import importlib
import re
import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi.testclient import TestClient

import mailer
from test_api import _load_app_with_tmp_db


def _signup_org(
    client: TestClient,
    org_name: str,
    station_name: str,
    username: str,
    email: str,
    password: str = "SenhaSegura123",
    promo_code: str = "",
    accepted_terms: bool = True,
):
    return client.post(
        "/api/signup",
        json={
            "organization_name": org_name,
            "station_name": station_name,
            "station_code": "P01",
            "username": username,
            "email": email,
            "password": password,
            "promo_code": promo_code,
            "accepted_terms": accepted_terms,
        },
    )


def test_isolamento_multi_tenant_e_roles_superadmin_vs_admin(tmp_path):
    _, _, client = _load_app_with_tmp_db(tmp_path)
    mailer.clear_dev_outbox()

    # 1) Org Alfa se cadastra via /api/signup (nome do posto igual ao que Org Beta vai usar)
    r_a = _signup_org(client, "Rede Alfa", "Posto Centro", "admin_alfa", "alfa@redealfa.com.br")
    assert r_a.status_code == 200, r_a.text
    alfa_org_id = r_a.json()["organization"]["id"]
    alfa_st_id = r_a.json()["station"]["id"]
    assert r_a.json()["user"]["role"] == "admin"
    assert r_a.json()["user"]["is_superadmin"] is False
    alfa_cfg = client.get(f"/api/stations/{alfa_st_id}/config").json()
    assert alfa_cfg["shifts"] == []
    assert alfa_cfg["employees"] == []

    # Org admin NÃO acessa rotas do superadmin
    assert client.get("/api/superadmin/organizations").status_code == 403
    assert client.get("/api/superadmin/settings").status_code == 403

    # Org Alfa não pode criar 2º posto acima do limite padrão (max_stations=1)
    r_quota = client.post("/api/stations", json={"name": "Posto Extra Alfa", "code": "P02"})
    assert r_quota.status_code == 402

    # Org Alfa não pode se auto-promover a billing_status='active' enquanto org está em trial
    r_self_active = client.put(
        f"/api/stations/{alfa_st_id}/integrations",
        json={"billing_status": "active", "webhook_url": "", "emails": [], "auto_send": False},
    )
    assert r_self_active.status_code == 402

    # Cria usuário gerente na Org Alfa
    r_u_alfa = client.post(
        "/api/users",
        json={"username": "gerente_alfa", "email": "g@redealfa.com.br", "password": "Password123", "role": "gerente", "station_ids": [alfa_st_id]},
    )
    assert r_u_alfa.status_code == 200
    alfa_gerente_id = r_u_alfa.json()["id"]

    # 2) Org Beta se cadastra em nova sessão com o MESMO nome de posto ("Posto Centro")
    client.post("/api/logout")
    r_b = _signup_org(client, "Rede Beta", "Posto Centro", "admin_beta", "beta@redebeta.com.br")
    assert r_b.status_code == 200, r_b.text
    beta_org_id = r_b.json()["organization"]["id"]
    beta_st_id = r_b.json()["station"]["id"]
    assert beta_org_id != alfa_org_id
    assert beta_st_id != alfa_st_id

    # Org Beta vê APENAS o seu posto e os seus usuários
    beta_stations = client.get("/api/stations").json()
    assert [s["id"] for s in beta_stations] == [beta_st_id]
    beta_users = client.get("/api/users").json()
    assert [u["username"] for u in beta_users] == ["admin_beta"]

    # Isolamento estrito: Org Beta NÃO consegue acessar, editar, excluir nem vincular recursos da Org Alfa
    assert client.get(f"/api/stations/{alfa_st_id}/config").status_code == 403
    assert client.put(f"/api/stations/{alfa_st_id}", json={"name": "Hack", "code": "H"}).status_code == 403
    assert client.delete(f"/api/stations/{alfa_st_id}").status_code == 403
    assert client.get(f"/api/stations/{alfa_st_id}/integrations").status_code == 403
    assert client.post(
        "/api/users",
        json={"username": "infiltrador", "password": "Password123", "role": "gerente", "station_ids": [alfa_st_id]},
    ).status_code == 400
    assert client.put(f"/api/users/{alfa_gerente_id}/stations", json={"station_ids": [beta_st_id]}).status_code == 404
    assert client.post(f"/api/users/{alfa_gerente_id}/reset-password", json={"new_password": "NovaSenha999"}).status_code == 404
    assert client.delete(f"/api/users/{alfa_gerente_id}").status_code == 404

    # 3) Superadmin amplia max_stations da Org Alfa para 3 -> Org Alfa agora consegue criar 2º posto
    client.post("/api/logout")
    r_sa = client.post("/api/login", json={"username": "admin", "password": "SenhaForte123"})
    assert r_sa.status_code == 200
    assert r_sa.json()["role"] == "superadmin"

    r_up = client.put(
        f"/api/superadmin/organizations/{alfa_org_id}",
        json={"plan": "rede", "status": "active", "max_stations": 3},
    )
    assert r_up.status_code == 200
    assert r_up.json()["max_stations"] == 3
    assert r_up.json()["status"] == "active"

    client.post("/api/logout")
    assert client.post("/api/login", json={"username": "admin_alfa", "password": "SenhaSegura123"}).status_code == 200
    r_st2 = client.post("/api/stations", json={"name": "Posto Filial Alfa", "code": "P02"})
    assert r_st2.status_code == 200


def test_signup_com_parametros_globais_e_campanhas_promocionais(tmp_path):
    _, _, client = _load_app_with_tmp_db(tmp_path)
    mailer.clear_dev_outbox()

    assert client.post("/api/login", json={"username": "admin", "password": "SenhaForte123"}).status_code == 200

    # Superadmin desabilita cadastro público e ajusta trial padrão para 21 dias
    r_set = client.put(
        "/api/superadmin/settings",
        json={"default_trial_days": 21, "public_signup_enabled": False},
    )
    assert r_set.status_code == 200
    assert r_set.json()["default_trial_days"] == 21
    assert r_set.json()["public_signup_enabled"] is False

    # Cadastro público deve retornar 403 quando desabilitado
    client.post("/api/logout")
    r_blocked = _signup_org(client, "Org Bloqueada", "Posto X", "user_blk", "blk@posto.com.br")
    assert r_blocked.status_code == 403

    # Reabilita cadastro público e cria 3 cupons (válido com limite 1, expirado e inativo)
    assert client.post("/api/login", json={"username": "admin", "password": "SenhaForte123"}).status_code == 200
    assert client.put("/api/superadmin/settings", json={"public_signup_enabled": True}).status_code == 200

    future_date = (datetime.now(timezone.utc) + timedelta(days=30)).date().isoformat()
    past_date = (datetime.now(timezone.utc) - timedelta(days=2)).date().isoformat()

    c_ok = client.post(
        "/api/superadmin/campaigns",
        json={
            "code": "LANCAMENTO",
            "description": "Promo de lançamento +9 dias e 3 postos",
            "extra_trial_days": 9,
            "grant_plan": "rede",
            "grant_max_stations": 3,
            "discount_percent": 20,
            "max_uses": 1,
            "valid_until": future_date,
            "active": True,
        },
    )
    assert c_ok.status_code == 200
    c_exp = client.post(
        "/api/superadmin/campaigns",
        json={"code": "EXPIRADO", "extra_trial_days": 10, "valid_until": past_date, "active": True},
    )
    assert c_exp.status_code == 200
    c_inact = client.post(
        "/api/superadmin/campaigns",
        json={"code": "INATIVO", "extra_trial_days": 10, "active": False},
    )
    assert c_inact.status_code == 200

    client.post("/api/logout")

    # Config pública reflete os 21 dias parametrizados
    pub_cfg = client.get("/api/public/signup-config").json()
    assert pub_cfg["public_signup_enabled"] is True
    assert pub_cfg["default_trial_days"] == 21

    # Preview de cupom válido soma 21 + 9 = 30 dias
    prev = client.get("/api/public/promo/lancamento")
    assert prev.status_code == 200
    assert prev.json()["total_trial_days"] == 30
    assert prev.json()["grant_max_stations"] == 3

    # Signup sem aceite de termos -> 400
    r_no_terms = _signup_org(client, "Sem Termo", "Posto ST", "user_st", "st@posto.com.br", accepted_terms=False)
    assert r_no_terms.status_code == 400

    # Signup com cupom expirado ou inativo -> 400
    assert _signup_org(client, "Exp", "Posto E", "user_exp", "exp@posto.com.br", promo_code="EXPIRADO").status_code == 400
    assert _signup_org(client, "Ina", "Posto I", "user_ina", "ina@posto.com.br", promo_code="INATIVO").status_code == 400

    # Signup válido com cupom LANCAMENTO
    r_ok = _signup_org(client, "Rede Promo", "Posto Promo 1", "admin_promo", "promo@rede.com.br", promo_code="lancamento")
    assert r_ok.status_code == 200, r_ok.text
    body = r_ok.json()
    assert body["trial_days"] == 30
    assert body["organization"]["max_stations"] == 3
    assert body["organization"]["plan"] == "rede"
    assert body["organization"]["promo_code"] == "LANCAMENTO"
    assert body["user"]["legal_acceptance_required"] is False

    # Verifica e-mail de boas-vindas no fallback dev outbox
    outbox = mailer.get_dev_outbox()
    assert any("promo@rede.com.br" in m["to"] and "30 dias" in m["text"] for m in outbox)

    # 2º uso do cupom (max_uses=1) deve falhar com 400
    client.post("/api/logout")
    r_exhausted = _signup_org(client, "Rede Promo 2", "Posto Promo 2", "admin_promo2", "promo2@rede.com.br", promo_code="LANCAMENTO")
    assert r_exhausted.status_code == 400
    assert "limite" in r_exhausted.json()["detail"].lower()


def test_suspensao_manual_bloqueia_acesso_imediato_e_reativacao(tmp_path):
    _, _, client = _load_app_with_tmp_db(tmp_path)

    r_s = _signup_org(client, "Rede Suspensao", "Posto S1", "admin_susp", "susp@posto.com.br")
    assert r_s.status_code == 200
    org_id = r_s.json()["organization"]["id"]
    st_id = r_s.json()["station"]["id"]

    # Cria 1 frentista e link do app da equipe antes da suspensão
    shifts = [{"name": "Manhã", "start_hhmm": "05:00", "end_hhmm": "13:00", "break_minutes": 60, "min_staff": 1}]
    emps = [{"id": "F1", "name": "Carlos", "gender": "M", "fixed_shift": "Manhã", "prev_sundays_streak": 0, "prev_consecutive_days": 0, "absences": []}]
    assert client.put(f"/api/stations/{st_id}/config", json={"shifts": shifts, "employees": emps}).status_code == 200
    crew_link = client.post(f"/api/stations/{st_id}/crew/F1/link").json()
    crew_hdr = {"X-Crew-Token": crew_link["token"]}
    assert client.get("/api/crew/me", headers=crew_hdr).status_code == 200

    # Guarda cookie da sessão ativa do admin da organização suspensa
    tenant_cookies = dict(client.cookies)

    # Superadmin suspende a organização com motivo explícito
    client.post("/api/logout")
    assert client.post("/api/login", json={"username": "admin", "password": "SenhaForte123"}).status_code == 200
    # Não permite suspender a própria org da plataforma (id=1)
    assert client.post("/api/superadmin/organizations/1/suspend", json={"reason": "Teste inválido"}).status_code == 400

    r_susp = client.post(
        f"/api/superadmin/organizations/{org_id}/suspend",
        json={"reason": "Inadimplência fatura #991"},
    )
    assert r_susp.status_code == 200
    assert r_susp.json()["status"] == "suspended"
    assert r_susp.json()["suspended_reason"] == "Inadimplência fatura #991"

    # Sessão já autenticada do tenant é bloqueada IMEDIATAMENTE em endpoints operacionais
    client.post("/api/logout")
    client.cookies.update(tenant_cookies)
    r_me = client.get("/api/me")
    assert r_me.status_code == 200
    assert r_me.json()["organization"]["status"] == "suspended"

    r_ops = client.get("/api/stations")
    assert r_ops.status_code == 403
    assert "Inadimplência fatura #991" in r_ops.json()["detail"]
    assert client.get(f"/api/stations/{st_id}/config").status_code == 403

    # App da equipe também bloqueado durante suspensão
    assert client.get("/api/crew/me", headers=crew_hdr).status_code == 403

    # Novo login também é bloqueado com mensagem clara
    client.cookies.clear()
    r_login_blk = client.post("/api/login", json={"username": "admin_susp", "password": "SenhaSegura123"})
    assert r_login_blk.status_code == 403
    assert "Inadimplência fatura #991" in r_login_blk.json()["detail"]

    # Superadmin reativa organização com +10 dias de trial
    assert client.post("/api/login", json={"username": "admin", "password": "SenhaForte123"}).status_code == 200
    r_react = client.post(
        f"/api/superadmin/organizations/{org_id}/reactivate",
        json={"status": "trial", "extend_trial_days": 10},
    )
    assert r_react.status_code == 200
    assert r_react.json()["status"] == "trial"
    assert r_react.json()["suspended_reason"] == ""

    # Tenant volta a logar e operar normalmente
    client.post("/api/logout")
    assert client.post("/api/login", json={"username": "admin_susp", "password": "SenhaSegura123"}).status_code == 200
    assert client.get("/api/stations").status_code == 200
    assert client.get("/api/crew/me", headers=crew_hdr).status_code == 200


def test_aceite_obrigatorio_marco_legal_e_mudanca_de_versao(tmp_path):
    _, _, client = _load_app_with_tmp_db(tmp_path)

    # Verifica conteúdo obrigatório do Marco Legal em português
    terms = client.get("/api/legal/terms").json()
    full = terms["full_text"]
    assert "CLT" in full
    assert "141/2026" in full
    assert "MTE" in full
    assert "59-A" in full
    assert "12x36" in full
    assert "apoio" in full.lower()
    assert "empregador" in full.lower()
    assert "contador" in full.lower()
    assert "CCT" in full

    # Org se cadastra e cria um gerente (ainda sem aceite próprio)
    r_s = _signup_org(client, "Rede Legal", "Posto Legal 1", "admin_legal", "legal@posto.com.br")
    assert r_s.status_code == 200
    st_id = r_s.json()["station"]["id"]
    assert client.post(
        "/api/users",
        json={"username": "gerente_legal", "password": "Password123", "role": "gerente", "station_ids": [st_id]},
    ).status_code == 200

    # Gerente faz primeiro login -> bloqueado com 428 até aceitar termos
    client.post("/api/logout")
    assert client.post("/api/login", json={"username": "gerente_legal", "password": "Password123"}).status_code == 200
    me_before = client.get("/api/me").json()
    assert me_before["legal_acceptance_required"] is True
    assert client.get("/api/stations").status_code == 428
    assert client.get(f"/api/stations/{st_id}/config").status_code == 428

    # Recusa aceite=False (400) e versão errada (409)
    assert client.post("/api/legal/accept", json={"accepted": False}).status_code == 400
    assert client.post("/api/legal/accept", json={"accepted": True, "terms_version": "1999.0"}).status_code == 409

    # Aceite válido libera acesso imediatamente e registra trilha auditável
    r_acc = client.post(
        "/api/legal/accept",
        json={"accepted": True, "terms_version": terms["terms_version"]},
        headers={"User-Agent": "TestBrowser/2.0"},
    )
    assert r_acc.status_code == 200
    assert client.get("/api/me").json()["legal_acceptance_required"] is False
    assert client.get("/api/stations").status_code == 200

    # Superadmin atualiza a versão vigente dos termos para 2026.3
    client.post("/api/logout")
    assert client.post("/api/login", json={"username": "admin", "password": "SenhaForte123"}).status_code == 200
    assert client.put("/api/superadmin/settings", json={"active_terms_version": "2026.3"}).status_code == 200
    # Superadmin continua operando normalmente sem se auto-bloquear
    assert client.get("/api/stations").status_code == 200

    # Auditoria lista aceites da versão anterior com IP e User-Agent
    logs = client.get("/api/superadmin/legal-acceptances").json()
    ger_log = next(l for l in logs if l["username"] == "gerente_legal")
    assert ger_log["terms_version"] == terms["terms_version"]
    assert ger_log["user_agent"] == "TestBrowser/2.0"
    assert ger_log["ip_address"] != ""

    # Gerente agora é novamente bloqueado (428) até aceitar a nova versão 2026.3
    client.post("/api/logout")
    assert client.post("/api/login", json={"username": "gerente_legal", "password": "Password123"}).status_code == 200
    assert client.get("/api/me").json()["legal_acceptance_required"] is True
    assert client.get("/api/stations").status_code == 428
    assert client.post("/api/legal/accept", json={"accepted": True, "terms_version": "2026.3"}).status_code == 200
    assert client.get("/api/stations").status_code == 200


def test_recuperacao_senha_token_expiravel_e_mailer(tmp_path):
    database, _, client = _load_app_with_tmp_db(tmp_path)
    mailer.clear_dev_outbox()

    r_s = _signup_org(client, "Rede Reset", "Posto Reset", "admin_reset", "reset@posto.com.br", password="SenhaAntiga123")
    assert r_s.status_code == 200
    client.post("/api/logout")

    # Login via e-mail também funciona
    assert client.post("/api/login", json={"username": "reset@posto.com.br", "password": "SenhaAntiga123"}).status_code == 200
    client.post("/api/logout")

    # Anti-enumeração: e-mail inexistente retorna 200 genérico sem disparar e-mail
    mailer.clear_dev_outbox()
    r_unknown = client.post("/api/auth/forgot-password", json={"identifier": "naoexiste@posto.com.br"})
    assert r_unknown.status_code == 200
    assert mailer.get_dev_outbox() == []

    # Solicitação válida envia e-mail com token e grava APENAS hash no banco
    r_fp = client.post("/api/auth/forgot-password", json={"identifier": "reset@posto.com.br"})
    assert r_fp.status_code == 200
    outbox = mailer.get_dev_outbox()
    assert len(outbox) == 1
    m = re.search(r"Token de recuperação:\s*(\S+)", outbox[0]["text"])
    assert m is not None
    raw_token = m.group(1)

    with database.get_conn() as conn:
        tok_row = conn.execute("SELECT token_hash, used_at FROM password_reset_tokens ORDER BY id DESC LIMIT 1").fetchone()
    assert tok_row is not None
    assert tok_row["token_hash"] != raw_token
    assert len(tok_row["token_hash"]) == 64

    # Token inválido falha (400)
    assert client.post("/api/auth/reset-password", json={"token": "token_invalido_1234567890", "new_password": "NovaSenha123"}).status_code == 400

    # Token válido redefine a senha e não pode ser reutilizado
    r_rp = client.post("/api/auth/reset-password", json={"token": raw_token, "new_password": "NovaSenhaSuper456"})
    assert r_rp.status_code == 200
    assert client.post("/api/auth/reset-password", json={"token": raw_token, "new_password": "OutraSenha789"}).status_code == 400

    # Senha antiga falha, nova senha entra
    assert client.post("/api/login", json={"username": "admin_reset", "password": "SenhaAntiga123"}).status_code == 401
    assert client.post("/api/login", json={"username": "admin_reset", "password": "NovaSenhaSuper456"}).status_code == 200
    client.post("/api/logout")

    # Testa expiração do token
    mailer.clear_dev_outbox()
    assert client.post("/api/auth/forgot-password", json={"identifier": "admin_reset"}).status_code == 200
    m2 = re.search(r"Token de recuperação:\s*(\S+)", mailer.get_dev_outbox()[0]["text"])
    expired_token = m2.group(1)
    past_iso = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()
    with database.get_conn() as conn:
        conn.execute("UPDATE password_reset_tokens SET expires_at = ? WHERE used_at IS NULL", (past_iso,))
    r_exp = client.post("/api/auth/reset-password", json={"token": expired_token, "new_password": "NaoDeveFuncionar1"})
    assert r_exp.status_code == 400
    assert "expirado" in r_exp.json()["detail"].lower()


def test_migracao_sqlite_com_check_constraint_promove_superadmin(tmp_path):
    """Garante migração segura de bancos em produção com CHECK(role IN ('admin', 'gerente', 'usuario'))."""
    db_file = tmp_path / "escala.db"
    conn = sqlite3.connect(db_file)
    conn.executescript(
        """
        CREATE TABLE stations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL UNIQUE,
            code TEXT DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE TABLE users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT NOT NULL UNIQUE,
            password_hash TEXT NOT NULL,
            role TEXT NOT NULL CHECK(role IN ('admin', 'gerente', 'usuario')),
            station_id INTEGER REFERENCES stations(id) ON DELETE SET NULL,
            must_change_password INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL
        );
        INSERT INTO stations (name, code, created_at) VALUES ('Posto Producao', 'PP', '2026-06-01T00:00:00Z');
        """
    )
    import database as db_mod

    conn.execute(
        "INSERT INTO users (username, password_hash, role, station_id, must_change_password, created_at) VALUES (?, ?, 'admin', NULL, 0, '2026-06-01T00:00:00Z')",
        ("admin", db_mod.hash_password("ProdPass123")),
    )
    conn.commit()
    conn.close()

    database, _, client = _load_app_with_tmp_db(tmp_path)
    r_login = client.post("/api/login", json={"username": "admin", "password": "ProdPass123"})
    assert r_login.status_code == 200
    assert r_login.json()["role"] == "superadmin"
    assert r_login.json()["organization"]["name"] == "Organização Principal"

    with database.get_conn() as c2:
        st = c2.execute("SELECT organization_id FROM stations WHERE name = 'Posto Producao'").fetchone()
    assert st["organization_id"] == r_login.json()["organization_id"]


def test_camada_postgresql_traducao_sql_e_wrapper():
    import database

    assert database.is_postgres_url("postgres://user:pass@host:5432/db") is True
    assert database.is_postgres_url("postgresql://user:pass@host:5432/db") is True
    assert database.is_postgres_url("") is False
    assert database._normalize_postgres_url("postgres://u:p@h/db") == "postgresql://u:p@h/db"

    # Placeholders '?' fora de strings viram '%s'; '?' dentro de literal é preservado; '%' vira '%%'
    sql_ph = database._translate_placeholders("SELECT * FROM users WHERE note = 'ok?' AND name LIKE '%a%' AND id = ?")
    assert sql_ph == "SELECT * FROM users WHERE note = 'ok?' AND name LIKE '%a%' AND id = %s"

    # DDL + INSERT OR IGNORE + RETURNING id
    ddl_pg, ret_ddl = database._translate_sql_for_postgres(
        "CREATE TABLE organizations (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL)"
    )
    assert "SERIAL PRIMARY KEY" in ddl_pg
    assert ret_ddl is False

    ins_org, ret_org = database._translate_sql_for_postgres(
        "INSERT INTO organizations (name) VALUES (?)"
    )
    assert ins_org == "INSERT INTO organizations (name) VALUES (%s) RETURNING id"
    assert ret_org is True

    ins_ign, ret_ign = database._translate_sql_for_postgres(
        "INSERT OR IGNORE INTO app_settings (key, value) VALUES (?, ?)"
    )
    assert ins_ign == "INSERT INTO app_settings (key, value) VALUES (%s, %s) ON CONFLICT DO NOTHING"
    assert ret_ign is False

    ins_us, ret_us = database._translate_sql_for_postgres(
        "INSERT INTO user_stations (user_id, station_id) VALUES (?, ?)"
    )
    assert "RETURNING" not in ins_us
    assert ret_us is False

    # Testa _PostgresConnectionWrapper com conexão fake (sem precisar de servidor Postgres vivo)
    executed: list[tuple[str, object]] = []

    class FakeCursor:
        def __init__(self):
            self.rowcount = 1
            self._rows = [{"id": 42, "column_name": "organization_id"}]

        def execute(self, sql, params=None):
            executed.append((sql, params))

        def executemany(self, sql, seq):
            executed.append((sql, list(seq)))

        def fetchone(self):
            return self._rows[0]

        def fetchall(self):
            return self._rows

        def close(self):
            pass

    class FakeConn:
        def __init__(self):
            self.committed = False
            self.rolled_back = False
            self.closed = False

        def cursor(self, cursor_factory=None):
            return FakeCursor()

        def commit(self):
            self.committed = True

        def rollback(self):
            self.rolled_back = True

        def close(self):
            self.closed = True

    fake = FakeConn()
    with database._PostgresConnectionWrapper(fake) as pg_conn:
        cur = pg_conn.execute("INSERT INTO organizations (name) VALUES (?)", ("Org PG",))
        assert cur.lastrowid == 42
        pg_conn.executemany("INSERT INTO shifts (station_id, name) VALUES (?, ?)", [(1, "Manhã"), (1, "Tarde")])
        cols = database.get_table_columns(pg_conn, "stations")
        assert "organization_id" in cols

    assert fake.committed is True
    assert fake.closed is True
    assert any("RETURNING id" in s for s, _ in executed)
    assert any("information_schema.columns" in s for s, _ in executed)


def test_superadmin_isento_do_limite_de_postos_enquanto_admin_cliente_continua_bloqueado(tmp_path):
    """Superadmin cria múltiplos postos mesmo com max_stations=1/trial; admin de cliente continua sujeito ao limite."""
    _, _, client = _load_app_with_tmp_db(tmp_path)

    # 1) Login como superadmin da plataforma ('admin')
    r_sa = client.post("/api/login", json={"username": "admin", "password": "SenhaForte123"})
    assert r_sa.status_code == 200
    assert r_sa.json()["role"] == "superadmin"
    assert r_sa.json()["is_superadmin"] is True
    assert r_sa.json()["station_limit_exempt"] is True

    # Reduz deliberadamente a própria org do superadmin para plano trial com max_stations=1
    sa_org_id = r_sa.json()["organization_id"]
    r_downgrade = client.put(
        f"/api/superadmin/organizations/{sa_org_id}",
        json={"plan": "trial", "status": "trial", "max_stations": 1},
    )
    assert r_downgrade.status_code == 200
    assert r_downgrade.json()["max_stations"] == 1

    # /api/me e /api/billing/status confirmam isenção e não exibem CTA falso de assinatura para superadmin
    me_sa = client.get("/api/me").json()
    assert me_sa["station_limit_exempt"] is True
    bs_sa = client.get("/api/billing/status").json()
    assert bs_sa["is_superadmin"] is True
    assert bs_sa["station_limit_exempt"] is True
    assert bs_sa["show_subscribe_cta"] is False
    assert bs_sa["show_migrate_from_complimentary_cta"] is False

    # Superadmin consegue criar 2º, 3º e 4º postos além do max_stations=1 do plano
    for idx in (2, 3, 4):
        r_new = client.post("/api/stations", json={"name": f"Posto Superadmin {idx}", "code": f"SA{idx}"})
        assert r_new.status_code == 200, r_new.text

    sa_stations = client.get("/api/stations").json()
    assert len(sa_stations) == 4

    # Superadmin também consegue ativar integrações no novo posto mesmo com a org em trial
    new_st_id = sa_stations[-1]["id"]
    r_int = client.put(
        f"/api/stations/{new_st_id}/integrations",
        json={"billing_status": "active", "webhook_url": "", "emails": [], "auto_send": False},
    )
    assert r_int.status_code == 200
    assert r_int.json()["is_paid"] is True

    # 2) Cliente cadastrado via /api/signup (role='admin', max_stations=1) continua bloqueado no limite
    client.post("/api/logout")
    r_cli = _signup_org(client, "Rede Cliente Limite", "Posto Matriz Cliente", "admin_cliente", "cli@posto.com.br")
    assert r_cli.status_code == 200, r_cli.text
    cli_org_id = r_cli.json()["organization"]["id"]
    cli_st_id = r_cli.json()["station"]["id"]
    assert r_cli.json()["user"]["role"] == "admin"
    assert r_cli.json()["user"]["is_superadmin"] is False
    assert r_cli.json()["user"]["station_limit_exempt"] is False

    bs_cli = client.get("/api/billing/status").json()
    assert bs_cli["is_superadmin"] is False
    assert bs_cli["station_limit_exempt"] is False
    assert bs_cli["show_subscribe_cta"] is True

    # 2º posto do cliente com max_stations=1 -> bloqueado com HTTP 402
    r_cli_blk = client.post("/api/stations", json={"name": "Posto Extra Bloqueado", "code": "P02"})
    assert r_cli_blk.status_code == 402
    assert "limite do plano atingido" in r_cli_blk.json()["detail"].lower()

    # Gerente continua bloqueado com HTTP 403
    assert client.post(
        "/api/users",
        json={"username": "gerente_cli", "password": "Password123", "role": "gerente", "station_ids": [cli_st_id]},
    ).status_code == 200
    client.post("/api/logout")
    assert client.post("/api/login", json={"username": "gerente_cli", "password": "Password123"}).status_code == 200
    assert client.post("/api/legal/accept", json={"accepted": True}).status_code == 200
    assert client.post("/api/stations", json={"name": "Posto Gerente", "code": "PG"}).status_code == 403

    # Ao ampliar limite do cliente para 2, consegue criar o 2º posto e volta a bloquear no 3º
    client.post("/api/logout")
    assert client.post("/api/login", json={"username": "admin", "password": "SenhaForte123"}).status_code == 200
    assert client.put(
        f"/api/superadmin/organizations/{cli_org_id}",
        json={"plan": "rede", "status": "active", "max_stations": 2},
    ).status_code == 200

    client.post("/api/logout")
    assert client.post("/api/login", json={"username": "admin_cliente", "password": "SenhaSegura123"}).status_code == 200
    assert client.post("/api/stations", json={"name": "Posto Filial 2", "code": "P02"}).status_code == 200
    r_cli_blk3 = client.post("/api/stations", json={"name": "Posto Filial 3", "code": "P03"})
    assert r_cli_blk3.status_code == 402


def test_frontend_isencao_limite_postos_superadmin_vs_admin_cliente():
    """Garante que a UI não exibe falso limite/bloqueio de plano para superadmin e preserva cota para admin cliente."""
    import json
    import shutil
    import subprocess
    import pytest

    node_bin = shutil.which("node")
    if not node_bin:
        pytest.skip("node não disponível no ambiente")

    app_js = Path(__file__).resolve().parent.parent / "static" / "app.js"
    harness = r"""
const fs = require("fs");
const vm = require("vm");

function makeClassList(initial = []) {
  const set = new Set(initial);
  return {
    add(...c) { c.forEach((x) => set.add(x)); },
    remove(...c) { c.forEach((x) => set.delete(x)); },
    toggle(c, force) {
      if (force === undefined) { if (set.has(c)) { set.delete(c); return false; } set.add(c); return true; }
      if (force) set.add(c); else set.delete(c);
      return !!force;
    },
    contains(c) { return set.has(c); },
  };
}
const elements = {};
function makeEl(id) {
  return {
    id, innerHTML: "", textContent: "", value: "", checked: false, disabled: false,
    className: "", classList: makeClassList(), dataset: {},
    setAttribute() {}, getAttribute() { return null; },
    querySelectorAll() { return []; }, addEventListener() {},
  };
}
const doc = {
  documentElement: { classList: makeClassList() },
  getElementById(id) { if (!elements[id]) elements[id] = makeEl(id); return elements[id]; },
  addEventListener() {},
};
const sandbox = {
  console, document: doc,
  window: { innerWidth: 1440, innerHeight: 900, location: { origin: "https://escalaposto.com.br" }, addEventListener() {} },
  location: { hash: "", search: "", pathname: "/app", reload() {} },
  localStorage: { getItem() { return null; }, setItem() {}, removeItem() {} },
  URLSearchParams,
  fetch: async () => ({ ok: false, status: 401, json: async () => ({}) }),
  setTimeout, clearTimeout, setInterval: () => 1, clearInterval() {},
  Date, Math, JSON, Map, Set, Array, Object, Number, String, Boolean, RegExp, Promise,
  encodeURIComponent, decodeURIComponent,
};
sandbox.globalThis = sandbox;
const ctx = vm.createContext(sandbox);
vm.runInContext(fs.readFileSync(process.env.APP_JS_PATH, "utf8"), ctx, { filename: "static/app.js" });

const plans = [
  { id: "posto_unico", name: "Posto Único", max_stations: 1, monthly_price: 149, yearly_monthly_equivalent: 119, yearly_price: 1428, features: [] },
  { id: "rede", name: "Rede (até 5 postos)", max_stations: 5, monthly_price: 499, yearly_monthly_equivalent: 399, yearly_price: 4788, popular: true, features: [] }
];

const res = vm.runInContext(`
  // 1) Superadmin com org em trial e max_stations=1 (já com 3 postos)
  currentUser = {
    id: 1, username: "admin", role: "superadmin", is_superadmin: true, station_limit_exempt: true,
    organization: { id: 1, name: "Organização Principal", plan: "trial", status: "trial", max_stations: 1, billing_mode: "trial" }
  };
  stations = [
    { id: 1, name: "Posto 1", code: "P1", billing_status: "trial" },
    { id: 2, name: "Posto 2", code: "P2", billing_status: "trial" },
    { id: 3, name: "Posto 3", code: "P3", billing_status: "trial" }
  ];
  renderSidebarOrgCard();
  const saSidebarMeta = document.getElementById("sidebarOrgMeta").innerHTML;
  const saSidebarBtn = document.getElementById("btnSidebarBilling").textContent;

  billingStatusCache = {
    organization: currentUser.organization,
    billing_mode: "trial",
    billing_label: "Trial",
    can_manage_billing: true,
    is_superadmin: true,
    station_limit_exempt: true,
    show_subscribe_cta: false,
    show_migrate_from_complimentary_cta: false,
    complimentary: { active: false, effective: false, expired: false },
    asaas: { configured: true, env: "sandbox", emit_nfse: false, invoice_url: "" },
    plans: ${JSON.stringify(plans)},
    station_count: 3,
    stations
  };
  _syncStationsBillingFromStatus(billingStatusCache);
  const saQuotaBadge = document.getElementById("adminStationQuotaBadge").textContent;
  renderBillingPanel("adminBillingBody");
  const saBillingHtml = document.getElementById("adminBillingBody").innerHTML;

  // 2) Admin de organização cliente com trial e max_stations=1 (com 1 posto)
  currentUser = {
    id: 2, username: "admin_cliente", role: "admin", is_superadmin: false, station_limit_exempt: false,
    organization: { id: 2, name: "Posto Cliente", plan: "trial", status: "trial", max_stations: 1, billing_mode: "trial" }
  };
  stations = [{ id: 10, name: "Posto Matriz", code: "PM", billing_status: "trial" }];
  renderSidebarOrgCard();
  const cliSidebarMeta = document.getElementById("sidebarOrgMeta").innerHTML;
  const cliSidebarBtn = document.getElementById("btnSidebarBilling").textContent;

  billingStatusCache = {
    organization: currentUser.organization,
    billing_mode: "trial",
    billing_label: "Trial",
    can_manage_billing: true,
    is_superadmin: false,
    station_limit_exempt: false,
    show_subscribe_cta: true,
    show_migrate_from_complimentary_cta: false,
    complimentary: { active: false, effective: false, expired: false },
    asaas: { configured: true, env: "sandbox", emit_nfse: false, invoice_url: "" },
    plans: ${JSON.stringify(plans)},
    station_count: 1,
    stations
  };
  _syncStationsBillingFromStatus(billingStatusCache);
  const cliQuotaBadge = document.getElementById("adminStationQuotaBadge").textContent;
  renderBillingPanel("adminBillingBody");
  const cliBillingHtml = document.getElementById("adminBillingBody").innerHTML;

  ({ saSidebarMeta, saSidebarBtn, saQuotaBadge, saBillingHtml, cliSidebarMeta, cliSidebarBtn, cliQuotaBadge, cliBillingHtml });
`, ctx);

process.stdout.write(JSON.stringify(res));
"""
    proc = subprocess.run(
        [node_bin, "-e", harness],
        env={"APP_JS_PATH": str(app_js)},
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"STDOUT: {proc.stdout}\nSTDERR: {proc.stderr}"
    out = json.loads(proc.stdout)

    # Superadmin: sem falso limite de plano nem CTA de assinatura
    assert "ilimitados (Superadmin)" in out["saSidebarMeta"]
    assert "até 1 posto" not in out["saSidebarMeta"]
    assert out["saSidebarBtn"] == "Plano & Assinatura"
    assert out["saQuotaBadge"] == "3 posto(s) • ilimitado (Superadmin)"
    assert 'data-superadmin-exempt-banner="true"' in out["saBillingHtml"]
    assert "Assinar Posto Único" not in out["saBillingHtml"]
    assert "Requer até 1 posto" not in out["saBillingHtml"]

    # Admin cliente: limite e CTA de plano 100% preservados
    assert "até 1 posto(s)" in out["cliSidebarMeta"]
    assert out["cliSidebarBtn"] == "Assinar Plano"
    assert out["cliQuotaBadge"] == "1 / 1 posto(s)"
    assert 'data-superadmin-exempt-banner="true"' not in out["cliBillingHtml"]
    assert "Assinar Posto Único" in out["cliBillingHtml"]

