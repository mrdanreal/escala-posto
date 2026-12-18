"""Testes de blindagem do modelo de negócio e cobrança (A1, M5, A3, A4, A6 e M-cancel)."""

from datetime import date, datetime, timedelta, timezone
import importlib
import re
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient

import billing
import mailer


def _load_app(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("ADMIN_INITIAL_PASSWORD", "AdminHardening123!")
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("SIGNUP_ORG_LIMIT", raising=False)
    monkeypatch.delenv("ASAAS_API_KEY", raising=False)
    monkeypatch.delenv("ASAAS_WEBHOOK_TOKEN", raising=False)
    monkeypatch.delenv("RESEND_API_KEY", raising=False)
    monkeypatch.delenv("SMTP_HOST", raising=False)
    monkeypatch.delenv("REQUIRE_EMAIL_VERIFICATION", raising=False)
    monkeypatch.delenv("TURNSTILE_SITE_KEY", raising=False)
    monkeypatch.delenv("TURNSTILE_SECRET_KEY", raising=False)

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


def _signup(client: TestClient, idx: int, *, email: str | None = None, turnstile_token: str = ""):
    payload = {
        "organization_name": f"Rede Blindagem {idx}",
        "station_name": f"Posto Blindagem {idx}",
        "station_code": f"PB{idx:02d}",
        "username": f"gestor_blind_{idx}",
        "email": email or f"gestor{idx}@postoblindagem.com.br",
        "password": "SenhaSegura123",
        "accepted_terms": True,
    }
    if turnstile_token:
        payload["turnstile_token"] = turnstile_token
    return client.post("/api/signup", json=payload)


def _make_shifts(count: int = 1):
    return [
        {
            "name": f"Turno {i + 1}",
            "start_hhmm": f"{(6 + (i % 10)):02d}:00",
            "end_hhmm": f"{(14 + (i % 10)):02d}:00",
            "break_minutes": 60,
            "min_staff": 1,
        }
        for i in range(count)
    ]


def _make_employees(
    count: int = 2,
    *,
    shift_name: str = "Turno 1",
    prefix: str = "Frentista",
    start_idx: int = 1,
):
    return [
        {
            "id": f"e_{prefix.lower().replace(' ', '_')}_{start_idx + i}",
            "name": f"{prefix} {start_idx + i}",
            "gender": "M" if i % 2 == 0 else "F",
            "fixed_shift": shift_name,
            "work_regime": "5x2",
            "absences": [],
        }
        for i in range(count)
    ]


def _generate(
    client: TestClient,
    station_id: int,
    *,
    start_date: str | None = None,
    num_days: int = 30,
    save_to_history: bool = True,
    employees=None,
    shifts=None,
):
    return client.post(
        f"/api/stations/{station_id}/generate",
        json={
            "start_date": start_date or date.today().isoformat(),
            "num_days": num_days,
            "holidays": [],
            "shifts": shifts if shifts is not None else _make_shifts(1),
            "employees": employees if employees is not None else _make_employees(2),
            "save_to_history": save_to_history,
        },
    )


class _FakeAsaasClient:
    def __init__(self, *, customer_id: str = "cus_fake_1", sub_prefix: str = "sub_fake"):
        self.env = "sandbox"
        self.emit_nfse = False
        self.customer_id = customer_id
        self.sub_prefix = sub_prefix
        self.sub_seq = 0
        self.canceled_subs: list[str] = []
        self.created_customers: list[dict] = []

    def get_or_create_customer(self, **kwargs):
        return {"id": self.customer_id, "externalReference": kwargs.get("external_reference", "")}

    def create_customer(self, **kwargs):
        self.created_customers.append(kwargs)
        return {"id": f"cus_fresh_{len(self.created_customers)}", "externalReference": kwargs.get("external_reference", "")}

    def create_subscription(self, **kwargs):
        self.sub_seq += 1
        sid = f"{self.sub_prefix}_{self.sub_seq}"
        return {
            "id": sid,
            "status": "PENDING",
            "invoiceUrl": f"https://sandbox.asaas.com/i/{sid}",
            "externalReference": kwargs.get("external_reference", ""),
        }

    def list_subscription_payments(self, subscription_id: str, limit: int = 5):
        return [
            {
                "id": f"pay_{subscription_id}",
                "status": "PENDING",
                "billingType": "PIX",
                "invoiceUrl": f"https://sandbox.asaas.com/i/{subscription_id}",
            }
        ]

    def get_payment_pix_qrcode(self, payment_id: str):
        return {
            "encodedImage": "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=",
            "payload": "00020101021226580014BR.GOV.BCB.PIX0136fake-pix",
            "expirationDate": "2026-12-31 23:59:59",
        }

    def cancel_subscription(self, subscription_id: str):
        self.canceled_subs.append(subscription_id)
        return {"id": subscription_id, "deleted": True}


# ==============================================================================
# A1 — Normalização canônica de e-mail e anti-trial infinito
# ==============================================================================


def test_a1_canonical_email_normalization_and_signup_dedup(tmp_path, monkeypatch):
    db, _, client = _load_app(tmp_path, monkeypatch)

    assert db.canonicalize_email("  Joao.Silva+Trial1@GMAIL.com ") == "joaosilva@gmail.com"
    assert db.canonicalize_email("j.o.a.o.s.i.l.v.a+abc@googlemail.com") == "joaosilva@gmail.com"
    assert db.canonicalize_email("Gerente.Sul+teste@PostoSul.com.br") == "gerente.sul@postosul.com.br"
    assert db.canonicalize_email("gerente.sul@postosul.com.br") != db.canonicalize_email("gerentesul@postosul.com.br")

    # 1º cadastro Gmail
    r1 = _signup(client, 1, email="dono.posto@gmail.com")
    assert r1.status_code == 200, r1.text

    # Tentativas de múltiplos trials via +tag, pontos e googlemail.com são bloqueadas
    for idx, alias in enumerate(
        [
            "dono.posto+1@gmail.com",
            "donoposto@gmail.com",
            "d.o.n.o.p.o.s.t.o+promo@googlemail.com",
        ],
        start=2,
    ):
        r_dup = _signup(client, idx, email=alias)
        assert r_dup.status_code == 400, f"Alias {alias} deveria ser bloqueado: {r_dup.text}"
        assert "já está em uso" in r_dup.json()["detail"].lower()

    # Domínio próprio: +tag bloqueado, mas ponto distinto continua sendo e-mail diferente
    r_corp = _signup(client, 10, email="maria.souza@redeexemplo.com.br")
    assert r_corp.status_code == 200, r_corp.text
    r_corp_plus = _signup(client, 11, email="maria.souza+trial2@redeexemplo.com.br")
    assert r_corp_plus.status_code == 400
    r_corp_nodot = _signup(client, 12, email="mariasouza@redeexemplo.com.br")
    assert r_corp_nodot.status_code == 200


# ==============================================================================
# A1 — Limites práticos do trial (num_days, start_date, 1 futura, exports vs mural/equipe)
# ==============================================================================


def test_a1_trial_practical_limits_and_exemptions(tmp_path, monkeypatch):
    db, main_mod, client = _load_app(tmp_path, monkeypatch)

    r_s = _signup(client, 1)
    assert r_s.status_code == 200, r_s.text
    org_id = r_s.json()["organization"]["id"]
    st_id = r_s.json()["station"]["id"]
    today = main_mod._today_local()

    # 1) Trial bloqueia num_days > 35 (impede gerar 90 dias de graça)
    r_90 = _generate(client, st_id, start_date=today.isoformat(), num_days=45)
    assert r_90.status_code == 402
    assert r_90.json()["detail"].startswith("Limite do plano atingido:")
    assert "35" in r_90.json()["detail"]

    # 2) Trial bloqueia start_date > trial_ends_at + 7 dias
    far_future = (today + timedelta(days=35)).isoformat()
    r_far = _generate(client, st_id, start_date=far_future, num_days=30)
    assert r_far.status_code == 402
    assert r_far.json()["detail"].startswith("Limite do plano atingido:")

    # 3) Avaliação real de 1 posto (35 dias a partir de hoje) funciona
    r_ok = _generate(client, st_id, start_date=today.isoformat(), num_days=35, save_to_history=True)
    assert r_ok.status_code == 200, r_ok.text
    sched_id = r_ok.json()["schedule_id"]

    # 4) 2ª escala futura salva no mesmo posto durante trial é bloqueada com 402
    r_second = _generate(
        client,
        st_id,
        start_date=(today + timedelta(days=2)).isoformat(),
        num_days=30,
        save_to_history=True,
    )
    assert r_second.status_code == 402
    assert r_second.json()["detail"].startswith("Limite do plano atingido:")

    # Mas prévia sem salvar (save_to_history=False) continua permitida no trial
    r_preview = _generate(
        client,
        st_id,
        start_date=(today + timedelta(days=2)).isoformat(),
        num_days=30,
        save_to_history=False,
    )
    assert r_preview.status_code == 200, r_preview.text

    # 5) Exportações Folha/REP-P/JSON são bloqueadas durante trial (402), mas mural e App da Equipe funcionam
    assert client.get(f"/api/schedules/{sched_id}").status_code == 200
    for ep in ("export.json", "export-payroll.csv", "export-rep.csv"):
        r_exp = client.get(f"/api/schedules/{sched_id}/{ep}")
        assert r_exp.status_code == 402, f"{ep} deveria retornar 402 no trial"
        assert r_exp.json()["detail"].startswith("Limite do plano atingido:")

    # Publicar + gerar link /equipe + consultar /api/crew/me funcionam no trial
    r_pub = client.post(f"/api/schedules/{sched_id}/publish")
    assert r_pub.status_code == 200, r_pub.text
    emp_ext_id = _make_employees(2)[0]["id"]
    r_link = client.post(f"/api/stations/{st_id}/crew/{emp_ext_id}/link")
    assert r_link.status_code == 200, r_link.text
    crew_token = r_link.json()["token"]
    r_crew = client.get("/api/crew/me", headers={"X-Crew-Token": crew_token})
    assert r_crew.status_code == 200, r_crew.text

    # 6) Ao ativar pagamento, limites de trial deixam de valer (exporta, gera >35d e salva 2ª futura)
    now_iso = datetime.now(timezone.utc).isoformat()
    with db.get_conn() as conn:
        conn.execute(
            """
            UPDATE organizations
            SET plan = 'posto_unico', status = 'active', billing_last_event = 'PAYMENT_CONFIRMED',
                first_paid_at = ?, billing_provider = 'asaas'
            WHERE id = ?
            """,
            (now_iso, org_id),
        )
        conn.execute("UPDATE stations SET billing_status = 'active' WHERE organization_id = ?", (org_id,))

    assert client.get(f"/api/schedules/{sched_id}/export.json").status_code == 200
    assert client.get(f"/api/schedules/{sched_id}/export-payroll.csv").status_code == 200
    assert client.get(f"/api/schedules/{sched_id}/export-rep.csv").status_code == 200
    r_paid_45 = _generate(client, st_id, start_date=(today + timedelta(days=3)).isoformat(), num_days=45, save_to_history=True)
    assert r_paid_45.status_code == 200, r_paid_45.text

    # 7) Superadmin nunca sofre limites de trial
    _login(client, "admin", "AdminHardening123!")
    r_st_sa = client.post("/api/stations", json={"name": "Posto SA Trial", "code": "SA1"})
    assert r_st_sa.status_code == 200, r_st_sa.text
    sa_st_id = r_st_sa.json()["id"]
    r_sa_gen = _generate(client, sa_st_id, start_date=(today + timedelta(days=40)).isoformat(), num_days=45)
    assert r_sa_gen.status_code == 200, r_sa_gen.text
    assert client.get(f"/api/schedules/{r_sa_gen.json()['schedule_id']}/export.json").status_code == 200


# ==============================================================================
# A1 + M5 — Verificação de e-mail aditiva e compatível com produção/testes
# ==============================================================================


def test_a1_email_verification_flow_and_env_toggle(tmp_path, monkeypatch):
    db, _, client = _load_app(tmp_path, monkeypatch)

    # Modo padrão em teste/log_fallback: verificação desabilitada (email_verified=True)
    r_cfg_off = client.get("/api/public/signup-config")
    assert r_cfg_off.status_code == 200
    assert r_cfg_off.json()["email_verification_required"] is False

    r_s_off = _signup(client, 1)
    assert r_s_off.status_code == 200
    assert r_s_off.json()["email_verified"] is True
    assert r_s_off.json()["email_verification_required"] is False

    # Ativando REQUIRE_EMAIL_VERIFICATION=true (ou e-mail transacional real)
    monkeypatch.setenv("REQUIRE_EMAIL_VERIFICATION", "true")
    mailer.clear_dev_outbox()

    r_cfg_on = client.get("/api/public/signup-config")
    assert r_cfg_on.json()["email_verification_required"] is True

    r_s_on = _signup(client, 2)
    assert r_s_on.status_code == 200, r_s_on.text
    body = r_s_on.json()
    st_id = body["station"]["id"]
    assert body["email_verified"] is False
    assert body["email_verification_required"] is True

    # Link de verificação enviado no e-mail de boas-vindas
    outbox = mailer.get_dev_outbox()
    assert len(outbox) == 1
    m = re.search(r"/api/verify-email\?token=([A-Za-z0-9_\-]+)", outbox[0]["text"])
    assert m is not None, outbox[0]["text"]
    first_token = m.group(1)

    # Antes de confirmar o e-mail: /generate bloqueado com 403
    r_gen_blocked = _generate(client, st_id)
    assert r_gen_blocked.status_code == 403
    assert "confirme seu e-mail" in r_gen_blocked.json()["detail"].lower()

    # Reenvio invalida o token anterior e gera um novo
    mailer.clear_dev_outbox()
    r_resend = client.post("/api/auth/resend-verification")
    assert r_resend.status_code == 200, r_resend.text
    outbox2 = mailer.get_dev_outbox()
    assert len(outbox2) == 1
    m2 = re.search(r"/api/verify-email\?token=([A-Za-z0-9_\-]+)", outbox2[0]["text"])
    assert m2 is not None
    second_token = m2.group(1)
    assert second_token != first_token

    # Token antigo foi invalidado
    assert client.post("/api/verify-email", json={"token": first_token}).status_code == 400

    # Confirma via GET /api/verify-email?token=... (JSON e idempotência HTML)
    r_ver = client.get(
        f"/api/verify-email?token={second_token}",
        headers={"Accept": "application/json"},
    )
    assert r_ver.status_code == 200, r_ver.text
    assert r_ver.json()["email_verified"] is True
    assert r_ver.json()["already_verified"] is False

    # Re-clicando o link já confirmado retorna HTML 200 amigável
    r_ver_html = client.get(f"/api/verify-email?token={second_token}", headers={"Accept": "text/html"})
    assert r_ver_html.status_code == 200
    assert "confirmado" in r_ver_html.text.lower()

    # /api/me reflete verificado e /generate + /publish passam a funcionar
    assert client.get("/api/me").json()["email_verified"] is True
    r_gen_ok = _generate(client, st_id)
    assert r_gen_ok.status_code == 200, r_gen_ok.text
    assert client.post(f"/api/schedules/{r_gen_ok.json()['schedule_id']}/publish").status_code == 200


# ==============================================================================
# M5 — Cloudflare Turnstile opcional + escape HTML no mailer
# ==============================================================================


def test_m5_turnstile_optional_and_enforced_when_configured(tmp_path, monkeypatch):
    _, main_mod, client = _load_app(tmp_path, monkeypatch)

    # Sem chaves configuradas -> zero quebra
    cfg0 = client.get("/api/public/signup-config").json()
    assert cfg0["turnstile_site_key"] == ""
    assert cfg0["turnstile_enabled"] is False
    assert client.post(
        "/api/public/waitlist",
        json={"name": "Carlos Silva", "station_name": "Posto Zero", "email": "carlos@zero.com.br"},
    ).status_code == 200

    # Configurando chaves Turnstile
    monkeypatch.setenv("TURNSTILE_SITE_KEY", "0x4AAAAAAA_test_site_key")
    monkeypatch.setenv("TURNSTILE_SECRET_KEY", "0x4AAAAAAA_test_secret_key")

    cfg1 = client.get("/api/public/signup-config").json()
    assert cfg1["turnstile_site_key"] == "0x4AAAAAAA_test_site_key"
    assert cfg1["turnstile_enabled"] is True

    calls: list[tuple[str, str]] = []

    def _fake_siteverify(secret: str, token: str, remote_ip: str = ""):
        calls.append((secret, token))
        return {"success": token == "valid-turnstile-token"}

    monkeypatch.setattr(main_mod, "_call_turnstile_siteverify", _fake_siteverify)

    # Sem token -> 400 tanto em /api/signup quanto em /api/public/waitlist
    assert _signup(client, 1).status_code == 400
    assert client.post(
        "/api/public/waitlist",
        json={"name": "Ana Lima", "station_name": "Posto Um", "email": "ana@um.com.br"},
    ).status_code == 400

    # Token inválido -> 400
    assert _signup(client, 1, turnstile_token="bad-token").status_code == 400
    assert client.post(
        "/api/public/waitlist",
        json={"name": "Ana Lima", "station_name": "Posto Um", "email": "ana@um.com.br", "turnstile_token": "bad-token"},
    ).status_code == 400

    # Token válido -> 200
    assert _signup(client, 1, turnstile_token="valid-turnstile-token").status_code == 200
    assert client.post(
        "/api/public/waitlist",
        json={"name": "Ana Lima", "station_name": "Posto Um", "email": "ana@um.com.br", "turnstile_token": "valid-turnstile-token"},
    ).status_code == 200
    assert len(calls) == 4


def test_m5_mailer_html_escaping():
    mailer.clear_dev_outbox()
    mailer.send_welcome_email(
        to_email="gestor@posto.com.br",
        username="<b>hacker</b>",
        org_name="<script>alert(1)</script>",
        trial_days=14,
        promo_code="<img src=x>",
        verify_url="https://app.escalalegal.com.br/api/verify-email?token=abc&x=1",
    )
    msg = mailer.get_dev_outbox()[-1]
    assert "<script>" not in msg["html"]
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in msg["html"]
    assert "&lt;b&gt;hacker&lt;/b&gt;" in msg["html"]
    assert "&lt;img src=x&gt;" in msg["html"]


# ==============================================================================
# A3 — Fechamento de todos os furos do limite 45 frentistas distintos / 30d
# ==============================================================================


def test_a3_distinct_employees_30d_closes_all_bypass_vectors(tmp_path, monkeypatch):
    db, main_mod, client = _load_app(tmp_path, monkeypatch)

    # Verifica tradução PostgreSQL para as novas tabelas idempotentes
    pg_sql_usage, expects_ret_u = db._translate_sql_for_postgres(
        "INSERT OR IGNORE INTO station_employee_usage (station_id, identity_key, cpf_norm, reg_norm, name_norm, first_seen_at, last_seen_at) VALUES (?, ?, ?, ?, ?, ?, ?)"
    )
    assert "ON CONFLICT DO NOTHING" in pg_sql_usage and expects_ret_u is False
    pg_sql_wh, expects_ret_w = db._translate_sql_for_postgres(
        "INSERT OR IGNORE INTO billing_webhook_events (event_id, event_type, payment_id, subscription_id, organization_id, received_at) VALUES (?, ?, ?, ?, NULL, ?)"
    )
    assert "ON CONFLICT DO NOTHING" in pg_sql_wh and expects_ret_w is False

    # Normalização robusta de acentos, espaços extras, CPF e matrícula
    count_norm = main_mod._count_distinct_employee_identities(
        [
            ("", "", "José  da Silva"),
            ("", "", "jose da silva"),
            ("123.456.789-01", "", "Carlos A"),
            ("12345678901", "", "Carlos A. Jr"),
            ("", "MAT-001", "Pedro"),
            ("", "mat001", "Pedro H"),
        ]
    )
    assert count_norm == 3

    # Cria cliente pago (posto_unico -> 30/posto, 45 distintos em 30 dias)
    r_s = _signup(client, 1)
    assert r_s.status_code == 200, r_s.text
    org_id = r_s.json()["organization"]["id"]
    st_id = r_s.json()["station"]["id"]
    now_iso = datetime.now(timezone.utc).isoformat()
    with db.get_conn() as conn:
        conn.execute(
            "UPDATE organizations SET plan = 'posto_unico', status = 'active', first_paid_at = ? WHERE id = ?",
            (now_iso, org_id),
        )
        conn.execute("UPDATE stations SET billing_status = 'active' WHERE organization_id = ?", (org_id,))

    # Bypass 1: save_to_history=False NÃO escapa da contagem de 30 dias
    batch_a = _make_employees(25, prefix="TurnoA", start_idx=1)
    r_a = _generate(client, st_id, employees=batch_a, save_to_history=False)
    assert r_a.status_code == 200, r_a.text

    # Tentar gerar mais 21 distintos (25 + 21 = 46 > 45) mesmo com save_to_history=False -> 402
    batch_b_over = _make_employees(21, prefix="TurnoB", start_idx=1)
    r_b_over = _generate(client, st_id, employees=batch_b_over, save_to_history=False)
    assert r_b_over.status_code == 402
    assert "45" in r_b_over.json()["detail"]

    # Bypass 2: PUT /api/stations/{id}/config também valida o limite de 45/30d
    r_cfg_over = client.put(
        f"/api/stations/{st_id}/config",
        json={"shifts": _make_shifts(1), "employees": batch_b_over},
    )
    assert r_cfg_over.status_code == 402
    assert "45" in r_cfg_over.json()["detail"]

    # Bypass 3: gerar escala salva com 20 novos (25 + 20 = 45 -> permitido), depois DELETAR a escala
    batch_b_ok = _make_employees(20, prefix="TurnoB", start_idx=1)
    r_b_ok = _generate(client, st_id, employees=batch_b_ok, save_to_history=True)
    assert r_b_ok.status_code == 200, r_b_ok.text
    sched_id = r_b_ok.json()["schedule_id"]

    # Exclui a escala — os 20 frentistas continuam registrados em station_employee_usage
    r_del = client.delete(f"/api/schedules/{sched_id}")
    assert r_del.status_code == 200, r_del.text

    # Tentar adicionar apenas 1 frentista novo (45 + 1 = 46 > 45) falha em /config e /generate!
    batch_c = _make_employees(1, prefix="ExtraPosDelete", start_idx=1)
    assert client.put(
        f"/api/stations/{st_id}/config",
        json={"shifts": _make_shifts(1), "employees": batch_c},
    ).status_code == 402
    assert _generate(client, st_id, employees=batch_c, save_to_history=False).status_code == 402

    # Mas gerar de novo com frentistas já contados (batch_b_ok) continua funcionando (45 <= 45)
    r_sched2 = _generate(client, st_id, employees=batch_b_ok[:2], save_to_history=True)
    assert r_sched2.status_code == 200, r_sched2.text
    sched2_id = r_sched2.json()["schedule_id"]
    days_payload = [{"date": d["date"], "assignments": d["assignments"]} for d in r_sched2.json()["days"]]

    # Bypass 4: PUT /schedules/{id}, POST /repair/plan e POST /retify bloqueiam quando histórico + equipe > 45
    with db.get_conn() as conn:
        conn.execute(
            """
            INSERT INTO station_employee_usage (station_id, identity_key, cpf_norm, reg_norm, name_norm, first_seen_at, last_seen_at)
            VALUES (?, 'name:infiltrador 46', '', '', 'infiltrador 46', ?, ?)
            """,
            (st_id, now_iso, now_iso),
        )

    assert client.put(f"/api/schedules/{sched2_id}", json={"days": days_payload}).status_code == 402
    assert client.post(
        f"/api/schedules/{sched2_id}/repair/plan",
        json={"days": days_payload, "mode": "auto"},
    ).status_code == 402
    assert client.post(
        f"/api/schedules/{sched2_id}/retify",
        json={"days": days_payload, "reason": "Ajuste operacional teste", "source": "manual"},
    ).status_code == 402

    # Superadmin nunca é bloqueado pelo limite de 45/30d
    _login(client, "admin", "AdminHardening123!")
    r_sa_st = client.post("/api/stations", json={"name": "Posto SA 45", "code": "SA45"})
    assert r_sa_st.status_code == 200
    sa_sid = r_sa_st.json()["id"]
    with db.get_conn() as conn:
        for i in range(50):
            conn.execute(
                """
                INSERT INTO station_employee_usage (station_id, identity_key, cpf_norm, reg_norm, name_norm, first_seen_at, last_seen_at)
                VALUES (?, ?, '', '', ?, ?, ?)
                """,
                (sa_sid, f"name:sa emp {i}", f"sa emp {i}", now_iso, now_iso),
            )
    assert _generate(client, sa_sid, employees=_make_employees(2, prefix="SAExtra")).status_code == 200


# ==============================================================================
# A4 — Bloqueio de downgrade mantendo postos extras e respeito ao max_stations real
# ==============================================================================


def test_a4_prevent_downgrade_keeping_extra_stations_and_enforce_webhook_max(tmp_path, monkeypatch):
    db, main_mod, client = _load_app(tmp_path, monkeypatch)
    monkeypatch.setenv("ASAAS_WEBHOOK_TOKEN", "wh_a4_secret")
    fake_asaas = _FakeAsaasClient()
    monkeypatch.setattr(main_mod, "_get_asaas_client", lambda: fake_asaas)

    r_s = _signup(client, 1)
    assert r_s.status_code == 200
    org_id = r_s.json()["organization"]["id"]
    st1_id = r_s.json()["station"]["id"]

    # Eleva temporariamente para 5 postos (Rede) e cria mais 2 postos (total = 3 postos)
    with db.get_conn() as conn:
        conn.execute(
            "UPDATE organizations SET plan = 'rede', status = 'active', max_stations = 5, first_paid_at = ? WHERE id = ?",
            (datetime.now(timezone.utc).isoformat(), org_id),
        )
        conn.execute("UPDATE stations SET billing_status = 'active' WHERE organization_id = ?", (org_id,))

    r_st2 = client.post("/api/stations", json={"name": "Posto Extra 2", "code": "P2"})
    r_st3 = client.post("/api/stations", json={"name": "Posto Extra 3", "code": "P3"})
    assert r_st2.status_code == 200 and r_st3.status_code == 200
    st2_id = r_st2.json()["id"]
    st3_id = r_st3.json()["id"]

    # 1) Tentar contratar posto_unico (max_stations=1) com 3 postos -> HTTP 400 em ambos endpoints
    for endpoint in ("/api/billing/subscribe", "/api/billing/asaas/subscribe"):
        r_down = client.post(
            endpoint,
            json={"plan": "posto_unico", "cycle": "monthly", "billing_type": "PIX", "cpf_cnpj": "52998224725"},
        )
        assert r_down.status_code == 400, f"{endpoint}: {r_down.text}"
        detail = r_down.json()["detail"].lower()
        assert "posto" in detail and ("remova" in detail or "compatível" in detail)

    # 2) Webhook PAYMENT_CONFIRMED para posto_unico NÃO faz max(station_count, 1); aplica max_stations = 1 real
    r_wh = client.post(
        "/api/billing/asaas/webhook",
        headers={"asaas-access-token": "wh_a4_secret"},
        json={
            "id": "evt_a4_downgrade_1",
            "event": "PAYMENT_CONFIRMED",
            "payment": {
                "id": "pay_a4_1",
                "customer": "cus_a4_1",
                "subscription": "sub_a4_1",
                "externalReference": f"org:{org_id}:plan:posto_unico:cycle:monthly",
            },
        },
    )
    assert r_wh.status_code == 200, r_wh.text
    assert r_wh.json()["max_stations"] == 1

    with db.get_conn() as conn:
        org_after = conn.execute("SELECT plan, max_stations FROM organizations WHERE id = ?", (org_id,)).fetchone()
        assert org_after["plan"] == "posto_unico"
        assert int(org_after["max_stations"]) == 1

    # Posto #1 opera normalmente; criação de novo posto e geração nos postos excedentes (#2 e #3) -> 402
    assert client.post("/api/stations", json={"name": "Posto Extra 4", "code": "P4"}).status_code == 402
    assert _generate(client, st1_id, save_to_history=False).status_code == 200
    assert _generate(client, st2_id, save_to_history=False).status_code == 402
    assert _generate(client, st3_id, save_to_history=False).status_code == 402

    # 3) POST /api/stations também respeita billing_pending_plan quando menor que max_stations atual
    with db.get_conn() as conn:
        conn.execute(
            "UPDATE organizations SET max_stations = 5, billing_pending_plan = 'posto_unico' WHERE id = ?",
            (org_id,),
        )
    assert client.post("/api/stations", json={"name": "Posto Pending Block", "code": "PPB"}).status_code == 402


# ==============================================================================
# A6 — Webhook idempotente, stale subscription, org mismatch e isolamento cross-tenant
# ==============================================================================


def test_a6_webhook_idempotency_stale_sub_and_cross_tenant_guards(tmp_path, monkeypatch):
    db, main_mod, client = _load_app(tmp_path, monkeypatch)
    monkeypatch.setenv("ASAAS_WEBHOOK_TOKEN", "wh_a6_secret")

    # Cria 2 organizações distintas
    r_o1 = _signup(client, 1)
    org1_id = r_o1.json()["organization"]["id"]
    r_o2 = _signup(client, 2)
    org2_id = r_o2.json()["organization"]["id"]

    with db.get_conn() as conn:
        conn.execute(
            """
            UPDATE organizations
            SET billing_customer_id = 'cus_org1', billing_subscription_id = 'sub_new_1',
                status = 'active', plan = 'rede', max_stations = 5, first_paid_at = ?
            WHERE id = ?
            """,
            (datetime.now(timezone.utc).isoformat(), org1_id),
        )
        conn.execute("UPDATE stations SET billing_status = 'active' WHERE organization_id = ?", (org1_id,))

    # 1) Deduplicação por event.id
    evt_payload = {
        "id": "evt_unique_9001",
        "event": "PAYMENT_CONFIRMED",
        "payment": {
            "id": "pay_9001",
            "customer": "cus_org1",
            "subscription": "sub_new_1",
            "externalReference": f"org:{org1_id}:plan:rede:cycle:monthly",
        },
    }
    r1 = client.post("/api/billing/asaas/webhook", headers={"asaas-access-token": "wh_a6_secret"}, json=evt_payload)
    assert r1.status_code == 200
    assert r1.json().get("duplicate") is not True

    r2 = client.post("/api/billing/asaas/webhook", headers={"asaas-access-token": "wh_a6_secret"}, json=evt_payload)
    assert r2.status_code == 200
    assert r2.json()["duplicate"] is True
    assert r2.json()["reason"] == "duplicate_event"

    # 2) Deduplicação determinística (sem event.id, por event + payment.id + subscription + dateUpdated)
    det_payload = {
        "event": "PAYMENT_RECEIVED",
        "payment": {
            "id": "pay_det_1",
            "customer": "cus_org1",
            "subscription": "sub_new_1",
            "dateUpdated": "2026-12-18 10:00:00",
            "externalReference": f"org:{org1_id}:plan:rede:cycle:monthly",
        },
    }
    rd1 = client.post("/api/billing/asaas/webhook", headers={"asaas-access-token": "wh_a6_secret"}, json=det_payload)
    assert rd1.status_code == 200 and rd1.json().get("duplicate") is not True
    rd2 = client.post("/api/billing/asaas/webhook", headers={"asaas-access-token": "wh_a6_secret"}, json=det_payload)
    assert rd2.status_code == 200 and rd2.json()["duplicate"] is True

    # 3) Evento de assinatura antiga (sub_old_1 != sub_new_1) é ignorado sem rebaixar org1
    r_stale = client.post(
        "/api/billing/asaas/webhook",
        headers={"asaas-access-token": "wh_a6_secret"},
        json={
            "id": "evt_stale_del_1",
            "event": "SUBSCRIPTION_DELETED",
            "subscription": {"id": "sub_old_1", "customer": "cus_org1"},
        },
    )
    assert r_stale.status_code == 200
    assert r_stale.json()["ignored"] is True
    assert r_stale.json()["reason"] == "stale_subscription"

    with db.get_conn() as conn:
        st_org1 = conn.execute("SELECT status, billing_subscription_id FROM organizations WHERE id = ?", (org1_id,)).fetchone()
        assert st_org1["status"] == "active"
        assert st_org1["billing_subscription_id"] == "sub_new_1"

    # 4) Divergência cross-tenant de externalReference (org2 tentando afetar cus_org1) é ignorada
    r_mismatch = client.post(
        "/api/billing/asaas/webhook",
        headers={"asaas-access-token": "wh_a6_secret"},
        json={
            "id": "evt_mismatch_1",
            "event": "PAYMENT_OVERDUE",
            "payment": {
                "id": "pay_mis_1",
                "customer": "cus_org1",
                "subscription": "sub_new_1",
                "externalReference": f"org:{org2_id}:plan:posto_unico:cycle:monthly",
            },
        },
    )
    assert r_mismatch.status_code == 200
    assert r_mismatch.json()["ignored"] is True
    assert r_mismatch.json()["reason"] == "org_mismatch"

    # 5) AsaasClient.find_customer ignora cliente remoto cujo externalReference pertence a outra organização
    asaas_cli = billing.AsaasClient(api_key="test_key", env="sandbox")

    def _fake_request(method, path, payload=None, params=None):
        if params and "externalReference" in params:
            return {"data": []}
        return {
            "data": [
                {"id": "cus_other_org", "email": "shared@posto.com.br", "externalReference": "org:999"},
                {"id": "cus_legacy_noref", "email": "shared@posto.com.br", "externalReference": ""},
            ]
        }

    monkeypatch.setattr(asaas_cli, "_request", _fake_request)
    found = asaas_cli.find_customer(email="shared@posto.com.br", external_reference="org:42")
    assert found is not None and found["id"] == "cus_legacy_noref"

    def _fake_request_only_other(method, path, payload=None, params=None):
        if params and "externalReference" in params:
            return {"data": []}
        return {"data": [{"id": "cus_other_org", "email": "shared@posto.com.br", "externalReference": "org:999"}]}

    monkeypatch.setattr(asaas_cli, "_request", _fake_request_only_other)
    assert asaas_cli.find_customer(email="shared@posto.com.br", external_reference="org:42") is None

    # 6) Subscribe recria cliente se o provedor retornar um customer_id já vinculado a outra org no banco
    fake_shared = _FakeAsaasClient(customer_id="cus_org1", sub_prefix="sub_org2")
    monkeypatch.setattr(main_mod, "_get_asaas_client", lambda: fake_shared)
    # Logado atualmente como gestor_blind_2 (org2_id)
    r_sub_o2 = client.post(
        "/api/billing/subscribe",
        json={"plan": "posto_unico", "cycle": "monthly", "billing_type": "PIX", "cpf_cnpj": "52998224725"},
    )
    assert r_sub_o2.status_code == 200, r_sub_o2.text
    assert r_sub_o2.json()["customer_id"] != "cus_org1"
    assert r_sub_o2.json()["customer_id"].startswith("cus_fresh_")


# ==============================================================================
# M-cancel — Cancelamento pós-pagamento com first_paid_at e proteção de contas beta
# ==============================================================================


def test_mcancel_first_paid_at_and_beta_without_trial_deadline(tmp_path, monkeypatch):
    db, main_mod, client = _load_app(tmp_path, monkeypatch)
    monkeypatch.setenv("ASAAS_WEBHOOK_TOKEN", "wh_mcancel_secret")
    fake_asaas = _FakeAsaasClient(customer_id="cus_mc_1", sub_prefix="sub_mc")
    monkeypatch.setattr(main_mod, "_get_asaas_client", lambda: fake_asaas)

    # Caso 1: Org paga -> recebe evento não mapeado (PAYMENT_CREATED) que sobrescreve billing_last_event -> cancela
    r_s1 = _signup(client, 1)
    assert r_s1.status_code == 200
    org1_id = r_s1.json()["organization"]["id"]

    r_sub = client.post(
        "/api/billing/subscribe",
        json={"plan": "posto_unico", "cycle": "monthly", "billing_type": "PIX", "cpf_cnpj": "52998224725"},
    )
    assert r_sub.status_code == 200
    sub_id = r_sub.json()["subscription_id"]

    # Confirma pagamento -> grava first_paid_at
    r_conf = client.post(
        "/api/billing/asaas/webhook",
        headers={"asaas-access-token": "wh_mcancel_secret"},
        json={
            "id": "evt_mc_paid_1",
            "event": "PAYMENT_CONFIRMED",
            "payment": {"id": "pay_mc_1", "customer": "cus_mc_1", "subscription": sub_id},
        },
    )
    assert r_conf.status_code == 200

    # Evento não mapeado (ex.: PAYMENT_CREATED do próximo mês) sobrescreve billing_last_event
    r_created = client.post(
        "/api/billing/asaas/webhook",
        headers={"asaas-access-token": "wh_mcancel_secret"},
        json={
            "id": "evt_mc_created_2",
            "event": "PAYMENT_CREATED",
            "payment": {"id": "pay_mc_2", "customer": "cus_mc_1", "subscription": sub_id},
        },
    )
    assert r_created.status_code == 200

    with db.get_conn() as conn:
        row1 = conn.execute("SELECT billing_last_event, first_paid_at FROM organizations WHERE id = ?", (org1_id,)).fetchone()
        assert row1["billing_last_event"] == "PAYMENT_CREATED"
        assert row1["first_paid_at"] is not None

    # Ao cancelar, deve ir para past_due (bloqueando com 402), NÃO voltar para trial!
    r_can = client.post("/api/billing/asaas/cancel")
    assert r_can.status_code == 200, r_can.text
    assert r_can.json()["organization"]["status"] == "past_due"
    assert r_can.json()["organization"]["has_confirmed_payment"] is True

    # Reset-billing pelo superadmin limpa first_paid_at
    _login(client, "admin", "AdminHardening123!")
    r_rst = client.post(f"/api/superadmin/organizations/{org1_id}/reset-billing", json={})
    assert r_rst.status_code == 200, r_rst.text
    with db.get_conn() as conn:
        row1_rst = conn.execute("SELECT first_paid_at, status FROM organizations WHERE id = ?", (org1_id,)).fetchone()
        assert row1_rst["first_paid_at"] is None
        assert row1_rst["status"] == "trial"

    # Caso 2: Conta Beta (trial_ends_at=NULL, cortesia expirada) cria assinatura pendente e cancela sem pagar
    # NÃO pode virar trial sem prazo; deve ir para past_due!
    r_s2 = _signup(client, 2)
    assert r_s2.status_code == 200
    org2_id = r_s2.json()["organization"]["id"]
    past_iso = (datetime.now(timezone.utc) - timedelta(days=2)).isoformat()
    with db.get_conn() as conn:
        conn.execute(
            """
            UPDATE organizations
            SET status = 'active', plan = 'posto_unico', trial_ends_at = NULL,
                complimentary_active = 1, complimentary_until = ?
            WHERE id = ?
            """,
            (past_iso, org2_id),
        )

    fake_asaas2 = _FakeAsaasClient(customer_id="cus_mc_2", sub_prefix="sub_mc2")
    monkeypatch.setattr(main_mod, "_get_asaas_client", lambda: fake_asaas2)
    r_sub2 = client.post(
        "/api/billing/subscribe",
        json={"plan": "posto_unico", "cycle": "monthly", "billing_type": "PIX", "cpf_cnpj": "52998224725"},
    )
    assert r_sub2.status_code == 200, r_sub2.text

    r_can2 = client.post("/api/billing/asaas/cancel")
    assert r_can2.status_code == 200, r_can2.text
    assert r_can2.json()["organization"]["status"] == "past_due"
    assert client.get("/api/me").json()["billing_expired_lock"] is True

    # Caso 3: Conta Trial normal (com trial_ends_at futuro válido) cancela assinatura pendente antes de pagar -> volta para trial
    r_s3 = _signup(client, 3)
    assert r_s3.status_code == 200
    fake_asaas3 = _FakeAsaasClient(customer_id="cus_mc_3", sub_prefix="sub_mc3")
    monkeypatch.setattr(main_mod, "_get_asaas_client", lambda: fake_asaas3)
    assert client.post(
        "/api/billing/subscribe",
        json={"plan": "posto_unico", "cycle": "monthly", "billing_type": "PIX", "cpf_cnpj": "52998224725"},
    ).status_code == 200
    r_can3 = client.post("/api/billing/asaas/cancel")
    assert r_can3.status_code == 200, r_can3.text
    assert r_can3.json()["organization"]["status"] == "trial"
