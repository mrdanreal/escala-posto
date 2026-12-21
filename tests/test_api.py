import importlib
import json
import os
import sqlite3
import sys
from datetime import date, timedelta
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
    r_landing = client.get("/")
    assert r_landing.status_code == 200
    assert "/static/landing.js" in r_landing.text
    assert "/static/styles.css" in r_landing.text

    r_app = client.get("/app")
    assert r_app.status_code == 200
    assert "/static/app.js" in r_app.text
    assert "/static/styles.css" in r_app.text

    assert client.get("/static/styles.css").status_code == 200
    assert client.get("/static/landing.js").status_code == 200
    assert client.get("/static/app.js").status_code == 200


def test_novo_posto_consistencia_e_edicao_manual(tmp_path):
    _, _, client = _load_app_with_tmp_db(tmp_path)
    assert client.post("/api/login", json={"username": "admin", "password": "SenhaForte123"}).status_code == 200

    # 1) Cria posto novo (inicia zerado: 0 turnos e 0 funcionários)
    r_st = client.post("/api/stations", json={"name": "Posto Novo Teste", "code": "PNT"})
    assert r_st.status_code == 200
    st_id = r_st.json()["id"]

    cfg0 = client.get(f"/api/stations/{st_id}/config").json()
    assert cfg0["shifts"] == []
    assert cfg0["employees"] == []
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

    r_app = client.get("/app")
    assert r_app.status_code == 200
    assert r_app.headers.get("cache-control") == "no-cache"

    r_equipe = client.get("/equipe")
    assert r_equipe.status_code == 200
    assert r_equipe.headers.get("cache-control") == "no-cache"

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

    # Login como gerente_rede: primeiro acesso exige aceite dos termos legais antes de operar
    client.post("/api/logout")
    assert client.post("/api/login", json={"username": "gerente_rede", "password": "Password123"}).status_code == 200
    assert client.get("/api/stations").status_code == 428
    assert client.post("/api/legal/accept", json={"accepted": True}).status_code == 200
    vis_ids = [s["id"] for s in client.get("/api/stations").json()]
    assert vis_ids == sorted([1, st2_id])
    assert client.get("/api/stations/1/config").status_code == 200
    assert client.get(f"/api/stations/{st2_id}/config").status_code == 200
    assert client.get(f"/api/stations/{st3_id}/config").status_code == 403

    # Export JSON estruturado (RH/Folha + Laudo) acessível ao gerente do Posto 1
    exp = client.get(f"/api/schedules/{sched_id}/export.json")
    assert exp.status_code == 200
    body = exp.json()
    assert body["schema_version"] == "1.2"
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


def test_cpf_mod11_unicidade_chave_integracao_e_carryover(tmp_path):
    _, _, client = _load_app_with_tmp_db(tmp_path)
    assert client.post("/api/login", json={"username": "admin", "password": "SenhaForte123"}).status_code == 200

    cfg = client.get("/api/stations/1/config").json()
    emps = cfg["employees"]

    # 1) CPF com dígito verificador inválido -> HTTP 400
    bad_emps = [dict(e) for e in emps]
    bad_emps[0]["cpf"] = "123.456.789-00"
    r_bad = client.put("/api/stations/1/config", json={"shifts": cfg["shifts"], "employees": bad_emps})
    assert r_bad.status_code == 400

    # 2) CPF com dígitos repetidos -> HTTP 400
    rep_emps = [dict(e) for e in emps]
    rep_emps[0]["cpf"] = "111.111.111-11"
    assert client.put("/api/stations/1/config", json={"shifts": cfg["shifts"], "employees": rep_emps}).status_code == 400

    # 3) CPF duplicado no mesmo posto -> HTTP 400
    dup_emps = [dict(e) for e in emps]
    dup_emps[0]["cpf"] = "529.982.247-25"
    dup_emps[1]["cpf"] = "52998224725"
    r_dup = client.put("/api/stations/1/config", json={"shifts": cfg["shifts"], "employees": dup_emps})
    assert r_dup.status_code == 400
    assert "duplicado" in r_dup.json()["detail"].lower()

    # 4) CPF válido no 1º, só matrícula no 2º, vazio nos demais (zero fricção!) -> HTTP 200
    good_emps = [dict(e) for e in emps]
    good_emps[0]["cpf"] = "529.982.247-25"
    good_emps[0]["registration_code"] = "F-101"
    good_emps[1]["cpf"] = ""
    good_emps[1]["registration_code"] = "F-102"
    r_ok = client.put("/api/stations/1/config", json={"shifts": cfg["shifts"], "employees": good_emps})
    assert r_ok.status_code == 200

    # Gera escala e verifica chaves de integração + LGPD masking + readiness
    r_gen = client.post(
        "/api/stations/1/generate",
        json={
            "start_date": "2026-12-21",
            "num_days": 30,
            "holidays": [],
            "shifts": cfg["shifts"],
            "employees": good_emps,
            "save_to_history": True,
        },
    )
    assert r_gen.status_code == 200
    gen_data = r_gen.json()
    e0 = next(e for e in gen_data["employee_summary"] if e["id"] == good_emps[0]["id"])
    e1 = next(e for e in gen_data["employee_summary"] if e["id"] == good_emps[1]["id"])
    e2 = next(e for e in gen_data["employee_summary"] if e["id"] == good_emps[2]["id"])
    assert e0["cpf"] == "52998224725"
    assert e0["cpf_masked"] == "•••.982.247-••"
    assert e0["integration_key"] == "cpf:52998224725"
    assert e1["integration_key"] == "mat:F-102"
    assert e2["integration_key"].startswith("local:1:")
    assert gen_data["integration_readiness"]["with_cpf"] == 1
    assert gen_data["integration_readiness"]["with_registration_code"] == 2
    assert gen_data["integration_readiness"]["ready"] is False

    # Carryover continua casando por CPF mesmo se o frentista for renomeado e mudar ext_id
    renamed_emps = [dict(e) for e in good_emps]
    renamed_emps[0]["id"] = "E_NEW_ID"
    renamed_emps[0]["name"] = "João Renomeado Completo"
    assert client.put("/api/stations/1/config", json={"shifts": cfg["shifts"], "employees": renamed_emps}).status_code == 200
    co = client.get("/api/stations/1/carryover?start_date=2027-01-20").json()
    assert co["found"] is True
    assert "E_NEW_ID" in co["carryover"]


def test_exportacoes_folha_rep_por_competencia_e_congelamento_tempus_regit_actum(tmp_path):
    _, _, client = _load_app_with_tmp_db(tmp_path)
    assert client.post("/api/login", json={"username": "admin", "password": "SenhaForte123"}).status_code == 200

    cfg = client.get("/api/stations/1/config").json()
    emps = [dict(e) for e in cfg["employees"]]
    emps[0]["cpf"] = "52998224725"
    emps[0]["registration_code"] = "MAT-01"
    r_gen = client.post(
        "/api/stations/1/generate",
        json={
            "start_date": "2026-12-21",
            "num_days": 35,
            "holidays": [{"date": "2026-12-25", "name": "Natal"}],
            "shifts": cfg["shifts"],
            "employees": emps,
            "save_to_history": True,
        },
    )
    assert r_gen.status_code == 200
    sched_id = r_gen.json()["schedule_id"]
    assert r_gen.json()["schedule_status"] == "draft"

    # CSV Folha filtrado pela competência 2026-12
    r_pay = client.get(f"/api/schedules/{sched_id}/export-payroll.csv?competence=2026-12")
    assert r_pay.status_code == 200
    pay_text = r_pay.content.decode("utf-8-sig")
    assert "chave_integracao;matricula;cpf;nome" in pay_text
    assert "2026-12;cpf:52998224725;MAT-01;52998224725" in pay_text

    # CSV Ponto REP-P filtrado pela competência 2026-12 (11 dias x num_emps + header)
    r_rep = client.get(f"/api/schedules/{sched_id}/export-rep.csv?competence=2026-12")
    assert r_rep.status_code == 200
    rep_lines = [ln for ln in r_rep.content.decode("utf-8-sig").splitlines() if ln.strip()]
    assert len(rep_lines) == 1 + 11 * len(emps)
    assert "data;dia_semana;chave_integracao;matricula;cpf;nome;tipo_dia;turno;entrada;saida;intervalo_min" in rep_lines[0]

    # Publica & Congela com assinatura SHA-256
    r_pub = client.post(f"/api/schedules/{sched_id}/publish")
    assert r_pub.status_code == 200
    pub_body = r_pub.json()
    assert pub_body["schedule_status"] == "published"
    assert len(pub_body["legal_hash"]) == 64
    assert pub_body["integrity_valid"] is True

    # Edição manual em escala publicada deve ser bloqueada com HTTP 409
    override = [{"date": d["date"], "assignments": dict(d["assignments"])} for d in pub_body["days"]]
    r_edit_blocked = client.put(f"/api/schedules/{sched_id}", json={"days": override})
    assert r_edit_blocked.status_code == 409

    # Tempus regit actum: mesmo que um frentista saia da equipe depois, a escala publicada permanece íntegra
    trimmed = emps[:-1]
    assert client.put("/api/stations/1/config", json={"shifts": cfg["shifts"], "employees": trimmed}).status_code == 200
    r_after = client.get(f"/api/schedules/{sched_id}")
    assert r_after.status_code == 200
    assert r_after.json()["integrity_valid"] is True
    assert r_after.json()["consistency"]["error_count"] == 0

    # Reabre para rascunho -> volta a auditar ao vivo (detecta frentista removido) e impede republicação com erro (HTTP 400)
    r_reopen = client.post(f"/api/schedules/{sched_id}/reopen")
    assert r_reopen.status_code == 200
    assert r_reopen.json()["schedule_status"] == "draft"
    assert r_reopen.json()["consistency"]["error_count"] > 0
    r_pub_fail = client.post(f"/api/schedules/{sched_id}/publish")
    assert r_pub_fail.status_code == 400


def test_integracoes_pagas_gate_402_webhook_hmac_e_api_token(tmp_path, monkeypatch):
    _, main_mod, client = _load_app_with_tmp_db(tmp_path)
    assert client.post("/api/login", json={"username": "admin", "password": "SenhaForte123"}).status_code == 200

    # Status inicial é trial
    r_get = client.get("/api/stations/1/integrations")
    assert r_get.status_code == 200
    assert r_get.json()["billing_status"] == "trial"
    assert r_get.json()["is_paid"] is False

    # Tentar habilitar envio automático ou rotacionar token em posto trial -> HTTP 402
    r_402 = client.put(
        "/api/stations/1/integrations",
        json={
            "billing_status": "trial",
            "webhook_url": "https://api.contabilidade.exemplo.com/hook",
            "emails": ["folha@contabilidade.com.br"],
            "auto_send": True,
        },
    )
    assert r_402.status_code == 402
    assert client.post("/api/stations/1/integrations/test-webhook").status_code == 402

    # Proteção SSRF bloqueia localhost / IP privado
    r_ssrf = client.put(
        "/api/stations/1/integrations",
        json={
            "billing_status": "active",
            "webhook_url": "http://127.0.0.1:8000/internal",
            "emails": [],
            "auto_send": False,
        },
    )
    assert r_ssrf.status_code == 400

    # Ativa posto como pagante (billing_status = 'active') -> gera API Token e segredo HMAC
    r_act = client.put(
        "/api/stations/1/integrations",
        json={
            "billing_status": "active",
            "webhook_url": "https://api.contabilidade.exemplo.com/hook",
            "emails": ["folha@contabilidade.com.br"],
            "auto_send": True,
            "rotate_api_token": True,
            "rotate_webhook_secret": True,
        },
    )
    assert r_act.status_code == 200
    act_data = r_act.json()
    assert act_data["is_paid"] is True
    assert act_data["auto_send"] is True
    api_token = act_data["plain_api_token"]
    wh_secret = act_data["plain_webhook_secret"]
    assert api_token.startswith("el_")
    assert wh_secret.startswith("whsec_")

    # Mock do envio HTTP do webhook para validar disparo assinado no publish
    sent_calls = []

    def fake_dispatch(url, secret, event, payload):
        sent_calls.append({"url": url, "secret": secret, "event": event, "schedule_id": payload["schedule"]["id"]})
        return {"sent": True, "http_status": 200, "error": None}

    monkeypatch.setattr(main_mod, "_dispatch_webhook", fake_dispatch)

    cfg = client.get("/api/stations/1/config").json()
    r_gen = client.post(
        "/api/stations/1/generate",
        json={
            "start_date": "2026-12-21",
            "num_days": 30,
            "holidays": [],
            "shifts": cfg["shifts"],
            "employees": cfg["employees"],
            "save_to_history": True,
        },
    )
    sched_id = r_gen.json()["schedule_id"]

    r_pub = client.post(f"/api/schedules/{sched_id}/publish")
    assert r_pub.status_code == 200
    disp = r_pub.json()["integration_dispatch"]
    assert disp["eligible"] is True
    assert disp["webhook_result"]["sent"] is True
    assert disp["auto_email_targets"] == ["folha@contabilidade.com.br"]
    assert len(sent_calls) == 1 and sent_calls[0]["event"] == "schedule.published"
    assert sent_calls[0]["secret"] == wh_secret

    # Pull API externa com Bearer Token válido -> HTTP 200 (sem cookie de sessão!)
    client.post("/api/logout")
    r_pull_unauth = client.get("/api/integrations/stations/1/latest-export.json")
    assert r_pull_unauth.status_code == 401
    r_pull_ok = client.get(
        "/api/integrations/stations/1/latest-export.json",
        headers={"Authorization": f"Bearer {api_token}"},
    )
    assert r_pull_ok.status_code == 200
    assert r_pull_ok.json()["schedule"]["id"] == sched_id
    assert r_pull_ok.json()["schedule"]["status"] == "published"

    # Rebaixa posto para inadimplente ('past_due') -> API Token imediatamente bloqueado com HTTP 402
    assert client.post("/api/login", json={"username": "admin", "password": "SenhaForte123"}).status_code == 200
    r_down = client.put(
        "/api/stations/1/integrations",
        json={
            "billing_status": "past_due",
            "webhook_url": "https://api.contabilidade.exemplo.com/hook",
            "emails": ["folha@contabilidade.com.br"],
            "auto_send": False,
        },
    )
    assert r_down.status_code == 200
    assert r_down.json()["auto_send"] is False

    r_pull_402 = client.get(
        "/api/integrations/stations/1/latest-export.json",
        headers={"Authorization": f"Bearer {api_token}"},
    )
    assert r_pull_402.status_code == 402


def test_escala_12x36_api_carryover_31_dias_exportacoes_e_crew_isolamento(tmp_path):
    import csv
    import io

    _, _, client = _load_app_with_tmp_db(tmp_path)
    assert client.post("/api/login", json={"username": "admin", "password": "SenhaForte123"}).status_code == 200

    st_res = client.post("/api/stations", json={"name": "Posto 12x36 Rodovia", "code": "P12"})
    assert st_res.status_code == 200
    st_id = st_res.json()["id"]

    shifts_payload = [
        {"name": "Manhã", "start_hhmm": "06:00", "end_hhmm": "14:00", "break_minutes": 60, "min_staff": 1, "regime": "5x2", "intrajornada_mode": "granted"},
        {"name": "Dia 12x36", "start_hhmm": "07:00", "end_hhmm": "19:00", "break_minutes": 60, "min_staff": 1, "regime": "12x36", "intrajornada_mode": "granted"},
        {"name": "Noite 12x36", "start_hhmm": "19:00", "end_hhmm": "31:00", "break_minutes": 60, "min_staff": 1, "regime": "12x36", "intrajornada_mode": "indemnified"},
    ]
    emps_payload = [
        {"id": "M1", "name": "João 5x2", "gender": "M", "fixed_shift": "Manhã", "work_regime": "5x2"},
        {"id": "M2", "name": "Paula 5x2", "gender": "F", "fixed_shift": "Manhã", "work_regime": "5x2"},
        {"id": "D1", "name": "Carlos Dia", "gender": "M", "fixed_shift": "Dia 12x36", "work_regime": "12x36"},
        {"id": "D2", "name": "Ana Dia", "gender": "F", "fixed_shift": "Dia 12x36", "work_regime": "12x36"},
        {"id": "N1", "name": "Bruno Noite", "gender": "M", "fixed_shift": "Noite 12x36", "work_regime": "12x36"},
        {"id": "N2", "name": "Diana Noite", "gender": "F", "fixed_shift": "Noite 12x36", "work_regime": "12x36"},
    ]

    # Gera mês de 31 dias (outubro/2026) com feriado 12/10
    r_gen = client.post(
        f"/api/stations/{st_id}/generate",
        json={
            "start_date": "2026-10-01",
            "num_days": 31,
            "holidays": [{"date": "2026-10-12", "name": "Nossa Sra. Aparecida"}],
            "shifts": shifts_payload,
            "employees": emps_payload,
            "regime_12x36_legal_basis": "acordo_individual",
            "max_12x36_shift_minutes": 720,
            "pay_holidays_100_in_12x36_cct": False,
            "apply_reduced_hour_on_prorogation": True,
            "save_to_history": True,
        },
    )
    assert r_gen.status_code == 200
    g1 = r_gen.json()
    sched_id = g1["schedule_id"]
    assert g1["has_12x36"] is True
    assert g1["regime_12x36_legal_basis"] == "acordo_individual"
    assert g1["consistency"]["error_count"] == 0
    assert g1["legal_report"]["rules_total"] == 13

    # Publica e valida integridade SHA-256 v2
    r_pub = client.post(f"/api/schedules/{sched_id}/publish")
    assert r_pub.status_code == 200
    assert r_pub.json()["integrity_valid"] is True

    # Carryover para 01/11/2026 (mês seguinte após mês de 31 dias): quem trabalhou Noite 12x36 em 31/10 tem offset +420 (07:00 de 01/11)
    r_co = client.get(f"/api/stations/{st_id}/carryover?start_date=2026-11-01")
    assert r_co.status_code == 200
    co = r_co.json()
    assert co["found"] is True
    last_day_assign = g1["days"][-1]["assignments"]
    night_worker_last = "N1" if last_day_assign["N1"] == "Noite 12x36" else "N2"
    assert co["carryover"][night_worker_last]["prev_worked_last_day"] is True
    assert co["carryover"][night_worker_last]["prev_last_shift_end_offset_min"] == 420

    # Gera novembro aplicando carryover: quem trabalhou em 31/10 obrigatoriamente folga em 01/11
    emps_nov = []
    for e in emps_payload:
        c = co["carryover"][e["id"]]
        emps_nov.append({
            **e,
            "prev_sundays_streak": c["prev_sundays_streak"],
            "prev_consecutive_days": c["prev_consecutive_days"],
            "prev_last_shift_end_offset_min": c["prev_last_shift_end_offset_min"],
        })
    r_nov = client.post(
        f"/api/stations/{st_id}/generate",
        json={
            "start_date": "2026-11-01",
            "num_days": 30,
            "holidays": [],
            "shifts": shifts_payload,
            "employees": emps_nov,
            "regime_12x36_legal_basis": "acordo_individual",
            "save_to_history": False,
        },
    )
    assert r_nov.status_code == 200
    assert r_nov.json()["days"][0]["assignments"][night_worker_last] == "FOLGA"

    # Export JSON v1.2 + Folha CSV + REP-P CSV
    r_json = client.get(f"/api/schedules/{sched_id}/export.json")
    assert r_json.status_code == 200
    ej = r_json.json()
    assert ej["schema_version"] == "1.2"
    assert ej["schedule"]["has_12x36"] is True
    assert any(s["regime"] == "12x36" and s["intrajornada_mode"] == "indemnified" for s in ej["shifts"])

    r_pay = client.get(f"/api/schedules/{sched_id}/export-payroll.csv")
    assert r_pay.status_code == 200
    pay_rows = list(csv.DictReader(io.StringIO(r_pay.text.lstrip("\ufeff")), delimiter=";"))
    assert "regime_jornada" in pay_rows[0]
    assert "feriados_12x36_compensados" in pay_rows[0]
    assert "horas_prorrogacao_pos_05h" in pay_rows[0]
    assert "intrajornada_indenizada_h" in pay_rows[0]
    n1_row = next(r for r in pay_rows if r["nome"] == "Bruno Noite")
    assert n1_row["regime_jornada"] == "12x36"
    assert float(n1_row["horas_prorrogacao_pos_05h"]) > 0
    assert float(n1_row["intrajornada_indenizada_h"]) > 0

    r_rep = client.get(f"/api/schedules/{sched_id}/export-rep.csv")
    assert r_rep.status_code == 200
    rep_rows = list(csv.DictReader(io.StringIO(r_rep.text.lstrip("\ufeff")), delimiter=";"))
    assert "regime_jornada" in rep_rows[0]
    assert "feriado_compensado_12x36" in rep_rows[0]
    assert any(r["tipo_dia"] == "DSR_FOLGA" and r["regime_jornada"] == "12x36" for r in rep_rows)
    assert any(r["data"] == "2026-10-12" and r["feriado_compensado_12x36"] == "SIM" for r in rep_rows)

    # Férias em frentista 12x36 emite alerta CLT Art. 134 §3º
    r_vac = client.post(
        f"/api/stations/{st_id}/absences",
        json={"employee_id": "D1", "start": "2026-12-01", "end": "2026-12-10", "type": "ferias"},
    )
    assert r_vac.status_code == 200
    assert any("134 §3º" in w for w in r_vac.json().get("clt_warnings", []))

    # App do Frentista (/api/crew): expõe work_regime e bloqueia troca_turno entre regimes diferentes
    link = client.post(f"/api/stations/{st_id}/crew/N1/link").json()
    hdr = {"X-Crew-Token": link["token"]}
    me = client.get("/api/crew/me", headers=hdr).json()
    assert me["employee"]["work_regime"] == "12x36"
    r_bad_swap = client.post(
        "/api/crew/requests",
        headers=hdr,
        json={
            "type": "troca_turno",
            "start": (date.today() + timedelta(days=7)).isoformat(),
            "desired_shift": "Manhã",
        },
    )
    assert r_bad_swap.status_code == 400
    assert "regime" in r_bad_swap.json()["detail"].lower()


def test_migracao_banco_legado_sem_colunas_12x36(tmp_path, monkeypatch):
    import importlib
    import sqlite3

    db_file = tmp_path / "legacy_pre_12x36.db"
    conn = sqlite3.connect(db_file)
    conn.executescript(
        """
        CREATE TABLE stations (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, code TEXT DEFAULT '');
        CREATE TABLE shifts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            station_id INTEGER NOT NULL,
            name TEXT NOT NULL,
            start_hhmm TEXT NOT NULL,
            end_hhmm TEXT NOT NULL,
            break_minutes INTEGER NOT NULL DEFAULT 60,
            min_staff INTEGER NOT NULL DEFAULT 2
        );
        CREATE TABLE employees (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            station_id INTEGER NOT NULL,
            ext_id TEXT NOT NULL,
            name TEXT NOT NULL,
            gender TEXT NOT NULL,
            fixed_shift TEXT,
            prev_sundays_streak INTEGER NOT NULL DEFAULT 0,
            prev_consecutive_days INTEGER NOT NULL DEFAULT 0,
            absences_json TEXT NOT NULL DEFAULT '[]'
        );
        INSERT INTO stations (id, name, code) VALUES (1, 'Posto Legado 5x2', 'LEG');
        INSERT INTO shifts (station_id, name, start_hhmm, end_hhmm, break_minutes, min_staff)
            VALUES (1, 'Manhã', '06:00', '14:00', 60, 2);
        INSERT INTO employees (station_id, ext_id, name, gender, fixed_shift)
            VALUES (1, 'E1', 'José', 'M', 'Manhã');
        """
    )
    conn.commit()
    conn.close()

    monkeypatch.setenv("ESCALA_DB_PATH", str(db_file))
    import database as db_mod
    importlib.reload(db_mod)
    db_mod.init_db()

    with db_mod.get_conn() as c:
        sh = c.execute("SELECT regime, intrajornada_mode FROM shifts WHERE station_id = 1").fetchone()
        em = c.execute("SELECT work_regime, prev_last_shift_end_offset_min FROM employees WHERE station_id = 1").fetchone()
        assert sh["regime"] == "5x2"
        assert sh["intrajornada_mode"] == "granted"
        assert em["work_regime"] == "5x2"
        assert em["prev_last_shift_end_offset_min"] is None


def test_login_nao_expoe_password_hash(tmp_path):
    database, main_mod, client = _load_app_with_tmp_db(tmp_path)

    r_login = client.post("/api/login", json={"username": "admin", "password": "SenhaForte123"})
    assert r_login.status_code == 200
    login_data = r_login.json()
    assert "password_hash" not in login_data
    assert "password_hash" not in r_login.text

    r_me = client.get("/api/me")
    assert r_me.status_code == 200
    me_data = r_me.json()
    assert "password_hash" not in me_data
    assert set(login_data.keys()) == set(me_data.keys())

    # Também valida login por e-mail
    r_create = client.post(
        "/api/users",
        json={
            "username": "gestor_sec",
            "email": "gestor.sec@posto.com.br",
            "password": "Password123",
            "role": "usuario",
            "station_id": 1,
        },
    )
    assert r_create.status_code == 200
    assert "password_hash" not in r_create.json()

    r_email_login = client.post(
        "/api/login",
        json={"username": "gestor.sec@posto.com.br", "password": "Password123"},
    )
    assert r_email_login.status_code == 200
    email_data = r_email_login.json()
    assert email_data["username"] == "gestor_sec"
    assert "password_hash" not in email_data
    assert "password_hash" not in r_email_login.text

    # Defesa em profundidade: _build_user_context nunca vaza password_hash mesmo se receber SELECT *
    with database.get_conn() as conn:
        full_row = conn.execute("SELECT * FROM users WHERE username = 'admin'").fetchone()
        assert "password_hash" in dict(full_row)
        ctx = main_mod._build_user_context(conn, full_row)
        assert "password_hash" not in ctx
        assert "created_at" not in ctx


def test_api_desired_staff_por_dia_semana_validacao_geracao_publicacao_e_export(tmp_path):
    _, _, client = _load_app_with_tmp_db(tmp_path)
    assert client.post("/api/login", json={"username": "admin", "password": "SenhaForte123"}).status_code == 200
    st_id = client.get("/api/stations").json()[0]["id"]

    # Validação HTTP 422: desejado < mínimo (global)
    r_bad_global = client.put(
        f"/api/stations/{st_id}/config",
        json={
            "shifts": [
                {"name": "Manhã", "start_hhmm": "05:00", "end_hhmm": "13:00", "break_minutes": 60, "min_staff": 3, "desired_staff": 2}
            ],
            "employees": [{"id": "E1", "name": "Carlos", "gender": "M", "fixed_shift": "Manhã"}],
        },
    )
    assert r_bad_global.status_code == 422

    # Validação HTTP 422: desejado por dia < mínimo daquele dia
    r_bad_wd = client.put(
        f"/api/stations/{st_id}/config",
        json={
            "shifts": [
                {
                    "name": "Manhã",
                    "start_hhmm": "05:00",
                    "end_hhmm": "13:00",
                    "break_minutes": 60,
                    "min_staff": 2,
                    "min_staff_by_weekday": {"sex": 3},
                    "desired_staff_by_weekday": {"sex": 2},
                }
            ],
            "employees": [{"id": "E1", "name": "Carlos", "gender": "M", "fixed_shift": "Manhã"}],
        },
    )
    assert r_bad_wd.status_code == 422

    # Configuração válida com reforço desejado em sexta/sábado e mínimo reduzido no domingo
    shifts_payload = [
        {
            "name": "Manhã",
            "start_hhmm": "05:00",
            "end_hhmm": "13:00",
            "break_minutes": 60,
            "min_staff": 2,
            "desired_staff": None,
            "min_staff_by_weekday": {"dom": 1},
            "desired_staff_by_weekday": {"sex": 3, "sab": 3},
            "regime": "5x2",
            "intrajornada_mode": "granted",
        }
    ]
    emps_payload = [
        {"id": "E1", "name": "Carlos", "gender": "M", "fixed_shift": "Manhã"},
        {"id": "E2", "name": "João", "gender": "M", "fixed_shift": "Manhã"},
        {"id": "E3", "name": "Ana", "gender": "F", "fixed_shift": "Manhã"},
        {"id": "E4", "name": "Mariana", "gender": "F", "fixed_shift": "Manhã"},
    ]
    r_put = client.put(f"/api/stations/{st_id}/config", json={"shifts": shifts_payload, "employees": emps_payload})
    assert r_put.status_code == 200

    # Round-trip via GET /config preserva min_staff_by_weekday e desired_staff_by_weekday
    cfg = client.get(f"/api/stations/{st_id}/config").json()
    sh_cfg = cfg["shifts"][0]
    assert sh_cfg["min_staff"] == 2
    assert sh_cfg["desired_staff"] is None
    assert sh_cfg["min_staff_by_weekday"] == {"dom": 1}
    assert sh_cfg["desired_staff_by_weekday"] == {"sex": 3, "sab": 3}

    # Geração via API inclui coverage_summary e shift_coverage por dia
    r_gen = client.post(
        f"/api/stations/{st_id}/generate",
        json={
            "start_date": "2026-12-21",
            "num_days": 35,
            "holidays": [],
            "shifts": shifts_payload,
            "employees": emps_payload,
            "save_to_history": True,
        },
    )
    assert r_gen.status_code == 200
    gen = r_gen.json()
    assert gen["consistency"]["error_count"] == 0
    cs = gen["coverage_summary"]
    assert cs["has_desired_targets"] is True
    assert cs["desired_target_periods"] == 10
    assert cs["desired_met_periods"] == 10
    assert gen["days"][4]["shift_coverage"]["Manhã"]["status"] == "desired_met"

    # Publicação funciona normalmente e export.json carrega coverage_summary e campos nos shifts
    sched_id = gen["schedule_id"]
    r_pub = client.post(f"/api/schedules/{sched_id}/publish")
    assert r_pub.status_code == 200
    ej = client.get(f"/api/schedules/{sched_id}/export.json").json()
    assert ej["coverage_summary"]["desired_met_periods"] == 10
    assert ej["shifts"][0]["desired_staff_by_weekday"] == {"sex": 3, "sab": 3}
    assert ej["shifts"][0]["min_staff_by_weekday"] == {"dom": 1}

    # Publicação também é permitida quando desejado não é 100% atingido (equipe enxuta no mínimo obrigatório)
    shifts_tight = [
        {
            "name": "Manhã",
            "start_hhmm": "05:00",
            "end_hhmm": "13:00",
            "break_minutes": 60,
            "min_staff": 2,
            "desired_staff": 4,
            "regime": "5x2",
            "intrajornada_mode": "granted",
        }
    ]
    emps_tight = [
        {"id": "E1", "name": "Carlos", "gender": "M", "fixed_shift": "Manhã"},
        {"id": "E2", "name": "João", "gender": "M", "fixed_shift": "Manhã"},
        {"id": "E3", "name": "Pedro", "gender": "M", "fixed_shift": "Manhã"},
    ]
    r_gen_tight = client.post(
        f"/api/stations/{st_id}/generate",
        json={
            "start_date": "2026-12-21",
            "num_days": 35,
            "holidays": [],
            "shifts": shifts_tight,
            "employees": emps_tight,
            "save_to_history": True,
        },
    )
    assert r_gen_tight.status_code == 200
    gen_tight = r_gen_tight.json()
    assert gen_tight["consistency"]["error_count"] == 0
    assert gen_tight["coverage_summary"]["desired_at_min_periods"] > 0
    assert client.post(f"/api/schedules/{gen_tight['schedule_id']}/publish").status_code == 200


def test_migracao_idempotente_colunas_desired_staff(tmp_path, monkeypatch):
    import importlib
    import sqlite3

    db_file = tmp_path / "legacy_pre_desired.db"
    conn = sqlite3.connect(db_file)
    conn.executescript(
        """
        CREATE TABLE stations (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, code TEXT DEFAULT '');
        CREATE TABLE shifts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            station_id INTEGER NOT NULL,
            name TEXT NOT NULL,
            start_hhmm TEXT NOT NULL,
            end_hhmm TEXT NOT NULL,
            break_minutes INTEGER NOT NULL DEFAULT 60,
            min_staff INTEGER NOT NULL DEFAULT 2,
            regime TEXT NOT NULL DEFAULT '5x2',
            intrajornada_mode TEXT NOT NULL DEFAULT 'granted'
        );
        INSERT INTO stations (id, name, code) VALUES (1, 'Posto Legado', 'L01');
        INSERT INTO shifts (station_id, name, start_hhmm, end_hhmm, break_minutes, min_staff)
            VALUES (1, 'Manhã', '06:00', '14:00', 60, 2);
        """
    )
    conn.commit()
    conn.close()

    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    import database as db_mod
    monkeypatch.setattr(db_mod, "DB_PATH", str(db_file))
    monkeypatch.setattr(db_mod, "DATABASE_URL", "")
    # Executa init_db() duas vezes para confirmar idempotência
    db_mod.init_db()
    db_mod.init_db()

    with db_mod.get_conn() as c:
        cols = db_mod.get_table_columns(c, "shifts")
        assert {"desired_staff", "min_staff_by_weekday_json", "desired_staff_by_weekday_json"}.issubset(cols)
        sh = c.execute(
            "SELECT desired_staff, min_staff_by_weekday_json, desired_staff_by_weekday_json FROM shifts WHERE station_id = 1"
        ).fetchone()
        assert sh["desired_staff"] is None
        assert sh["min_staff_by_weekday_json"] == "{}"
        assert sh["desired_staff_by_weekday_json"] == "{}"

    # Verifica também que a tradução de SQL para PostgreSQL aceita as colunas novas sem erro
    for ddl in (
        "ALTER TABLE shifts ADD COLUMN desired_staff INTEGER",
        "ALTER TABLE shifts ADD COLUMN min_staff_by_weekday_json TEXT NOT NULL DEFAULT '{}'",
        "ALTER TABLE shifts ADD COLUMN desired_staff_by_weekday_json TEXT NOT NULL DEFAULT '{}'",
    ):
        translated, ret_id = db_mod._translate_sql_for_postgres(ddl)
        assert translated == ddl
        assert ret_id is False


def test_posto_fechado_api_5x2_12x36_publicacao_reparo_e_exportacao(tmp_path):
    _, main_mod, client = _load_app_with_tmp_db(tmp_path)
    assert client.post("/api/login", json={"username": "admin", "password": "SenhaForte123"}).status_code == 200

    # Salva mix de feriado fechado (Natal), feriado aberto (Ano Novo) e data comum fechada (Manutenção 08/01)
    holidays_payload = [
        {"date": "2026-12-25", "name": "Natal", "closed": True},
        {"date": "2027-01-01", "name": "Confraternização Universal", "closed": False},
        {"date": "2027-01-08", "name": "Manutenção programada", "closed": True},
    ]
    r_put = client.put("/api/stations/1/holidays", json={"holidays": holidays_payload})
    assert r_put.status_code == 200

    cfg = client.get("/api/stations/1/config").json()
    hol_by_date = {h["date"]: h for h in cfg["holidays"]}
    assert hol_by_date["2026-12-25"]["closed"] is True
    assert hol_by_date["2027-01-01"]["closed"] is False
    assert hol_by_date["2027-01-08"]["closed"] is True
    assert hol_by_date["2027-01-08"]["name"] == "Manutenção programada"

    # Gera escala 5x2 com datas fechadas
    r_gen = client.post(
        "/api/stations/1/generate",
        json={
            "start_date": "2026-12-21",
            "num_days": 35,
            "holidays": cfg["holidays"],
            "shifts": cfg["shifts"],
            "employees": cfg["employees"],
            "save_to_history": True,
        },
    )
    assert r_gen.status_code == 200, r_gen.text
    gen = r_gen.json()
    assert gen["consistency"]["error_count"] == 0
    assert not any(i["code"] == "MIN_STAFF" for i in gen["consistency"]["issues"])
    assert gen["coverage_summary"]["closed_days"] == 2
    assert gen["coverage_summary"]["below_min_periods"] == 0
    assert gen["legal_report"]["closed_days_count"] == 2

    days_by_iso = {d["date"]: d for d in gen["days"]}
    for iso in ("2026-12-25", "2027-01-08"):
        assert days_by_iso[iso]["is_closed"] is True
        assert all(cnt == 0 for cnt in days_by_iso[iso]["shift_counts"].values())
        assert all(val == "FECHADO" for val in days_by_iso[iso]["assignments"].values())
    assert days_by_iso["2027-01-01"]["is_closed"] is False
    assert days_by_iso["2027-01-01"]["is_holiday"] is True
    assert sum(days_by_iso["2027-01-01"]["shift_counts"].values()) >= 4

    # Publicação / congelamento com 0 erros e assinatura SHA-256 íntegra
    sid = gen["schedule_id"]
    r_pub = client.post(f"/api/schedules/{sid}/publish")
    assert r_pub.status_code == 200, r_pub.text
    pub = r_pub.json()
    assert pub["schedule_status"] == "published"
    assert pub["integrity_valid"] is True
    assert len(pub["legal_hash"]) == 64

    # Exportações JSON e REP-P CSV refletem posto fechado
    ej = client.get(f"/api/schedules/{sid}/export.json").json()
    ej_by_iso = {d["date"]: d for d in ej["daily_assignments"]}
    assert ej_by_iso["2026-12-25"]["is_closed"] is True
    assert ej_by_iso["2027-01-01"]["is_closed"] is False
    assert ej_by_iso["2027-01-08"]["is_closed"] is True

    rep_csv = client.get(f"/api/schedules/{sid}/export-rep.csv")
    assert rep_csv.status_code == 200
    assert "POSTO_FECHADO" in rep_csv.text

    # App do frentista recebe is_closed=True e value="FECHADO"
    main_mod._today_local = lambda: date(2026, 12, 24)
    link = client.post("/api/stations/1/crew/E1/link").json()
    crew_me = client.get("/api/crew/me", headers={"X-Crew-Token": link["token"]}).json()
    crew_days = {d["date"]: d for d in crew_me["schedules"][0]["days"]}
    assert crew_days["2026-12-25"]["is_closed"] is True
    assert crew_days["2026-12-25"]["value"] == "FECHADO"
    assert crew_days["2026-12-25"]["is_work"] is False

    # Reparo mid-month na semana de 08/01 (posto fechado) com atestado em E1 e E2
    main_mod._today_local = lambda: date(2027, 1, 4)
    for eid in ("E1", "E2"):
        r_abs = client.post(
            "/api/stations/1/absences",
            json={"employee_id": eid, "start": "2027-01-05", "end": "2027-01-09", "type": "atestado", "apply_to_schedules": True},
        )
        assert r_abs.status_code == 200

    plan = client.post(f"/api/schedules/{sid}/repair/plan", json={"days": [], "mode": "auto"}).json()
    assert plan["feasible"] is True
    assert plan["audit"]["error_count"] == 0
    closed_repaired = next(d for d in plan["days"] if d["date"] == "2027-01-08")
    for eid, val in closed_repaired["assignments"].items():
        if eid in ("E1", "E2"):
            assert val == "ATESTADO"
        else:
            assert val == "FECHADO"

    ret = client.post(
        f"/api/schedules/{sid}/retify",
        json={"days": plan["days"], "cutoff_date": plan["cutoff_date"], "reason": "Atestado com posto fechado em 08/01", "source": "repair:minimal"},
    )
    assert ret.status_code == 200, ret.text
    ret_body = ret.json()
    assert ret_body["retification"]["republished"] is True
    assert ret_body["schedule_status"] == "published"
    assert ret_body["integrity_valid"] is True
    assert ret_body["version"] == 2

    # Posto 2 com regime 12x36 e data fechada -> geração 0 erros e publicação
    r_st2 = client.post("/api/stations", json={"name": "Posto 12x36 Fechado", "code": "P12F"})
    assert r_st2.status_code == 200
    st2_id = r_st2.json()["id"]
    shifts_12 = [
        {"name": "Diurno 12x36", "start_hhmm": "07:00", "end_hhmm": "19:00", "break_minutes": 60, "min_staff": 1, "regime": "12x36", "intrajornada_mode": "granted"},
        {"name": "Noturno 12x36", "start_hhmm": "19:00", "end_hhmm": "31:00", "break_minutes": 60, "min_staff": 1, "regime": "12x36", "intrajornada_mode": "indemnified"},
    ]
    emps_12 = [
        {"id": "D1", "name": "Carlos", "gender": "M", "fixed_shift": "Diurno 12x36", "work_regime": "12x36"},
        {"id": "D2", "name": "Ana", "gender": "F", "fixed_shift": "Diurno 12x36", "work_regime": "12x36"},
        {"id": "N1", "name": "Pedro", "gender": "M", "fixed_shift": "Noturno 12x36", "work_regime": "12x36"},
        {"id": "N2", "name": "Maria", "gender": "F", "fixed_shift": "Noturno 12x36", "work_regime": "12x36"},
    ]
    r_gen12 = client.post(
        f"/api/stations/{st2_id}/generate",
        json={
            "start_date": "2026-12-21",
            "num_days": 30,
            "holidays": [{"date": "2026-12-25", "name": "Natal", "closed": True}],
            "shifts": shifts_12,
            "employees": emps_12,
            "regime_12x36_legal_basis": "acordo_individual",
            "save_to_history": True,
        },
    )
    assert r_gen12.status_code == 200, r_gen12.text
    gen12 = r_gen12.json()
    assert gen12["consistency"]["error_count"] == 0
    d25 = next(d for d in gen12["days"] if d["date"] == "2026-12-25")
    assert d25["is_closed"] is True
    assert d25["shift_counts"] == {"Diurno 12x36": 0, "Noturno 12x36": 0}
    assert all(v == "FECHADO" for v in d25["assignments"].values())
    assert client.post(f"/api/schedules/{gen12['schedule_id']}/publish").status_code == 200

    # Verifica contratos de UI (checkbox/toggle e legenda)
    html_app = client.get("/app").text
    js_app = client.get("/static/app.js").text
    assert "Posto fechado" in html_app
    assert "modHolidayClosed" in js_app
    assert "Posto fechado nesta data" in js_app


def test_retrocompatibilidade_holidays_json_legado_sem_closed(tmp_path):
    db_mod, main_mod, client = _load_app_with_tmp_db(tmp_path)
    assert client.post("/api/login", json={"username": "admin", "password": "SenhaForte123"}).status_code == 200

    # Injeta formatos legados diretamente no banco: lista de strings e dicts sem "closed", além de dict com closed=true
    with db_mod.get_conn() as conn:
        conn.execute(
            "UPDATE stations SET holidays_json = ? WHERE id = 1",
            (json.dumps(["2026-12-24", {"date": "2026-12-25", "name": "Natal"}, {"date": "2027-01-01", "name": "Ano Novo", "closed": True}]),),
        )

    # init_db() executado duas vezes deve ser idempotente e preservar closed=True sem perder dados legados
    db_mod.init_db()
    db_mod.init_db()

    cfg = client.get("/api/stations/1/config").json()
    by_dt = {h["date"]: h for h in cfg["holidays"]}
    assert by_dt["2026-12-24"] == {"date": "2026-12-24", "name": "", "closed": False}
    assert by_dt["2026-12-25"] == {"date": "2026-12-25", "name": "Natal", "closed": False}
    assert by_dt["2027-01-01"] == {"date": "2027-01-01", "name": "Ano Novo", "closed": True}

    # Payload legado na API (omitindo "closed") continua aceito normalmente
    r_put_legacy = client.put(
        "/api/stations/1/holidays",
        json={"holidays": [{"date": "2026-12-25", "name": "Natal"}]},
    )
    assert r_put_legacy.status_code == 200
    cfg2 = client.get("/api/stations/1/config").json()
    assert cfg2["holidays"] == [{"date": "2026-12-25", "name": "Natal", "closed": False}]

    # Gera, publica e verifica que escala antiga sem is_closed nos dias continua com hash v1 íntegro
    r_gen = client.post(
        "/api/stations/1/generate",
        json={
            "start_date": "2026-12-21",
            "num_days": 30,
            "holidays": [{"date": "2026-12-25", "name": "Natal"}],
            "shifts": cfg2["shifts"],
            "employees": cfg2["employees"],
            "save_to_history": True,
        },
    )
    assert r_gen.status_code == 200
    sid = r_gen.json()["schedule_id"]
    pub = client.post(f"/api/schedules/{sid}/publish")
    assert pub.status_code == 200
    assert pub.json()["integrity_valid"] is True

    # Simula result_json legado no banco sem a chave is_closed em days[] e valida leitura/integridade
    with db_mod.get_conn() as conn:
        row = conn.execute("SELECT result_json FROM schedules WHERE id = ?", (sid,)).fetchone()
        raw = json.loads(row["result_json"])
        for d in raw.get("days") or []:
            d.pop("is_closed", None)
        if isinstance(raw.get("published_snapshot"), dict):
            for d in raw["published_snapshot"].get("days") or []:
                d.pop("is_closed", None)
        conn.execute("UPDATE schedules SET result_json = ? WHERE id = ?", (json.dumps(raw), sid))

    reloaded = client.get(f"/api/schedules/{sid}").json()
    assert reloaded["consistency"]["error_count"] == 0
    assert reloaded["integrity_valid"] is True


def test_novo_posto_signup_e_criacao_manual_iniciam_zerados_e_suportam_shifts_explicitos(tmp_path):
    _, _, client = _load_app_with_tmp_db(tmp_path)

    # 1) Posto seed de demonstração da organização inicial continua íntegro (2 turnos + 9 frentistas)
    assert client.post("/api/login", json={"username": "admin", "password": "SenhaForte123"}).status_code == 200
    seed_cfg = client.get("/api/stations/1/config").json()
    assert len(seed_cfg["shifts"]) == 2
    assert len(seed_cfg["employees"]) == 9
    client.post("/api/logout")

    # 2) Cadastro público (/api/signup) cria posto zerado (0 turnos e 0 frentistas)
    r_signup = client.post(
        "/api/signup",
        json={
            "organization_name": "Auto Posto Zero",
            "station_name": "Posto Zero Matriz",
            "station_code": "PZ1",
            "username": "gestor_zero",
            "email": "zero@autopostozero.com.br",
            "password": "Password123",
            "accepted_terms": True,
        },
    )
    assert r_signup.status_code == 200, r_signup.text
    signup_st_id = r_signup.json()["station"]["id"]

    cfg_signup = client.get(f"/api/stations/{signup_st_id}/config").json()
    assert cfg_signup["shifts"] == []
    assert cfg_signup["employees"] == []
    assert cfg_signup["history"] == []
    assert cfg_signup["latest_schedule_roster"] is None

    # 3) Nenhum endpoint quebra com lista de turnos vazia ([])
    assert client.get("/api/stations").status_code == 200
    carry = client.get(f"/api/stations/{signup_st_id}/carryover?start_date=2026-12-21")
    assert carry.status_code == 200
    assert carry.json() == {"found": False, "carryover": {}}
    assert client.get(f"/api/stations/{signup_st_id}/crew").json() == {"employees": [], "pending_requests": 0}
    assert client.get(f"/api/stations/{signup_st_id}/crew-requests").json() == []
    assert client.get(f"/api/stations/{signup_st_id}/integrations").status_code == 200
    assert client.put(f"/api/stations/{signup_st_id}/config", json={"shifts": [], "employees": []}).status_code == 200

    # Tentar gerar escala sem turnos retorna 400 limpo (sem 500)
    r_gen_empty = client.post(
        f"/api/stations/{signup_st_id}/generate",
        json={
            "start_date": "2026-12-21",
            "num_days": 30,
            "holidays": [],
            "shifts": [],
            "employees": [],
            "save_to_history": True,
        },
    )
    assert r_gen_empty.status_code == 400

    # 4) Criação manual via POST /api/stations sem shifts ou com shifts=[] nasce zerada; com shifts explícito persiste
    client.post("/api/logout")
    assert client.post("/api/login", json={"username": "admin", "password": "SenhaForte123"}).status_code == 200

    r_manual_default = client.post("/api/stations", json={"name": "Posto Manual Zerado", "code": "PMZ"})
    assert r_manual_default.status_code == 200
    st_manual_id = r_manual_default.json()["id"]
    cfg_manual = client.get(f"/api/stations/{st_manual_id}/config").json()
    assert cfg_manual["shifts"] == []
    assert cfg_manual["employees"] == []

    r_manual_empty = client.post("/api/stations", json={"name": "Posto Manual Vazio", "code": "PMV", "shifts": []})
    assert r_manual_empty.status_code == 200
    cfg_empty = client.get(f"/api/stations/{r_manual_empty.json()['id']}/config").json()
    assert cfg_empty["shifts"] == []
    assert cfg_empty["employees"] == []

    explicit_shifts = [
        {"name": "Comercial", "start_hhmm": "08:00", "end_hhmm": "17:00", "break_minutes": 60, "min_staff": 2}
    ]
    r_manual_explicit = client.post(
        "/api/stations",
        json={"name": "Posto Com Turno Explicito", "code": "PTE", "shifts": explicit_shifts},
    )
    assert r_manual_explicit.status_code == 200
    cfg_explicit = client.get(f"/api/stations/{r_manual_explicit.json()['id']}/config").json()
    assert len(cfg_explicit["shifts"]) == 1
    assert cfg_explicit["shifts"][0]["name"] == "Comercial"
    assert cfg_explicit["employees"] == []


def test_api_min_staff_zero_validacao_persistencia_geracao_e_exportacoes(tmp_path):
    _, _, client = _load_app_with_tmp_db(tmp_path)
    assert client.post("/api/login", json={"username": "admin", "password": "SenhaForte123"}).status_code == 200
    st_id = client.get("/api/stations").json()[0]["id"]

    # 1) Validações HTTP 422: negativo, > 50, desired < min, turno zerado nos 7 dias
    invalid_payloads = [
        [{"name": "Manhã", "start_hhmm": "06:00", "end_hhmm": "14:00", "break_minutes": 60, "min_staff": -1}],
        [{"name": "Manhã", "start_hhmm": "06:00", "end_hhmm": "14:00", "break_minutes": 60, "min_staff": 51}],
        [{"name": "Manhã", "start_hhmm": "06:00", "end_hhmm": "14:00", "break_minutes": 60, "min_staff": 0}],
        [{
            "name": "Manhã", "start_hhmm": "06:00", "end_hhmm": "14:00", "break_minutes": 60,
            "min_staff": 2,
            "min_staff_by_weekday": {"seg": 0, "ter": 0, "qua": 0, "qui": 0, "sex": 0, "sab": 0, "dom": 0},
        }],
        [{
            "name": "Manhã", "start_hhmm": "06:00", "end_hhmm": "14:00", "break_minutes": 60,
            "min_staff": 2, "desired_staff": 1,
        }],
    ]
    for bad_shifts in invalid_payloads:
        r_bad = client.put(f"/api/stations/{st_id}/config", json={"shifts": bad_shifts, "employees": []})
        assert r_bad.status_code == 422, f"Esperado 422 para {bad_shifts}, veio {r_bad.status_code}: {r_bad.text}"

    # 2) Persistência com dom: 0 (loja fechada aos domingos) + turno comercial seg–sex
    shifts_payload = [
        {
            "name": "Manhã", "start_hhmm": "06:00", "end_hhmm": "14:20", "break_minutes": 60,
            "min_staff": 2, "desired_staff": 3,
            "min_staff_by_weekday": {"dom": 0},
        },
        {
            "name": "Comercial", "start_hhmm": "08:00", "end_hhmm": "17:00", "break_minutes": 60,
            "min_staff": 1,
            "min_staff_by_weekday": {"sab": 0, "dom": 0},
        },
    ]
    employees_payload = [
        {"id": "M1", "name": "Ana", "gender": "F", "fixed_shift": "Manhã"},
        {"id": "M2", "name": "Bruno", "gender": "M", "fixed_shift": "Manhã"},
        {"id": "M3", "name": "Carla", "gender": "F", "fixed_shift": "Manhã"},
        {"id": "C1", "name": "Diego", "gender": "M", "fixed_shift": "Comercial"},
    ]
    r_put = client.put(
        f"/api/stations/{st_id}/config",
        json={"shifts": shifts_payload, "employees": employees_payload},
    )
    assert r_put.status_code == 200, r_put.text

    cfg = client.get(f"/api/stations/{st_id}/config").json()
    by_name = {s["name"]: s for s in cfg["shifts"]}
    assert by_name["Manhã"]["min_staff_by_weekday"] == {"dom": 0}
    assert by_name["Comercial"]["min_staff_by_weekday"] == {"sab": 0, "dom": 0}

    # 3) Geração com domingo recorrente fechado + 1 data pontual fechada (sexta 2027-01-15)
    r_gen = client.post(
        f"/api/stations/{st_id}/generate",
        json={
            "start_date": "2027-01-04",
            "num_days": 35,
            "holidays": ["2027-01-15"],
            "closed_dates": ["2027-01-15"],
            "shifts": shifts_payload,
            "employees": employees_payload,
            "save_to_history": True,
        },
    )
    assert r_gen.status_code == 200, r_gen.text
    gen = r_gen.json()
    sched_id = gen["schedule_id"]
    assert gen["consistency"]["error_count"] == 0
    assert gen["coverage_summary"]["below_min_periods"] == 0
    assert gen["coverage_summary"]["closed_days"] == 1
    assert gen["coverage_summary"]["inactive_periods"] >= 12  # 4 dom * 2 + 4 sab * 1

    # Domingo tem 0 alocações e status "inactive"; sexta pontual fechada tem is_closed=True
    by_date = {d["date"]: d for d in gen["days"]}
    assert by_date["2027-01-10"]["is_closed"] is False
    assert by_date["2027-01-10"]["shift_counts"] == {"Manhã": 0, "Comercial": 0}
    assert by_date["2027-01-10"]["shift_coverage"]["Manhã"]["status"] == "inactive"
    assert by_date["2027-01-15"]["is_closed"] is True
    assert by_date["2027-01-15"]["shift_coverage"]["Manhã"]["status"] == "closed"

    # 4) Publicação + exportações JSON, folha CSV e REP-P CSV funcionam sem erro e distinguem DSR_FOLGA vs POSTO_FECHADO
    r_pub = client.post(f"/api/schedules/{sched_id}/publish")
    assert r_pub.status_code == 200, r_pub.text

    r_json = client.get(f"/api/schedules/{sched_id}/export.json")
    assert r_json.status_code == 200
    assert r_json.json()["schedule"]["integrity_valid"] is True

    r_pay = client.get(f"/api/schedules/{sched_id}/export-payroll.csv")
    assert r_pay.status_code == 200
    assert "Ana" in r_pay.text

    r_rep = client.get(f"/api/schedules/{sched_id}/export-rep.csv")
    assert r_rep.status_code == 200
    rep_lines = r_rep.text.splitlines()
    assert any("2027-01-10" in ln and "DSR_FOLGA" in ln for ln in rep_lines)
    assert any("2027-01-15" in ln and "POSTO_FECHADO" in ln for ln in rep_lines)
