"""Testes do Painel de Andamento do Lançamento, last_login_at e Suporte In-App."""

import importlib
import json
import re
import shutil
import sqlite3
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parent.parent
INDEX_HTML_PATH = REPO_ROOT / "static" / "index.html"
APP_JS_PATH = REPO_ROOT / "static" / "app.js"


def _setup_isolated_app(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("DATABASE_URL", "")
    monkeypatch.setenv("ADMIN_INITIAL_PASSWORD", "SuperAdmin#2026")
    monkeypatch.delenv("SIGNUP_ORG_LIMIT", raising=False)
    monkeypatch.delenv("RESEND_API_KEY", raising=False)
    monkeypatch.delenv("SMTP_HOST", raising=False)

    import database
    import mailer
    import main

    importlib.reload(database)
    importlib.reload(mailer)
    importlib.reload(main)
    main._login_failures.clear()
    main._public_rate_hits.clear()
    mailer.clear_dev_outbox()
    return database, mailer, main, TestClient(main.app)


def _login(client: TestClient, username: str, password: str):
    r = client.post("/api/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return r.json()


def _signup_client(main_mod, org_name: str, username: str, email: str, password: str = "Senha123!"):
    c = TestClient(main_mod.app)
    r = c.post(
        "/api/signup",
        json={
            "organization_name": org_name,
            "station_name": f"Posto {org_name}",
            "username": username,
            "email": email,
            "password": password,
            "accepted_terms": True,
            "terms_version": "2026.2",
        },
    )
    assert r.status_code == 200, r.text
    return c, r.json()


def _strip_html(raw: str) -> str:
    return re.sub(r"<[^>]+>", " ", raw or "")


def test_schema_support_requests_last_login_e_traducao_postgres(tmp_path, monkeypatch):
    database, _mailer, _main, _client = _setup_isolated_app(tmp_path, monkeypatch)

    assert "support_requests" in database._PG_ID_TABLES

    # Verifica tabela, colunas e índices criados em SQLite
    with database.get_conn() as conn:
        sr_cols = database.get_table_columns(conn, "support_requests")
        assert {
            "id",
            "organization_id",
            "station_id",
            "user_id",
            "requester_name",
            "requester_email",
            "requester_phone",
            "category",
            "subject",
            "message",
            "context_view",
            "status",
            "priority",
            "admin_notes",
            "created_at",
            "updated_at",
            "resolved_at",
        }.issubset(sr_cols)

        usr_cols = database.get_table_columns(conn, "users")
        assert "last_login_at" in usr_cols

        idxs = {
            r["name"]
            for r in conn.execute("SELECT name FROM sqlite_master WHERE type='index'").fetchall()
        }
        assert "idx_support_requests_org" in idxs
        assert "idx_support_requests_status" in idxs
        assert "idx_support_requests_created" in idxs

        # Valida CHECK constraint de category/status/priority
        now_iso = datetime.now(timezone.utc).isoformat()
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                """
                INSERT INTO support_requests (
                    requester_name, category, subject, message, status, priority, created_at, updated_at
                ) VALUES ('Teste', 'invalida', 'Assunto', 'Mensagem', 'open', 'normal', ?, ?)
                """,
                (now_iso, now_iso),
            )

    # Tradução PostgreSQL gera RETURNING id para support_requests
    sql_pg, expects_id = database._translate_sql_for_postgres(
        "INSERT INTO support_requests (requester_name, subject, message, created_at, updated_at) VALUES (?, ?, ?, ?, ?)"
    )
    assert expects_id is True
    assert "RETURNING id" in sql_pg
    assert sql_pg.count("%s") == 5

    # Migração inline idempotente em banco legado sem last_login_at
    legacy_dir = tmp_path / "legacy"
    legacy_dir.mkdir()
    monkeypatch.setenv("DATA_DIR", str(legacy_dir))
    importlib.reload(database)
    raw = sqlite3.connect(database.DB_PATH)
    raw.executescript(
        """
        CREATE TABLE organizations (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, plan TEXT NOT NULL DEFAULT 'trial', status TEXT NOT NULL DEFAULT 'trial', trial_ends_at TEXT, max_stations INTEGER NOT NULL DEFAULT 1, promo_code TEXT NOT NULL DEFAULT '', billing_customer_id TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL, suspended_reason TEXT NOT NULL DEFAULT '', suspended_at TEXT);
        CREATE TABLE stations (id INTEGER PRIMARY KEY AUTOINCREMENT, organization_id INTEGER, name TEXT NOT NULL, code TEXT DEFAULT '', created_at TEXT NOT NULL);
        CREATE TABLE users (id INTEGER PRIMARY KEY AUTOINCREMENT, username TEXT NOT NULL UNIQUE, email TEXT NOT NULL DEFAULT '', password_hash TEXT NOT NULL, role TEXT NOT NULL CHECK(role IN ('superadmin', 'admin', 'gerente', 'usuario')), organization_id INTEGER, station_id INTEGER, must_change_password INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL);
        """
    )
    raw.commit()
    raw.close()

    database.init_db()
    database.init_db()
    with database.get_conn() as conn:
        assert "last_login_at" in database.get_table_columns(conn, "users")
        assert "subject" in database.get_table_columns(conn, "support_requests")


def test_last_login_at_atualizado_no_login_e_nao_em_falha(tmp_path, monkeypatch):
    database, _mailer, main, sa_client = _setup_isolated_app(tmp_path, monkeypatch)
    _client_a, signup_data = _signup_client(main, "Posto Login", "gestor_login", "login@posto.com.br")
    user_id = signup_data["user"]["id"]

    # Antes de um POST /api/login, last_login_at permanece NULL
    with database.get_conn() as conn:
        row = conn.execute("SELECT last_login_at FROM users WHERE id = ?", (user_id,)).fetchone()
        assert row["last_login_at"] is None

    # Senha errada não atualiza last_login_at
    bad_client = TestClient(main.app)
    r_bad = bad_client.post("/api/login", json={"username": "gestor_login", "password": "wrong"})
    assert r_bad.status_code == 401
    with database.get_conn() as conn:
        row = conn.execute("SELECT last_login_at FROM users WHERE id = ?", (user_id,)).fetchone()
        assert row["last_login_at"] is None

    # Login válido grava last_login_at e retorna no payload + /api/me
    login_data = _login(bad_client, "gestor_login", "Senha123!")
    assert login_data["last_login_at"] is not None
    r_me = bad_client.get("/api/me")
    assert r_me.status_code == 200
    assert r_me.json()["last_login_at"] == login_data["last_login_at"]

    # Também aparece no launch-overview do superadmin
    _login(sa_client, "admin", "SuperAdmin#2026")
    ov = sa_client.get("/api/superadmin/launch-overview").json()
    assert len(ov["clients"]) == 1
    assert ov["clients"][0]["last_login_at"] == login_data["last_login_at"]


def test_launch_overview_exclui_plataforma_cobre_6_etapas_funil_buckets_e_prioridade(tmp_path, monkeypatch):
    database, _mailer, main, sa_client = _setup_isolated_app(tmp_path, monkeypatch)

    # Sem autenticação -> 401
    assert sa_client.get("/api/superadmin/launch-overview").status_code == 401

    # Cria 6 organizações clientes — uma para cada etapa do funil + diferentes buckets comerciais
    now_dt = datetime.now(timezone.utc)
    now_iso = now_dt.isoformat()
    old_5d_iso = (now_dt - timedelta(days=5)).isoformat()
    old_3d_iso = (now_dt - timedelta(days=3)).isoformat()
    past_iso = (now_dt - timedelta(days=1)).isoformat()
    soon_iso = (now_dt + timedelta(days=3)).isoformat()
    future_iso = (now_dt + timedelta(days=20)).isoformat()

    c1, d1 = _signup_client(main, "Org 1 Sem Turnos", "user1", "u1@posto.com.br")
    c2, d2 = _signup_client(main, "Org 2 Sem Frentistas", "user2", "u2@posto.com.br")
    c3, d3 = _signup_client(main, "Org 3 Sem Escala", "user3", "u3@posto.com.br")
    c4, d4 = _signup_client(main, "Org 4 So Rascunho", "user4", "u4@posto.com.br")
    c5, d5 = _signup_client(main, "Org 5 Publicada", "user5", "u5@posto.com.br")
    c6, d6 = _signup_client(main, "Org 6 Equipe Conectada", "user6", "u6@posto.com.br")

    # Cliente não pode acessar /api/superadmin/launch-overview -> 403
    assert c1.get("/api/superadmin/launch-overview").status_code == 403

    org_ids = [d["user"]["organization_id"] for d in (d1, d2, d3, d4, d5, d6)]
    with database.get_conn() as conn:
        st_ids = [
            conn.execute("SELECT id FROM stations WHERE organization_id = ? LIMIT 1", (oid,)).fetchone()["id"]
            for oid in org_ids
        ]
        platform_st_id = conn.execute("SELECT id FROM stations WHERE organization_id = 1 LIMIT 1").fetchone()["id"]

        # Coloca dados na organização da plataforma para provar que NÃO contaminam KPIs nem ciência
        conn.execute(
            "INSERT INTO crew_access (station_id, employee_ext_id, token_hash, created_by, created_at) VALUES (?, 'E1', 'plat_tok_1', 'admin', ?)",
            (platform_st_id, now_iso),
        )
        conn.execute(
            """
            INSERT INTO crew_notifications (station_id, employee_ext_id, kind, title, message, created_at, acknowledged_at)
            VALUES (?, 'E1', 'published', 'Escala', 'Msg', ?, NULL)
            """,
            (platform_st_id, now_iso),
        )

        # Org 1 (sem_turnos): criada há 5d + trial expirado -> needs_attention=True
        conn.execute(
            "UPDATE organizations SET created_at = ?, trial_ends_at = ? WHERE id = ?",
            (old_5d_iso, past_iso, org_ids[0]),
        )

        # Org 2 (sem_frentistas): 1 turno, 0 frentistas; checkout pendente
        conn.execute(
            "INSERT INTO shifts (station_id, name, start_hhmm, end_hhmm, break_minutes, min_staff) VALUES (?, 'Manhã', '06:00', '14:00', 60, 1)",
            (st_ids[1],),
        )
        conn.execute(
            "UPDATE organizations SET billing_provider = 'asaas', billing_pending_plan = 'posto_unico', billing_last_event = 'SUBSCRIPTION_CREATED', trial_ends_at = ? WHERE id = ?",
            (future_iso, org_ids[1]),
        )

        # Org 3 (sem_escala): 1 turno + 2 frentistas, 0 escalas; cortesia beta vencendo em 3d
        conn.execute(
            "INSERT INTO shifts (station_id, name, start_hhmm, end_hhmm, break_minutes, min_staff) VALUES (?, 'Manhã', '06:00', '14:00', 60, 1)",
            (st_ids[2],),
        )
        conn.execute(
            "INSERT INTO employees (station_id, ext_id, name, gender, fixed_shift) VALUES (?, 'E1', 'Ana', 'F', 'Manhã'), (?, 'E2', 'Bruno', 'M', 'Manhã')",
            (st_ids[2], st_ids[2]),
        )
        conn.execute(
            "UPDATE organizations SET status = 'active', plan = 'posto_unico', complimentary_active = 1, complimentary_until = ? WHERE id = ?",
            (soon_iso, org_ids[2]),
        )

        # Org 4 (so_rascunho): turno + frentista + 1 rascunho; past_due
        conn.execute(
            "INSERT INTO shifts (station_id, name, start_hhmm, end_hhmm, break_minutes, min_staff) VALUES (?, 'Manhã', '06:00', '14:00', 60, 1)",
            (st_ids[3],),
        )
        conn.execute(
            "INSERT INTO employees (station_id, ext_id, name, gender, fixed_shift) VALUES (?, 'E1', 'Carlos', 'M', 'Manhã')",
            (st_ids[3],),
        )
        conn.execute(
            """
            INSERT INTO schedules (station_id, start_date, num_days, holidays_json, result_json, status, created_by, created_at)
            VALUES (?, '2026-12-21', 35, '[]', '{}', 'draft', 'u4', ?)
            """,
            (st_ids[3], old_3d_iso),
        )
        conn.execute(
            "UPDATE organizations SET status = 'past_due', plan = 'posto_unico', billing_provider = 'asaas', billing_subscription_id = 'sub_4', billing_last_event = 'PAYMENT_OVERDUE' WHERE id = ?",
            (org_ids[3],),
        )

        # Org 5 (escala_publicada): publicada sem link de equipe; pagante Asaas confirmado (sem alertas)
        conn.execute(
            "INSERT INTO shifts (station_id, name, start_hhmm, end_hhmm, break_minutes, min_staff) VALUES (?, 'Manhã', '06:00', '14:00', 60, 1)",
            (st_ids[4],),
        )
        conn.execute(
            "INSERT INTO employees (station_id, ext_id, name, gender, fixed_shift) VALUES (?, 'E1', 'Daniela', 'F', 'Manhã')",
            (st_ids[4],),
        )
        conn.execute(
            """
            INSERT INTO schedules (station_id, start_date, num_days, holidays_json, result_json, status, published_at, published_by, created_by, created_at)
            VALUES (?, '2026-12-21', 35, '[]', '{}', 'published', ?, 'u5', 'u5', ?)
            """,
            (st_ids[4], now_iso, now_iso),
        )
        conn.execute(
            "UPDATE organizations SET status = 'active', plan = 'posto_unico', billing_provider = 'asaas', billing_last_event = 'PAYMENT_CONFIRMED' WHERE id = ?",
            (org_ids[4],),
        )

        # Org 6 (equipe_conectada): publicada + 2 links ativos + 1/2 avisos com ciência (50.0%); suspensa
        conn.execute(
            "INSERT INTO shifts (station_id, name, start_hhmm, end_hhmm, break_minutes, min_staff) VALUES (?, 'Manhã', '06:00', '14:00', 60, 1)",
            (st_ids[5],),
        )
        conn.execute(
            "INSERT INTO employees (station_id, ext_id, name, gender, fixed_shift) VALUES (?, 'E1', 'Eva', 'F', 'Manhã'), (?, 'E2', 'Fabio', 'M', 'Manhã')",
            (st_ids[5], st_ids[5]),
        )
        conn.execute(
            """
            INSERT INTO schedules (station_id, start_date, num_days, holidays_json, result_json, status, published_at, published_by, created_by, created_at)
            VALUES (?, '2026-12-21', 35, '[]', '{}', 'published', ?, 'u6', 'u6', ?)
            """,
            (st_ids[5], now_iso, now_iso),
        )
        conn.execute(
            """
            INSERT INTO crew_access (station_id, employee_ext_id, token_hash, created_by, created_at)
            VALUES (?, 'E1', 'tok_c6_1', 'u6', ?), (?, 'E2', 'tok_c6_2', 'u6', ?)
            """,
            (st_ids[5], now_iso, st_ids[5], now_iso),
        )
        conn.execute(
            """
            INSERT INTO crew_notifications (station_id, employee_ext_id, kind, title, message, created_at, acknowledged_at)
            VALUES (?, 'E1', 'published', 'Escala', 'Msg 1', ?, ?),
                   (?, 'E2', 'published', 'Escala', 'Msg 2', ?, NULL)
            """,
            (st_ids[5], now_iso, now_iso, st_ids[5], now_iso),
        )
        conn.execute(
            "UPDATE organizations SET status = 'suspended', suspended_reason = 'Teste suspenso', suspended_at = ? WHERE id = ?",
            (now_iso, org_ids[5]),
        )

        # 1 lead pendente na fila de espera
        conn.execute(
            """
            INSERT INTO waitlist_leads (name, station_name, email, status, created_at, updated_at)
            VALUES ('Lead Fila', 'Posto Fila', 'lead@fila.com.br', 'pending', ?, ?)
            """,
            (now_iso, now_iso),
        )

    # Org 2 abre 2 chamados de suporte para testar prioridade no topo
    for i in range(2):
        r_sup = c2.post(
            "/api/support/requests",
            json={"category": "setup", "subject": f"Ajuda setup {i+1}", "message": "Preciso de apoio nos turnos."},
        )
        assert r_sup.status_code == 201, r_sup.text

    _login(sa_client, "admin", "SuperAdmin#2026")
    sa_client.put("/api/superadmin/settings", json={"signup_org_limit": 10})

    res = sa_client.get("/api/superadmin/launch-overview")
    assert res.status_code == 200, res.text
    data = res.json()

    s = data["summary"]
    assert s["clients_total"] == 6  # exclui a organização da plataforma (#1)
    assert s["signup_org_limit"] == 10
    assert s["signup_spots_remaining"] == 4
    assert s["clients_in_setup"] == 4
    assert s["clients_activated"] == 2
    assert s["clients_paying_asaas"] == 1
    assert s["clients_checkout_pending"] == 2  # Org 2 (checkout) + Org 4 (past_due com subscription_id)
    assert s["clients_complimentary"] == 1
    assert s["clients_complimentary_expiring_soon"] == 1
    assert s["clients_trial"] == 2  # Org 1 (expirado) + Org 2 (trial)
    assert s["clients_trial_expired"] == 1
    assert s["clients_past_due"] == 1
    assert s["clients_suspended"] == 1
    assert s["waitlist_pending"] == 1
    assert s["support_open"] == 2
    assert s["support_total_7d"] == 2
    assert s["support_resolved"] == 0
    assert s["crew_active_links"] == 2  # exclui link da plataforma
    assert s["crew_ack_rate_pct"] == 50.0  # 1/2 da Org 6, exclui notificação da plataforma

    funnel = data["setup_funnel"]
    assert funnel == {
        "sem_turnos": 1,
        "sem_frentistas": 1,
        "sem_escala": 1,
        "so_rascunho": 1,
        "escala_publicada": 1,
        "equipe_conectada": 1,
    }
    assert sum(funnel.values()) == s["clients_total"]

    clients = data["clients"]
    assert len(clients) == 6
    assert all(c["id"] != 1 for c in clients)

    # Prioridade: Org 2 tem needs_attention=True e 2 chamados abertos -> deve vir em 1º lugar
    assert clients[0]["id"] == org_ids[1]
    assert clients[0]["open_support_count"] == 2
    assert clients[0]["needs_attention"] is True
    assert clients[0]["billing_bucket"] == "checkout_pending"

    by_id = {c["id"]: c for c in clients}
    assert by_id[org_ids[0]]["setup_stage"] == "sem_turnos"
    assert by_id[org_ids[0]]["billing_bucket"] == "trial_expired"
    assert by_id[org_ids[0]]["needs_attention"] is True
    assert any("Parado no setup" in r for r in by_id[org_ids[0]]["attention_reasons"])
    assert any("Trial expirado" in r for r in by_id[org_ids[0]]["attention_reasons"])

    assert by_id[org_ids[2]]["setup_stage"] == "sem_escala"
    assert by_id[org_ids[2]]["billing_bucket"] == "complimentary"
    assert any("Cortesia vence" in r for r in by_id[org_ids[2]]["attention_reasons"])

    assert by_id[org_ids[3]]["setup_stage"] == "so_rascunho"
    assert by_id[org_ids[3]]["billing_bucket"] == "past_due"
    assert any("inadimplente" in r.lower() for r in by_id[org_ids[3]]["attention_reasons"])

    assert by_id[org_ids[4]]["setup_stage"] == "escala_publicada"
    assert by_id[org_ids[4]]["billing_bucket"] == "paying_asaas"
    assert by_id[org_ids[4]]["needs_attention"] is False

    assert by_id[org_ids[5]]["setup_stage"] == "equipe_conectada"
    assert by_id[org_ids[5]]["billing_bucket"] == "suspended"
    assert by_id[org_ids[5]]["needs_attention"] is False


def test_suporte_cliente_isolamento_best_effort_email_e_superadmin_crud(tmp_path, monkeypatch):
    database, mailer, main, sa_client = _setup_isolated_app(tmp_path, monkeypatch)

    c_a, d_a = _signup_client(main, "Posto Alfa", "admin_alfa", "alfa@posto.com.br")
    c_b, d_b = _signup_client(main, "Posto Beta", "admin_beta", "beta@posto.com.br")

    with database.get_conn() as conn:
        st_a = conn.execute("SELECT id FROM stations WHERE organization_id = ?", (d_a["user"]["organization_id"],)).fetchone()["id"]
        st_b = conn.execute("SELECT id FROM stations WHERE organization_id = ?", (d_b["user"]["organization_id"],)).fetchone()["id"]

    # Sem autenticação -> 401
    anon = TestClient(main.app)
    assert anon.post("/api/support/requests", json={"subject": "Oi", "message": "Teste 123"}).status_code == 401
    assert anon.get("/api/support/requests/mine").status_code == 401

    # Tentativa de referenciar posto de outra organização -> 403
    r_cross = c_a.post(
        "/api/support/requests",
        json={"category": "bug", "subject": "Posto alheio", "message": "Tentando usar posto B.", "station_id": st_b},
    )
    assert r_cross.status_code == 403

    # Posto inexistente -> 404
    r_missing = c_a.post(
        "/api/support/requests",
        json={"category": "bug", "subject": "Posto 9999", "message": "Posto inexistente.", "station_id": 9999},
    )
    assert r_missing.status_code == 404

    # Envio válido pelo cliente A (e-mail gravado na dev outbox)
    mailer.clear_dev_outbox()
    r_create = c_a.post(
        "/api/support/requests",
        json={
            "category": "escala",
            "subject": "Dúvida no rodízio de domingo",
            "message": "Como ajusto o domingo de uma frentista nova?",
            "requester_phone": "(11) 98888-7777",
            "station_id": st_a,
            "context_view": "schedule",
        },
    )
    assert r_create.status_code == 201, r_create.text
    body_a = r_create.json()
    assert body_a["ok"] is True
    assert body_a["email_dispatched"] is True
    req_a = body_a["request"]
    assert req_a["status"] == "open"
    assert req_a["category"] == "escala"
    assert req_a["context_view"] == "schedule"
    assert req_a["station_id"] == st_a
    assert "admin_notes" not in req_a

    outbox = mailer.get_dev_outbox()
    assert len(outbox) == 1
    assert "Dúvida no rodízio de domingo" in outbox[0]["subject"]

    # Falha no mailer é best-effort e nunca impede gravação (201)
    monkeypatch.setattr(main, "send_support_request_notification_email", lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("SMTP down")))
    r_fail_mail = c_b.post(
        "/api/support/requests",
        json={"category": "cobranca", "subject": "Dúvida no Pix", "message": "Quando confirma o pagamento?"},
    )
    assert r_fail_mail.status_code == 201
    assert r_fail_mail.json()["email_dispatched"] is False
    req_b_id = r_fail_mail.json()["request"]["id"]

    # Superadmin atualiza chamado A com notas internas e resolve; depois reabre
    _login(sa_client, "admin", "SuperAdmin#2026")
    r_upd = sa_client.put(
        f"/api/superadmin/support-requests/{req_a['id']}",
        json={"status": "resolved", "priority": "high", "admin_notes": "Nota sigilosa interna do atendimento."},
    )
    assert r_upd.status_code == 200, r_upd.text
    upd_a = r_upd.json()
    assert upd_a["status"] == "resolved"
    assert upd_a["priority"] == "high"
    assert upd_a["resolved_at"] is not None
    assert upd_a["admin_notes"] == "Nota sigilosa interna do atendimento."

    # Isolamento multi-tenant + não vazamento de admin_notes em /api/support/requests/mine
    mine_a = c_a.get("/api/support/requests/mine").json()["requests"]
    assert len(mine_a) == 1
    assert mine_a[0]["id"] == req_a["id"]
    assert mine_a[0]["status"] == "resolved"
    assert "admin_notes" not in mine_a[0]
    assert "Nota sigilosa" not in json.dumps(mine_a)

    mine_b = c_b.get("/api/support/requests/mine").json()["requests"]
    assert len(mine_b) == 1
    assert mine_b[0]["id"] == req_b_id

    # Reabrir limpa resolved_at
    r_reopen = sa_client.put(
        f"/api/superadmin/support-requests/{req_a['id']}",
        json={"status": "in_progress"},
    )
    assert r_reopen.status_code == 200
    assert r_reopen.json()["resolved_at"] is None

    # Registro manual externo pelo superadmin (sem org e com org)
    r_ext = sa_client.post(
        "/api/superadmin/support-requests",
        json={
            "requester_name": "Marcos WhatsApp",
            "requester_phone": "(21) 97777-6666",
            "category": "setup",
            "subject": "Contato via WhatsApp sobre turnos 12x36",
            "message": "Explicamos o cadastro de turno 12x36 no WhatsApp.",
            "status": "resolved",
            "priority": "normal",
            "admin_notes": "Resolvido em 10 min.",
        },
    )
    assert r_ext.status_code == 201, r_ext.text
    ext_item = r_ext.json()
    assert ext_item["organization_id"] is None
    assert ext_item["resolved_at"] is not None
    assert ext_item["admin_notes"] == "Resolvido em 10 min."

    # Listagem superadmin com filtros e contadores
    r_list = sa_client.get("/api/superadmin/support-requests")
    assert r_list.status_code == 200
    lst = r_list.json()
    assert lst["counts"]["total"] == 3
    assert lst["counts"]["open"] == 1
    assert lst["counts"]["in_progress"] == 1
    assert lst["counts"]["resolved"] == 1
    assert lst["counts"]["last_7d"] == 3
    assert lst["counts"]["last_30d"] == 3

    r_filt = sa_client.get("/api/superadmin/support-requests", params={"status": "open", "category": "cobranca", "q": "pix"})
    assert r_filt.status_code == 200
    assert len(r_filt.json()["requests"]) == 1
    assert r_filt.json()["requests"][0]["id"] == req_b_id

    # Cliente não pode acessar rotas superadmin de suporte
    assert c_a.get("/api/superadmin/support-requests").status_code == 403
    assert c_a.post("/api/superadmin/support-requests", json={"requester_name": "X", "subject": "abc", "message": "abc"}).status_code == 403

    # Exclusão
    r_del = sa_client.delete(f"/api/superadmin/support-requests/{ext_item['id']}")
    assert r_del.status_code == 200
    assert sa_client.delete(f"/api/superadmin/support-requests/{ext_item['id']}").status_code == 404

    # Rate limit em memória em POST /api/support/requests
    monkeypatch.setattr(main, "MAX_SUPPORT_PER_IP", 2)
    main._public_rate_hits.clear()
    for _ in range(2):
        assert c_a.post("/api/support/requests", json={"subject": "Teste RL", "message": "Mensagem valida 123"}).status_code == 201
    assert c_a.post("/api/support/requests", json={"subject": "Teste RL 3", "message": "Mensagem valida 123"}).status_code == 429


def test_frontend_abas_lancamento_suporte_orgs_sem_plataforma_e_modal_cliente():
    node_bin = shutil.which("node")
    if not node_bin:
        pytest.skip("node não disponível no ambiente")

    html = INDEX_HTML_PATH.read_text(encoding="utf-8")
    for el_id in (
        "saTab-launch",
        "saPanel-launch",
        "saLaunchKpiGrid",
        "saLaunchFunnelGrid",
        "saLaunchQuickFilters",
        "saLaunchClientsList",
        "saTab-support",
        "saPanel-support",
        "saSupportOpenBadge",
        "saSupportKpiGrid",
        "saSupportList",
        "btnSidebarSupport",
        "supportModal",
        "clientSupportForm",
        "clientSupportCategory",
        "clientSupportSubject",
        "clientSupportMessage",
        "clientSupportPhone",
        "clientSupportHistory",
    ):
        assert f'id="{el_id}"' in html, f"Elemento #{el_id} ausente em static/index.html"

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

const els = {};
function makeEl(id) {
  return {
    id, innerHTML: "", textContent: "", value: "", checked: false, disabled: false,
    className: "",
    classList: makeClassList(["supportModal", "saPanel-orgs", "saPanel-support", "saSupportOpenBadge"].includes(id) ? ["hidden"] : []),
    dataset: {},
    focus() {}, setAttribute() {}, getAttribute() { return null; },
    querySelectorAll() { return []; }, addEventListener() {}, appendChild() {}, remove() {},
  };
}

let postedSupport = null;
const sandbox = {
  console,
  document: {
    getElementById(id) { if (!els[id]) els[id] = makeEl(id); return els[id]; },
    querySelectorAll() { return []; },
    addEventListener() {},
    documentElement: { setAttribute() {}, removeAttribute() {}, classList: makeClassList() },
    hidden: false,
  },
  window: { innerWidth: 1440, innerHeight: 900, addEventListener() {}, location: { origin: "https://escalaposto.com.br" } },
  location: { pathname: "/app", hash: "", search: "", reload() {} },
  history: { replaceState() {} },
  localStorage: { getItem() { return null; }, setItem() {}, removeItem() {} },
  URLSearchParams,
  fetch: async (url, opts = {}) => {
    if (url === "/api/me") return { ok: false, status: 401, json: async () => ({}) };
    if (url === "/api/support/requests" && opts.method === "POST") {
      postedSupport = JSON.parse(opts.body);
      return {
        ok: true, status: 201,
        json: async () => ({
          ok: true,
          request: { id: 9, ...postedSupport, status: "open", created_at: "2026-12-17T18:00:00+00:00", station_name: "Posto 1" },
          support_email: "suporte@escalaposto.com.br",
        }),
      };
    }
    if (url === "/api/support/requests/mine") {
      return {
        ok: true, status: 200,
        json: async () => ({
          requests: [
            { id: 9, category: "setup", subject: "Ajuda turnos", status: "open", station_name: "Posto 1", created_at: "2026-12-17T18:00:00+00:00" },
          ],
          support_email: "suporte@escalaposto.com.br",
        }),
      };
    }
    if (url === "/api/superadmin/launch-overview") {
      return {
        ok: true, status: 200,
        json: async () => ({
          summary: {
            clients_total: 2, signup_org_limit: 5, signup_spots_remaining: 3,
            clients_in_setup: 1, clients_activated: 1, clients_paying_asaas: 1,
            clients_checkout_pending: 0, clients_complimentary: 0, clients_complimentary_expiring_soon: 0,
            clients_trial: 1, clients_trial_expired: 0, clients_past_due: 0, clients_suspended: 0,
            waitlist_pending: 2, support_open: 1, support_total_7d: 2, support_resolved: 1,
            crew_active_links: 3, crew_ack_rate_pct: 66.7,
          },
          setup_funnel: { sem_turnos: 1, sem_frentistas: 0, sem_escala: 0, so_rascunho: 0, escala_publicada: 0, equipe_conectada: 1 },
          clients: [
            {
              id: 2, name: "Posto D'Avila", plan: "trial", status: "trial", created_at: "2026-12-14T10:00:00+00:00",
              days_since_signup: 3, admin_name: "dono", admin_email: "dono@davila.com.br", last_login_at: "2026-12-16T12:00:00+00:00",
              billing_bucket: "trial", billing_label: "Trial", stations_count: 1, shifts_count: 0, employees_count: 0,
              draft_schedules_count: 0, published_schedules_count: 0, crew_active_links_count: 0, last_schedule_at: null,
              setup_stage: "sem_turnos", open_support_count: 1, needs_attention: true,
              attention_reasons: ["1 chamado(s) aberto(s)", "Parado no setup há 3d"],
            },
            {
              id: 3, name: "Posto Ativo", plan: "posto_unico", status: "active", created_at: "2026-12-10T10:00:00+00:00",
              days_since_signup: 7, admin_name: "ger", admin_email: "ger@ativo.com.br", last_login_at: null,
              billing_bucket: "paying_asaas", billing_label: "Assinatura Ativa", stations_count: 1, shifts_count: 2, employees_count: 6,
              draft_schedules_count: 0, published_schedules_count: 1, crew_active_links_count: 3, last_schedule_at: "2026-12-16T15:00:00+00:00",
              setup_stage: "equipe_conectada", open_support_count: 0, needs_attention: false, attention_reasons: [],
            },
          ],
        }),
      };
    }
    if (url === "/api/superadmin/support-requests") {
      return {
        ok: true, status: 200,
        json: async () => ({
          requests: [
            {
              id: 1, organization_id: 2, organization_name: "Posto D'Avila", station_name: "Posto 1",
              requester_name: "dono", requester_email: "dono@davila.com.br", requester_phone: "(11) 99999-1111",
              category: "setup", subject: "Ajuda nos turnos", message: "Como configurar?", context_view: "team",
              status: "open", priority: "high", admin_notes: "Ligar amanhã", created_at: "2026-12-17T10:00:00+00:00", resolved_at: null,
            },
          ],
          counts: { total: 2, open: 1, in_progress: 0, resolved: 1, last_7d: 2, last_30d: 2 },
        }),
      };
    }
    if (url === "/api/superadmin/organizations") {
      return {
        ok: true, status: 200,
        json: async () => ([
          { id: 1, name: "Organização Principal", plan: "corporativo", status: "active", max_stations: 999, station_count: 1, user_count: 1, legal_accepted_count: 0, admins: [], is_platform_org: true },
          { id: 2, name: "Posto D'Avila", plan: "trial", status: "trial", max_stations: 1, station_count: 1, user_count: 1, legal_accepted_count: 1, admins: [], is_platform_org: false },
          { id: 3, name: "Posto Ativo", plan: "posto_unico", status: "active", billing_provider: "asaas", billing_cycle: "monthly", max_stations: 1, station_count: 1, user_count: 1, legal_accepted_count: 1, admins: [], is_platform_org: false },
          { id: 4, name: "Posto Atrasado", plan: "posto_unico", status: "past_due", max_stations: 1, station_count: 1, user_count: 1, legal_accepted_count: 1, admins: [], is_platform_org: false },
        ]),
      };
    }
    if (url === "/api/superadmin/waitlist") {
      return { ok: true, status: 200, json: async () => ({ leads: [], pending_count: 0, total_count: 0, counts_by_status: {} }) };
    }
    if (url === "/api/superadmin/settings") {
      return { ok: true, status: 200, json: async () => ({ signup_org_limit: 5, signup_org_count: 3, signup_limit_reached: false, default_trial_days: 14, default_max_stations_trial: 1, active_terms_version: "2026.2", support_email: "suporte@escalaposto.com.br", public_signup_enabled: true }) };
    }
    return { ok: true, status: 200, json: async () => ([]) };
  },
  setTimeout, clearTimeout, setInterval: () => 1, clearInterval() {},
  Date, Math, JSON, Map, Set, Array, Object, Number, String, Boolean, RegExp, Promise,
  encodeURIComponent, decodeURIComponent,
};
sandbox.globalThis = sandbox;
const ctx = vm.createContext(sandbox);
vm.runInContext(fs.readFileSync(process.env.APP_JS_PATH, "utf8"), ctx, { filename: "static/app.js" });
ctx.showToast = () => {};

(async () => {
  const defaultTab = vm.runInContext("currentSuperadminTab", ctx);
  vm.runInContext(`currentUser = { id: 1, username: "admin", role: "superadmin", support_email: "suporte@escalaposto.com.br" };`, ctx);
  await vm.runInContext("carregarSuperadminDados()", ctx);

  const launchKpiHtml = els.saLaunchKpiGrid.innerHTML;
  const launchClientsHtml = els.saLaunchClientsList.innerHTML;
  const supportBadgeText = els.saSupportOpenBadge.textContent;
  const supportListHtml = els.saSupportList.innerHTML;
  const orgsKpiHtml = els.saOrgsKpiGrid.innerHTML;

  // Testar modal de suporte cliente
  vm.runInContext(`currentUser = { id: 2, username: "dono", role: "admin", support_email: "suporte@escalaposto.com.br" }; currentView = "schedule"; currentStationId = 7;`, ctx);
  vm.runInContext("abrirModalSuporteCliente()", ctx);
  await new Promise((r) => setTimeout(r, 15));
  sandbox.document.getElementById("clientSupportCategory").value = "setup";
  sandbox.document.getElementById("clientSupportSubject").value = "Ajuda turnos";
  sandbox.document.getElementById("clientSupportMessage").value = "Não estou conseguindo salvar os horários.";
  sandbox.document.getElementById("clientSupportPhone").value = "(11) 98888-0000";
  await vm.runInContext("enviarChamadoSuporteCliente()", ctx);

  const clientModalFallback = els.clientSupportEmailFallback.innerHTML;
  const clientHistoryHtml = els.clientSupportHistory.innerHTML;

  process.stdout.write(JSON.stringify({
    defaultTab,
    launchKpiHtml,
    launchClientsHtml,
    supportBadgeText,
    supportListHtml,
    orgsKpiHtml,
    postedSupport,
    clientModalFallback,
    clientHistoryHtml,
  }));
})();
"""
    proc = subprocess.run(
        [node_bin, "-e", harness],
        env={"APP_JS_PATH": str(APP_JS_PATH)},
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"STDOUT: {proc.stdout}\nSTDERR: {proc.stderr}"
    out = json.loads(proc.stdout)

    assert out["defaultTab"] == "launch"
    assert "Lote: 2 / 5" in _strip_html(out["launchKpiHtml"])
    assert "Posto D&#39;Avila" in out["launchClientsHtml"]
    assert "mailto:dono@davila.com.br?" in out["launchClientsHtml"]
    assert "abrirContaDoLancamento(2)" in out["launchClientsHtml"]
    assert "Parado no setup há 3d" in out["launchClientsHtml"]
    assert out["supportBadgeText"] == "1"
    assert "wa.me/5511999991111" in out["supportListHtml"]

    # Contas / Organizações exclui a conta técnica da plataforma (3 clientes, 1 pagante ativa, 1 inadimplente)
    orgs_text = re.sub(r"\s+", " ", _strip_html(out["orgsKpiHtml"]))
    assert "Total de Contas 3" in orgs_text
    assert "Pagantes Ativas 1" in orgs_text
    assert "Inadimplentes 1" in orgs_text

    # Modal de suporte cliente captura context_view e station_id, sem expor Asaas/Resend
    assert out["postedSupport"]["context_view"] == "schedule"
    assert out["postedSupport"]["station_id"] == 7
    assert "suporte@escalaposto.com.br" in out["clientModalFallback"]
    assert "Ajuda turnos" in out["clientHistoryHtml"]
    for txt in (
        _strip_html(out["launchKpiHtml"]),
        _strip_html(out["launchClientsHtml"]),
        _strip_html(out["orgsKpiHtml"]),
        _strip_html(out["clientModalFallback"]),
        _strip_html(out["clientHistoryHtml"]),
    ):
        assert "asaas" not in txt.lower()
        assert "resend" not in txt.lower()
