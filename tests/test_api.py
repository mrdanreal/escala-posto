import importlib
import os
import sqlite3
import sys
from pathlib import Path

from fastapi.testclient import TestClient


def _load_app_with_tmp_db(tmp_path: Path):
    os.environ["DATA_DIR"] = str(tmp_path)
    os.environ["ADMIN_INITIAL_PASSWORD"] = "SenhaForte123"
    for mod in ("main", "database"):
        if mod in sys.modules:
            del sys.modules[mod]
    import database
    import main
    importlib.reload(database)
    importlib.reload(main)
    return database, main, TestClient(main.app)


def test_migracao_banco_antigo(tmp_path):
    db_file = tmp_path / "escala.db"
    conn = sqlite3.connect(db_file)
    conn.executescript(
        """
        CREATE TABLE stations (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL UNIQUE, code TEXT DEFAULT '', created_at TEXT NOT NULL);
        CREATE TABLE users (id INTEGER PRIMARY KEY AUTOINCREMENT, username TEXT NOT NULL UNIQUE, password_hash TEXT NOT NULL, role TEXT NOT NULL, station_id INTEGER, created_at TEXT NOT NULL);
        CREATE TABLE shifts (id INTEGER PRIMARY KEY AUTOINCREMENT, station_id INTEGER NOT NULL, name TEXT NOT NULL, start_hhmm TEXT NOT NULL, end_hhmm TEXT NOT NULL, break_minutes INTEGER NOT NULL, min_staff INTEGER NOT NULL);
        CREATE TABLE employees (id INTEGER PRIMARY KEY AUTOINCREMENT, station_id INTEGER NOT NULL, ext_id TEXT NOT NULL, name TEXT NOT NULL, gender TEXT NOT NULL, fixed_shift TEXT, prev_sundays_streak INTEGER NOT NULL, prev_consecutive_days INTEGER NOT NULL);
        CREATE TABLE schedules (id INTEGER PRIMARY KEY AUTOINCREMENT, station_id INTEGER NOT NULL, start_date TEXT NOT NULL, num_days INTEGER NOT NULL, holidays_json TEXT NOT NULL, result_json TEXT NOT NULL, created_by TEXT NOT NULL, created_at TEXT NOT NULL);
        INSERT INTO stations (name, code, created_at) VALUES ('Posto Legado', 'PL', '2026-01-01');
        """
    )
    conn.commit()
    conn.close()

    database, _, client = _load_app_with_tmp_db(tmp_path)
    st_cols = [r["name"] for r in database.get_conn().execute("PRAGMA table_info(stations)").fetchall()]
    assert "holidays_json" in st_cols
    assert "default_start_date" in st_cols
    emp_cols = [r["name"] for r in database.get_conn().execute("PRAGMA table_info(employees)").fetchall()]
    assert "absences_json" in emp_cols

    res = client.post("/api/login", json={"username": "admin", "password": "SenhaForte123"})
    assert res.status_code == 200


def test_fluxo_postos_feriados_isolados_e_virada_automatica(tmp_path):
    _, _, client = _load_app_with_tmp_db(tmp_path)
    assert client.post("/api/login", json={"username": "admin", "password": "SenhaForte123"}).status_code == 200

    r_st = client.post("/api/stations", json={"name": "Posto B", "code": "PB"})
    assert r_st.status_code == 200
    st2_id = r_st.json()["id"]
    assert client.put(f"/api/stations/{st2_id}", json={"name": "Posto B Editado", "code": "PBE"}).status_code == 200

    client.put("/api/stations/1/holidays", json={"holidays": [{"date": "2027-01-25", "name": "Aniversário SP"}]})
    cfg1 = client.get("/api/stations/1/config").json()
    cfg2 = client.get(f"/api/stations/{st2_id}/config").json()
    assert any(h["date"] == "2027-01-25" and h["name"] == "Aniversário SP" for h in cfg1["holidays"])
    assert cfg2["holidays"] == []

    gen = client.post("/api/stations/1/generate", json={
        "start_date": "2026-12-21",
        "num_days": 35,
        "holidays": cfg1["holidays"],
        "shifts": cfg1["shifts"],
        "employees": cfg1["employees"],
    })
    assert gen.status_code == 200
    carry = client.get("/api/stations/1/carryover?start_date=2027-01-25").json()
    assert carry["found"] is True
    assert carry["source_end_date"] == "2027-01-24"
    assert len(carry["carryover"]) == 9


def test_rbac_e_rate_limit_login(tmp_path):
    _, _, client = _load_app_with_tmp_db(tmp_path)
    assert client.post("/api/login", json={"username": "admin", "password": "SenhaForte123"}).status_code == 200
    assert client.post("/api/users", json={"username": "leitor", "password": "User1234", "role": "usuario", "station_id": 1}).status_code == 200
    client.post("/api/logout")

    assert client.post("/api/login", json={"username": "leitor", "password": "User1234"}).status_code == 200
    assert client.post("/api/stations", json={"name": "Invasor", "code": "X"}).status_code == 403
    assert client.put("/api/stations/1/holidays", json={"holidays": []}).status_code == 403
    client.post("/api/logout")

    for _ in range(5):
        r = client.post("/api/login", json={"username": "admin", "password": "errada"})
        assert r.status_code == 401
    r_blocked = client.post("/api/login", json={"username": "admin", "password": "errada"})
    assert r_blocked.status_code == 429


def test_proxy_headers_e_rate_limit_por_ip_real(tmp_path):
    from starlette.requests import Request
    from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

    _, main, _ = _load_app_with_tmp_db(tmp_path)

    def _make_req(client_host: str, xff: str | None = None) -> Request:
        headers = [(b"x-forwarded-for", xff.encode("latin1"))] if xff else []
        scope = {
            "type": "http",
            "method": "POST",
            "path": "/api/login",
            "headers": headers,
            "client": (client_host, 12345),
        }
        return Request(scope)

    # Proxy confiável (CGNAT Railway): pega IP público mais à direita, ignorando IP forjado à esquerda
    assert main._get_client_ip(_make_req("100.64.0.10", "1.2.3.4, 203.0.113.50")) == "203.0.113.50"
    assert main._get_client_ip(_make_req("10.0.0.5", "198.51.100.7, 100.64.0.10")) == "198.51.100.7"
    # Cliente público direto tentando forjar X-Forwarded-For é ignorado
    assert main._get_client_ip(_make_req("203.0.113.99", "198.51.100.1")) == "203.0.113.99"

    # Fluxo completo com ProxyHeadersMiddleware (mesma configuração do railway.json)
    trusted = "127.0.0.1,::1,10.0.0.0/8,100.64.0.0/10,172.16.0.0/12,192.168.0.0/16,fc00::/7,fe80::/10"
    proxied_app = ProxyHeadersMiddleware(main.app, trusted_hosts=trusted)
    client = TestClient(proxied_app, client=("100.64.0.10", 50000))

    for i in range(5):
        # Tentativa de bypass alternando o IP forjado à esquerda não funciona
        r = client.post(
            "/api/login",
            json={"username": "admin", "password": "errada"},
            headers={"X-Forwarded-For": f"1.1.1.{i}, 198.51.100.10", "X-Forwarded-Proto": "https"},
        )
        assert r.status_code == 401

    r_blocked = client.post(
        "/api/login",
        json={"username": "admin", "password": "errada"},
        headers={"X-Forwarded-For": "9.9.9.9, 198.51.100.10", "X-Forwarded-Proto": "https"},
    )
    assert r_blocked.status_code == 429

    # Outro usuário real (outro IP público) atrás do mesmo proxy não é bloqueado
    r_other_user = client.post(
        "/api/login",
        json={"username": "admin", "password": "SenhaForte123"},
        headers={"X-Forwarded-For": "198.51.100.20", "X-Forwarded-Proto": "https"},
    )
    assert r_other_user.status_code == 200
    assert "Secure" in r_other_user.headers.get("set-cookie", "")


def test_admin_initial_password_promove_senha_padrao_e_nao_sobrescreve_troca(tmp_path, monkeypatch):
    # Boot 1 sem ADMIN_INITIAL_PASSWORD: cria admin/admin123 com must_change_password=1
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.delenv("ADMIN_INITIAL_PASSWORD", raising=False)
    for mod in ("main", "database"):
        sys.modules.pop(mod, None)
    import database
    import main
    importlib.reload(database)
    importlib.reload(main)
    client1 = TestClient(main.app)
    r1 = client1.post("/api/login", json={"username": "admin", "password": "admin123"})
    assert r1.status_code == 200
    assert r1.json()["must_change_password"] is True
    assert 'escala_session="' not in r1.headers.get("set-cookie", "")

    # Boot 2 com ADMIN_INITIAL_PASSWORD definida depois: promove a senha padrão automaticamente
    monkeypatch.setenv("ADMIN_INITIAL_PASSWORD", "NovaSenhaEnv123")
    for mod in ("main", "database"):
        sys.modules.pop(mod, None)
    import database
    import main
    importlib.reload(database)
    importlib.reload(main)
    client2 = TestClient(main.app)
    assert client2.post("/api/login", json={"username": "admin", "password": "admin123"}).status_code == 401
    r2 = client2.post("/api/login", json={"username": "admin", "password": "NovaSenhaEnv123"})
    assert r2.status_code == 200
    assert r2.json()["must_change_password"] is False
    assert client2.get("/api/me").status_code == 200

    # Admin troca a senha pela UI -> próximo boot com ADMIN_INITIAL_PASSWORD não sobrescreve
    assert client2.post(
        "/api/change-password",
        json={"current_password": "NovaSenhaEnv123", "new_password": "SenhaEscolhidaUI456"},
    ).status_code == 200

    for mod in ("main", "database"):
        sys.modules.pop(mod, None)
    import database
    import main
    importlib.reload(database)
    importlib.reload(main)
    client3 = TestClient(main.app)
    assert client3.post("/api/login", json={"username": "admin", "password": "NovaSenhaEnv123"}).status_code == 401
    assert client3.post("/api/login", json={"username": "admin", "password": "SenhaEscolhidaUI456"}).status_code == 200


def test_ativos_frontend_servidos(tmp_path):
    _, _, client = _load_app_with_tmp_db(tmp_path)
    r_index = client.get("/")
    assert r_index.status_code == 200
    assert "/static/app.js" in r_index.text
    assert "/static/styles.css" in r_index.text
    assert client.get("/static/styles.css").status_code == 200
    assert client.get("/static/app.js").status_code == 200


def test_novo_posto_consistencia_e_edicao_manual(tmp_path):
    _, _, client = _load_app_with_tmp_db(tmp_path)
    assert client.post("/api/login", json={"username": "admin", "password": "SenhaForte123"}).status_code == 200

    # 1) Cria posto novo (vem com 2 turnos padrão e 0 funcionários)
    r_st = client.post("/api/stations", json={"name": "Posto Novo Teste", "code": "PNT"})
    assert r_st.status_code == 200
    st_id = r_st.json()["id"]

    cfg0 = client.get(f"/api/stations/{st_id}/config").json()
    assert len(cfg0["shifts"]) == 2
    assert len(cfg0["employees"]) == 0
    assert cfg0["latest_schedule_roster"] is None

    # 2) Salva turnos e equipe mínima para 5x2 (1 turno com min_staff=1, 4 frentistas)
    new_shifts = [{"name": "Diurno", "start_hhmm": "08:00", "end_hhmm": "17:00", "break_minutes": 60, "min_staff": 1}]
    new_emps = [
        {"id": "N1", "name": "Marcos", "gender": "M", "fixed_shift": "Diurno", "prev_sundays_streak": 0, "prev_consecutive_days": 0, "absences": []},
        {"id": "N2", "name": "Paulo", "gender": "M", "fixed_shift": "Diurno", "prev_sundays_streak": 0, "prev_consecutive_days": 0, "absences": []},
        {"id": "N3", "name": "Carla", "gender": "F", "fixed_shift": "Diurno", "prev_sundays_streak": 0, "prev_consecutive_days": 0, "absences": []},
        {"id": "N4", "name": "Lia", "gender": "F", "fixed_shift": "Diurno", "prev_sundays_streak": 0, "prev_consecutive_days": 0, "absences": []},
    ]
    assert client.put(f"/api/stations/{st_id}/config", json={"shifts": new_shifts, "employees": new_emps}).status_code == 200

    # 3) Gera primeira escala do posto novo
    r_gen = client.post(
        f"/api/stations/{st_id}/generate",
        json={
            "start_date": "2026-12-21",
            "num_days": 30,
            "holidays": [],
            "shifts": new_shifts,
            "employees": new_emps,
            "save_to_history": True,
        },
    )
    assert r_gen.status_code == 200
    gen_data = r_gen.json()
    assert gen_data["consistency"]["status"] == "ok"

    cfg1 = client.get(f"/api/stations/{st_id}/config").json()
    sched_id = cfg1["history"][0]["id"]
    assert cfg1["latest_schedule_roster"]["schedule_id"] == sched_id
    assert cfg1["latest_schedule_roster"]["consistency"]["error_count"] == 0

    # 4) Remove Marcos (N1) da equipe -> escala em curso deve acusar inconsistência automaticamente
    reduced_emps = [e for e in new_emps if e["id"] != "N1"]
    assert client.put(f"/api/stations/{st_id}/config", json={"shifts": new_shifts, "employees": reduced_emps}).status_code == 200

    cfg2 = client.get(f"/api/stations/{st_id}/config").json()
    assert cfg2["latest_schedule_roster"]["consistency"]["error_count"] > 0

    sched_after_del = client.get(f"/api/schedules/{sched_id}").json()
    assert sched_after_del["consistency"]["status"] == "error"
    assert any(m["id"] == "N1" for m in sched_after_del["consistency"]["missing_employees"])

    # 5) Validação prévia (dry-run) de edição manual limpando N1 para FOLGA e cobrindo com N2 onde necessário
    override_days = []
    for d in sched_after_del["days"]:
        assign = dict(d["assignments"])
        assign["N1"] = "FOLGA"
        if not any(assign[eid] == "Diurno" for eid in ("N2", "N3", "N4")):
            assign["N2"] = "Diurno"
        override_days.append({"date": d["date"], "assignments": assign})

    r_val = client.post(f"/api/schedules/{sched_id}/validate", json={"days": override_days})
    assert r_val.status_code == 200
    val_data = r_val.json()
    assert len(val_data["consistency"]["missing_employees"]) == 0
    # Ainda não persistiu
    still_orig = client.get(f"/api/schedules/{sched_id}").json()
    assert any(m["id"] == "N1" for m in still_orig["consistency"]["missing_employees"])

    # 6) Salva edição manual via PUT
    r_put = client.put(f"/api/schedules/{sched_id}", json={"days": override_days})
    assert r_put.status_code == 200
    put_data = r_put.json()
    assert put_data["manual_edited"] is True
    assert put_data["manual_edited_by"] == "admin"
    assert len(put_data["consistency"]["missing_employees"]) == 0

    # 7) Usuário somente leitura não pode validar nem editar manualmente
    assert client.post(
        "/api/users",
        json={"username": "leitor_manual", "password": "user1234", "role": "usuario", "station_id": st_id},
    ).status_code == 200
    client.post("/api/logout")
    assert client.post("/api/login", json={"username": "leitor_manual", "password": "user1234"}).status_code == 200
    assert client.post(f"/api/schedules/{sched_id}/validate", json={"days": override_days}).status_code == 403
    assert client.put(f"/api/schedules/{sched_id}", json={"days": override_days}).status_code == 403


def test_shift_payload_bounds_and_static_cache_headers(tmp_path):
    _, _, client = _load_app_with_tmp_db(tmp_path)

    r_root = client.get("/")
    assert r_root.status_code == 200
    assert r_root.headers.get("cache-control") == "no-cache"

    r_js = client.get("/static/app.js")
    assert r_js.status_code == 200
    assert r_js.headers.get("cache-control") == "no-cache"

    assert client.post("/api/login", json={"username": "admin", "password": "SenhaForte123"}).status_code == 200

    # min_staff fora do intervalo (0 ou > 50) e break_minutes fora (negativo ou > 240) -> HTTP 422
    assert (
        client.put(
            "/api/stations/1/config",
            json={
                "shifts": [{"name": "Manhã", "start_hhmm": "05:00", "end_hhmm": "13:00", "break_minutes": 60, "min_staff": 0}],
                "employees": [],
            },
        ).status_code
        == 422
    )
    assert (
        client.put(
            "/api/stations/1/config",
            json={
                "shifts": [{"name": "Manhã", "start_hhmm": "05:00", "end_hhmm": "13:00", "break_minutes": 60, "min_staff": 51}],
                "employees": [],
            },
        ).status_code
        == 422
    )
    assert (
        client.put(
            "/api/stations/1/config",
            json={
                "shifts": [{"name": "Manhã", "start_hhmm": "05:00", "end_hhmm": "13:00", "break_minutes": 300, "min_staff": 2}],
                "employees": [],
            },
        ).status_code
        == 422
    )


def test_ferias_parceladas_clt_e_atestado_escala_vigente(tmp_path):
    _, _, client = _load_app_with_tmp_db(tmp_path)
    assert client.post("/api/login", json={"username": "admin", "password": "SenhaForte123"}).status_code == 200

    # Cadastra Natal como feriado no posto 1
    r_hol = client.put(
        "/api/stations/1/holidays",
        json={"holidays": [{"date": "2026-12-25", "name": "Natal"}]},
    )
    assert r_hol.status_code == 200

    # Pega primeiro frentista e gera escala vigente (2026-12-21, 35 dias)
    cfg = client.get("/api/stations/1/config").json()
    emp_id = cfg["employees"][0]["id"]
    r_gen = client.post(
        "/api/stations/1/generate",
        json={
            "start_date": "2026-12-21",
            "num_days": 35,
            "holidays": [{"date": "2026-12-25", "name": "Natal"}],
            "shifts": cfg["shifts"],
            "employees": cfg["employees"],
            "save_to_history": True,
        },
    )
    assert r_gen.status_code == 200
    sched = r_gen.json()
    sched_id = client.get("/api/stations/1/config").json()["history"][0]["id"]

    # 1) CLT Art. 134 §1º: parcela de férias < 5 dias deve ser bloqueada (400)
    r_short = client.post(
        "/api/stations/1/absences",
        json={"employee_id": emp_id, "start": "2027-02-01", "end": "2027-02-04", "type": "ferias", "apply_to_schedules": False},
    )
    assert r_short.status_code == 400
    assert "Art. 134" in r_short.json()["detail"]

    # 2) CLT Art. 134 §3º: férias iniciando nos 2 dias anteriores a feriado (Natal 25/12) -> bloqueado (400)
    r_pre_hol = client.post(
        "/api/stations/1/absences",
        json={"employee_id": emp_id, "start": "2026-12-23", "end": "2027-01-05", "type": "ferias", "apply_to_schedules": False},
    )
    assert r_pre_hol.status_code == 400
    assert "Art. 134" in r_pre_hol.json()["detail"]

    # 3) Parcelamento válido futuro: 1ª parcela 15d + 2ª parcela 15d
    r_v1 = client.post(
        "/api/stations/1/absences",
        json={"employee_id": emp_id, "start": "2027-02-01", "end": "2027-02-15", "type": "ferias", "note": "1ª parcela", "apply_to_schedules": False},
    )
    assert r_v1.status_code == 200
    assert r_v1.json()["clt_warnings"] == []

    # Sobreposição de férias no mesmo frentista -> 400
    r_overlap = client.post(
        "/api/stations/1/absences",
        json={"employee_id": emp_id, "start": "2027-02-10", "end": "2027-02-20", "type": "ferias", "apply_to_schedules": False},
    )
    assert r_overlap.status_code == 400

    r_v2 = client.post(
        "/api/stations/1/absences",
        json={"employee_id": emp_id, "start": "2027-07-05", "end": "2027-07-19", "type": "ferias", "note": "2ª parcela", "apply_to_schedules": False},
    )
    assert r_v2.status_code == 200
    assert r_v2.json()["clt_warnings"] == []

    # 4) Atestado na escala vigente (apply_to_schedules=True) substitui dia trabalhado e reaudita CLT
    worked_day = next(
        d["date"] for d in sched["days"] if d["assignments"].get(emp_id) not in ("FOLGA", "FÉRIAS", "ATESTADO", "FOLGA SOLIC.")
    )
    r_med = client.post(
        "/api/stations/1/absences",
        json={
            "employee_id": emp_id,
            "start": worked_day,
            "end": worked_day,
            "type": "atestado",
            "note": "Atestado 1 dia",
            "apply_to_schedules": True,
        },
    )
    assert r_med.status_code == 200
    med_body = r_med.json()
    assert len(med_body["updated_schedules"]) == 1
    assert med_body["updated_schedules"][0]["schedule_id"] == sched_id
    assert med_body["updated_schedules"][0]["days_updated"] == 1

    # Escala salva agora mostra ATESTADO naquela data
    reloaded = client.get(f"/api/schedules/{sched_id}").json()
    target_day = next(d for d in reloaded["days"] if d["date"] == worked_day)
    assert target_day["assignments"][emp_id] == "ATESTADO"

    # 5) Remoção de ausência via DELETE funciona
    r_del = client.request(
        "DELETE",
        "/api/stations/1/absences",
        json={"employee_id": emp_id, "start": "2027-07-05", "end": "2027-07-19", "type": "ferias"},
    )
    assert r_del.status_code == 200
    assert r_del.json()["removed"] == 1
    assert isinstance(r_del.json()["employee_absences"], list)


def test_gerente_multi_posto_e_exportacao_json_laudo(tmp_path):
    _, _, client = _load_app_with_tmp_db(tmp_path)
    assert client.post("/api/login", json={"username": "admin", "password": "SenhaForte123"}).status_code == 200

    # Cria Posto 2 e Posto 3 (Posto 1 já existe no seed)
    r2 = client.post("/api/stations", json={"name": "Posto 2 - Centro", "code": "P02"})
    r3 = client.post("/api/stations", json={"name": "Posto 3 - Rodovia", "code": "P03"})
    assert r2.status_code == 200 and r3.status_code == 200
    st2_id = r2.json()["id"]
    st3_id = r3.json()["id"]

    # Cria gerente vinculado a 2 postos (1 e st2_id), sem acesso a st3_id
    r_u = client.post(
        "/api/users",
        json={"username": "gerente_rede", "password": "Password123", "role": "gerente", "station_ids": [1, st2_id]},
    )
    assert r_u.status_code == 200
    assert r_u.json()["station_ids"] == sorted([1, st2_id])

    users = client.get("/api/users").json()
    mgr = next(u for u in users if u["username"] == "gerente_rede")
    assert mgr["station_ids"] == sorted([1, st2_id])
    assert len(mgr["station_names"]) == 2

    # Gera uma escala no Posto 1 para validar export.json + legal_report
    cfg1 = client.get("/api/stations/1/config").json()
    r_gen = client.post(
        "/api/stations/1/generate",
        json={
            "start_date": "2026-12-21",
            "num_days": 30,
            "holidays": [],
            "shifts": cfg1["shifts"],
            "employees": cfg1["employees"],
            "save_to_history": True,
        },
    )
    assert r_gen.status_code == 200
    assert r_gen.json()["legal_report"]["rules_total"] == 10
    sched_id = client.get("/api/stations/1/config").json()["history"][0]["id"]

    # Login como gerente_rede: vê postos 1 e 2, bloqueado no posto 3
    client.post("/api/logout")
    assert client.post("/api/login", json={"username": "gerente_rede", "password": "Password123"}).status_code == 200
    vis_ids = [s["id"] for s in client.get("/api/stations").json()]
    assert vis_ids == sorted([1, st2_id])
    assert client.get("/api/stations/1/config").status_code == 200
    assert client.get(f"/api/stations/{st2_id}/config").status_code == 200
    assert client.get(f"/api/stations/{st3_id}/config").status_code == 403

    # Export JSON estruturado (RH/Folha + Laudo) acessível ao gerente do Posto 1
    exp = client.get(f"/api/schedules/{sched_id}/export.json")
    assert exp.status_code == 200
    body = exp.json()
    assert body["schema_version"] == "1.0"
    assert body["legal_report"]["rules_total"] == 10
    assert len(body["payroll_audit_summary"]) == len(cfg1["employees"])
    assert len(body["daily_assignments"]) == 30

    # Admin reatribui gerente_rede para [st2_id, st3_id] via PUT /api/users/{id}/stations
    client.post("/api/logout")
    assert client.post("/api/login", json={"username": "admin", "password": "SenhaForte123"}).status_code == 200
    r_upd = client.put(f"/api/users/{mgr['id']}/stations", json={"station_ids": [st2_id, st3_id]})
    assert r_upd.status_code == 200

    client.post("/api/logout")
    assert client.post("/api/login", json={"username": "gerente_rede", "password": "Password123"}).status_code == 200
    vis_ids2 = [s["id"] for s in client.get("/api/stations").json()]
    assert vis_ids2 == sorted([st2_id, st3_id])
    assert client.get("/api/stations/1/config").status_code == 403
    assert client.get(f"/api/stations/{st3_id}/config").status_code == 200