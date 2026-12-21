"""Testes automatizados para exclusão permanente de organizações no Painel Superadmin."""

import importlib
import json
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import billing


REPO_ROOT = Path(__file__).resolve().parent.parent
APP_JS_PATH = REPO_ROOT / "static" / "app.js"
INDEX_HTML_PATH = REPO_ROOT / "static" / "index.html"


def _assert_no_asaas_leak(text: str) -> None:
    assert "asaas" not in (text or "").lower(), f"Vazamento de nome do provedor detectado: {text!r}"


def _load_app(tmp_path, monkeypatch, *, signup_limit_env=None):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("ADMIN_INITIAL_PASSWORD", "AdminDeleteOrg123!")
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("ASAAS_API_KEY", raising=False)
    if signup_limit_env is None:
        monkeypatch.delenv("SIGNUP_ORG_LIMIT", raising=False)
    else:
        monkeypatch.setenv("SIGNUP_ORG_LIMIT", str(signup_limit_env))

    import database
    import main

    importlib.reload(database)
    importlib.reload(main)
    return database, main, TestClient(main.app)


def _login(client: TestClient, username: str, password: str):
    r = client.post("/api/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return r


def _signup_client(client: TestClient, idx: int, *, org_name: str | None = None):
    name = org_name or f"Rede Cliente {idx}"
    r = client.post(
        "/api/signup",
        json={
            "organization_name": name,
            "station_name": f"Posto {idx}",
            "station_code": f"P{idx:02d}",
            "username": f"admin_del_{idx}",
            "email": f"admin{idx}@cliente-del.com.br",
            "password": "SenhaSegura123",
            "accepted_terms": True,
        },
    )
    assert r.status_code == 200, r.text
    return r.json()


class _FakeAsaasClient:
    def __init__(self, *, cancel_error: Exception | None = None):
        self.cancel_error = cancel_error
        self.cancel_calls: list[str] = []

    def cancel_subscription(self, subscription_id: str):
        self.cancel_calls.append(subscription_id)
        if self.cancel_error is not None:
            raise self.cancel_error
        return {"id": subscription_id, "deleted": True}


def test_rbac_bloqueio_plataforma_superadmin_404_e_confirm_name(tmp_path, monkeypatch):
    database, main, client = _load_app(tmp_path, monkeypatch)

    # Sem autenticação -> 401
    r_unauth = client.post("/api/superadmin/organizations/1/delete", json={"confirm_name": "Organização Principal"})
    assert r_unauth.status_code == 401

    # Cria cliente 1 (admin) e um gerente dentro dele
    c1 = _signup_client(client, 1, org_name="Posto Teste RBAC")
    org1_id = c1["organization"]["id"]
    st1_id = c1["station"]["id"]

    r_mk_mgr = client.post(
        "/api/users",
        json={
            "username": "gerente_rbac_1",
            "email": "ger1@cliente-del.com.br",
            "password": "SenhaSegura123",
            "role": "gerente",
            "station_ids": [st1_id],
        },
    )
    assert r_mk_mgr.status_code == 200, r_mk_mgr.text

    # Admin cliente -> 403
    r_admin = client.post(f"/api/superadmin/organizations/{org1_id}/delete", json={"confirm_name": "Posto Teste RBAC"})
    assert r_admin.status_code == 403

    # Gerente -> 403
    client.post("/api/logout")
    _login(client, "gerente_rbac_1", "SenhaSegura123")
    r_mgr = client.post(f"/api/superadmin/organizations/{org1_id}/delete", json={"confirm_name": "Posto Teste RBAC"})
    assert r_mgr.status_code == 403

    # Cria uma segunda organização que contenha um usuário com role='superadmin' (mesmo não sendo a org do usuário logado)
    now = datetime.now(timezone.utc).isoformat()
    with database.get_conn() as conn:
        platform_org = conn.execute(
            "SELECT id, name FROM organizations WHERE id = (SELECT organization_id FROM users WHERE role = 'superadmin' LIMIT 1)"
        ).fetchone()
        platform_org_id = int(platform_org["id"])
        platform_org_name = platform_org["name"]

        cur_sa_org = conn.execute(
            "INSERT INTO organizations (name, plan, status, max_stations, created_at) VALUES (?, 'corporativo', 'active', 10, ?)",
            ("Org Secundaria Superadmin", now),
        )
        other_sa_org_id = int(cur_sa_org.lastrowid)
        conn.execute(
            "INSERT INTO users (username, email, password_hash, role, organization_id, created_at) VALUES (?, ?, ?, 'superadmin', ?, ?)",
            ("sa_extra", "sa2@escalalegal.local", database.hash_password("SenhaSegura123"), other_sa_org_id, now),
        )
        # Simula assinatura vinculada em org1 para garantir que confirm_name inválido NÃO chama o gateway
        conn.execute(
            "UPDATE organizations SET billing_subscription_id = 'sub_should_not_cancel' WHERE id = ?",
            (org1_id,),
        )

    fake_asaas = _FakeAsaasClient()
    monkeypatch.setattr(main, "_get_asaas_client", lambda: fake_asaas)

    # Login como superadmin
    client.post("/api/logout")
    _login(client, "admin", "AdminDeleteOrg123!")

    # Bloqueio da conta técnica da plataforma -> 400
    r_plat = client.post(
        f"/api/superadmin/organizations/{platform_org_id}/delete",
        json={"confirm_name": platform_org_name},
    )
    assert r_plat.status_code == 400
    _assert_no_asaas_leak(r_plat.json()["detail"])

    # Bloqueio de qualquer outra organização que possua usuário superadmin -> 400
    r_other_sa = client.post(
        f"/api/superadmin/organizations/{other_sa_org_id}/delete",
        json={"confirm_name": "Org Secundaria Superadmin"},
    )
    assert r_other_sa.status_code == 400
    _assert_no_asaas_leak(r_other_sa.json()["detail"])

    # Organização inexistente -> 404
    r_404 = client.post("/api/superadmin/organizations/999999/delete", json={"confirm_name": "Inexistente"})
    assert r_404.status_code == 404

    # confirm_name incorreto ou vazio -> 400 (e NÃO cancela assinatura nem apaga)
    for bad_name in ("", "   ", "Posto Errado", "Posto Teste"):
        r_bad = client.post(
            f"/api/superadmin/organizations/{org1_id}/delete",
            json={"confirm_name": bad_name},
        )
        assert r_bad.status_code == 400, f"Esperado 400 para {bad_name!r}, veio {r_bad.status_code}"
        _assert_no_asaas_leak(r_bad.json()["detail"])

    assert fake_asaas.cancel_calls == []
    with database.get_conn() as conn:
        assert conn.execute("SELECT id FROM organizations WHERE id = ?", (org1_id,)).fetchone() is not None


def test_exclusao_cascata_completa_sem_orfaos_e_isolamento_de_outras_orgs(tmp_path, monkeypatch):
    database, main, client = _load_app(tmp_path, monkeypatch)

    # Cria 2 clientes: org_del (que será excluída) e org_keep (que deve permanecer intacta)
    c_del = _signup_client(client, 1, org_name="Rede Exclusão Total")
    org_del_id = c_del["organization"]["id"]
    st_del_1 = c_del["station"]["id"]
    user_del_admin_id = c_del["user"]["id"]

    # Cria um 2º posto na org_del (elevando max_stations antes)
    with database.get_conn() as conn:
        conn.execute("UPDATE organizations SET max_stations = 5 WHERE id = ?", (org_del_id,))
    r_st2 = client.post("/api/stations", json={"name": "Posto Filial Del", "code": "P1B"})
    assert r_st2.status_code == 200, r_st2.text
    st_del_2 = r_st2.json()["id"]

    # Cria um gerente vinculado a ambos os postos (popula user_stations)
    r_mgr = client.post(
        "/api/users",
        json={
            "username": "gerente_del_cascade",
            "email": "ger@del.com.br",
            "password": "SenhaSegura123",
            "role": "gerente",
            "station_ids": [st_del_1, st_del_2],
        },
    )
    assert r_mgr.status_code == 200, r_mgr.text
    user_del_mgr_id = r_mgr.json()["id"]

    # Configura turnos e frentistas COM ausências em st_del_1
    r_cfg = client.put(
        f"/api/stations/{st_del_1}/config",
        json={
            "shifts": [
                {"name": "Manhã", "start_hhmm": "06:00", "end_hhmm": "14:00", "break_minutes": 60, "min_staff": 1},
                {"name": "Tarde", "start_hhmm": "14:00", "end_hhmm": "22:00", "break_minutes": 60, "min_staff": 1},
            ],
            "employees": [
                {
                    "id": "E1",
                    "name": "Carlos Del",
                    "gender": "M",
                    "fixed_shift": "Manhã",
                    "absences": [{"start": "2027-01-10", "end": "2027-01-15", "type": "ferias", "note": "Férias"}],
                },
                {
                    "id": "E2",
                    "name": "Maria Del",
                    "gender": "F",
                    "fixed_shift": "Tarde",
                    "absences": [{"start": "2027-01-05", "end": "2027-01-06", "type": "atestado", "note": "Médico"}],
                },
            ],
        },
    )
    assert r_cfg.status_code == 200, r_cfg.text

    # Abre chamado de suporte e envia feedback beta como org_del
    r_sup = client.post(
        "/api/support/requests",
        json={
            "category": "duvida",
            "subject": "Dúvida antes de excluir",
            "message": "Mensagem de teste para verificar cascata de suporte.",
            "station_id": st_del_1,
        },
    )
    assert r_sup.status_code == 201, r_sup.text

    r_fb = client.post(
        "/api/beta-feedback",
        json={
            "rating": 5,
            "would_subscribe": "sim",
            "best_part": "Muito bom",
            "improvement_or_blocker": "",
            "station_id": st_del_1,
        },
    )
    assert r_fb.status_code == 201, r_fb.text

    # Popula schedules, schedule_versions, crew_access, crew_notifications, crew_requests e password_reset_tokens
    now = datetime.now(timezone.utc).isoformat()
    with database.get_conn() as conn:
        fk_state = conn.execute("PRAGMA foreign_keys").fetchone()[0]
        assert fk_state == 1, "PRAGMA foreign_keys deve estar ativo em get_conn()"

        cur_sch = conn.execute(
            """
            INSERT INTO schedules (station_id, start_date, num_days, holidays_json, result_json, status, created_by, created_at)
            VALUES (?, '2027-01-01', 30, '[]', '{}', 'published', 'admin_del_1', ?)
            """,
            (st_del_1, now),
        )
        sch_del_id = int(cur_sch.lastrowid)

        conn.execute(
            """
            INSERT INTO schedule_versions (schedule_id, version, status, result_json, archived_by, archived_at)
            VALUES (?, 1, 'published', '{}', 'admin_del_1', ?)
            """,
            (sch_del_id, now),
        )
        conn.execute(
            """
            INSERT INTO crew_access (station_id, employee_ext_id, token_hash, created_by, created_at)
            VALUES (?, 'E1', 'hash_del_token_1', 'admin_del_1', ?)
            """,
            (st_del_1, now),
        )
        conn.execute(
            """
            INSERT INTO crew_notifications (station_id, employee_ext_id, schedule_id, schedule_version, kind, title, message, created_at)
            VALUES (?, 'E1', ?, 1, 'published', 'Nova escala', 'Confira sua escala', ?)
            """,
            (st_del_1, sch_del_id, now),
        )
        conn.execute(
            """
            INSERT INTO crew_requests (station_id, employee_ext_id, employee_name, type, start_date, end_date, created_at)
            VALUES (?, 'E1', 'Carlos Del', 'folga', '2027-01-20', '2027-01-20', ?)
            """,
            (st_del_1, now),
        )
        conn.execute(
            """
            INSERT INTO password_reset_tokens (user_id, token_hash, expires_at, created_at)
            VALUES (?, 'reset_hash_del_1', ?, ?)
            """,
            (user_del_admin_id, now, now),
        )
        conn.execute(
            """
            INSERT INTO email_verification_tokens (user_id, token_hash, expires_at, created_at)
            VALUES (?, 'verify_hash_del_1', ?, ?)
            """,
            (user_del_admin_id, now, now),
        )
        conn.execute(
            """
            INSERT OR IGNORE INTO station_employee_usage (station_id, identity_key, cpf_norm, reg_norm, name_norm, first_seen_at, last_seen_at)
            VALUES (?, 'name:carlos_del', '', '', 'carlos del', ?, ?)
            """,
            (st_del_1, now, now),
        )
        conn.execute(
            """
            INSERT OR IGNORE INTO station_employee_usage (station_id, identity_key, cpf_norm, reg_norm, name_norm, first_seen_at, last_seen_at)
            VALUES (?, 'name:extra_del', '', '', 'extra del', ?, ?)
            """,
            (st_del_2, now, now),
        )
        conn.execute(
            """
            INSERT INTO billing_webhook_events (event_id, event_type, organization_id, payment_id, subscription_id, received_at)
            VALUES ('evt_del_1', 'PAYMENT_CONFIRMED', ?, 'pay_del_1', 'sub_del_1', ?)
            """,
            (org_del_id, now),
        )
        # Registro extra de suporte e feedback vinculado apenas via station_id / user_id (sem organization_id) para garantir 0 órfãos
        conn.execute(
            """
            INSERT INTO support_requests (organization_id, station_id, user_id, requester_name, subject, message, created_at, updated_at)
            VALUES (NULL, ?, NULL, 'Externo', 'Chamado por posto', 'Vinculado apenas por station_id', ?, ?)
            """,
            (st_del_2, now, now),
        )
        conn.execute(
            """
            INSERT INTO beta_feedback (organization_id, station_id, user_id, rating, would_subscribe, created_at)
            VALUES (NULL, NULL, ?, 4, 'talvez', ?)
            """,
            (user_del_mgr_id, now),
        )

    # Cria cliente 2 (org_keep) com suporte e feedback próprios que NÃO podem ser afetados
    client.post("/api/logout")
    c_keep = _signup_client(client, 2, org_name="Rede Preservada")
    org_keep_id = c_keep["organization"]["id"]
    st_keep_id = c_keep["station"]["id"]
    assert (
        client.post(
            "/api/support/requests",
            json={"category": "setup", "subject": "Chamado org keep", "message": "Deve permanecer.", "station_id": st_keep_id},
        ).status_code
        == 201
    )
    assert (
        client.post(
            "/api/beta-feedback",
            json={"rating": 5, "would_subscribe": "sim", "station_id": st_keep_id},
        ).status_code
        == 201
    )
    user_keep_id = c_keep["user"]["id"]
    with database.get_conn() as conn:
        conn.execute(
            """
            INSERT INTO email_verification_tokens (user_id, token_hash, expires_at, created_at)
            VALUES (?, 'verify_hash_keep_1', ?, ?)
            """,
            (user_keep_id, now, now),
        )
        conn.execute(
            """
            INSERT OR IGNORE INTO station_employee_usage (station_id, identity_key, cpf_norm, reg_norm, name_norm, first_seen_at, last_seen_at)
            VALUES (?, 'name:keep_emp', '', '', 'keep emp', ?, ?)
            """,
            (st_keep_id, now, now),
        )
        conn.execute(
            """
            INSERT INTO billing_webhook_events (event_id, event_type, organization_id, payment_id, subscription_id, received_at)
            VALUES ('evt_keep_1', 'PAYMENT_CONFIRMED', ?, 'pay_keep_1', 'sub_keep_1', ?)
            """,
            (org_keep_id, now),
        )

    # Superadmin exclui org_del usando confirm_name com espaços e caixa diferente (casefold)
    client.post("/api/logout")
    _login(client, "admin", "AdminDeleteOrg123!")

    r_del = client.post(
        f"/api/superadmin/organizations/{org_del_id}/delete",
        json={"confirm_name": "  rede exclusão total  "},
    )
    assert r_del.status_code == 200, r_del.text
    body = r_del.json()
    assert body["deleted"] is True
    assert body["org_id"] == org_del_id
    assert body["org_name"] == "Rede Exclusão Total"
    assert body["subscription_cancel_status"] == "not_applicable"
    assert body["subscription_canceled"] is False
    _assert_no_asaas_leak(json.dumps(body, ensure_ascii=False))

    counts = body["deleted_counts"]
    assert counts["organizations"] == 1
    assert counts["stations"] == 2
    assert counts["users"] == 2
    assert counts["user_stations"] == 2
    assert counts["shifts"] == 2
    assert counts["employees"] == 2
    assert counts["schedules"] == 1
    assert counts["schedule_versions"] == 1
    assert counts["crew_access"] == 1
    assert counts["crew_notifications"] == 1
    assert counts["crew_requests"] == 1
    assert counts["station_employee_usage"] == 2
    assert counts["email_verification_tokens"] >= 1
    assert counts["password_reset_tokens"] == 1
    assert counts["legal_acceptances"] >= 1
    assert counts["support_requests"] == 2
    assert counts["beta_feedback"] == 2
    assert counts["billing_webhook_events"] == 1

    # Verifica integridade no banco com PRAGMA foreign_keys = ON e 0 registros órfãos
    with database.get_conn() as conn:
        assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        fk_violations = conn.execute("PRAGMA foreign_key_check").fetchall()
        assert fk_violations == [], f"Violações de FK encontradas: {fk_violations}"

        assert conn.execute("SELECT COUNT(*) FROM organizations WHERE id = ?", (org_del_id,)).fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM stations WHERE organization_id = ?", (org_del_id,)).fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM users WHERE organization_id = ?", (org_del_id,)).fetchone()[0] == 0
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM user_stations WHERE user_id IN (?, ?) OR station_id IN (?, ?)",
                (user_del_admin_id, user_del_mgr_id, st_del_1, st_del_2),
            ).fetchone()[0]
            == 0
        )
        assert conn.execute("SELECT COUNT(*) FROM shifts WHERE station_id IN (?, ?)", (st_del_1, st_del_2)).fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM employees WHERE station_id IN (?, ?)", (st_del_1, st_del_2)).fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM schedules WHERE station_id IN (?, ?)", (st_del_1, st_del_2)).fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM schedule_versions WHERE schedule_id = ?", (sch_del_id,)).fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM crew_access WHERE station_id IN (?, ?)", (st_del_1, st_del_2)).fetchone()[0] == 0
        assert (
            conn.execute("SELECT COUNT(*) FROM crew_notifications WHERE station_id IN (?, ?)", (st_del_1, st_del_2)).fetchone()[0]
            == 0
        )
        assert conn.execute("SELECT COUNT(*) FROM crew_requests WHERE station_id IN (?, ?)", (st_del_1, st_del_2)).fetchone()[0] == 0
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM station_employee_usage WHERE station_id IN (?, ?)",
                (st_del_1, st_del_2),
            ).fetchone()[0]
            == 0
        )
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM email_verification_tokens WHERE user_id IN (?, ?)",
                (user_del_admin_id, user_del_mgr_id),
            ).fetchone()[0]
            == 0
        )
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM password_reset_tokens WHERE user_id IN (?, ?)",
                (user_del_admin_id, user_del_mgr_id),
            ).fetchone()[0]
            == 0
        )
        assert (
            conn.execute(
                "SELECT COUNT(*) FROM legal_acceptances WHERE organization_id = ? OR user_id IN (?, ?)",
                (org_del_id, user_del_admin_id, user_del_mgr_id),
            ).fetchone()[0]
            == 0
        )
        # Nenhuma linha órfã (com NULL) deixada em support_requests, beta_feedback ou billing_webhook_events
        assert conn.execute("SELECT COUNT(*) FROM support_requests WHERE organization_id IS NULL").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM beta_feedback WHERE organization_id IS NULL").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM billing_webhook_events WHERE organization_id IS NULL").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM billing_webhook_events WHERE event_id = 'evt_del_1'").fetchone()[0] == 0

        # org_keep e seus dados permanecem 100% intactos
        assert conn.execute("SELECT COUNT(*) FROM organizations WHERE id = ?", (org_keep_id,)).fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM stations WHERE organization_id = ?", (org_keep_id,)).fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM support_requests WHERE organization_id = ?", (org_keep_id,)).fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM beta_feedback WHERE organization_id = ?", (org_keep_id,)).fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM email_verification_tokens WHERE user_id = ?", (user_keep_id,)).fetchone()[0] >= 1
        assert conn.execute("SELECT COUNT(*) FROM station_employee_usage WHERE station_id = ?", (st_keep_id,)).fetchone()[0] >= 1
        assert conn.execute("SELECT COUNT(*) FROM billing_webhook_events WHERE organization_id = ?", (org_keep_id,)).fetchone()[0] == 1


def test_cancelamento_best_effort_sucesso_404_erro_externo_e_sem_config(tmp_path, monkeypatch):
    database, main, client = _load_app(tmp_path, monkeypatch)

    # Caso 1: cancelamento externo com sucesso
    c1 = _signup_client(client, 1, org_name="Org Sub OK")
    org1 = c1["organization"]["id"]
    with database.get_conn() as conn:
        conn.execute("UPDATE organizations SET billing_subscription_id = 'sub_ok_1' WHERE id = ?", (org1,))
    client.post("/api/logout")

    # Caso 2: assinatura já não existe no provedor (HTTP 404)
    c2 = _signup_client(client, 2, org_name="Org Sub 404")
    org2 = c2["organization"]["id"]
    with database.get_conn() as conn:
        conn.execute("UPDATE organizations SET billing_subscription_id = 'sub_404_2' WHERE id = ?", (org2,))
    client.post("/api/logout")

    # Caso 3: erro 500 externo no provedor
    c3 = _signup_client(client, 3, org_name="Org Sub 500")
    org3 = c3["organization"]["id"]
    with database.get_conn() as conn:
        conn.execute("UPDATE organizations SET billing_subscription_id = 'sub_500_3' WHERE id = ?", (org3,))
    client.post("/api/logout")

    # Caso 4: provedor não configurado (ASAAS_API_KEY ausente)
    c4 = _signup_client(client, 4, org_name="Org Sub Unconfigured")
    org4 = c4["organization"]["id"]
    with database.get_conn() as conn:
        conn.execute("UPDATE organizations SET billing_subscription_id = 'sub_unconf_4' WHERE id = ?", (org4,))
    client.post("/api/logout")

    _login(client, "admin", "AdminDeleteOrg123!")

    # Executa Caso 1 (sucesso)
    fake_ok = _FakeAsaasClient()
    monkeypatch.setattr(main, "_get_asaas_client", lambda: fake_ok)
    r1 = client.post(f"/api/superadmin/organizations/{org1}/delete", json={"confirm_name": "Org Sub OK"})
    assert r1.status_code == 200, r1.text
    b1 = r1.json()
    assert b1["deleted"] is True
    assert b1["subscription_canceled"] is True
    assert b1["subscription_cancel_status"] == "canceled"
    assert b1["previous_subscription_id"] == "sub_ok_1"
    assert fake_ok.cancel_calls == ["sub_ok_1"]
    _assert_no_asaas_leak(json.dumps(b1, ensure_ascii=False))

    # Executa Caso 2 (404 tolerado)
    fake_404 = _FakeAsaasClient(cancel_error=billing.AsaasAPIError("Assinatura não encontrada.", status_code=404))
    monkeypatch.setattr(main, "_get_asaas_client", lambda: fake_404)
    r2 = client.post(f"/api/superadmin/organizations/{org2}/delete", json={"confirm_name": "Org Sub 404"})
    assert r2.status_code == 200, r2.text
    b2 = r2.json()
    assert b2["deleted"] is True
    assert b2["subscription_canceled"] is False
    assert b2["subscription_cancel_status"] == "already_absent"
    assert fake_404.cancel_calls == ["sub_404_2"]
    _assert_no_asaas_leak(json.dumps(b2, ensure_ascii=False))

    # Executa Caso 3 (500 tolerado)
    fake_500 = _FakeAsaasClient(cancel_error=billing.AsaasAPIError("Erro interno.", status_code=500))
    monkeypatch.setattr(main, "_get_asaas_client", lambda: fake_500)
    r3 = client.post(f"/api/superadmin/organizations/{org3}/delete", json={"confirm_name": "Org Sub 500"})
    assert r3.status_code == 200, r3.text
    b3 = r3.json()
    assert b3["deleted"] is True
    assert b3["subscription_canceled"] is False
    assert b3["subscription_cancel_status"] == "failed"
    assert fake_500.cancel_calls == ["sub_500_3"]
    _assert_no_asaas_leak(json.dumps(b3, ensure_ascii=False))

    # Executa Caso 4 (provedor não configurado via AsaasClient real sem API key)
    monkeypatch.setattr(main, "_get_asaas_client", lambda: billing.AsaasClient(api_key=""))
    r4 = client.post(f"/api/superadmin/organizations/{org4}/delete", json={"confirm_name": "Org Sub Unconfigured"})
    assert r4.status_code == 200, r4.text
    b4 = r4.json()
    assert b4["deleted"] is True
    assert b4["subscription_canceled"] is False
    assert b4["subscription_cancel_status"] == "provider_not_configured"
    _assert_no_asaas_leak(json.dumps(b4, ensure_ascii=False))

    with database.get_conn() as conn:
        left = conn.execute(
            "SELECT COUNT(*) FROM organizations WHERE id IN (?, ?, ?, ?)",
            (org1, org2, org3, org4),
        ).fetchone()[0]
    assert left == 0


def test_exclusao_libera_vaga_no_signup_org_limit(tmp_path, monkeypatch):
    _, _, client = _load_app(tmp_path, monkeypatch, signup_limit_env="1")

    # 1º cliente ocupa a única vaga
    c1 = _signup_client(client, 1, org_name="Conta Teste Vaga")
    org1_id = c1["organization"]["id"]
    client.post("/api/logout")

    pub_full = client.get("/api/public/signup-config").json()
    assert pub_full["signup_limit_reached"] is True
    assert pub_full["public_signup_open"] is False

    # 2º cliente é bloqueado com 403
    r_blocked = client.post(
        "/api/signup",
        json={
            "organization_name": "Conta Nova Posto",
            "station_name": "Posto 2",
            "station_code": "P02",
            "username": "admin_vaga_2",
            "email": "vaga2@cliente-del.com.br",
            "password": "SenhaSegura123",
            "accepted_terms": True,
        },
    )
    assert r_blocked.status_code == 403

    # Superadmin exclui a conta de teste
    _login(client, "admin", "AdminDeleteOrg123!")
    r_del = client.post(
        f"/api/superadmin/organizations/{org1_id}/delete",
        json={"confirm_name": "Conta Teste Vaga"},
    )
    assert r_del.status_code == 200, r_del.text

    st_after = client.get("/api/superadmin/settings").json()
    assert st_after["signup_org_count"] == 0
    assert st_after["signup_org_remaining"] == 1
    assert st_after["signup_limit_reached"] is False
    client.post("/api/logout")

    # Config pública volta a abrir vagas e novo cliente consegue cadastrar
    pub_open = client.get("/api/public/signup-config").json()
    assert pub_open["signup_limit_reached"] is False
    assert pub_open["public_signup_open"] is True

    c2 = _signup_client(client, 2, org_name="Conta Nova Posto")
    assert c2["organization"]["name"] == "Conta Nova Posto"


def test_delete_organization_cascade_traducao_postgresql():
    import database

    executed: list[tuple[str, tuple]] = []

    class _FakeCursor:
        rowcount = 1

    class _FakePgConn:
        def execute(self, sql: str, params=None):
            adapted, returning_id = database._translate_sql_for_postgres(sql)
            assert "?" not in adapted, f"Placeholder '?' sobrou no SQL PostgreSQL: {adapted}"
            assert returning_id is False
            param_tuple = tuple(params or ())
            assert adapted.count("%s") == len(param_tuple), (
                f"Contagem de %s ({adapted.count('%s')}) != params ({len(param_tuple)}) em: {adapted}"
            )
            executed.append((adapted.strip(), param_tuple))
            return _FakeCursor()

    counts = database.delete_organization_cascade(_FakePgConn(), 42)
    expected_tables = [
        "schedule_versions",
        "crew_notifications",
        "crew_requests",
        "crew_access",
        "schedules",
        "station_employee_usage",
        "employees",
        "shifts",
        "user_stations",
        "email_verification_tokens",
        "password_reset_tokens",
        "legal_acceptances",
        "support_requests",
        "beta_feedback",
        "billing_webhook_events",
        "users",
        "stations",
        "organizations",
    ]
    assert list(counts.keys()) == expected_tables
    # 18 DELETEs + 1 UPDATE prévio em stations.parent_station_id para evitar erro de FK autorreferencial
    assert len(executed) == len(expected_tables) + 1
    assert any("UPDATE stations SET parent_station_id = NULL" in " ".join(sql.split()) for sql, _ in executed)
    assert all(v == 1 for v in counts.values())


def test_frontend_excluir_organizacao_ui_modal_xss_e_recarga():
    node_bin = shutil.which("node")
    if not node_bin:
        pytest.skip("Node.js indisponível")

    harness = r"""
const fs = require("fs");
const vm = require("vm");

function makeClassList(initial = []) {
  const set = new Set(initial.filter(Boolean));
  return {
    add(...cls) { cls.forEach((c) => c && set.add(c)); },
    remove(...cls) { cls.forEach((c) => set.delete(c)); },
    toggle(c, force) {
      if (force === undefined) {
        if (set.has(c)) { set.delete(c); return false; }
        set.add(c); return true;
      }
      if (force) set.add(c); else set.delete(c);
      return !!force;
    },
    contains(c) { return set.has(c); },
  };
}

const elements = {};
function makeEl(id) {
  const listeners = {};
  return {
    id, innerHTML: "", textContent: "", value: "", checked: false, disabled: false,
    className: "", classList: makeClassList(), dataset: {}, onclick: null,
    _listeners: listeners,
    setAttribute() {}, getAttribute() { return null; },
    querySelectorAll(sel) {
      if (id === "saOrgsList" && sel === '[data-action="delete-org"]') {
        const matches = [...this.innerHTML.matchAll(/data-action="delete-org"[^>]*data-org-id="(\d+)"/g)];
        return matches.map((m) => {
          const b = makeEl("delBtn_" + m[1]);
          b.dataset.orgId = m[1];
          b.getAttribute = (k) => (k === "data-org-id" ? m[1] : null);
          this._deleteButtons = this._deleteButtons || [];
          this._deleteButtons.push(b);
          return b;
        });
      }
      return [];
    },
    addEventListener(ev, fn) { (listeners[ev] = listeners[ev] || []).push(fn); },
    async trigger(ev) {
      for (const fn of (listeners[ev] || [])) await fn();
    },
    appendChild() {}, remove() {}, focus() {},
  };
}

const doc = {
  hidden: false,
  documentElement: { classList: makeClassList() },
  getElementById(id) { if (!elements[id]) elements[id] = makeEl(id); return elements[id]; },
  querySelector() { return makeEl("q"); },
  createElement() { return makeEl("dyn"); },
  addEventListener() {},
};

const fetchCalls = [];
let reloadCount = 0;
let modalClosed = false;
const toasts = [];
let lastModal = null;

const sandbox = {
  console, document: doc,
  window: { innerWidth: 1440, innerHeight: 900, location: { origin: "https://escalaposto.com.br" }, addEventListener() {} },
  location: { hash: "", search: "", pathname: "/app", reload() {} },
  localStorage: { getItem() { return null; }, setItem() {}, removeItem() {} },
  sessionStorage: { getItem() { return null; }, setItem() {}, removeItem() {} },
  URLSearchParams,
  fetch: async (url, opts) => {
    fetchCalls.push({ url, opts });
    if (String(url).endsWith("/delete")) {
      return {
        ok: true,
        status: 200,
        json: async () => ({
          deleted: true,
          org_id: 2,
          org_name: 'Posto "XSS" <script>alert(1)</script>',
          deleted_counts: { organizations: 1, stations: 1, users: 1 },
          subscription_cancel_status: "canceled",
          subscription_canceled: true,
          subscription_cancel_note: "Assinatura externa cancelada no provedor de pagamento.",
        }),
      };
    }
    return { ok: false, status: 404, json: async () => ({}) };
  },
  setTimeout, clearTimeout, setInterval: () => 1, clearInterval() {},
  Date, Math, JSON, Map, Set, Array, Object, Number, String, Boolean, RegExp, Promise,
  encodeURIComponent, decodeURIComponent,
};

vm.createContext(sandbox);
vm.runInContext(fs.readFileSync(process.argv[1], "utf8"), sandbox);

sandbox.showToast = (msg, type) => toasts.push({ msg, type });
sandbox.openGenericModal = (cfg) => {
  lastModal = cfg;
  elements.btnSaCancelDeleteOrg = makeEl("btnSaCancelDeleteOrg");
  elements.saDeleteOrgConfirmInput = makeEl("saDeleteOrgConfirmInput");
  elements.btnSaConfirmDeleteOrg = makeEl("btnSaConfirmDeleteOrg");
  elements.btnSaConfirmDeleteOrg.disabled = true;
};
sandbox.closeGenericModal = () => { modalClosed = true; };
sandbox.carregarSuperadminDados = async () => { reloadCount += 1; };

const maliciousName = 'Posto "XSS" <script>alert(1)</script>';
vm.runInContext(`
  currentUser = { role: "superadmin", organization: { id: 1, name: "Plataforma" } };
  supportOrgFilterId = 2;
  supportOrgFilterName = ${JSON.stringify(maliciousName)};
  superadminOrgs = [
    { id: 1, name: "Plataforma", status: "active", plan: "corporativo", is_platform_org: true, max_stations: 999, station_count: 1, user_count: 1, legal_accepted_count: 1, admins: [] },
    { id: 2, name: ${JSON.stringify(maliciousName)}, status: "trial", plan: "trial", is_platform_org: false, max_stations: 1, station_count: 2, user_count: 3, legal_accepted_count: 1, admins: [] }
  ];
`, sandbox);

sandbox.renderSuperadminOrgs();
const orgHtml = elements.saOrgsList.innerHTML;

// Verifica ausência de botão na plataforma, presença na org cliente e ausência de onclick inline / XSS
if (!orgHtml.includes('data-action="delete-org" data-org-id="2"')) {
  throw new Error("Botão Excluir organização ausente para org cliente 2");
}
if (orgHtml.includes('data-org-id="1"')) {
  throw new Error("Botão Excluir organização não pode aparecer para conta da plataforma");
}
if (/onclick="[^"]*Excluir/i.test(orgHtml) || orgHtml.includes("<script>")) {
  throw new Error("Vulnerabilidade XSS ou handler onclick inline detectado no HTML de organizações");
}
if (orgHtml.toLowerCase().includes("asaas")) {
  throw new Error("HTML de organizações mencionou Asaas");
}

// Dispara clique via addEventListener registrado em renderSuperadminOrgs
const delBtn = (elements.saOrgsList._deleteButtons || [])[0];
if (!delBtn) throw new Error("Listener de clique do botão Excluir organização não foi registrado");

(async () => {
  await delBtn.trigger("click");

  if (!lastModal) throw new Error("Modal de exclusão não foi aberto");
  if (lastModal.bodyHtml.toLowerCase().includes("asaas") || lastModal.title.toLowerCase().includes("asaas")) {
    throw new Error("Modal de exclusão mencionou Asaas");
  }
  if (lastModal.bodyHtml.includes("<script>")) {
    throw new Error("Nome da organização não foi escapado no corpo do modal");
  }
  if (!lastModal.bodyHtml.includes("usuários") || !lastModal.bodyHtml.includes("postos") || !lastModal.bodyHtml.includes("escalas")) {
    throw new Error("Aviso permanente sobre usuários, postos e escalas ausente no modal");
  }
  if (elements.btnSaConfirmDeleteOrg.disabled !== true) {
    throw new Error("Botão de exclusão deve iniciar desabilitado");
  }

  // Digita texto incorreto -> permanece desabilitado
  elements.saDeleteOrgConfirmInput.value = "Nome Errado";
  await elements.saDeleteOrgConfirmInput.trigger("input");
  if (elements.btnSaConfirmDeleteOrg.disabled !== true) {
    throw new Error("Botão deve permanecer desabilitado com nome incorreto");
  }

  // Digita o nome exato (case-insensitive) -> habilita botão
  elements.saDeleteOrgConfirmInput.value = maliciousName.toLowerCase();
  await elements.saDeleteOrgConfirmInput.trigger("input");
  if (elements.btnSaConfirmDeleteOrg.disabled !== false) {
    throw new Error("Botão deve habilitar ao digitar o nome exato da organização");
  }

  // Confirma exclusão -> chama endpoint, fecha modal, limpa filtro de suporte e recarrega painel superadmin
  await elements.btnSaConfirmDeleteOrg.trigger("click");
  const hit = fetchCalls.find((c) => c.url === "/api/superadmin/organizations/2/delete" && c.opts.method === "POST");
  if (!hit) throw new Error("Endpoint POST /api/superadmin/organizations/2/delete não foi chamado");
  const sent = JSON.parse(hit.opts.body);
  if (sent.confirm_name !== maliciousName.toLowerCase()) {
    throw new Error("Payload confirm_name inesperado: " + hit.opts.body);
  }
  if (!modalClosed) throw new Error("Modal não foi fechado após exclusão");
  if (reloadCount !== 1) throw new Error("carregarSuperadminDados não foi chamado após exclusão");
  if (vm.runInContext("supportOrgFilterId", sandbox) !== null) {
    throw new Error("supportOrgFilterId deveria ser limpo ao excluir a org filtrada");
  }
  if (!toasts.some((t) => t.type === "success" && t.msg.includes("excluída permanentemente"))) {
    throw new Error("Toast de sucesso não disparado");
  }
  console.log("FRONTEND_DELETE_ORG_OK");
})().catch((err) => { console.error(err); process.exit(1); });
"""

    proc = subprocess.run(
        [node_bin, "-e", harness, str(APP_JS_PATH)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    assert "FRONTEND_DELETE_ORG_OK" in proc.stdout
    assert "exclusão de contas" in INDEX_HTML_PATH.read_text(encoding="utf-8").lower()
