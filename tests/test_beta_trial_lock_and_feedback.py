"""Testes completos de trava de vencimento (trial/cortesia), prazo dinâmico na Landing Page e Feedback do Beta."""

from datetime import datetime, timedelta, timezone
import importlib
import json
import re
import shutil
import sqlite3
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import mailer

REPO_ROOT = Path(__file__).resolve().parent.parent
APP_JS_PATH = REPO_ROOT / "static" / "app.js"
LANDING_JS_PATH = REPO_ROOT / "static" / "landing.js"
LANDING_HTML_PATH = REPO_ROOT / "static" / "landing.html"
INDEX_HTML_PATH = REPO_ROOT / "static" / "index.html"


def _load_app(tmp_path, monkeypatch, *, default_trial_days_env=None):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("ADMIN_INITIAL_PASSWORD", "AdminBetaLock123!")
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("SIGNUP_ORG_LIMIT", raising=False)
    if default_trial_days_env is not None:
        monkeypatch.setenv("DEFAULT_TRIAL_DAYS", str(default_trial_days_env))
    else:
        monkeypatch.delenv("DEFAULT_TRIAL_DAYS", raising=False)

    import database
    import main

    importlib.reload(database)
    importlib.reload(main)
    mailer.clear_dev_outbox()
    return database, main, TestClient(main.app)


def _login(client: TestClient, username: str, password: str):
    r = client.post("/api/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return r


def _signup_client(client: TestClient, idx: int, *, email: str | None = None):
    user_email = f"gestor.beta{idx}@posto.com.br" if email is None else email
    r = client.post(
        "/api/signup",
        json={
            "organization_name": f"Rede Beta {idx}",
            "station_name": f"Posto Beta {idx}",
            "station_code": f"PB{idx:02d}",
            "username": f"gestor_beta_{idx}",
            "email": user_email,
            "password": "SenhaSegura123",
            "accepted_terms": True,
        },
    )
    assert r.status_code == 200, r.text
    return r.json()


def _minimal_generate_payload(start_date: str = "2026-12-21", num_days: int = 30):
    return {
        "start_date": start_date,
        "num_days": num_days,
        "holidays": [],
        "shifts": [
            {
                "name": "Manhã",
                "start_hhmm": "05:00",
                "end_hhmm": "13:00",
                "break_minutes": 60,
                "min_staff": 1,
            },
        ],
        "employees": [
            {"id": "e1", "name": "Carlos Silva", "gender": "M", "fixed_shift": "Manhã", "prev_sundays_streak": 0, "prev_consecutive_days": 0, "absences": []},
            {"id": "e2", "name": "Ana Souza", "gender": "F", "fixed_shift": "Manhã", "prev_sundays_streak": 0, "prev_consecutive_days": 0, "absences": []},
        ],
        "save_to_history": True,
    }


def _strip_html(html: str) -> str:
    return re.sub(r"<[^>]+>", " ", html or "")


def _assert_no_provider_names(text: str):
    low = (text or "").lower()
    assert "asaas" not in low, f"Texto voltado ao cliente vazou 'asaas': {text}"
    assert "resend" not in low, f"Texto voltado ao cliente vazou 'resend': {text}"


# =============================================================================
# 1. BANCO DE DADOS: SCHEMA, IDEMPOTÊNCIA E COMPATIBILIDADE POSTGRESQL
# =============================================================================


def test_db_beta_feedback_schema_idempotencia_e_postgres(tmp_path, monkeypatch):
    database, _, _ = _load_app(tmp_path, monkeypatch)

    # init_db() é idempotente
    database.init_db()
    database.init_db()

    with database.get_conn() as conn:
        org_cols = database.get_table_columns(conn, "organizations")
        assert "feedback_email_sent_at" in org_cols

        fb_cols = database.get_table_columns(conn, "beta_feedback")
        expected = {
            "id",
            "organization_id",
            "station_id",
            "user_id",
            "respondent_name",
            "respondent_email",
            "rating",
            "would_subscribe",
            "best_part",
            "improvement_or_blocker",
            "trigger_context",
            "admin_notes",
            "created_at",
        }
        assert expected.issubset(fb_cols)

        idx_names = {
            r["name"]
            for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='index' AND tbl_name='beta_feedback'"
            ).fetchall()
        }
        assert "idx_beta_feedback_org" in idx_names
        assert "idx_beta_feedback_created" in idx_names

        # CHECK constraint bloqueia rating inválido
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                """
                INSERT INTO beta_feedback (rating, would_subscribe, trigger_context, created_at)
                VALUES (6, 'sim', 'manual', '2026-12-17T00:00:00+00:00')
                """
            )

        # CHECK constraint bloqueia would_subscribe inválido
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                """
                INSERT INTO beta_feedback (rating, would_subscribe, trigger_context, created_at)
                VALUES (5, 'com_certeza', 'manual', '2026-12-17T00:00:00+00:00')
                """
            )

        # CHECK constraint bloqueia trigger_context inválido
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                """
                INSERT INTO beta_feedback (rating, would_subscribe, trigger_context, created_at)
                VALUES (4, 'talvez', 'origem_invalida', '2026-12-17T00:00:00+00:00')
                """
            )

    # Tradutor SQLite -> PostgreSQL
    assert "beta_feedback" in database._PG_ID_TABLES
    pg_insert, wants_id = database._translate_sql_for_postgres(
        "INSERT INTO beta_feedback (organization_id, rating, created_at) VALUES (?, ?, ?)"
    )
    assert wants_id is True
    assert "RETURNING id" in pg_insert
    assert "%s" in pg_insert

    pg_ddl, _ = database._translate_sql_for_postgres(
        """
        CREATE TABLE IF NOT EXISTS beta_feedback (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            organization_id INTEGER REFERENCES organizations(id) ON DELETE SET NULL,
            rating INTEGER NOT NULL CHECK(rating BETWEEN 1 AND 5)
        )
        """
    )
    assert "SERIAL PRIMARY KEY" in pg_ddl
    assert "ON DELETE SET NULL" in pg_ddl


# =============================================================================
# 2. TRAVA REAL DE VENCIMENTO (TRIAL E CORTESIA) + EXCEÇÕES + DESBLOQUEIO
# =============================================================================


def test_trava_402_trial_expirado_preserva_leitura_billing_suporte_feedback_e_equipe(tmp_path, monkeypatch):
    database, _, client = _load_app(tmp_path, monkeypatch)

    signup_data = _signup_client(client, 1)
    org_id = signup_data["organization"]["id"]
    station_id = client.get("/api/stations").json()[0]["id"]

    # Durante trial vigente: billing_expired_lock é False e gera + publica normalmente
    me_active = client.get("/api/me").json()
    assert me_active["billing_expired_lock"] is False
    assert me_active["trial_days_remaining"] >= 13
    assert me_active["complimentary_days_remaining"] is None
    assert me_active["beta_feedback_submitted"] is False

    gen_res = client.post(f"/api/stations/{station_id}/generate", json=_minimal_generate_payload())
    assert gen_res.status_code == 200, gen_res.text
    sched = gen_res.json()
    sched_id = sched["schedule_id"]
    days_payload = [{"date": d["date"], "assignments": dict(d["assignments"])} for d in sched["days"]]

    # Publica para criar link /equipe e testar preservação do App da Equipe após vencer
    pub_res = client.post(f"/api/schedules/{sched_id}/publish")
    assert pub_res.status_code == 200, pub_res.text

    link_res = client.post(f"/api/stations/{station_id}/crew/e1/link")
    assert link_res.status_code == 200, link_res.text
    crew_token = link_res.json()["token"]

    # Expirar trial no banco (ontem)
    expired_iso = (datetime.now(timezone.utc) - timedelta(days=2)).isoformat()
    with database.get_conn() as conn:
        conn.execute("UPDATE organizations SET trial_ends_at = ? WHERE id = ?", (expired_iso, org_id))

    # Verificar campos aditivos em /api/me, /api/login e /api/billing/status
    me_exp = client.get("/api/me").json()
    assert me_exp["billing_expired_lock"] is True
    assert me_exp["trial_days_remaining"] == 0
    assert me_exp["beta_feedback_submitted"] is False

    login_exp = _login(client, "gestor_beta_1", "SenhaSegura123").json()
    assert login_exp["billing_expired_lock"] is True
    assert login_exp["trial_days_remaining"] == 0
    assert login_exp["beta_feedback_submitted"] is False

    bs_exp = client.get("/api/billing/status")
    assert bs_exp.status_code == 200, bs_exp.text
    bs_data = bs_exp.json()
    assert bs_data["billing_expired_lock"] is True
    assert bs_data["trial_days_remaining"] == 0
    assert bs_data["beta_feedback_submitted"] is False

    # TODOS os endpoints operacionais de escrita / geração / reparo / exportação retornam HTTP 402
    blocked_calls = [
        ("POST", f"/api/stations/{station_id}/generate", _minimal_generate_payload()),
        ("PUT", f"/api/schedules/{sched_id}", {"days": days_payload}),
        ("POST", f"/api/schedules/{sched_id}/publish", None),
        ("POST", f"/api/schedules/{sched_id}/reopen", None),
        (
            "POST",
            f"/api/schedules/{sched_id}/coverage-candidates",
            {"days": days_payload, "date": days_payload[0]["date"], "shift": "Manhã"},
        ),
        (
            "POST",
            f"/api/schedules/{sched_id}/repair/plan",
            {"days": days_payload, "cutoff_date": days_payload[0]["date"], "mode": "auto"},
        ),
        (
            "POST",
            f"/api/schedules/{sched_id}/retify",
            {
                "days": days_payload,
                "cutoff_date": days_payload[0]["date"],
                "reason": "Troca por atestado médico",
                "source": "manual",
            },
        ),
        ("GET", f"/api/schedules/{sched_id}/export.json", None),
        ("GET", f"/api/schedules/{sched_id}/export-payroll.csv", None),
        ("GET", f"/api/schedules/{sched_id}/export-rep.csv", None),
    ]
    for method, url, body in blocked_calls:
        r = client.request(method, url, json=body) if body is not None else client.request(method, url)
        assert r.status_code == 402, f"Esperava 402 em {method} {url}, veio {r.status_code}: {r.text}"
        detail = r.json().get("detail", "")
        assert "teste" in detail.lower() or "assinatura" in detail.lower()
        _assert_no_provider_names(detail)

    # Leitura / histórico continuam liberados
    assert client.get("/api/stations").status_code == 200
    assert client.get(f"/api/stations/{station_id}/config").status_code == 200
    assert client.get(f"/api/schedules/{sched_id}").status_code == 200

    # Suporte continua liberado
    assert client.get("/api/support/requests/mine").status_code == 200
    sup_post = client.post(
        "/api/support/requests",
        json={"category": "cobranca", "subject": "Dúvida assinatura", "message": "Quero efetivar o plano."},
    )
    assert sup_post.status_code == 201, sup_post.text

    # Feedback continua liberado mesmo com conta expirada
    fb_post = client.post(
        "/api/beta-feedback",
        json={
            "rating": 5,
            "would_subscribe": "sim",
            "best_part": "Gerou a escala 5x2 rapidinho.",
            "improvement_or_blocker": "Nada bloqueou.",
            "trigger_context": "trial_expired",
            "station_id": station_id,
        },
    )
    assert fb_post.status_code == 201, fb_post.text
    assert client.get("/api/beta-feedback/mine").status_code == 200

    # App da Equipe (/equipe) continua acessível com o token da equipe
    crew_client = TestClient(client.app)
    assert crew_client.get("/equipe").status_code == 200
    crew_me = crew_client.get("/api/crew/me", headers={"X-Crew-Token": crew_token})
    assert crew_me.status_code == 200, crew_me.text
    assert len(crew_me.json()["schedules"]) >= 1


def test_trava_402_cortesia_expirada_e_desbloqueio_imediato_ao_ativar(tmp_path, monkeypatch):
    database, _, client = _load_app(tmp_path, monkeypatch)

    signup_data = _signup_client(client, 2)
    org_id = signup_data["organization"]["id"]
    station_id = client.get("/api/stations").json()[0]["id"]

    gen_ok = client.post(f"/api/stations/{station_id}/generate", json=_minimal_generate_payload())
    assert gen_ok.status_code == 200
    sched_id = gen_ok.json()["schedule_id"]

    # Simular cortesia beta vencida ontem (sem assinatura paga ativa)
    past_iso = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
    with database.get_conn() as conn:
        conn.execute(
            """
            UPDATE organizations
            SET status = 'active',
                plan = 'posto_unico',
                complimentary_active = 1,
                complimentary_until = ?,
                complimentary_reason = 'Beta tester lote 1',
                trial_ends_at = ?
            WHERE id = ?
            """,
            (past_iso, past_iso, org_id),
        )

    me_comp_exp = client.get("/api/me").json()
    assert me_comp_exp["billing_expired_lock"] is True
    assert me_comp_exp["organization"]["billing_mode"] == "complimentary_expired"
    assert me_comp_exp["complimentary_days_remaining"] == 0

    r_gen_blocked = client.post(f"/api/stations/{station_id}/generate", json=_minimal_generate_payload())
    assert r_gen_blocked.status_code == 402
    assert "cortesia" in r_gen_blocked.json()["detail"].lower()
    _assert_no_provider_names(r_gen_blocked.json()["detail"])

    r_exp_blocked = client.get(f"/api/schedules/{sched_id}/export-payroll.csv")
    assert r_exp_blocked.status_code == 402

    # Desbloqueio 1: nova cortesia vigente concedida pelo Superadmin
    future_iso = (datetime.now(timezone.utc) + timedelta(days=15)).isoformat()
    with database.get_conn() as conn:
        conn.execute(
            "UPDATE organizations SET status = 'active', complimentary_active = 1, complimentary_until = ? WHERE id = ?",
            (future_iso, org_id),
        )

    me_comp_ok = client.get("/api/me").json()
    assert me_comp_ok["billing_expired_lock"] is False
    assert me_comp_ok["complimentary_days_remaining"] >= 14
    assert client.get(f"/api/schedules/{sched_id}/export.json").status_code == 200

    # Expirar novamente e testar Desbloqueio 2: assinatura paga confirmada (status = active)
    with database.get_conn() as conn:
        conn.execute(
            "UPDATE organizations SET status = 'trial', complimentary_active = 0, complimentary_until = NULL, trial_ends_at = ? WHERE id = ?",
            (past_iso, org_id),
        )
    assert client.get("/api/me").json()["billing_expired_lock"] is True
    assert client.post(f"/api/schedules/{sched_id}/publish").status_code == 402

    with database.get_conn() as conn:
        conn.execute(
            "UPDATE organizations SET status = 'active', plan = 'posto_unico', billing_provider = 'asaas' WHERE id = ?",
            (org_id,),
        )
    me_paid = client.get("/api/me").json()
    assert me_paid["billing_expired_lock"] is False
    assert client.post(f"/api/schedules/{sched_id}/publish").status_code == 200
    assert client.get(f"/api/schedules/{sched_id}/export-rep.csv").status_code == 200


def test_superadmin_nunca_e_bloqueado_pela_trava_402(tmp_path, monkeypatch):
    database, _, client = _load_app(tmp_path, monkeypatch)

    _login(client, "admin", "AdminBetaLock123!")

    # Forçar a org técnica do superadmin para parecer expirada
    past_iso = (datetime.now(timezone.utc) - timedelta(days=5)).isoformat()
    with database.get_conn() as conn:
        conn.execute(
            "UPDATE organizations SET status = 'trial', trial_ends_at = ?, complimentary_until = ? WHERE id = 1",
            (past_iso, past_iso),
        )

    me_sa = client.get("/api/me").json()
    assert me_sa["role"] == "superadmin"
    assert me_sa["billing_expired_lock"] is False

    station_id = client.get("/api/stations").json()[0]["id"]
    gen = client.post(f"/api/stations/{station_id}/generate", json=_minimal_generate_payload())
    assert gen.status_code == 200, gen.text
    sched_id = gen.json()["schedule_id"]
    assert client.post(f"/api/schedules/{sched_id}/publish").status_code == 200
    assert client.get(f"/api/schedules/{sched_id}/export.json").status_code == 200
    assert client.get(f"/api/schedules/{sched_id}/export-payroll.csv").status_code == 200
    assert client.get(f"/api/schedules/{sched_id}/export-rep.csv").status_code == 200


# =============================================================================
# 3. LANDING PAGE DINÂMICA (data-trial-days + landing.js)
# =============================================================================


def test_landing_page_prazo_trial_dinamico_e_preservacao_fila_espera(tmp_path, monkeypatch):
    _, _, client = _load_app(tmp_path, monkeypatch)

    _login(client, "admin", "AdminBetaLock123!")
    assert client.put("/api/superadmin/settings", json={"default_trial_days": 21}).status_code == 200

    r = client.get("/")
    assert r.status_code == 200
    html = r.text
    assert 'data-trial-days' in html
    assert "14 dias" not in html
    assert "<span data-trial-days>14</span> dias" in html
    _assert_no_provider_names(_strip_html(html))

    cfg = client.get("/api/public/signup-config").json()
    assert cfg["default_trial_days"] == 21

    node_bin = shutil.which("node")
    assert node_bin, "Node.js necessário para testar landing.js"

    harness = r"""
const fs = require("fs");
const vm = require("vm");

function runScenario(signupCfg) {
  const trialNodes = [
    { textContent: "14" },
    { textContent: "14" },
    { textContent: "14" },
  ];
  const ctaNodes = [
    {
      href: "/app#signup",
      textContent: "Testar grátis por 14 dias (sem cartão)",
      innerHTML: 'Testar grátis por <span data-trial-days>14</span> dias (sem cartão)',
      setAttribute(k, v) { this[k] = v; },
      removeAttribute(k) { delete this[k]; },
      querySelector(sel) { return sel === "span" ? trialNodes[0] : null; },
      querySelectorAll(sel) { return sel === "[data-trial-days]" ? [trialNodes[0]] : []; },
    },
    {
      href: "/app#signup",
      textContent: "Começar grátis",
      innerHTML: "Começar grátis",
      setAttribute(k, v) { this[k] = v; },
      removeAttribute(k) { delete this[k]; },
      querySelector() { return null; },
      querySelectorAll() { return []; },
    },
  ];
  const sandbox = {
    window: {
      location: { pathname: "/", hash: "", search: "" },
      addEventListener() {},
      scrollY: 0,
      matchMedia: () => ({ matches: false }),
    },
    document: {
      getElementById() { return null; },
      querySelectorAll(sel) {
        if (sel === "[data-trial-days]") return trialNodes;
        if (sel === 'a[href="/app#signup"]') return ctaNodes;
        return [];
      },
      querySelector() { return null; },
      addEventListener() {},
      body: { style: {} },
    },
    fetch: async (url) => {
      if (url === "/api/public/signup-config") {
        return { ok: true, status: 200, json: async () => signupCfg };
      }
      return { ok: true, status: 200, json: async () => ({}) };
    },
    console,
    setTimeout,
    clearTimeout,
    Promise,
  };
  sandbox.globalThis = sandbox;
  const ctx = vm.createContext(sandbox);
  vm.runInContext(fs.readFileSync(process.env.LANDING_JS_PATH, "utf8"), ctx, { filename: "static/landing.js" });
  return new Promise((resolve) => {
    setTimeout(() => {
      resolve({
        trialValues: trialNodes.map((n) => n.textContent),
        ctaTexts: ctaNodes.map((n) => n.textContent),
        ctaHrefs: ctaNodes.map((n) => n.href),
      });
    }, 30);
  });
}

(async () => {
  const openRes = await runScenario({ default_trial_days: 30, signup_limit_reached: false, public_signup_enabled: true });
  const wlRes = await runScenario({ default_trial_days: 21, signup_limit_reached: true, public_signup_enabled: true });
  process.stdout.write(JSON.stringify({ openRes, wlRes }));
})();
"""
    proc = subprocess.run(
        [node_bin, "-e", harness],
        env={"LANDING_JS_PATH": str(LANDING_JS_PATH)},
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"STDOUT: {proc.stdout}\nSTDERR: {proc.stderr}"
    out = json.loads(proc.stdout)

    assert out["openRes"]["trialValues"] == ["30", "30", "30"]
    assert out["openRes"]["ctaHrefs"][0] == "/app#signup"
    assert "Testar grátis" in out["openRes"]["ctaTexts"][0]

    # Quando fila de espera está ativa, os data-trial-days foram atualizados E os CTAs viram "Entrar na fila de espera"
    assert out["wlRes"]["trialValues"] == ["21", "21", "21"]
    assert out["wlRes"]["ctaTexts"] == ["Entrar na fila de espera", "Entrar na fila de espera"]


# =============================================================================
# 4. COLETA DE FEEDBACK DO BETA: ENVIO, ISOLAMENTO, RATE LIMIT, BEST-EFFORT E SUPERADMIN
# =============================================================================


def test_beta_feedback_envio_isolamento_validacao_best_effort_e_rate_limit(tmp_path, monkeypatch):
    _, main, client_a = _load_app(tmp_path, monkeypatch)
    client_b = TestClient(main.app)

    _signup_client(client_a, 1)
    st_a = client_a.get("/api/stations").json()[0]["id"]

    _signup_client(client_b, 2)
    st_b = client_b.get("/api/stations").json()[0]["id"]

    # Validação de payload
    assert client_a.post("/api/beta-feedback", json={"rating": 0, "would_subscribe": "sim"}).status_code == 422
    assert client_a.post("/api/beta-feedback", json={"rating": 6, "would_subscribe": "sim"}).status_code == 422
    assert client_a.post("/api/beta-feedback", json={"rating": 5, "would_subscribe": "invalido"}).status_code == 422
    assert (
        client_a.post("/api/beta-feedback", json={"rating": 5, "would_subscribe": "sim", "trigger_context": "x"}).status_code
        == 422
    )
    # Não permite informar station_id de outra organização
    cross = client_a.post(
        "/api/beta-feedback",
        json={"rating": 5, "would_subscribe": "sim", "station_id": st_b},
    )
    assert cross.status_code == 403

    # Envio válido grava 201 e dispara e-mail best-effort para support_email
    mailer.clear_dev_outbox()
    ok = client_a.post(
        "/api/beta-feedback",
        json={
            "rating": 5,
            "would_subscribe": "sim",
            "best_part": "Cálculo automático de domingos e 5x2",
            "improvement_or_blocker": "Quero importar férias em lote",
            "trigger_context": "first_publish",
            "station_id": st_a,
        },
    )
    assert ok.status_code == 201, ok.text
    body = ok.json()
    assert body["ok"] is True
    fb = body["feedback"]
    assert fb["rating"] == 5
    assert fb["would_subscribe"] == "sim"
    assert fb["trigger_context"] == "first_publish"
    assert "admin_notes" not in fb

    outbox = mailer.get_dev_outbox()
    assert len(outbox) == 1
    assert "Feedback Beta" in outbox[0]["subject"]
    assert "5/5" in outbox[0]["subject"]
    _assert_no_provider_names(outbox[0]["html"])

    # /api/me e /api/beta-feedback/mine refletem submissão para Org A, mas NÃO para Org B
    assert client_a.get("/api/me").json()["beta_feedback_submitted"] is True
    mine_a = client_a.get("/api/beta-feedback/mine").json()
    assert mine_a["submitted"] is True
    assert mine_a["count"] == 1
    assert "admin_notes" not in mine_a["feedbacks"][0]

    assert client_b.get("/api/me").json()["beta_feedback_submitted"] is False
    mine_b = client_b.get("/api/beta-feedback/mine").json()
    assert mine_b["submitted"] is False
    assert mine_b["count"] == 0
    assert mine_b["feedbacks"] == []

    # Best-effort: se o e-mail falhar com exceção, a gravação continua retornando 201
    def _boom(**kwargs):
        raise RuntimeError("falha simulada no provedor de e-mail")

    monkeypatch.setattr(mailer, "send_beta_feedback_notification_email", _boom)
    ok_email_fail = client_b.post(
        "/api/beta-feedback",
        json={
            "rating": 3,
            "would_subscribe": "talvez",
            "best_part": "Visual limpo",
            "improvement_or_blocker": "Faltou relatório de banco de horas",
            "trigger_context": "manual",
            "station_id": st_b,
        },
    )
    assert ok_email_fail.status_code == 201, ok_email_fail.text
    assert client_b.get("/api/beta-feedback/mine").json()["count"] == 1

    # Rate limit em memória (MAX_FEEDBACK_PER_IP)
    monkeypatch.setattr(main, "MAX_FEEDBACK_PER_IP", 2)
    main._public_rate_hits.clear()
    for _ in range(2):
        r = client_a.post("/api/beta-feedback", json={"rating": 4, "would_subscribe": "sim"})
        assert r.status_code == 201
    r_limited = client_a.post("/api/beta-feedback", json={"rating": 4, "would_subscribe": "sim"})
    assert r_limited.status_code == 429


def test_superadmin_beta_feedback_crud_email_convite_e_launch_overview(tmp_path, monkeypatch):
    database, main, sa_client = _load_app(tmp_path, monkeypatch)
    c1 = TestClient(main.app)
    c2 = TestClient(main.app)

    org1 = _signup_client(c1, 1)["organization"]
    org2 = _signup_client(c2, 2)["organization"]
    org3 = _signup_client(TestClient(main.app), 3)["organization"]
    with database.get_conn() as conn:
        conn.execute("UPDATE users SET email = '' WHERE organization_id = ?", (org3["id"],))

    # Org 1 envia feedback nota 5 (sim); Org 2 envia nota 3 (talvez); Org 3 não envia
    r1 = c1.post(
        "/api/beta-feedback",
        json={
            "rating": 5,
            "would_subscribe": "sim",
            "best_part": "Economizou horas no fechamento",
            "improvement_or_blocker": "Nenhum",
            "trigger_context": "first_publish",
        },
    )
    assert r1.status_code == 201
    fb1_id = r1.json()["feedback"]["id"]

    r2 = c2.post(
        "/api/beta-feedback",
        json={
            "rating": 3,
            "would_subscribe": "talvez",
            "best_part": "Laudo CLT",
            "improvement_or_blocker": "Preço para 2 postos",
            "trigger_context": "trial_ending",
        },
    )
    assert r2.status_code == 201
    fb2_id = r2.json()["feedback"]["id"]

    # Cliente comum não acessa endpoints de superadmin
    assert c1.get("/api/superadmin/beta-feedback").status_code == 403
    assert c1.put(f"/api/superadmin/beta-feedback/{fb1_id}", json={"admin_notes": "hack"}).status_code == 403
    assert c1.delete(f"/api/superadmin/beta-feedback/{fb1_id}").status_code == 403
    assert c1.post(f"/api/superadmin/organizations/{org1['id']}/send-feedback-email").status_code == 403

    _login(sa_client, "admin", "AdminBetaLock123!")

    # Listagem completa + contadores
    res_all = sa_client.get("/api/superadmin/beta-feedback")
    assert res_all.status_code == 200, res_all.text
    data_all = res_all.json()
    assert data_all["counts"]["total"] == 2
    assert data_all["counts"]["avg_rating"] == 4.0
    assert data_all["counts"]["sim"] == 1
    assert data_all["counts"]["talvez"] == 1
    assert data_all["counts"]["nao"] == 0
    assert data_all["counts"]["orgs_responded"] == 2
    assert data_all["counts"]["orgs_pending"] == 1

    # Filtros would_subscribe e q
    res_sim = sa_client.get("/api/superadmin/beta-feedback?would_subscribe=sim").json()
    assert len(res_sim["feedbacks"]) == 1
    assert res_sim["feedbacks"][0]["id"] == fb1_id

    res_q = sa_client.get("/api/superadmin/beta-feedback?q=fechamento").json()
    assert len(res_q["feedbacks"]) == 1
    assert res_q["feedbacks"][0]["organization_name"] == "Rede Beta 1"

    # PUT admin_notes (não vaza no /mine do cliente)
    upd = sa_client.put(
        f"/api/superadmin/beta-feedback/{fb1_id}",
        json={"admin_notes": "Cliente promotor — pedir depoimento"},
    )
    assert upd.status_code == 200
    assert upd.json()["admin_notes"] == "Cliente promotor — pedir depoimento"
    assert "admin_notes" not in c1.get("/api/beta-feedback/mine").json()["feedbacks"][0]

    # Envio de e-mail cordial de pedido de feedback para org2
    mailer.clear_dev_outbox()
    inv = sa_client.post(f"/api/superadmin/organizations/{org2['id']}/send-feedback-email")
    assert inv.status_code == 200, inv.text
    inv_data = inv.json()
    assert inv_data["sent_count"] == 1
    assert inv_data["feedback_email_sent_at"]
    assert inv_data["feedback_url"].endswith("/app#feedback")

    outbox = mailer.get_dev_outbox()
    assert len(outbox) == 1
    assert outbox[0]["to"] == ["gestor.beta2@posto.com.br"]
    assert "/app#feedback" in outbox[0]["html"]
    _assert_no_provider_names(outbox[0]["html"])
    _assert_no_provider_names(outbox[0]["subject"])

    # Org sem e-mail cadastrado retorna 400; org inexistente retorna 404
    assert sa_client.post(f"/api/superadmin/organizations/{org3['id']}/send-feedback-email").status_code == 400
    assert sa_client.post("/api/superadmin/organizations/99999/send-feedback-email").status_code == 404

    # Enriquecimento do GET /api/superadmin/launch-overview
    lo = sa_client.get("/api/superadmin/launch-overview")
    assert lo.status_code == 200, lo.text
    lo_data = lo.json()
    assert lo_data["summary"]["beta_feedback_count"] == 2
    assert lo_data["summary"]["beta_feedback_avg_rating"] == 4.0

    by_id = {c["id"]: c for c in lo_data["clients"]}
    assert by_id[org1["id"]]["has_beta_feedback"] is True
    assert by_id[org1["id"]]["beta_feedback_rating"] == 5
    assert by_id[org1["id"]]["feedback_email_sent_at"] is None

    assert by_id[org2["id"]]["has_beta_feedback"] is True
    assert by_id[org2["id"]]["beta_feedback_rating"] == 3
    assert by_id[org2["id"]]["feedback_email_sent_at"] is not None

    assert by_id[org3["id"]]["has_beta_feedback"] is False
    assert by_id[org3["id"]]["beta_feedback_rating"] is None

    # DELETE feedback atualiza contadores
    del_res = sa_client.delete(f"/api/superadmin/beta-feedback/{fb2_id}")
    assert del_res.status_code == 200
    after_del = sa_client.get("/api/superadmin/beta-feedback").json()
    assert after_del["counts"]["total"] == 1
    assert after_del["counts"]["avg_rating"] == 5.0
    assert sa_client.delete(f"/api/superadmin/beta-feedback/{fb2_id}").status_code == 404


# =============================================================================
# 5. FRONTEND /app: BANNERS, MODAL 402, MODAL FEEDBACK BETA E PAINEL SUPERADMIN
# =============================================================================


def test_frontend_banners_modal_402_feedback_beta_e_superadmin():
    node_bin = shutil.which("node")
    assert node_bin, "Node.js necessário para testar static/app.js"

    index_html = INDEX_HTML_PATH.read_text(encoding="utf-8")
    for elem_id in (
        "trialCountdownBanner",
        "billingExpiredBanner",
        "billingExpiredModal",
        "betaFeedbackModal",
        "btnSidebarBetaFeedback",
        "saTab-feedback",
        "saPanel-feedback",
        "saFeedbackList",
    ):
        assert f'id="{elem_id}"' in index_html

    harness = r"""
const fs = require("fs");
const vm = require("vm");

function makeClassList(initial = []) {
  const set = new Set(initial);
  return {
    add(...cls) { cls.forEach((c) => set.add(c)); },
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
    toArray() { return Array.from(set); },
  };
}

function makeEl(id, initialClasses = []) {
  const attrs = {};
  return {
    id,
    value: "",
    textContent: "",
    innerHTML: "",
    disabled: false,
    dataset: {},
    style: {},
    classList: makeClassList(initialClasses),
    addEventListener() {},
    setAttribute(k, v) { attrs[k] = String(v); },
    getAttribute(k) { return attrs[k] ?? null; },
    querySelector() { return null; },
    querySelectorAll() { return []; },
    click() {},
    focus() {},
  };
}

const els = {};
function getEl(id) {
  if (!els[id]) {
    const startHidden = [
      "trialCountdownBanner", "billingExpiredBanner", "billingExpiredModal",
      "betaFeedbackModal", "btnSidebarBetaFeedback", "saPanel-feedback",
      "genericModal", "absenceModal", "supportModal", "legalAcceptModal", "suspendedView",
    ].includes(id);
    els[id] = makeEl(id, startHidden ? ["hidden"] : []);
  }
  return els[id];
}

const ratingBtns = [1, 2, 3, 4, 5].map((r) => {
  const b = makeEl(`rb-${r}`);
  b.dataset.rating = String(r);
  return b;
});
const intentBtns = ["sim", "talvez", "nao"].map((it) => {
  const b = makeEl(`ib-${it}`);
  b.dataset.intent = it;
  return b;
});

const storage = new Map();
const postedFeedbacks = [];
const sentEmailOrgs = [];

const sandbox = {
  console,
  window: { location: { origin: "https://escalalegal.com.br", pathname: "/app", hash: "", search: "" }, addEventListener() {} },
  location: { pathname: "/app", hash: "", search: "", href: "/app" },
  history: { replaceState() {} },
  localStorage: { getItem: () => null, setItem() {}, removeItem() {} },
  sessionStorage: {
    getItem: (k) => (storage.has(k) ? storage.get(k) : null),
    setItem: (k, v) => storage.set(k, String(v)),
    removeItem: (k) => storage.delete(k),
  },
  Blob: function Blob(parts, opts) { this.parts = parts; this.opts = opts; },
  URL: { createObjectURL: () => "blob:mock" },
  document: {
    documentElement: { classList: makeClassList(), style: {} },
    body: { classList: makeClassList(), style: {} },
    getElementById: getEl,
    querySelector: () => null,
    querySelectorAll(sel) {
      if (sel === ".beta-rating-btn") return ratingBtns;
      if (sel === ".beta-intent-btn") return intentBtns;
      return [];
    },
    createElement: (tag) => makeEl(`created-${tag}`),
    addEventListener() {},
  },
  fetch: async (url, opts = {}) => {
    if (url === "/api/me") {
      return { ok: false, status: 401, json: async () => ({}) };
    }
    if (url === "/api/public/signup-config") {
      return { ok: true, status: 200, json: async () => ({ public_signup_enabled: true, default_trial_days: 14 }) };
    }
    if (url === "/api/beta-feedback" && opts.method === "POST") {
      const body = JSON.parse(opts.body);
      postedFeedbacks.push(body);
      return { ok: true, status: 201, json: async () => ({ id: 10, ...body }) };
    }
    if (url.includes("/export-payroll.csv") || url.includes("/export.json")) {
      return {
        ok: false,
        status: 402,
        json: async () => ({ detail: "Seu período de teste gratuito terminou. Efetive uma assinatura para continuar." }),
      };
    }
    if (url === "/api/superadmin/launch-overview") {
      return {
        ok: true, status: 200,
        json: async () => ({
          summary: {
            clients_total: 2, signup_org_limit: 5, signup_spots_remaining: 3,
            clients_in_setup: 1, clients_activated: 1, crew_active_links: 2,
            crew_ack_rate_pct: 50, clients_paying_asaas: 0, clients_complimentary: 1,
            clients_complimentary_expiring_soon: 0, clients_trial: 1, clients_trial_expired: 0,
            clients_past_due: 0, clients_checkout_pending: 0, waitlist_pending: 0,
            support_open: 0, support_total_7d: 0,
            beta_feedback_count: 1, beta_feedback_avg_rating: 5.0,
          },
          setup_funnel: {},
          clients: [
            {
              id: 2, name: "Posto Alfa", setup_stage: "scale_published", billing_bucket: "trial_active",
              stations_count: 1, shifts_count: 2, employees_count: 4, published_schedules_count: 1,
              draft_schedules_count: 0, open_support_count: 0, needs_attention: false, attention_reasons: [],
              has_beta_feedback: true, beta_feedback_rating: 5, feedback_email_sent_at: null,
              admin_name: "alfa", admin_email: "alfa@posto.com",
            },
            {
              id: 3, name: "Posto Beta", setup_stage: "account_created", billing_bucket: "complimentary",
              stations_count: 1, shifts_count: 0, employees_count: 0, published_schedules_count: 0,
              draft_schedules_count: 0, open_support_count: 0, needs_attention: true, attention_reasons: ["Parado no setup"],
              has_beta_feedback: false, beta_feedback_rating: null, feedback_email_sent_at: "2026-12-17T12:00:00+00:00",
              admin_name: "beta", admin_email: "beta@posto.com",
            },
          ],
        }),
      };
    }
    if (url === "/api/superadmin/beta-feedback") {
      return {
        ok: true, status: 200,
        json: async () => ({
          feedbacks: [
            {
              id: 10, organization_id: 2, organization_name: "Posto Alfa", station_name: "Posto 1",
              respondent_name: "alfa", respondent_email: "alfa@posto.com", rating: 5,
              would_subscribe: "sim", best_part: "Rápido e sem erro CLT",
              improvement_or_blocker: "Nenhum", trigger_context: "first_publish",
              admin_notes: "Promotor", created_at: "2026-12-17T10:00:00+00:00",
            },
          ],
          counts: { total: 1, avg_rating: 5.0, sim: 1, talvez: 0, nao: 0, orgs_responded: 1, orgs_pending: 1 },
        }),
      };
    }
    if (url.match(/\/api\/superadmin\/organizations\/\d+\/send-feedback-email$/)) {
      sentEmailOrgs.push(url);
      return { ok: true, status: 200, json: async () => ({ sent_count: 1 }) };
    }
    if (url === "/api/superadmin/support-requests") {
      return { ok: true, status: 200, json: async () => ({ requests: [], counts: {} }) };
    }
    if (url === "/api/superadmin/waitlist") {
      return { ok: true, status: 200, json: async () => ({ leads: [], pending_count: 0, total_count: 0, counts_by_status: {} }) };
    }
    if (url === "/api/superadmin/settings") {
      return { ok: true, status: 200, json: async () => ({}) };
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
  // Aguarda o init() automático finalizar seu fetch("/api/me") 401 antes dos cenários
  await new Promise((r) => setTimeout(r, 25));

  // 1. Cliente com 3 dias restantes no trial -> exibe banner de contagem regressiva
  vm.runInContext(`
    currentUser = {
      id: 2, username: "gestor", role: "admin",
      billing_expired_lock: false, trial_days_remaining: 3, complimentary_days_remaining: null,
      beta_feedback_submitted: false,
      organization: { id: 2, name: "Posto Alfa", status: "trial", billing_mode: "trial", trial_expired: false, trial_days_remaining: 3 },
    };
    currentStationId = 10;
    renderBillingTrialBanners();
  `, ctx);
  const countdownVisible = !els.trialCountdownBanner.classList.contains("hidden");
  const countdownText = els.trialCountdownText.textContent;
  const expiredHiddenDuringTrial = els.billingExpiredBanner.classList.contains("hidden");
  const sidebarFbVisible = !els.btnSidebarBetaFeedback.classList.contains("hidden");

  // 2. Superadmin nunca vê banner de contagem regressiva nem botão Avaliar Beta
  vm.runInContext(`
    currentUser = {
      id: 1, username: "admin", role: "superadmin",
      billing_expired_lock: false, trial_days_remaining: 1, beta_feedback_submitted: false,
      organization: { id: 1, name: "Plataforma", status: "trial", billing_mode: "trial", trial_expired: true },
    };
    renderBillingTrialBanners();
  `, ctx);
  const saCountdownHidden = els.trialCountdownBanner.classList.contains("hidden");
  const saExpiredHidden = els.billingExpiredBanner.classList.contains("hidden");
  const saSidebarFbHidden = els.btnSidebarBetaFeedback.classList.contains("hidden");

  // 3. Cliente expirado -> banner fixo + 402 em exportar CSV abre modal automaticamente
  vm.runInContext(`
    currentUser = {
      id: 2, username: "gestor", role: "admin",
      billing_expired_lock: true, trial_days_remaining: 0, beta_feedback_submitted: false,
      organization: { id: 2, name: "Posto Alfa", status: "trial", billing_mode: "trial", trial_expired: true },
    };
    activeScheduleId = 99;
    renderBillingTrialBanners();
  `, ctx);
  const expiredBannerVisible = !els.billingExpiredBanner.classList.contains("hidden");
  const expiredBannerText = els.billingExpiredBannerText.textContent;
  await vm.runInContext(`baixarExportacaoCsv("payroll")`, ctx);
  const modalOpenedOn402 = !els.billingExpiredModal.classList.contains("hidden");
  const modalDescOn402 = els.billingExpiredModalDesc.textContent;

  // 4. Auto-prompt pós 1ª publicação + dispensa na sessão
  vm.runInContext(`
    fecharModalBillingExpirado();
    currentUser.billing_expired_lock = false;
    betaFeedbackDismissedSession = false;
  `, ctx);
  const promptedFirst = vm.runInContext("maybePromptFeedbackAfterFirstPublish()", ctx);
  const fbModalOpened = !els.betaFeedbackModal.classList.contains("hidden");
  vm.runInContext("fecharModalFeedbackBeta(true)", ctx);
  const promptedAfterDismiss = vm.runInContext("maybePromptFeedbackAfterFirstPublish()", ctx);

  // 5. Envio manual de feedback marca beta_feedback_submitted = true e oculta CTA nos banners
  vm.runInContext(`
    abrirModalFeedbackBeta("email_link");
    selecionarNotaFeedbackBeta(5);
    selecionarIntencaoFeedbackBeta("sim");
    document.getElementById("betaFbBestPart").value = "Muito prático";
    document.getElementById("betaFbBlocker").value = "Quero app nativo";
  `, ctx);
  await vm.runInContext("enviarFeedbackBeta()", ctx);
  const submittedFlag = vm.runInContext("currentUser.beta_feedback_submitted", ctx);
  const sidebarFbLblAfter = els.lblSidebarBetaFeedback.textContent;

  // 6. Painel Superadmin: Lançamento + sub-aba Feedback Beta + Pedir feedback
  vm.runInContext(`currentUser = { id: 1, username: "admin", role: "superadmin" };`, ctx);
  await vm.runInContext("carregarSuperadminDados()", ctx);
  const launchKpiHtml = els.saLaunchKpiGrid.innerHTML;
  const launchClientsHtml = els.saLaunchClientsList.innerHTML;
  const feedbackKpiHtml = els.saFeedbackKpiGrid.innerHTML;
  const feedbackListHtml = els.saFeedbackList.innerHTML;
  const feedbackBadge = els.saFeedbackCountBadge.textContent;

  await vm.runInContext("enviarEmailFeedbackOrg(3)", ctx);

  process.stdout.write(JSON.stringify({
    countdownVisible,
    countdownText,
    expiredHiddenDuringTrial,
    sidebarFbVisible,
    saCountdownHidden,
    saExpiredHidden,
    saSidebarFbHidden,
    expiredBannerVisible,
    expiredBannerText,
    modalOpenedOn402,
    modalDescOn402,
    promptedFirst,
    fbModalOpened,
    promptedAfterDismiss,
    postedFeedbacks,
    submittedFlag,
    sidebarFbLblAfter,
    launchKpiHtml,
    launchClientsHtml,
    feedbackKpiHtml,
    feedbackListHtml,
    feedbackBadge,
    sentEmailOrgs,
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

    assert out["countdownVisible"] is True
    assert "Faltam 3 dias" in out["countdownText"]
    assert out["expiredHiddenDuringTrial"] is True
    assert out["sidebarFbVisible"] is True

    assert out["saCountdownHidden"] is True
    assert out["saExpiredHidden"] is True
    assert out["saSidebarFbHidden"] is True

    assert out["expiredBannerVisible"] is True
    assert "histórico continua disponível" in out["expiredBannerText"].lower()
    assert out["modalOpenedOn402"] is True
    assert "teste gratuito terminou" in out["modalDescOn402"].lower()

    assert out["promptedFirst"] is True
    assert out["fbModalOpened"] is True
    assert out["promptedAfterDismiss"] is False

    assert len(out["postedFeedbacks"]) == 1
    assert out["postedFeedbacks"][0]["rating"] == 5
    assert out["postedFeedbacks"][0]["would_subscribe"] == "sim"
    assert out["postedFeedbacks"][0]["trigger_context"] == "email_link"
    assert out["submittedFlag"] is True
    assert "enviado" in out["sidebarFbLblAfter"].lower()

    assert "Feedback Beta" in _strip_html(out["launchKpiHtml"])
    assert "5.0/5" in _strip_html(out["launchKpiHtml"])
    assert "★ 5/5 Beta" in out["launchClientsHtml"]
    assert "enviarEmailFeedbackOrg(3)" in out["launchClientsHtml"]
    assert out["feedbackBadge"] == "1"
    assert "Posto Alfa" in out["feedbackListHtml"]
    assert "Rápido e sem erro CLT" in out["feedbackListHtml"]
    assert out["sentEmailOrgs"] == ["/api/superadmin/organizations/3/send-feedback-email"]

    for txt in (
        out["countdownText"],
        out["expiredBannerText"],
        out["modalDescOn402"],
        _strip_html(out["launchKpiHtml"]),
        _strip_html(out["launchClientsHtml"]),
        _strip_html(out["feedbackKpiHtml"]),
        _strip_html(out["feedbackListHtml"]),
    ):
        _assert_no_provider_names(txt)


def test_frontend_deeplink_feedback_pos_login():
    node_bin = shutil.which("node")
    assert node_bin, "Node.js necessário para testar deep-link #feedback"

    harness = r"""
const fs = require("fs");
const vm = require("vm");

function makeClassList(initial = []) {
  const set = new Set(initial);
  return {
    add(...cls) { cls.forEach((c) => set.add(c)); },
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

function makeEl(id, initialClasses = []) {
  return {
    id, value: "", textContent: "", innerHTML: "", disabled: false,
    dataset: {}, style: {}, classList: makeClassList(initialClasses),
    addEventListener() {}, setAttribute() {}, getAttribute() { return null; },
    querySelector() { return null; }, querySelectorAll() { return []; },
    click() {}, focus() {},
  };
}

const els = {};
function getEl(id) {
  if (!els[id]) {
    els[id] = makeEl(id, ["betaFeedbackModal", "billingExpiredModal", "legalAcceptModal", "suspendedView"].includes(id) ? ["hidden"] : []);
  }
  return els[id];
}

const storage = new Map();
let loggedIn = false;
const replacedUrls = [];

const sandbox = {
  console,
  window: { location: { origin: "https://escalalegal.com.br", pathname: "/app", hash: "#feedback", search: "" }, addEventListener() {} },
  location: { pathname: "/app", hash: "#feedback", search: "", href: "/app#feedback" },
  history: { replaceState(_s, _t, url) { replacedUrls.push(url); } },
  localStorage: { getItem: () => null, setItem() {}, removeItem() {} },
  sessionStorage: {
    getItem: (k) => (storage.has(k) ? storage.get(k) : null),
    setItem: (k, v) => storage.set(k, String(v)),
    removeItem: (k) => storage.delete(k),
  },
  document: {
    documentElement: { classList: makeClassList(), style: {} },
    body: { classList: makeClassList(), style: {} },
    getElementById: getEl,
    querySelector: () => null,
    querySelectorAll: () => [],
    createElement: (tag) => makeEl(`c-${tag}`),
    addEventListener() {},
  },
  fetch: async (url) => {
    if (url === "/api/me") {
      if (!loggedIn) return { ok: false, status: 401, json: async () => ({}) };
      return {
        ok: true, status: 200,
        json: async () => ({
          id: 2, username: "gestor", role: "admin",
          must_change_password: false, legal_acceptance_required: false,
          billing_expired_lock: false, trial_days_remaining: 10, beta_feedback_submitted: false,
          organization: { id: 2, name: "Posto Alfa", status: "trial", billing_mode: "trial", max_stations: 1 },
        }),
      };
    }
    if (url === "/api/public/signup-config") {
      return { ok: true, status: 200, json: async () => ({ public_signup_enabled: true, default_trial_days: 14 }) };
    }
    if (url === "/api/stations") {
      return { ok: true, status: 200, json: async () => ([]) };
    }
    if (url === "/api/users") {
      return { ok: true, status: 200, json: async () => ([]) };
    }
    if (url === "/api/billing/status") {
      return { ok: true, status: 200, json: async () => ({ billing_mode: "trial", billing_expired_lock: false, organization: { id: 2, name: "Posto Alfa", status: "trial", billing_mode: "trial", max_stations: 1 } }) };
    }
    return { ok: true, status: 200, json: async () => ({}) };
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
  // 1. init() inicial sem login guarda o deep-link #feedback na sessão
  await new Promise((r) => setTimeout(r, 25));
  const savedFlag = storage.get("beta_feedback_deeplink");

  // 2. Após login (mesmo sem hash na URL), init() abre automaticamente o modal com trigger_context = "email_link"
  loggedIn = true;
  sandbox.location.hash = "";
  await vm.runInContext("init()", ctx);

  process.stdout.write(JSON.stringify({
    savedFlag,
    modalVisible: !els.betaFeedbackModal.classList.contains("hidden"),
    triggerContext: vm.runInContext("betaFeedbackTriggerContext", ctx),
    clearedFlag: storage.has("beta_feedback_deeplink"),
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
    assert out["savedFlag"] == "1"
    assert out["modalVisible"] is True
    assert out["triggerContext"] == "email_link"
    assert out["clearedFlag"] is False

