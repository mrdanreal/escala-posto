import io
import json
import sqlite3
import urllib.error
from datetime import datetime, timedelta, timezone

import pytest

import billing
from test_api import _load_app_with_tmp_db


def _signup_org(
    client,
    org_name: str,
    station_name: str,
    username: str,
    email: str,
    password: str = "SenhaSegura123",
    promo_code: str = "",
    invite_code: str = "",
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
            "invite_code": invite_code,
            "accepted_terms": True,
        },
    )


class _FakeHTTPResponse:
    def __init__(self, body: dict, status: int = 200):
        self._raw = json.dumps(body).encode("utf-8")
        self.status = status

    def read(self):
        return self._raw

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        return False


_SAMPLE_PNG_B64 = (
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)
_SAMPLE_PIX_PAYLOAD = (
    "00020101021226730014br.gov.bcb.pix2551pix-h.exemplo.com.br/qr/v2/abc123def456"
    "5204000053039865802BR5913ESCALA LEGAL6009SAO PAULO62070503***6304ABCD"
)


class _FakeAsaasClient:
    """Stub determinístico do AsaasClient para testes de endpoints sem chamadas externas."""

    def __init__(self, env: str = "sandbox", emit_nfse: bool = False):
        self.env = env
        self.emit_nfse = emit_nfse
        self.calls: list[tuple[str, dict]] = []
        self.customer_seq = 0
        self.sub_seq = 0
        self.sub_meta: dict[str, dict] = {}
        self.pix_qr_override: object = None
        self.pix_qr_error: Exception | None = None

    def get_or_create_customer(self, **kwargs):
        self.calls.append(("get_or_create_customer", kwargs))
        if kwargs.get("existing_customer_id"):
            return {"id": kwargs["existing_customer_id"]}
        self.customer_seq += 1
        return {"id": f"cus_fake_{self.customer_seq}", "name": kwargs.get("name")}

    def create_subscription(self, **kwargs):
        self.calls.append(("create_subscription", kwargs))
        self.sub_seq += 1
        sub_id = f"sub_fake_{self.sub_seq}"
        self.sub_meta[sub_id] = {
            "billingType": kwargs["billing_type"],
            "value": kwargs["value"],
            "dueDate": kwargs.get("next_due_date", "2026-12-20"),
        }
        return {
            "id": sub_id,
            "customer": kwargs["customer_id"],
            "billingType": kwargs["billing_type"],
            "value": kwargs["value"],
            "cycle": kwargs["cycle"],
            "status": "ACTIVE",
        }

    def list_subscription_payments(self, subscription_id: str, limit: int = 5):
        self.calls.append(("list_subscription_payments", {"subscription_id": subscription_id, "limit": limit}))
        meta = self.sub_meta.get(subscription_id, {})
        return [
            {
                "id": f"pay_for_{subscription_id}",
                "status": "PENDING",
                "billingType": meta.get("billingType", "PIX"),
                "value": meta.get("value", 149.00),
                "dueDate": meta.get("dueDate", "2026-12-20"),
                "invoiceUrl": f"https://sandbox.asaas.com/i/{subscription_id}",
                "bankSlipUrl": f"https://sandbox.asaas.com/b/pdf/{subscription_id}",
            }
        ]

    def get_payment_pix_qrcode(self, payment_id: str):
        self.calls.append(("get_payment_pix_qrcode", {"payment_id": payment_id}))
        if self.pix_qr_error is not None:
            raise self.pix_qr_error
        if self.pix_qr_override is not None:
            return self.pix_qr_override
        return {
            "payment_id": payment_id,
            "encoded_image": _SAMPLE_PNG_B64,
            "payload": f"{_SAMPLE_PIX_PAYLOAD}:{payment_id}",
            "expiration_date": "2026-12-25 23:59:59",
        }

    def cancel_subscription(self, subscription_id: str):
        self.calls.append(("cancel_subscription", {"subscription_id": subscription_id}))
        return {"deleted": True, "id": subscription_id}


def _create_schedule_for_station(client, station_id: int) -> int:
    cfg = client.get(f"/api/stations/{station_id}/config").json()
    shifts = [{"name": "Manhã", "start_hhmm": "05:00", "end_hhmm": "13:00", "break_minutes": 60, "min_staff": 1}]
    emps = [
        {"id": "E1", "name": "Carlos", "gender": "M", "fixed_shift": "Manhã", "prev_sundays_streak": 0, "prev_consecutive_days": 0, "absences": []},
        {"id": "E2", "name": "Ana", "gender": "F", "fixed_shift": "Manhã", "prev_sundays_streak": 0, "prev_consecutive_days": 0, "absences": []},
    ]
    assert client.put(f"/api/stations/{station_id}/config", json={"shifts": shifts, "employees": emps}).status_code == 200
    r_gen = client.post(
        f"/api/stations/{station_id}/generate",
        json={
            "start_date": "2026-12-21",
            "num_days": 30,
            "holidays": cfg.get("holidays", []),
            "shifts": shifts,
            "employees": emps,
            "save_to_history": True,
        },
    )
    assert r_gen.status_code == 200, r_gen.text
    return r_gen.json()["schedule_id"]


# ---------------------------------------------------------------------------
# 1. Testes unitários do cliente HTTP Asaas v3 (mockado)
# ---------------------------------------------------------------------------

def test_asaas_client_ambientes_precos_customer_assinatura_cancelamento(monkeypatch):
    monkeypatch.delenv("ASAAS_API_KEY", raising=False)
    monkeypatch.delenv("ASAAS_ENV", raising=False)
    monkeypatch.delenv("ASAAS_EMIT_NFSE", raising=False)

    assert billing.get_asaas_env() == "sandbox"
    assert billing.get_asaas_base_url() == "https://sandbox.asaas.com/api/v3"
    assert billing.is_asaas_nfse_enabled() is False

    # Sem ASAAS_API_KEY -> levanta AsaasConfigError
    unconfigured = billing.AsaasClient()
    with pytest.raises(billing.AsaasConfigError):
        unconfigured.find_customer(email="x@posto.com.br")

    # Produção e NFS-e configuráveis via env
    monkeypatch.setenv("ASAAS_ENV", "production")
    monkeypatch.setenv("ASAAS_EMIT_NFSE", "true")
    assert billing.get_asaas_base_url() == "https://api.asaas.com/v3"
    assert billing.is_asaas_nfse_enabled() is True

    # Catálogo de planos conforme docs/monetization-and-roadmap.md
    sp_u_m = billing.get_plan_charge_spec("posto_unico", "monthly")
    sp_u_y = billing.get_plan_charge_spec("posto_unico", "yearly")
    sp_r_m = billing.get_plan_charge_spec("rede", "monthly")
    sp_r_y = billing.get_plan_charge_spec("rede", "yearly")
    assert sp_u_m["value"] == 149.00 and sp_u_m["asaas_cycle"] == "MONTHLY" and sp_u_m["max_stations"] == 1
    assert sp_u_y["value"] == 1428.00 and sp_u_y["asaas_cycle"] == "YEARLY"
    assert sp_r_m["value"] == 499.00 and sp_r_m["asaas_cycle"] == "MONTHLY" and sp_r_m["max_stations"] == 5
    assert sp_r_y["value"] == 4788.00 and sp_r_y["asaas_cycle"] == "YEARLY"

    # Mock do transporte HTTP (urllib opener)
    seen_requests: list[dict] = []

    def fake_opener(req, timeout=15):
        seen_requests.append({
            "method": req.get_method(),
            "url": req.full_url,
            "headers": dict(req.header_items()),
            "body": json.loads(req.data.decode("utf-8")) if req.data else None,
        })
        if req.get_method() == "GET" and "/customers?" in req.full_url:
            return _FakeHTTPResponse({"data": []})
        if req.get_method() == "POST" and req.full_url.endswith("/customers"):
            return _FakeHTTPResponse({"id": "cus_12345", "name": "Posto Avenida"})
        if req.get_method() == "POST" and req.full_url.endswith("/subscriptions"):
            return _FakeHTTPResponse({"id": "sub_999", "status": "ACTIVE"})
        if req.get_method() == "GET" and "/subscriptions/sub_999/payments" in req.full_url:
            return _FakeHTTPResponse({"data": [{"id": "pay_1", "invoiceUrl": "https://sandbox.asaas.com/i/pay_1"}]})
        if req.get_method() == "DELETE" and req.full_url.endswith("/subscriptions/sub_999"):
            return _FakeHTTPResponse({"deleted": True, "id": "sub_999"})
        raise AssertionError(f"Unexpected request: {req.get_method()} {req.full_url}")

    cli = billing.AsaasClient(api_key="$aact_sandbox_key", env="sandbox", emit_nfse=False, opener=fake_opener)
    cust = cli.get_or_create_customer(
        name="Posto Avenida",
        email="fin@avenida.com.br",
        cpf_cnpj="12.345.678/0001-99",
        external_reference="org:7",
    )
    assert cust["id"] == "cus_12345"

    sub = cli.create_subscription(
        customer_id="cus_12345",
        billing_type="PIX",
        value=149.00,
        cycle="MONTHLY",
        next_due_date="2026-12-20",
        description="Escala Legal — Plano Posto Único (Mensal)",
        external_reference="org:7:plan:posto_unico:cycle:monthly",
    )
    assert sub["id"] == "sub_999"

    pays = cli.list_subscription_payments("sub_999")
    inv_url, _ = billing.extract_payment_link(sub, pays)
    assert inv_url == "https://sandbox.asaas.com/i/pay_1"

    canceled = cli.cancel_subscription("sub_999")
    assert canceled["deleted"] is True

    # Verifica header access_token e payloads enviados
    assert all(r["headers"].get("Access_token") == "$aact_sandbox_key" for r in seen_requests)
    post_cust = next(r for r in seen_requests if r["method"] == "POST" and r["url"].endswith("/customers"))
    assert post_cust["body"]["cpfCnpj"] == "12345678000199"
    post_sub = next(r for r in seen_requests if r["method"] == "POST" and r["url"].endswith("/subscriptions"))
    assert post_sub["body"]["billingType"] == "PIX"
    assert post_sub["body"]["value"] == 149.00

    # Tratamento de erro HTTP com payload de erros do Asaas
    def err_opener(req, timeout=15):
        err_json = json.dumps({"errors": [{"code": "invalid_cpfCnpj", "description": "CPF/CNPJ inválido"}]}).encode("utf-8")
        raise urllib.error.HTTPError(req.full_url, 400, "Bad Request", {}, io.BytesIO(err_json))

    cli_err = billing.AsaasClient(api_key="k", env="sandbox", opener=err_opener)
    with pytest.raises(billing.AsaasAPIError) as exc_info:
        cli_err.create_customer(name="Teste", cpf_cnpj="000")
    assert exc_info.value.status_code == 400
    assert "CPF/CNPJ inválido" in str(exc_info.value)


# ---------------------------------------------------------------------------
# 2. Fluxo Asaas end-to-end: checkout, auth webhook, transições e gate HTTP 402
# ---------------------------------------------------------------------------

def test_asaas_checkout_webhook_auth_transicoes_e_gate_402(tmp_path, monkeypatch):
    _, main_mod, client = _load_app_with_tmp_db(tmp_path)
    fake_asaas = _FakeAsaasClient()

    # Sem ASAAS_WEBHOOK_TOKEN configurado -> webhook retorna 403
    monkeypatch.delenv("ASAAS_WEBHOOK_TOKEN", raising=False)
    r_no_cfg = client.post("/api/billing/asaas/webhook", json={"event": "PAYMENT_CONFIRMED"})
    assert r_no_cfg.status_code == 403

    # Com ASAAS_WEBHOOK_TOKEN configurado -> token ausente ou inválido retorna 401
    monkeypatch.setenv("ASAAS_WEBHOOK_TOKEN", "wh_secret_asaas_123")
    assert client.post("/api/billing/asaas/webhook", json={"event": "PAYMENT_CONFIRMED"}).status_code == 401
    assert client.post(
        "/api/billing/asaas/webhook",
        headers={"asaas-access-token": "wrong-token"},
        json={"event": "PAYMENT_CONFIRMED"},
    ).status_code == 401

    # Org normal se cadastra em Trial (sem cartão)
    r_s = _signup_org(client, "Rede Combustível", "Posto Sul", "admin_sul", "fin@postosul.com.br")
    assert r_s.status_code == 200, r_s.text
    org_id = r_s.json()["organization"]["id"]
    st_id = r_s.json()["station"]["id"]
    assert r_s.json()["organization"]["billing_mode"] == "trial"
    assert r_s.json()["complimentary_active"] is False

    # Consulta /api/billing/status -> Trial com CTA de assinatura e 2 planos oficiais
    st_bill = client.get("/api/billing/status")
    assert st_bill.status_code == 200
    bs = st_bill.json()
    assert bs["billing_mode"] == "trial"
    assert bs["show_subscribe_cta"] is True
    assert {p["id"] for p in bs["plans"]} == {"posto_unico", "rede"}

    # Sem ASAAS_API_KEY -> /api/billing/asaas/subscribe retorna 503
    monkeypatch.delenv("ASAAS_API_KEY", raising=False)
    r_503 = client.post(
        "/api/billing/asaas/subscribe",
        json={"plan": "rede", "cycle": "yearly", "billing_type": "PIX", "cpf_cnpj": "52998224725"},
    )
    assert r_503.status_code == 503

    # Injeta cliente Asaas mockado e inicia assinatura do plano Rede (Anual, Pix)
    monkeypatch.setattr(main_mod, "_get_asaas_client", lambda: fake_asaas)
    r_sub = client.post(
        "/api/billing/asaas/subscribe",
        json={
            "plan": "rede",
            "cycle": "yearly",
            "billing_type": "PIX",
            "cpf_cnpj": "11.222.333/0001-81",
        },
    )
    assert r_sub.status_code == 200, r_sub.text
    sub_data = r_sub.json()
    assert sub_data["subscription_id"] == "sub_fake_1"
    assert sub_data["value"] == 4788.00
    assert sub_data["invoice_url"] == "https://sandbox.asaas.com/i/sub_fake_1"
    assert sub_data["emit_nfse"] is False

    # Antes da confirmação de pagamento, posto continua em trial (gate 402 ativo)
    r_402 = client.put(
        f"/api/stations/{st_id}/integrations",
        json={"billing_status": "active", "webhook_url": "https://erp.exemplo.com/hook", "emails": [], "auto_send": True},
    )
    assert r_402.status_code == 402

    # Gera uma escala para testar API Pull depois
    _create_schedule_for_station(client, st_id)

    # Webhook PAYMENT_CONFIRMED -> ativa posto e amplia max_stations para 5 (Rede)
    r_wh_ok = client.post(
        "/api/billing/asaas/webhook",
        headers={"asaas-access-token": "wh_secret_asaas_123"},
        json={
            "event": "PAYMENT_CONFIRMED",
            "payment": {
                "id": "pay_1",
                "customer": "cus_fake_1",
                "subscription": "sub_fake_1",
                "externalReference": f"org:{org_id}:plan:rede:cycle:yearly",
                "invoiceUrl": "https://sandbox.asaas.com/i/sub_fake_1",
            },
        },
    )
    assert r_wh_ok.status_code == 200
    assert r_wh_ok.json()["billing_status"] == "active"

    # Agora integrações estão liberadas (gera API token + pull retorna 200)
    r_int = client.put(
        f"/api/stations/{st_id}/integrations",
        json={
            "billing_status": "active",
            "webhook_url": "https://erp.exemplo.com/hook",
            "emails": ["dp@postosul.com.br"],
            "auto_send": True,
            "rotate_api_token": True,
        },
    )
    assert r_int.status_code == 200, r_int.text
    api_token = r_int.json()["plain_api_token"]
    assert api_token.startswith("el_")

    r_pull = client.get(
        f"/api/integrations/stations/{st_id}/latest-export.json",
        headers={"Authorization": f"Bearer {api_token}"},
    )
    assert r_pull.status_code == 200

    # Billing status agora é asaas_active com max_stations=5
    bs_active = client.get("/api/billing/status").json()
    assert bs_active["billing_mode"] == "asaas_active"
    assert bs_active["organization"]["max_stations"] == 5
    assert bs_active["show_subscribe_cta"] is False

    # Webhook PAYMENT_OVERDUE -> rebaixa para past_due e ativa gate HTTP 402
    r_wh_od = client.post(
        "/api/billing/asaas/webhook",
        headers={"asaas-access-token": "wh_secret_asaas_123"},
        json={"event": "PAYMENT_OVERDUE", "payment": {"customer": "cus_fake_1", "subscription": "sub_fake_1"}},
    )
    assert r_wh_od.status_code == 200
    assert r_wh_od.json()["billing_status"] == "past_due"
    assert client.get(
        f"/api/integrations/stations/{st_id}/latest-export.json",
        headers={"Authorization": f"Bearer {api_token}"},
    ).status_code == 402
    assert client.get("/api/billing/status").json()["billing_mode"] == "past_due"

    # Webhook PAYMENT_RECEIVED -> reativa imediatamente para active (pull volta a 200)
    r_wh_rec = client.post(
        "/api/billing/asaas/webhook",
        headers={"asaas-access-token": "wh_secret_asaas_123"},
        json={"event": "PAYMENT_RECEIVED", "payment": {"customer": "cus_fake_1", "subscription": "sub_fake_1"}},
    )
    assert r_wh_rec.status_code == 200
    assert r_wh_rec.json()["billing_status"] == "active"
    assert client.get(
        f"/api/integrations/stations/{st_id}/latest-export.json",
        headers={"Authorization": f"Bearer {api_token}"},
    ).status_code == 200

    # Webhook PAYMENT_REFUNDED -> suspended + gate 402
    r_wh_ref = client.post(
        "/api/billing/asaas/webhook",
        headers={"asaas-access-token": "wh_secret_asaas_123"},
        json={"event": "PAYMENT_REFUNDED", "payment": {"customer": "cus_fake_1", "subscription": "sub_fake_1"}},
    )
    assert r_wh_ref.status_code == 200
    assert r_wh_ref.json()["billing_status"] == "suspended"
    assert client.get(f"/api/stations/{st_id}/integrations").json()["billing_status"] == "suspended"
    assert client.get(
        f"/api/integrations/stations/{st_id}/latest-export.json",
        headers={"Authorization": f"Bearer {api_token}"},
    ).status_code == 402

    # Reativa e testa SUBSCRIPTION_DELETED -> suspended + gate 402 (sem travar login)
    assert client.post(
        "/api/billing/asaas/webhook",
        headers={"asaas-access-token": "wh_secret_asaas_123"},
        json={"event": "PAYMENT_CONFIRMED", "payment": {"customer": "cus_fake_1", "subscription": "sub_fake_1"}},
    ).status_code == 200
    r_wh_del = client.post(
        "/api/billing/asaas/webhook",
        headers={"asaas-access-token": "wh_secret_asaas_123"},
        json={"event": "SUBSCRIPTION_DELETED", "subscription": {"id": "sub_fake_1", "customer": "cus_fake_1"}},
    )
    assert r_wh_del.status_code == 200
    assert r_wh_del.json()["billing_status"] == "suspended"
    assert client.get(
        f"/api/integrations/stations/{st_id}/latest-export.json",
        headers={"Authorization": f"Bearer {api_token}"},
    ).status_code == 402
    # Admin ainda consegue consultar /api/billing/status para re-assinar
    assert client.get("/api/billing/status").status_code == 200


# ---------------------------------------------------------------------------
# 3. Cortesia / Beta Gratuito no Superadmin: ativação, proteção contra webhook e revogação
# ---------------------------------------------------------------------------

def test_superadmin_cortesia_beta_ativar_proteger_webhook_e_revogar(tmp_path, monkeypatch):
    _, main_mod, client = _load_app_with_tmp_db(tmp_path)
    monkeypatch.setenv("ASAAS_WEBHOOK_TOKEN", "wh_secret_beta")

    # Org se cadastra em Trial
    r_s = _signup_org(client, "Rede Parceira", "Posto Parceiro 1", "admin_parc", "parc@posto.com.br")
    assert r_s.status_code == 200
    org_id = r_s.json()["organization"]["id"]
    st_id = r_s.json()["station"]["id"]
    _create_schedule_for_station(client, st_id)

    # Admin comum não pode acionar rota superadmin de cortesia
    assert client.post(
        f"/api/superadmin/organizations/{org_id}/complimentary",
        json={"active": True},
    ).status_code == 403

    # Superadmin ativa Cortesia Beta em 1 clique (com validade e motivo)
    client.post("/api/logout")
    assert client.post("/api/login", json={"username": "admin", "password": "SenhaForte123"}).status_code == 200
    until_date = (datetime.now(timezone.utc) + timedelta(days=45)).date().isoformat()
    r_comp = client.post(
        f"/api/superadmin/organizations/{org_id}/complimentary",
        json={
            "active": True,
            "complimentary_until": until_date,
            "reason": "Piloto oficial parceria contábil",
            "plan": "rede",
            "max_stations": 5,
        },
    )
    assert r_comp.status_code == 200, r_comp.text
    comp_org = r_comp.json()
    assert comp_org["complimentary_active"] is True
    assert comp_org["billing_mode"] == "complimentary"
    assert comp_org["complimentary_reason"] == "Piloto oficial parceria contábil"

    # Admin da organização tem gate 402 totalmente liberado SEM Asaas e cria 2º posto já ativo!
    client.post("/api/logout")
    assert client.post("/api/login", json={"username": "admin_parc", "password": "SenhaSegura123"}).status_code == 200
    bs = client.get("/api/billing/status").json()
    assert bs["billing_mode"] == "complimentary"
    assert bs["show_subscribe_cta"] is False
    assert bs["show_migrate_from_complimentary_cta"] is True
    assert bs["complimentary"]["active"] is True

    r_int = client.put(
        f"/api/stations/{st_id}/integrations",
        json={
            "billing_status": "active",
            "webhook_url": "https://parceiro.exemplo.com/hook",
            "emails": ["dp@posto.com.br"],
            "auto_send": True,
            "rotate_api_token": True,
        },
    )
    assert r_int.status_code == 200
    api_token = r_int.json()["plain_api_token"]
    assert client.get(
        f"/api/integrations/stations/{st_id}/latest-export.json",
        headers={"Authorization": f"Bearer {api_token}"},
    ).status_code == 200

    # Novo posto criado durante cortesia já nasce com billing_status='active'
    r_st2 = client.post("/api/stations", json={"name": "Posto Parceiro 2", "code": "P02"})
    assert r_st2.status_code == 200
    assert r_st2.json()["billing_status"] == "active"

    # Webhooks de inadimplência/cancelamento do Asaas NÃO podem rebaixar enquanto Cortesia Beta estiver ativa!
    for evt in ("PAYMENT_OVERDUE", "SUBSCRIPTION_DELETED", "PAYMENT_REFUNDED"):
        r_wh = client.post(
            "/api/billing/asaas/webhook",
            headers={"asaas-access-token": "wh_secret_beta"},
            json={"event": evt, "payment": {"externalReference": f"org:{org_id}"}},
        )
        assert r_wh.status_code == 200
        assert r_wh.json()["ignored"] is True
        assert r_wh.json()["reason"] == "complimentary_active_protected"
        assert r_wh.json()["billing_status"] == "active"

    # Gate 402 continua aberto após os webhooks negativos
    assert client.get(
        f"/api/integrations/stations/{st_id}/latest-export.json",
        headers={"Authorization": f"Bearer {api_token}"},
    ).status_code == 200

    # Superadmin revoga a Cortesia Beta em 1 clique -> gate HTTP 402 volta imediatamente!
    client.post("/api/logout")
    assert client.post("/api/login", json={"username": "admin", "password": "SenhaForte123"}).status_code == 200
    r_rev = client.post(
        f"/api/superadmin/organizations/{org_id}/complimentary",
        json={"active": False},
    )
    assert r_rev.status_code == 200
    assert r_rev.json()["complimentary_active"] is False
    assert r_rev.json()["status"] == "trial"

    assert client.get(
        f"/api/integrations/stations/{st_id}/latest-export.json",
        headers={"Authorization": f"Bearer {api_token}"},
    ).status_code == 402


# ---------------------------------------------------------------------------
# 4. Gerador de Cupons Beta (validade obrigatória, sem perpétuos) + Signup sem fricção
# ---------------------------------------------------------------------------

def test_cupons_beta_gerador_validade_obrigatoria_e_signup_auto_liberado(tmp_path):
    database, _, client = _load_app_with_tmp_db(tmp_path)
    assert client.post("/api/login", json={"username": "admin", "password": "SenhaForte123"}).status_code == 200

    # 1) Rejeita criação sem validade para resgate (nem valid_until nem redeem_days) -> 422
    r_no_deadline = client.post(
        "/api/superadmin/beta-coupons",
        json={"plan": "posto_unico", "complimentary_days": 60, "max_uses": 1},
    )
    assert r_no_deadline.status_code == 422

    # 2) Rejeita criação sem duração de cortesia (complimentary_days) -> 422
    r_no_comp = client.post(
        "/api/superadmin/beta-coupons",
        json={"plan": "posto_unico", "redeem_days": 15, "max_uses": 1},
    )
    assert r_no_comp.status_code == 422

    # 3) Rejeita complimentary_days <= 0 -> 422
    r_zero_comp = client.post(
        "/api/superadmin/beta-coupons",
        json={"plan": "posto_unico", "redeem_days": 15, "complimentary_days": 0, "max_uses": 1},
    )
    assert r_zero_comp.status_code == 422

    # 4) Rejeita valid_until no passado -> 400
    past_date = (datetime.now(timezone.utc) - timedelta(days=2)).date().isoformat()
    r_past = client.post(
        "/api/superadmin/beta-coupons",
        json={"plan": "posto_unico", "valid_until": past_date, "complimentary_days": 30, "max_uses": 1},
    )
    assert r_past.status_code == 400

    # 5) Gera cupom com auto-geração de código não-previsível (PILOTO-XXXX-XXXX), 15d p/ resgate, 90d de cortesia, 1 uso
    r_gen = client.post(
        "/api/superadmin/beta-coupons",
        json={
            "prefix": "PILOTO",
            "description": "Convite individual Rede Norte",
            "plan": "rede",
            "max_stations": 5,
            "max_uses": 1,
            "redeem_days": 15,
            "complimentary_days": 90,
        },
    )
    assert r_gen.status_code == 200, r_gen.text
    coupon = r_gen.json()
    code = coupon["code"]
    assert code.startswith("PILOTO-") and len(code.split("-")) == 3
    assert coupon["complimentary_days"] == 90
    assert coupon["max_uses"] == 1
    assert coupon["invite_path"] == f"/app?convite={code}"
    assert coupon["active"] is True

    # Não permite tornar cupom perpétuo via PUT (valid_until vazio -> 400)
    assert client.put(
        f"/api/superadmin/beta-coupons/{coupon['id']}",
        json={"valid_until": ""},
    ).status_code == 400

    # Cria 2º cupom que será expirado no banco para testar bloqueio no signup
    r_gen_exp = client.post(
        "/api/superadmin/beta-coupons",
        json={"prefix": "EXP", "plan": "posto_unico", "redeem_days": 7, "complimentary_days": 30, "max_uses": 5},
    )
    assert r_gen_exp.status_code == 200
    exp_code = r_gen_exp.json()["code"]
    with database.get_conn() as conn:
        conn.execute("UPDATE beta_coupons SET valid_until = ? WHERE code = ?", (past_date, exp_code))

    # Logout para simular usuário beta clicando no link /app?convite=CODE
    client.post("/api/logout")

    # Preview público reconhece o cupom beta (case-insensitive) tanto em /api/public/promo quanto /api/public/beta-coupon
    prev = client.get(f"/api/public/promo/{code.lower()}")
    assert prev.status_code == 200
    assert prev.json()["kind"] == "beta_coupon"
    assert prev.json()["complimentary_days"] == 90
    assert prev.json()["max_stations"] == 5

    # Cupom expirado falha no preview e no signup (400)
    assert client.get(f"/api/public/promo/{exp_code}").status_code == 400
    r_signup_exp = _signup_org(client, "Org Exp", "Posto Exp", "u_exp_beta", "exp@beta.com.br", invite_code=exp_code)
    assert r_signup_exp.status_code == 400
    assert "expirado" in r_signup_exp.json()["detail"].lower()

    # Signup com cupom válido -> nasce com Cortesia Beta ativa, complimentary_until = now + 90d, posto active, sem cartão!
    before_signup = datetime.now(timezone.utc)
    r_ok = _signup_org(
        client,
        "Rede Norte Beta",
        "Posto Norte 1",
        "admin_norte",
        "norte@beta.com.br",
        invite_code=code.lower(),
    )
    after_signup = datetime.now(timezone.utc)
    assert r_ok.status_code == 200, r_ok.text
    body = r_ok.json()
    assert body["complimentary_active"] is True
    assert body["station"]["billing_status"] == "active"
    assert body["organization"]["plan"] == "rede"
    assert body["organization"]["max_stations"] == 5
    assert body["organization"]["billing_mode"] == "complimentary"
    assert body["organization"]["beta_coupon_code"] == code

    # Verifica que complimentary_until foi calculado corretamente (~90 dias a partir do resgate)
    until_dt = datetime.fromisoformat(body["complimentary_until"].replace("Z", "+00:00"))
    assert before_signup + timedelta(days=89, hours=23) <= until_dt <= after_signup + timedelta(days=90, minutes=5)

    # Sem nenhuma liberação manual do Superadmin e sem cartão, o usuário já usa integrações sem HTTP 402!
    st_id = body["station"]["id"]
    _create_schedule_for_station(client, st_id)
    r_int = client.put(
        f"/api/stations/{st_id}/integrations",
        json={
            "billing_status": "active",
            "webhook_url": "https://norte.exemplo.com/hook",
            "emails": ["contab@norte.com.br"],
            "auto_send": True,
            "rotate_api_token": True,
        },
    )
    assert r_int.status_code == 200
    token = r_int.json()["plain_api_token"]
    assert client.get(
        f"/api/integrations/stations/{st_id}/latest-export.json",
        headers={"Authorization": f"Bearer {token}"},
    ).status_code == 200

    # 2º resgate do mesmo cupom (max_uses=1) deve falhar com 400 (esgotado)
    client.post("/api/logout")
    r_dup_use = _signup_org(client, "Rede Extra", "Posto Extra", "u_extra", "extra@beta.com.br", invite_code=code)
    assert r_dup_use.status_code == 400
    assert "limite" in r_dup_use.json()["detail"].lower()


# ---------------------------------------------------------------------------
# 5. Transição Cortesia Beta -> Plano Pago Asaas & Expiração Automática
# ---------------------------------------------------------------------------

def test_transicao_cortesia_para_asaas_checkout_antecipado_e_expiracao_automatica(tmp_path, monkeypatch):
    database, main_mod, client = _load_app_with_tmp_db(tmp_path)
    monkeypatch.setenv("ASAAS_WEBHOOK_TOKEN", "wh_transicao_999")
    monkeypatch.setenv("BILLING_ALLOWED_METHODS", "PIX,BOLETO,CREDIT_CARD")
    fake_asaas = _FakeAsaasClient()
    monkeypatch.setattr(main_mod, "_get_asaas_client", lambda: fake_asaas)

    # Superadmin gera cupom beta de 5 dias (para testar aviso <= 7 dias) e outro de 30 dias (para testar expiração automática)
    assert client.post("/api/login", json={"username": "admin", "password": "SenhaForte123"}).status_code == 200
    c1 = client.post(
        "/api/superadmin/beta-coupons",
        json={"prefix": "MIG", "plan": "posto_unico", "redeem_days": 10, "complimentary_days": 5, "max_uses": 1},
    ).json()["code"]
    c2 = client.post(
        "/api/superadmin/beta-coupons",
        json={"prefix": "VENC", "plan": "posto_unico", "redeem_days": 10, "complimentary_days": 30, "max_uses": 1},
    ).json()["code"]
    client.post("/api/logout")

    # --- CENÁRIO A: Saída antecipada pelo cliente (migração durante cortesia ativa) ---
    r_a = _signup_org(client, "Posto Migração", "Posto M1", "admin_mig", "mig@posto.com.br", invite_code=c1)
    assert r_a.status_code == 200
    org_a = r_a.json()["organization"]["id"]
    st_a = r_a.json()["station"]["id"]
    _create_schedule_for_station(client, st_a)

    # Faltam <= 7 dias -> complimentary_expiring_soon == True + botão de migração disponível
    bs_a = client.get("/api/billing/status").json()
    assert bs_a["billing_mode"] == "complimentary"
    assert bs_a["complimentary"]["expiring_soon"] is True
    assert bs_a["show_migrate_from_complimentary_cta"] is True

    # Gera API token ainda na cortesia
    tok_a = client.put(
        f"/api/stations/{st_a}/integrations",
        json={"billing_status": "active", "webhook_url": "", "emails": [], "auto_send": False, "rotate_api_token": True},
    ).json()["plain_api_token"]

    # Cliente inicia checkout Asaas ANTES da cortesia vencer
    r_sub_a = client.post(
        "/api/billing/asaas/subscribe",
        json={"plan": "posto_unico", "cycle": "monthly", "billing_type": "CREDIT_CARD", "cpf_cnpj": "52998224725"},
    )
    assert r_sub_a.status_code == 200
    sub_a = r_sub_a.json()["subscription_id"]
    # Enquanto aguarda pagamento, cortesia continua ativa (não interrompe o cliente!)
    assert client.get("/api/billing/status").json()["billing_mode"] == "complimentary"

    # Asaas confirma o pagamento (PAYMENT_CONFIRMED) -> encerra cortesia e consolida assinante regular no Asaas!
    r_wh_a = client.post(
        "/api/billing/asaas/webhook",
        headers={"asaas-access-token": "wh_transicao_999"},
        json={
            "event": "PAYMENT_CONFIRMED",
            "payment": {
                "customer": "cus_fake_1",
                "subscription": sub_a,
                "externalReference": f"org:{org_a}:plan:posto_unico:cycle:monthly",
            },
        },
    )
    assert r_wh_a.status_code == 200
    assert r_wh_a.json()["complimentary_ended"] is True

    bs_a_paid = client.get("/api/billing/status").json()
    assert bs_a_paid["billing_mode"] == "asaas_active"
    assert bs_a_paid["complimentary"]["active"] is False
    assert bs_a_paid["complimentary"]["until"] is None

    # Como agora é assinante pago regular (sem cortesia ativa), futuro PAYMENT_OVERDUE funciona normalmente!
    r_wh_od = client.post(
        "/api/billing/asaas/webhook",
        headers={"asaas-access-token": "wh_transicao_999"},
        json={"event": "PAYMENT_OVERDUE", "payment": {"customer": "cus_fake_1", "subscription": sub_a}},
    )
    assert r_wh_od.status_code == 200
    assert r_wh_od.json()["billing_status"] == "past_due"
    assert client.get(
        f"/api/integrations/stations/{st_a}/latest-export.json",
        headers={"Authorization": f"Bearer {tok_a}"},
    ).status_code == 402

    # --- CENÁRIO B: Expiração automática sem intervenção manual -> reativa gate HTTP 402 ---
    client.post("/api/logout")
    r_b = _signup_org(client, "Posto Expiracao", "Posto E1", "admin_exp_auto", "expauto@posto.com.br", invite_code=c2)
    assert r_b.status_code == 200
    org_b = r_b.json()["organization"]["id"]
    st_b = r_b.json()["station"]["id"]
    _create_schedule_for_station(client, st_b)

    tok_b = client.put(
        f"/api/stations/{st_b}/integrations",
        json={"billing_status": "active", "webhook_url": "", "emails": [], "auto_send": False, "rotate_api_token": True},
    ).json()["plain_api_token"]
    assert client.get(
        f"/api/integrations/stations/{st_b}/latest-export.json",
        headers={"Authorization": f"Bearer {tok_b}"},
    ).status_code == 200

    # Avança o relógio simulando complimentary_until no passado (sem nenhuma ação manual do Superadmin)
    expired_iso = (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat()
    with database.get_conn() as conn:
        conn.execute("UPDATE organizations SET complimentary_until = ? WHERE id = ?", (expired_iso, org_b))

    # Gate HTTP 402 entra em vigor automaticamente na API Pull!
    assert client.get(
        f"/api/integrations/stations/{st_b}/latest-export.json",
        headers={"Authorization": f"Bearer {tok_b}"},
    ).status_code == 402

    # /api/billing/status já reporta cortesia expirada com CTA para assinar via Asaas
    bs_b = client.get("/api/billing/status").json()
    assert bs_b["billing_mode"] == "complimentary_expired"
    assert bs_b["complimentary"]["active"] is False
    assert bs_b["complimentary"]["expired"] is True
    assert bs_b["show_subscribe_cta"] is True

    # Cliente assina após expiração e PAYMENT_RECEIVED consolida como pagante ativo
    r_sub_b = client.post(
        "/api/billing/asaas/subscribe",
        json={"plan": "posto_unico", "cycle": "yearly", "billing_type": "BOLETO", "cpf_cnpj": "52998224725"},
    )
    assert r_sub_b.status_code == 200
    sub_b = r_sub_b.json()["subscription_id"]
    r_wh_b = client.post(
        "/api/billing/asaas/webhook",
        headers={"asaas-access-token": "wh_transicao_999"},
        json={
            "event": "PAYMENT_RECEIVED",
            "payment": {"subscription": sub_b, "externalReference": f"org:{org_b}:plan:posto_unico:cycle:yearly"},
        },
    )
    assert r_wh_b.status_code == 200
    assert r_wh_b.json()["billing_status"] == "active"
    assert client.get(
        f"/api/integrations/stations/{st_b}/latest-export.json",
        headers={"Authorization": f"Bearer {tok_b}"},
    ).status_code == 200
    bs_b_paid = client.get("/api/billing/status").json()
    assert bs_b_paid["billing_mode"] == "asaas_active"
    assert bs_b_paid["complimentary"]["expired"] is False


# ---------------------------------------------------------------------------
# 6. Compatibilidade de rotas (/ e /app) + Migração idempotente SQLite/Postgres
# ---------------------------------------------------------------------------

def test_rotas_app_e_raiz_e_migracao_idempotente_billing_beta(tmp_path):
    # Simula banco legado que já possui organizations mas SEM as novas colunas e SEM beta_coupons
    db_file = tmp_path / "escala.db"
    conn = sqlite3.connect(db_file)
    conn.executescript(
        """
        CREATE TABLE organizations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            plan TEXT NOT NULL DEFAULT 'trial',
            status TEXT NOT NULL DEFAULT 'trial',
            trial_ends_at TEXT,
            max_stations INTEGER NOT NULL DEFAULT 1,
            promo_code TEXT NOT NULL DEFAULT '',
            billing_customer_id TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            suspended_reason TEXT NOT NULL DEFAULT '',
            suspended_at TEXT
        );
        INSERT INTO organizations (name, plan, status, max_stations, created_at)
        VALUES ('Org Legada', 'corporativo', 'active', 999, '2026-01-01T00:00:00Z');
        """
    )
    conn.commit()
    conn.close()

    database, _, client = _load_app_with_tmp_db(tmp_path)
    # Migração deve ser idempotente (executar init_db novamente não falha)
    database.init_db()

    with database.get_conn() as c2:
        org_cols = database.get_table_columns(c2, "organizations")
        beta_cols = database.get_table_columns(c2, "beta_coupons")
    for col in (
        "billing_subscription_id",
        "billing_provider",
        "billing_cycle",
        "billing_invoice_url",
        "complimentary_active",
        "complimentary_until",
        "complimentary_reason",
        "beta_coupon_code",
    ):
        assert col in org_cols
    assert {"code", "valid_until", "complimentary_days", "max_uses", "used_count"}.issubset(beta_cols)

    # Tradução PostgreSQL suporta INSERT INTO beta_coupons RETURNING id
    pg_sql, ret = database._translate_sql_for_postgres(
        "INSERT INTO beta_coupons (code, valid_until, complimentary_days, created_at) VALUES (?, ?, ?, ?)"
    )
    assert pg_sql.endswith("RETURNING id") and ret is True

    # Separação Landing Page ("/") e SPA ("/app", "/app/") + presença da UI de convite/billing/superadmin
    r_root = client.get("/")
    r_app = client.get("/app")
    r_app_slash = client.get("/app/")
    assert r_root.status_code == 200
    assert "/static/landing.js" in r_root.text
    assert r_app.status_code == 200
    assert r_app_slash.status_code == 200
    assert r_app.text == r_app_slash.text
    assert 'id="adminBillingCard"' in r_app.text
    assert 'id="saPanel-beta"' in r_app.text
    assert 'id="signupPromoCode"' in r_app.text


def test_frontend_convite_url_e_ui_assinatura_cortesia_vs_trial():
    import shutil
    import subprocess
    from pathlib import Path

    node_bin = shutil.which("node")
    if not node_bin:
        pytest.skip("node não disponível no ambiente")

    app_js = Path(__file__).resolve().parent.parent / "static" / "app.js"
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
  window: { innerWidth: 1440, innerHeight: 900, location: { origin: "https://escalaposto.com.br" } },
  location: { hash: "", search: "?convite=beta-7k3m-9p2q", reload() {} },
  localStorage: { getItem() { return null; }, setItem() {}, removeItem() {} },
  URLSearchParams,
  fetch: async () => ({ ok: false, status: 401, json: async () => ({}) }),
  setTimeout, clearTimeout, Date, Math, JSON, Map, Set, Array, Object, Number, String, Boolean, RegExp, Promise,
  encodeURIComponent, decodeURIComponent,
};
sandbox.globalThis = sandbox;
const ctx = vm.createContext(sandbox);
vm.runInContext(fs.readFileSync(process.env.APP_JS_PATH, "utf8"), ctx, { filename: "static/app.js" });

const parsedInvite = vm.runInContext("_getInviteCodeFromUrl()", ctx);
const resolvedRoute = vm.runInContext("resolveInitialAuthRoute()", ctx);

// Renderiza painel em modo Cortesia Beta (expirando em 5 dias) -> sem pressão de cobrança, com data e botão de migração
const compHtml = vm.runInContext(`
  currentUser = { username: "gestor", role: "admin" };
  billingStatusCache = {
    organization: { name: "Posto Beta", plan: "rede", status: "active", max_stations: 5, billing_mode: "complimentary" },
    billing_mode: "complimentary",
    billing_label: "Cortesia Beta",
    can_manage_billing: true,
    show_subscribe_cta: false,
    show_migrate_from_complimentary_cta: true,
    complimentary: {
      active: true, effective: true, expired: false,
      until: "2026-12-20T23:59:59+00:00", days_remaining: 5, expiring_soon: true,
      reason: "Convite Beta", coupon_code: "BETA-7K3M-9P2Q"
    },
    asaas: { configured: true, env: "sandbox", emit_nfse: false, invoice_url: "" },
    plans: [
      { id: "posto_unico", name: "Posto Único", max_stations: 1, monthly_price: 149, yearly_monthly_equivalent: 119, yearly_price: 1428, features: [] },
      { id: "rede", name: "Rede (até 5 postos)", max_stations: 5, monthly_price: 499, yearly_monthly_equivalent: 399, yearly_price: 4788, popular: true, features: [] }
    ],
    station_count: 1
  };
  renderBillingPanel("adminBillingBody");
  document.getElementById("adminBillingBody").innerHTML;
`, ctx);

// Renderiza painel em modo Trial -> exibe planos e botão Assinar
const trialHtml = vm.runInContext(`
  billingStatusCache.billing_mode = "trial";
  billingStatusCache.show_subscribe_cta = true;
  billingStatusCache.complimentary.active = false;
  renderBillingPanel("adminBillingBody");
  document.getElementById("adminBillingBody").innerHTML;
`, ctx);

process.stdout.write(JSON.stringify({ parsedInvite, resolvedRoute, compHtml, trialHtml }));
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
    assert out["parsedInvite"] == "BETA-7K3M-9P2Q"
    assert out["resolvedRoute"]["mode"] == "signup"
    assert out["resolvedRoute"]["promo"] == "BETA-7K3M-9P2Q"
    assert "Cortesia / Beta Gratuito Ativo" in out["compHtml"]
    assert "20/12/2026" in out["compHtml"]
    assert "Migrar para plano pago" in out["compHtml"]
    assert "asaas" not in out["compHtml"].lower().replace("abrirmigracaocortesiaparaasaas", "")
    assert "Aviso de vencimento próximo" in out["compHtml"]
    assert "Assinar Posto Único" not in out["compHtml"]
    assert "Assinar Posto Único" in out["trialHtml"]
    assert "149,00" in out["trialHtml"]
    assert "499,00" in out["trialHtml"]


# ---------------------------------------------------------------------------
# 7. UX: Sem exposição de "Asaas" ao usuário final + atualização automática
# ---------------------------------------------------------------------------

def _strip_html_tags(html: str) -> str:
    import re

    return re.sub(r"<[^>]+>", " ", html or "")


def test_mensagens_api_e_frontend_nao_expoem_asaas_ao_usuario_final(tmp_path, monkeypatch):
    import shutil
    import subprocess
    from pathlib import Path

    _, main_mod, client = _load_app_with_tmp_db(tmp_path)
    fake_asaas = _FakeAsaasClient()

    # 1) HTML servido em /, /app, /equipe e assets HTML estáticos não citam "Asaas"
    for url in ("/", "/app", "/equipe", "/static/landing.html", "/static/index.html", "/static/crew.html"):
        r_page = client.get(url)
        assert r_page.status_code == 200
        assert "asaas" not in r_page.text.lower(), f"Exposição indevida em {url}"

    # 2) Mensagens de erro do webhook (403, 401, 400) não expõem "Asaas"
    monkeypatch.delenv("ASAAS_WEBHOOK_TOKEN", raising=False)
    r_wh_403 = client.post("/api/billing/asaas/webhook", json={"event": "PAYMENT_CONFIRMED"})
    assert r_wh_403.status_code == 403
    assert "asaas" not in r_wh_403.json()["detail"].lower()

    monkeypatch.setenv("ASAAS_WEBHOOK_TOKEN", "wh_secret_ux_123")
    r_wh_401 = client.post("/api/billing/asaas/webhook", headers={"asaas-access-token": "invalido"}, json={"event": "PAYMENT_CONFIRMED"})
    assert r_wh_401.status_code == 401
    assert "asaas" not in r_wh_401.json()["detail"].lower()

    r_wh_bad_json = client.post(
        "/api/billing/asaas/webhook",
        headers={"asaas-access-token": "wh_secret_ux_123", "Content-Type": "application/json"},
        content=b"{invalido",
    )
    assert r_wh_bad_json.status_code == 400
    assert "asaas" not in r_wh_bad_json.json()["detail"].lower()

    r_wh_no_evt = client.post(
        "/api/billing/asaas/webhook",
        headers={"asaas-access-token": "wh_secret_ux_123"},
        json={"payment": {}},
    )
    assert r_wh_no_evt.status_code == 400
    assert "asaas" not in r_wh_no_evt.json()["detail"].lower()

    # 3) Mensagens de erro da API de assinatura / cancelamento não expõem "Asaas"
    r_s = _signup_org(client, "Rede Neutro", "Posto N1", "admin_neutro", "fin@neutro.com.br")
    assert r_s.status_code == 200
    org_id = r_s.json()["organization"]["id"]

    # Sem ASAAS_API_KEY -> 503 com mensagem neutra
    monkeypatch.delenv("ASAAS_API_KEY", raising=False)
    r_503 = client.post(
        "/api/billing/asaas/subscribe",
        json={"plan": "posto_unico", "cycle": "monthly", "billing_type": "PIX", "cpf_cnpj": "52998224725"},
    )
    assert r_503.status_code == 503
    assert "asaas" not in r_503.json()["detail"].lower()

    # Cancelar sem assinatura ativa -> 400 com mensagem neutra
    r_cancel_400 = client.post("/api/billing/asaas/cancel")
    assert r_cancel_400.status_code == 400
    assert "asaas" not in r_cancel_400.json()["detail"].lower()

    # Erro HTTP do provedor contendo "Asaas" e URL externa é sanitizado na mensagem ao cliente
    def err_opener_with_vendor(req, timeout=15):
        err_json = json.dumps(
            {"errors": [{"code": "invalid_cpfCnpj", "description": "Asaas rejeitou o CPF/CNPJ informado (https://api.asaas.com/docs)"}]}
        ).encode("utf-8")
        raise urllib.error.HTTPError(req.full_url, 400, "Bad Request", {}, io.BytesIO(err_json))

    cli_err = billing.AsaasClient(api_key="k", env="sandbox", opener=err_opener_with_vendor)
    with pytest.raises(billing.AsaasAPIError) as exc_info:
        cli_err.create_customer(name="Teste", cpf_cnpj="000")
    assert "asaas" not in str(exc_info.value).lower()
    assert "CPF/CNPJ" in str(exc_info.value)

    def url_err_opener(req, timeout=15):
        raise urllib.error.URLError("Name or service not known: api.asaas.com")

    cli_net_err = billing.AsaasClient(api_key="k", env="sandbox", opener=url_err_opener)
    with pytest.raises(billing.AsaasAPIError) as net_exc:
        cli_net_err.create_customer(name="Teste")
    assert "asaas" not in str(net_exc.value).lower()

    # 4) payment_pending e billing_label em /api/billing/status ao longo de todo o ciclo
    bs_trial = client.get("/api/billing/status").json()
    assert bs_trial["payment_pending"] is False
    assert "asaas" not in bs_trial["billing_label"].lower()

    monkeypatch.setattr(main_mod, "_get_asaas_client", lambda: fake_asaas)
    r_sub = client.post(
        "/api/billing/asaas/subscribe",
        json={"plan": "rede", "cycle": "monthly", "billing_type": "PIX", "cpf_cnpj": "52998224725"},
    )
    assert r_sub.status_code == 200
    bs_pending = client.get("/api/billing/status").json()
    assert bs_pending["payment_pending"] is True
    assert "asaas" not in bs_pending["billing_label"].lower()

    r_wh_ok = client.post(
        "/api/billing/asaas/webhook",
        headers={"asaas-access-token": "wh_secret_ux_123"},
        json={
            "event": "PAYMENT_CONFIRMED",
            "payment": {"customer": "cus_fake_1", "subscription": "sub_fake_1", "externalReference": f"org:{org_id}:plan:rede:cycle:monthly"},
        },
    )
    assert r_wh_ok.status_code == 200
    bs_active = client.get("/api/billing/status").json()
    assert bs_active["billing_mode"] == "asaas_active"
    assert bs_active["payment_pending"] is False
    assert bs_active["billing_label"] == "Assinatura Ativa"
    assert "asaas" not in bs_active["billing_label"].lower()
    assert "asaas" not in bs_active["organization"]["billing_label"].lower()

    # PAYMENT_OVERDUE volta payment_pending=True; cancelamento volta payment_pending=False
    assert client.post(
        "/api/billing/asaas/webhook",
        headers={"asaas-access-token": "wh_secret_ux_123"},
        json={"event": "PAYMENT_OVERDUE", "payment": {"customer": "cus_fake_1", "subscription": "sub_fake_1"}},
    ).status_code == 200
    assert client.get("/api/billing/status").json()["payment_pending"] is True

    assert client.post("/api/billing/asaas/cancel").status_code == 200
    assert client.get("/api/billing/status").json()["payment_pending"] is False

    # 5) Auditoria de todo o texto visível renderizado pelo frontend em todos os estados de billing
    node_bin = shutil.which("node")
    if not node_bin:
        pytest.skip("node não disponível no ambiente")

    app_js = Path(__file__).resolve().parent.parent / "static" / "app.js"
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
  return {
    id, innerHTML: "", textContent: "", value: "", checked: false, disabled: false,
    className: "", classList: makeClassList(), dataset: {},
    setAttribute() {}, getAttribute() { return null; },
    querySelectorAll() { return []; }, addEventListener() {}, appendChild() {}, remove() {},
  };
}
const toasts = [];
const doc = {
  hidden: false,
  documentElement: { classList: makeClassList() },
  getElementById(id) { if (!elements[id]) elements[id] = makeEl(id); return elements[id]; },
  querySelector() { return makeEl("q"); },
  createElement() { return makeEl("dyn"); },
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
ctx.showToast = (msg, type) => toasts.push({ msg: String(msg), type });

const outputs = vm.runInContext(`
  currentUser = {
    username: "gestor", email: "fin@posto.com.br", role: "superadmin",
    organization: { name: "Posto Modelo", plan: "rede", status: "active", max_stations: 5, billing_mode: "asaas_active" }
  };
  renderSidebarOrgCard();
  const sidebarActiveHtml = document.getElementById("sidebarOrgMeta").innerHTML + " " + document.getElementById("btnSidebarBilling").textContent;

  const plans = [
    { id: "posto_unico", name: "Posto Único", max_stations: 1, monthly_price: 149, yearly_monthly_equivalent: 119, yearly_price: 1428, features: [] },
    { id: "rede", name: "Rede (até 5 postos)", max_stations: 5, monthly_price: 499, yearly_monthly_equivalent: 399, yearly_price: 4788, popular: true, features: [] }
  ];

  const samples = [];
  const modes = [
    { mode: "trial", show_subscribe_cta: true, configured: false, invoice_url: "https://pay.exemplo/1", payment_pending: true },
    { mode: "complimentary", show_subscribe_cta: false, showMigrationPlans: true, configured: true, invoice_url: "https://pay.exemplo/2", payment_pending: true },
    { mode: "asaas_active", show_subscribe_cta: false, configured: true, invoice_url: "https://pay.exemplo/3", payment_pending: false },
    { mode: "past_due", show_subscribe_cta: true, configured: true, invoice_url: "https://pay.exemplo/4", payment_pending: true },
    { mode: "complimentary_expired", show_subscribe_cta: true, configured: true, invoice_url: "https://pay.exemplo/5", payment_pending: false }
  ];

  for (const cfg of modes) {
    billingStatusCache = {
      organization: { name: "Posto Modelo", plan: "rede", status: cfg.mode === "asaas_active" ? "active" : "trial", max_stations: 5, billing_mode: cfg.mode },
      billing_mode: cfg.mode,
      billing_label: "Status",
      payment_pending: cfg.payment_pending,
      can_manage_billing: true,
      show_subscribe_cta: cfg.show_subscribe_cta,
      complimentary: { active: cfg.mode === "complimentary", effective: cfg.mode === "complimentary", expired: cfg.mode === "complimentary_expired", until: "2026-12-20T23:59:59+00:00", days_remaining: 4, expiring_soon: true, reason: "Beta", coupon_code: "BETA-1" },
      asaas: { configured: cfg.configured, env: "sandbox", emit_nfse: false, subscription_id: "sub_1", cycle: "monthly", payment_method: "PIX", invoice_url: cfg.invoice_url },
      plans,
      station_count: 1
    };
    renderBillingPanel("adminBillingBody", { showMigrationPlans: !!cfg.showMigrationPlans });
    samples.push({ name: "panel_" + cfg.mode, html: document.getElementById("adminBillingBody").innerHTML });
  }

  abrirCheckoutAsaas("rede", "monthly");
  samples.push({
    name: "checkout_modal",
    html: document.getElementById("genericModalTitle").textContent + " " + document.getElementById("genericModalBody").innerHTML + " " + document.getElementById("genericModalFooter").innerHTML
  });

  cancelarAssinaturaAsaas();
  samples.push({
    name: "cancel_modal",
    html: document.getElementById("genericModalTitle").textContent + " " + document.getElementById("genericModalBody").innerHTML + " " + document.getElementById("genericModalFooter").innerHTML
  });

  superadminOrgs = [{
    id: 1, name: "Posto X", plan: "rede", status: "active", max_stations: 5, station_count: 1, user_count: 1, legal_accepted_count: 1,
    billing_provider: "asaas", billing_cycle: "yearly", admins: []
  }];
  renderSuperadminOrgs();
  samples.push({ name: "sa_orgs", html: document.getElementById("saOrgsList").innerHTML });
  abrirModalCortesiaOrg(1);
  samples.push({ name: "sa_comp_modal", html: document.getElementById("genericModalBody").innerHTML });
  superadminSettings = {
    default_trial_days: 14, default_max_stations_trial: 1, active_terms_version: "2026.2",
    support_email: "suporte@escalalegal.com.br", public_signup_enabled: true,
    db_backend: "sqlite", email_provider: { provider: "log_fallback", configured: false, mail_from: "a@b.com" },
    asaas: { env: "sandbox", configured: false, webhook_configured: false, emit_nfse: false }
  };
  renderSuperadminSettings();
  samples.push({ name: "sa_settings", html: document.getElementById("saInfraStatusBox").innerHTML });

  ({ sidebarActiveHtml, samples });
`, ctx);

process.stdout.write(JSON.stringify({ outputs, toasts }));
"""
    proc = subprocess.run(
        [node_bin, "-e", harness],
        env={"APP_JS_PATH": str(app_js)},
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"STDOUT: {proc.stdout}\nSTDERR: {proc.stderr}"
    parsed = json.loads(proc.stdout)
    assert "asaas" not in _strip_html_tags(parsed["outputs"]["sidebarActiveHtml"]).lower()
    for sample in parsed["outputs"]["samples"]:
        visible_text = _strip_html_tags(sample["html"])
        assert "asaas" not in visible_text.lower(), f"Texto visível de '{sample['name']}' expôs Asaas: {visible_text}"


def test_frontend_polling_automatico_assinatura_visibilidade_foco_e_ativacao():
    import shutil
    import subprocess
    from pathlib import Path

    node_bin = shutil.which("node")
    if not node_bin:
        pytest.skip("node não disponível no ambiente")

    app_js = Path(__file__).resolve().parent.parent / "static" / "app.js"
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
  return {
    id, innerHTML: "", textContent: "", value: "", checked: false, disabled: false,
    className: "", classList: makeClassList(id === "genericModal" ? ["hidden"] : []), dataset: {},
    setAttribute() {}, getAttribute() { return null; },
    querySelectorAll() { return []; }, addEventListener() {}, appendChild() {}, remove() {},
  };
}

const docListeners = {};
const winListeners = {};
const intervals = new Map();
let nextIntervalId = 1;
const toasts = [];
const fetchCalls = [];

const doc = {
  hidden: false,
  documentElement: { classList: makeClassList() },
  getElementById(id) { if (!elements[id]) elements[id] = makeEl(id); return elements[id]; },
  querySelector() { return makeEl("q"); },
  createElement() { return makeEl("dyn"); },
  addEventListener(ev, fn) { (docListeners[ev] = docListeners[ev] || []).push(fn); },
};

const win = {
  innerWidth: 1440,
  innerHeight: 900,
  location: { origin: "https://escalaposto.com.br" },
  addEventListener(ev, fn) { (winListeners[ev] = winListeners[ev] || []).push(fn); },
};

const plans = [
  { id: "posto_unico", name: "Posto Único", max_stations: 1, monthly_price: 149, yearly_monthly_equivalent: 119, yearly_price: 1428, features: [] },
  { id: "rede", name: "Rede (até 5 postos)", max_stations: 5, monthly_price: 499, yearly_monthly_equivalent: 399, yearly_price: 4788, popular: true, features: [] }
];

let serverState = "trial_clean";

function buildBillingResponse() {
  if (serverState === "trial_clean") {
    return {
      organization: { id: 2, name: "Posto Teste", plan: "trial", status: "trial", max_stations: 1, billing_mode: "trial", billing_label: "Trial" },
      billing_mode: "trial", billing_label: "Trial", payment_pending: false,
      can_manage_billing: true, show_subscribe_cta: true, show_migrate_from_complimentary_cta: false,
      complimentary: { active: false, effective: false, expired: false },
      asaas: { configured: true, env: "sandbox", emit_nfse: false, subscription_id: "", invoice_url: "", pending_plan: "", last_event: "" },
      plans, station_count: 1,
      stations: [{ id: 10, name: "Posto 1", code: "P1", billing_status: "trial", integration_auto_send: false }]
    };
  }
  if (serverState === "pending_checkout") {
    return {
      organization: { id: 2, name: "Posto Teste", plan: "trial", status: "trial", max_stations: 1, billing_mode: "trial", billing_label: "Trial", billing_subscription_id: "sub_77", billing_invoice_url: "https://pay.exemplo/sub_77", billing_pending_plan: "rede", billing_last_event: "SUBSCRIPTION_CREATED" },
      billing_mode: "trial", billing_label: "Trial", payment_pending: true,
      can_manage_billing: true, show_subscribe_cta: true, show_migrate_from_complimentary_cta: false,
      complimentary: { active: false, effective: false, expired: false },
      asaas: { configured: true, env: "sandbox", emit_nfse: false, subscription_id: "sub_77", invoice_url: "https://pay.exemplo/sub_77", pending_plan: "rede", last_event: "SUBSCRIPTION_CREATED", cycle: "yearly", payment_method: "PIX" },
      plans, station_count: 1,
      stations: [{ id: 10, name: "Posto 1", code: "P1", billing_status: "trial", integration_auto_send: false }]
    };
  }
  if (serverState === "complimentary_migrating") {
    return {
      organization: { id: 2, name: "Posto Teste", plan: "rede", status: "active", max_stations: 5, billing_mode: "complimentary", billing_label: "Cortesia Beta", billing_subscription_id: "sub_88", billing_invoice_url: "https://pay.exemplo/sub_88", billing_pending_plan: "rede", billing_last_event: "SUBSCRIPTION_CREATED" },
      billing_mode: "complimentary", billing_label: "Cortesia Beta", payment_pending: true,
      can_manage_billing: true, show_subscribe_cta: false, show_migrate_from_complimentary_cta: true,
      complimentary: { active: true, effective: true, expired: false, until: "2026-12-30T23:59:59+00:00", days_remaining: 5, expiring_soon: true },
      asaas: { configured: true, env: "sandbox", emit_nfse: false, subscription_id: "sub_88", invoice_url: "https://pay.exemplo/sub_88", pending_plan: "rede", last_event: "SUBSCRIPTION_CREATED", cycle: "monthly", payment_method: "PIX" },
      plans, station_count: 1,
      stations: [{ id: 10, name: "Posto 1", code: "P1", billing_status: "active", integration_auto_send: false }]
    };
  }
  return {
    organization: { id: 2, name: "Posto Teste", plan: "rede", status: "active", max_stations: 5, billing_mode: "asaas_active", billing_label: "Assinatura Ativa", billing_subscription_id: "sub_77", billing_invoice_url: "https://pay.exemplo/sub_77", billing_pending_plan: "", billing_last_event: "PAYMENT_CONFIRMED" },
    billing_mode: "asaas_active", billing_label: "Assinatura Ativa", payment_pending: false,
    can_manage_billing: true, show_subscribe_cta: false, show_migrate_from_complimentary_cta: false,
    complimentary: { active: false, effective: false, expired: false },
    asaas: { configured: true, env: "sandbox", emit_nfse: false, subscription_id: "sub_77", invoice_url: "https://pay.exemplo/sub_77", pending_plan: "", last_event: "PAYMENT_CONFIRMED", cycle: "yearly", payment_method: "PIX" },
    plans, station_count: 1,
    stations: [{ id: 10, name: "Posto 1", code: "P1", billing_status: "active", integration_auto_send: false }]
  };
}

async function fakeFetch(url, opts) {
  fetchCalls.push({ url, method: (opts && opts.method) || "GET" });
  if (url === "/api/me") return { ok: false, status: 401, json: async () => ({}) };
  if (url === "/api/billing/status") return { ok: true, status: 200, json: async () => buildBillingResponse() };
  if (url === "/api/billing/asaas/subscribe") {
    serverState = "pending_checkout";
    return {
      ok: true, status: 200,
      json: async () => ({
        ok: true, subscription_id: "sub_77", invoice_url: "https://pay.exemplo/sub_77",
        plan: "rede", cycle: "yearly", billing_type: "PIX"
      })
    };
  }
  if (url === "/api/stations") {
    const isActive = serverState === "active";
    return { ok: true, status: 200, json: async () => [{ id: 10, name: "Posto 1", code: "P1", billing_status: isActive ? "active" : "trial", integration_auto_send: false, emp_count: 2, schedule_count: 1 }] };
  }
  if (url === "/api/users") return { ok: true, status: 200, json: async () => [] };
  if (url === "/api/stations/10/integrations") {
    const isActive = serverState === "active";
    return {
      ok: true, status: 200,
      json: async () => ({
        station_name: "Posto 1", billing_status: isActive ? "active" : "trial",
        is_paid: isActive, auto_send: false, emails: [], webhook_url: "",
        has_webhook_secret: false, has_api_token: false, pull_endpoint: "/api/integrations/stations/10/latest-export.json"
      })
    };
  }
  return { ok: true, status: 200, json: async () => ({}) };
}

const sandbox = {
  console, document: doc, window: win,
  location: { hash: "", search: "", pathname: "/app", reload() {} },
  localStorage: { getItem() { return null; }, setItem() {}, removeItem() {} },
  URLSearchParams,
  fetch: fakeFetch,
  setTimeout, clearTimeout,
  setInterval(fn, ms) { const id = nextIntervalId++; intervals.set(id, { fn, ms }); return id; },
  clearInterval(id) { intervals.delete(id); },
  Date, Math, JSON, Map, Set, Array, Object, Number, String, Boolean, RegExp, Promise,
  encodeURIComponent, decodeURIComponent,
};
sandbox.globalThis = sandbox;
const ctx = vm.createContext(sandbox);
vm.runInContext(fs.readFileSync(process.env.APP_JS_PATH, "utf8"), ctx, { filename: "static/app.js" });
ctx.showToast = (msg, type) => toasts.push({ msg: String(msg), type });

async function run() {
  // Aguarda init() assíncrono inicial concluir o /api/me 401 antes de montar o estado autenticado
  await new Promise((r) => setTimeout(r, 20));

  // 1) Trial limpo -> sem polling ativo
  await vm.runInContext(`
    currentUser = { id: 1, username: "admin_t", email: "a@p.com", role: "admin", organization: { name: "Posto Teste", plan: "trial", status: "trial", max_stations: 1, billing_mode: "trial" } };
    stations = [{ id: 10, name: "Posto 1", code: "P1", billing_status: "trial" }];
    carregarBillingStatus();
  `, ctx);
  const cleanIntervals = intervals.size;

  // 2) Abre checkout e confirma assinatura -> inicia polling de 5s e exibe feedback de espera
  await vm.runInContext(`
    abrirCheckoutAsaas("rede", "yearly");
    document.getElementById("asaasPayMethod").value = "PIX";
    document.getElementById("asaasPayerName").value = "Posto Teste";
    document.getElementById("asaasPayerEmail").value = "a@p.com";
    document.getElementById("asaasPayerCpfCnpj").value = "52998224725";
    document.getElementById("btnConfirmAsaasSub").onclick();
  `, ctx);
  const afterSubscribeIntervals = Array.from(intervals.values()).map((i) => i.ms);
  const checkoutResultHtml = doc.getElementById("asaasCheckoutResult").innerHTML;
  const pendingPanelHtml = doc.getElementById("adminBillingBody").innerHTML;

  // 3) Tick periódico consulta /api/billing/status enquanto aba está visível
  const statusCallsBeforeTick = fetchCalls.filter((c) => c.url === "/api/billing/status").length;
  const firstTimer = Array.from(intervals.values())[0];
  await firstTimer.fn();
  const statusCallsAfterTick = fetchCalls.filter((c) => c.url === "/api/billing/status").length;

  // 4) Aba vai para background (hidden=true) -> pausa polling (0 intervals ativos)
  doc.hidden = true;
  (docListeners["visibilitychange"] || []).forEach((fn) => fn());
  const intervalsWhileHidden = intervals.size;

  // 5) Pagamento confirmado em outra aba -> usuário volta para a aba (visibilitychange com hidden=false)
  serverState = "active";
  doc.hidden = false;
  (docListeners["visibilitychange"] || []).forEach((fn) => fn());
  await new Promise((r) => setTimeout(r, 30));

  const intervalsAfterActivation = intervals.size;
  const sidebarMetaAfter = doc.getElementById("sidebarOrgMeta").innerHTML;
  const adminPanelAfter = doc.getElementById("adminBillingBody").innerHTML;
  const modalBodyAfter = doc.getElementById("genericModalBody").innerHTML;
  const quotaAfter = doc.getElementById("adminStationQuotaBadge").textContent;
  const stationStatusAfter = vm.runInContext("stations[0].billing_status", ctx);
  const activationToasts = toasts.filter((t) => t.msg.toLowerCase().includes("ativada"));

  // 6) Novo foco após ativação NÃO faz novas requisições de polling
  const statusCallsAfterActivation = fetchCalls.filter((c) => c.url === "/api/billing/status").length;
  (winListeners["focus"] || []).forEach((fn) => fn());
  await new Promise((r) => setTimeout(r, 20));
  const statusCallsAfterIdleFocus = fetchCalls.filter((c) => c.url === "/api/billing/status").length;

  // 7) Modal de integrações aberto durante pagamento pendente atualiza automaticamente ao confirmar via tick
  serverState = "pending_checkout";
  await vm.runInContext(`
    billingStatusCache = null;
    billingJustActivated = false;
    carregarBillingStatus();
  `, ctx);
  await vm.runInContext(`abrirModalIntegracoesPosto(10)`, ctx);
  const intModalHtmlBefore = doc.getElementById("genericModalBody").innerHTML;
  const intNoticeHiddenBefore = intModalHtmlBefore.includes('id="intPaidGateNotice" class="hidden');
  serverState = "active";
  const intTimer = Array.from(intervals.values())[0];
  await intTimer.fn();
  await new Promise((r) => setTimeout(r, 30));
  const intModalHtmlAfter = doc.getElementById("genericModalBody").innerHTML;
  const intNoticeHiddenAfter = intModalHtmlAfter.includes('id="intPaidGateNotice" class="hidden');
  const intervalsAfterIntActivation = intervals.size;

  // 8) Cortesia Beta migrando antecipadamente -> polling inicia e ativa ao confirmar
  serverState = "complimentary_migrating";
  await vm.runInContext(`
    billingStatusCache = null;
    billingJustActivated = false;
    carregarBillingStatus();
  `, ctx);
  const intervalsDuringCompMigration = intervals.size;
  serverState = "active";
  (winListeners["focus"] || []).forEach((fn) => fn());
  await new Promise((r) => setTimeout(r, 30));
  const intervalsAfterCompMigrationActive = intervals.size;

  // 9) Limpeza no logout (fazerLogout)
  serverState = "pending_checkout";
  await vm.runInContext(`
    billingStatusCache = null;
    carregarBillingStatus();
  `, ctx);
  const intervalsBeforeLogout = intervals.size;
  await vm.runInContext(`fazerLogout()`, ctx);
  const intervalsAfterLogout = intervals.size;

  process.stdout.write(JSON.stringify({
    cleanIntervals,
    afterSubscribeIntervals,
    checkoutResultHtml,
    pendingPanelHtml,
    statusCallsBeforeTick,
    statusCallsAfterTick,
    intervalsWhileHidden,
    intervalsAfterActivation,
    sidebarMetaAfter,
    adminPanelAfter,
    modalBodyAfter,
    quotaAfter,
    stationStatusAfter,
    activationToastCount: activationToasts.length,
    activationToastMsg: activationToasts[0]?.msg || "",
    statusCallsAfterActivation,
    statusCallsAfterIdleFocus,
    intNoticeHiddenBefore,
    intNoticeHiddenAfter,
    intervalsAfterIntActivation,
    intervalsDuringCompMigration,
    intervalsAfterCompMigrationActive,
    intervalsBeforeLogout,
    intervalsAfterLogout,
  }));
}
run().catch((e) => { console.error(e); process.exit(1); });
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

    # Sem pagamento pendente -> sem polling
    assert out["cleanIntervals"] == 0

    # Após criar assinatura -> polling 5000ms ativo e banners de aguardando confirmação sem "Asaas"
    assert out["afterSubscribeIntervals"] == [5000]
    assert "Assinatura criada com sucesso" in out["checkoutResultHtml"]
    assert "asaas" not in _strip_html_tags(out["checkoutResultHtml"]).lower()
    assert "data-billing-pending-banner" in out["pendingPanelHtml"]
    assert out["statusCallsAfterTick"] == out["statusCallsBeforeTick"] + 1

    # Pausa quando aba oculta
    assert out["intervalsWhileHidden"] == 0

    # Ao voltar ao foco com status active -> encerra polling, atualiza UI completa e mostra toast
    assert out["intervalsAfterActivation"] == 0
    assert "Assinatura Ativa" in out["sidebarMetaAfter"]
    assert "até 5 posto(s)" in out["sidebarMetaAfter"]
    assert "Assinatura Recorrente Ativa" in out["adminPanelAfter"]
    assert "data-billing-activated-banner" in out["adminPanelAfter"]
    assert "data-billing-pending-banner" not in out["adminPanelAfter"]
    assert "Assinatura Recorrente Ativa" in out["modalBodyAfter"]
    assert out["quotaAfter"] == "1 / 5 posto(s)"
    assert out["stationStatusAfter"] == "active"
    assert out["activationToastCount"] >= 1
    assert "asaas" not in out["activationToastMsg"].lower()

    # Sem requisições extras depois de ativado
    assert out["statusCallsAfterIdleFocus"] == out["statusCallsAfterActivation"]

    # Modal de integrações aberto desbloqueia automaticamente o gate 402 sem F5
    assert out["intNoticeHiddenBefore"] is False
    assert out["intNoticeHiddenAfter"] is True
    assert out["intervalsAfterIntActivation"] == 0

    # Cortesia Beta migrando -> polling inicia e encerra ao ativar via focus
    assert out["intervalsDuringCompMigration"] == 1
    assert out["intervalsAfterCompMigrationActive"] == 0

    # Limpeza garantida no logout
    assert out["intervalsBeforeLogout"] == 1
    assert out["intervalsAfterLogout"] == 0


# ---------------------------------------------------------------------------
# 8. Pix Nativo no /app (QR Code + Copia e Cola, fallback, isolamento e UI)
# ---------------------------------------------------------------------------

def test_asaas_pix_qrcode_get_sem_body_e_find_pending_pix_payment():
    seen: list[dict] = []

    def fake_opener(req, timeout=15):
        seen.append({
            "method": req.get_method(),
            "url": req.full_url,
            "data": req.data,
            "headers": {k.lower(): v for k, v in req.header_items()},
        })
        return _FakeHTTPResponse({
            "success": True,
            "encodedImage": f"  {_SAMPLE_PNG_B64}\n",
            "payload": _SAMPLE_PIX_PAYLOAD,
            "expirationDate": "2026-12-25 23:59:59",
        })

    cli = billing.AsaasClient(api_key="$aact_pix_key", env="sandbox", opener=fake_opener)
    qr = cli.get_payment_pix_qrcode("pay_pix_999")
    assert len(seen) == 1
    assert seen[0]["method"] == "GET"
    assert seen[0]["url"] == "https://sandbox.asaas.com/api/v3/payments/pay_pix_999/pixQrCode"
    assert seen[0]["data"] is None
    assert "content-type" not in seen[0]["headers"]
    assert seen[0]["headers"].get("access_token") == "$aact_pix_key"
    assert qr == {
        "payment_id": "pay_pix_999",
        "encoded_image": _SAMPLE_PNG_B64,
        "payload": _SAMPLE_PIX_PAYLOAD,
        "expiration_date": "2026-12-25 23:59:59",
    }

    # Base64 malicioso/inválido é descartado sem contaminar data:image/png;base64,
    def bad_b64_opener(req, timeout=15):
        return _FakeHTTPResponse({
            "encodedImage": "<script>alert(1)</script>",
            "payload": _SAMPLE_PIX_PAYLOAD,
            "expirationDate": "",
        })

    cli_bad = billing.AsaasClient(api_key="k", env="sandbox", opener=bad_b64_opener)
    qr_bad = cli_bad.get_payment_pix_qrcode("pay_bad_img")
    assert qr_bad["encoded_image"] == ""
    assert qr_bad["payload"] == _SAMPLE_PIX_PAYLOAD
    assert qr_bad["expiration_date"] is None

    # Erro HTTP no endpoint pixQrCode sanitiza "Asaas" e URLs do provedor
    def err_pix_opener(req, timeout=15):
        err_json = json.dumps({
            "errors": [{"code": "pix_unavailable", "description": "Asaas falhou em https://api.asaas.com/v3/payments/1/pixQrCode"}]
        }).encode("utf-8")
        raise urllib.error.HTTPError(req.full_url, 400, "Bad Request", {}, io.BytesIO(err_json))

    cli_err = billing.AsaasClient(api_key="k", env="production", opener=err_pix_opener)
    with pytest.raises(billing.AsaasAPIError) as exc_info:
        cli_err.get_payment_pix_qrcode("pay_err")
    err_msg = str(exc_info.value).lower()
    assert "asaas" not in err_msg
    assert "https://api." not in err_msg

    # find_pending_pix_payment: priorização PENDING/OVERDUE + PIX -> UNDEFINED -> ignora pagas/cartão/boleto
    payments_mixed = [
        {"id": "p_paid", "status": "RECEIVED", "billingType": "PIX"},
        {"id": "p_card", "status": "PENDING", "billingType": "CREDIT_CARD"},
        {"id": "p_undef", "status": "PENDING", "billingType": "UNDEFINED"},
        {"id": "p_pix_overdue", "status": "OVERDUE", "billingType": "PIX"},
    ]
    assert billing.find_pending_pix_payment(payments_mixed)["id"] == "p_pix_overdue"

    payments_undef = [
        {"id": "p_boleto", "status": "PENDING", "billingType": "BOLETO"},
        {"id": "p_undef", "status": "PENDING", "billingType": "UNDEFINED"},
    ]
    assert billing.find_pending_pix_payment(payments_undef)["id"] == "p_undef"

    payments_non_pix = [
        {"id": "p_paid", "status": "CONFIRMED", "billingType": "PIX"},
        {"id": "p_boleto", "status": "PENDING", "billingType": "BOLETO"},
        {"id": "p_card", "status": "OVERDUE", "billingType": "CREDIT_CARD"},
    ]
    assert billing.find_pending_pix_payment(payments_non_pix) is None
    assert billing.find_pending_pix_payment([]) is None


def test_pix_nativo_subscribe_fallback_endpoint_isolamento_e_superadmin(tmp_path, monkeypatch):
    _, main_mod, client = _load_app_with_tmp_db(tmp_path)
    monkeypatch.setenv("ASAAS_WEBHOOK_TOKEN", "wh_pix_nativo_123")
    fake_asaas = _FakeAsaasClient()
    monkeypatch.setattr(main_mod, "_get_asaas_client", lambda: fake_asaas)

    # Org A se cadastra em Trial
    r_a = _signup_org(client, "Posto Pix A", "Posto A1", "admin_pix_a", "fin@postoa.com.br")
    assert r_a.status_code == 200, r_a.text
    org_a_id = r_a.json()["organization"]["id"]

    # Cria gerente e usuário comum na Org A para validar RBAC de GET /api/billing/pix-qrcode
    assert client.post(
        "/api/users",
        json={"username": "gerente_pix_a", "password": "SenhaSegura123", "role": "gerente", "email": "ger@postoa.com.br"},
    ).status_code == 200
    assert client.post(
        "/api/users",
        json={"username": "usuario_pix_a", "password": "SenhaSegura123", "role": "usuario", "email": "usr@postoa.com.br"},
    ).status_code == 200

    # Antes de assinar: GET /api/billing/pix-qrcode retorna pix_qr=None sem chamar Asaas
    r_qr_empty = client.get("/api/billing/pix-qrcode")
    assert r_qr_empty.status_code == 200
    assert r_qr_empty.json() == {"pix_qr": None, "billing_type": None}
    assert not any(name == "get_payment_pix_qrcode" for name, _ in fake_asaas.calls)

    # POST /api/billing/subscribe com PIX retorna pix_qr completo + billing_type
    r_sub_pix = client.post(
        "/api/billing/subscribe",
        json={"plan": "posto_unico", "cycle": "monthly", "billing_type": "PIX", "cpf_cnpj": "52998224725"},
    )
    assert r_sub_pix.status_code == 200, r_sub_pix.text
    sub_pix = r_sub_pix.json()
    assert sub_pix["billing_type"] == "PIX"
    assert sub_pix["pix_qr"] is not None
    assert sub_pix["pix_qr"]["payment_id"] == "pay_for_sub_fake_1"
    assert sub_pix["pix_qr"]["encoded_image"] == _SAMPLE_PNG_B64
    assert sub_pix["pix_qr"]["payload"] == f"{_SAMPLE_PIX_PAYLOAD}:pay_for_sub_fake_1"
    assert sub_pix["pix_qr"]["expiration_date"] == "2026-12-25 23:59:59"
    assert sub_pix["pix_qr"]["value"] == 149.00
    assert sub_pix["pix_qr"]["due_date"]

    # GET /api/billing/status expõe pending_billing_type='PIX' sem chamar pixQrCode
    qr_calls_before_status = sum(1 for name, _ in fake_asaas.calls if name == "get_payment_pix_qrcode")
    bs_a = client.get("/api/billing/status").json()
    qr_calls_after_status = sum(1 for name, _ in fake_asaas.calls if name == "get_payment_pix_qrcode")
    assert qr_calls_after_status == qr_calls_before_status
    assert bs_a["payment_pending"] is True
    assert bs_a["pending_billing_type"] == "PIX"
    assert bs_a["billing_type"] == "PIX"
    assert bs_a["asaas"]["invoice_url"] == "https://sandbox.asaas.com/i/sub_fake_1"
    assert "billing_expired_lock" in bs_a

    # GET /api/billing/pix-qrcode para admin da Org A retorna QR Code da Org A
    r_qr_a = client.get("/api/billing/pix-qrcode")
    assert r_qr_a.status_code == 200
    qr_a = r_qr_a.json()
    assert qr_a["billing_type"] == "PIX"
    assert qr_a["pix_qr"]["payment_id"] == "pay_for_sub_fake_1"
    assert qr_a["pix_qr"]["encoded_image"] == _SAMPLE_PNG_B64
    assert qr_a["pix_qr"]["payload"] == f"{_SAMPLE_PIX_PAYLOAD}:pay_for_sub_fake_1"

    # Gerente da Org A também acessa GET /api/billing/pix-qrcode (aceitando termos primeiro)
    client.post("/api/logout")
    assert client.post("/api/login", json={"username": "gerente_pix_a", "password": "SenhaSegura123"}).status_code == 200
    assert client.post("/api/legal/accept", json={"accepted": True}).status_code == 200
    r_qr_ger = client.get("/api/billing/pix-qrcode")
    assert r_qr_ger.status_code == 200
    assert r_qr_ger.json()["pix_qr"]["payment_id"] == "pay_for_sub_fake_1"

    # Usuário comum (read-only) recebe 403 sem mencionar Asaas
    client.post("/api/logout")
    assert client.post("/api/login", json={"username": "usuario_pix_a", "password": "SenhaSegura123"}).status_code == 200
    assert client.post("/api/legal/accept", json={"accepted": True}).status_code == 200
    r_qr_usr = client.get("/api/billing/pix-qrcode")
    assert r_qr_usr.status_code == 403
    assert "asaas" not in r_qr_usr.json()["detail"].lower()

    # Superadmin recebe {pix_qr: None} sem chamar Asaas
    client.post("/api/logout")
    assert client.post("/api/login", json={"username": "admin", "password": "SenhaForte123"}).status_code == 200
    qr_calls_before_sa = sum(1 for name, _ in fake_asaas.calls if name == "get_payment_pix_qrcode")
    r_qr_sa = client.get("/api/billing/pix-qrcode")
    assert r_qr_sa.status_code == 200
    assert r_qr_sa.json() == {"pix_qr": None, "billing_type": None}
    assert sum(1 for name, _ in fake_asaas.calls if name == "get_payment_pix_qrcode") == qr_calls_before_sa

    # Isolamento multi-tenant: Org B sem assinatura pendente recebe pix_qr=None (nunca vê QR da Org A)
    client.post("/api/logout")
    r_b = _signup_org(client, "Posto Pix B", "Posto B1", "admin_pix_b", "fin@postob.com.br")
    assert r_b.status_code == 200
    assert client.get("/api/billing/pix-qrcode").json() == {"pix_qr": None, "billing_type": None}

    # Fallback best-effort: erro no pixQrCode NÃO falha a assinatura e mantém invoice_url
    fake_asaas.pix_qr_error = billing.AsaasAPIError("Falha temporária no provedor de pagamento.", status_code=502)
    r_sub_fallback = client.post(
        "/api/billing/subscribe",
        json={"plan": "rede", "cycle": "yearly", "billing_type": "PIX", "cpf_cnpj": "52998224725"},
    )
    assert r_sub_fallback.status_code == 200, r_sub_fallback.text
    fb_data = r_sub_fallback.json()
    assert fb_data["billing_type"] == "PIX"
    assert fb_data["pix_qr"] is None
    assert fb_data["invoice_url"] == "https://sandbox.asaas.com/i/sub_fake_2"
    assert "asaas" not in (fb_data.get("organization") or {}).get("billing_label", "").lower()

    # Quando pixQrCode retorna vazio (sem encoded_image e sem payload), também cai no fallback pix_qr=None
    fake_asaas.pix_qr_error = None
    fake_asaas.pix_qr_override = {"payment_id": "pay_for_sub_fake_2", "encoded_image": "", "payload": "", "expiration_date": None}
    r_qr_b_empty = client.get("/api/billing/pix-qrcode")
    assert r_qr_b_empty.status_code == 200
    assert r_qr_b_empty.json()["pix_qr"] is None

    # Quando pixQrCode volta ao normal, Org B vê exclusivamente seu próprio QR Code (sub_fake_2 != sub_fake_1)
    fake_asaas.pix_qr_override = None
    r_qr_b_ok = client.get("/api/billing/pix-qrcode")
    assert r_qr_b_ok.status_code == 200
    assert r_qr_b_ok.json()["pix_qr"]["payment_id"] == "pay_for_sub_fake_2"

    # BOLETO e CREDIT_CARD preservam comportamento atual quando habilitados via BILLING_ALLOWED_METHODS (não chamam pixQrCode, pix_qr=None)
    monkeypatch.setenv("BILLING_ALLOWED_METHODS", "PIX,BOLETO,CREDIT_CARD")
    for bt in ("BOLETO", "CREDIT_CARD"):
        qr_before = sum(1 for name, _ in fake_asaas.calls if name == "get_payment_pix_qrcode")
        r_bt = client.post(
            "/api/billing/subscribe",
            json={"plan": "posto_unico", "cycle": "monthly", "billing_type": bt, "cpf_cnpj": "52998224725"},
        )
        assert r_bt.status_code == 200, r_bt.text
        bt_data = r_bt.json()
        assert bt_data["billing_type"] == bt
        assert bt_data["pix_qr"] is None
        assert bt_data["invoice_url"]
        assert sum(1 for name, _ in fake_asaas.calls if name == "get_payment_pix_qrcode") == qr_before
        assert client.get("/api/billing/status").json()["pending_billing_type"] == bt
        assert client.get("/api/billing/pix-qrcode").json() == {"pix_qr": None, "billing_type": bt}
        assert sum(1 for name, _ in fake_asaas.calls if name == "get_payment_pix_qrcode") == qr_before

    # Após confirmação de pagamento (PAYMENT_CONFIRMED) na Org A, /pix-qrcode retorna None e pending_billing_type=None
    r_wh_a = client.post(
        "/api/billing/asaas/webhook",
        headers={"asaas-access-token": "wh_pix_nativo_123"},
        json={
            "event": "PAYMENT_CONFIRMED",
            "payment": {
                "customer": "cus_fake_1",
                "subscription": "sub_fake_1",
                "externalReference": f"org:{org_a_id}:plan:posto_unico:cycle:monthly",
            },
        },
    )
    assert r_wh_a.status_code == 200
    client.post("/api/logout")
    assert client.post("/api/login", json={"username": "admin_pix_a", "password": "SenhaSegura123"}).status_code == 200
    bs_a_active = client.get("/api/billing/status").json()
    assert bs_a_active["payment_pending"] is False
    assert bs_a_active["pending_billing_type"] is None
    assert client.get("/api/billing/pix-qrcode").json() == {"pix_qr": None, "billing_type": None}


def test_frontend_pix_nativo_card_copia_cola_reload_troca_e_ativacao():
    import shutil
    import subprocess
    from pathlib import Path

    node_bin = shutil.which("node")
    if not node_bin:
        pytest.skip("node não disponível no ambiente")

    app_js = Path(__file__).resolve().parent.parent / "static" / "app.js"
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
  return {
    id, innerHTML: "", textContent: "", value: "", checked: false, disabled: false,
    className: "", classList: makeClassList(id === "genericModal" ? ["hidden"] : []), dataset: {},
    setAttribute() {}, getAttribute() { return null; },
    querySelectorAll() { return []; }, addEventListener() {}, appendChild() {}, remove() {},
    select() {},
  };
}

const SAMPLE_B64 = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=";
const SAMPLE_PAYLOAD = "00020101021226730014br.gov.bcb.pix2551pix-h.exemplo.com.br/qr/v2/abc1235204000053039865802BR5913ESCALA LEGAL6009SAO PAULO62070503***6304ABCD";

const intervals = new Map();
let nextIntervalId = 1;
const toasts = [];
const fetchCalls = [];
const openedUrls = [];
const copiedTexts = [];

const doc = {
  hidden: false,
  documentElement: { classList: makeClassList() },
  getElementById(id) { if (!elements[id]) elements[id] = makeEl(id); return elements[id]; },
  querySelector() { return makeEl("q"); },
  createElement() { return makeEl("dyn"); },
  addEventListener() {},
};

const win = {
  innerWidth: 1440,
  innerHeight: 900,
  location: { origin: "https://escalaposto.com.br" },
  addEventListener() {},
  open(url) { openedUrls.push(url); return null; },
};

const plans = [
  { id: "posto_unico", name: "Posto Único", max_stations: 1, monthly_price: 149, yearly_monthly_equivalent: 119, yearly_price: 1428, features: [] },
  { id: "rede", name: "Rede (até 5 postos)", max_stations: 5, monthly_price: 499, yearly_monthly_equivalent: 399, yearly_price: 4788, popular: true, features: [] }
];

let serverState = "trial_clean";
let subscribeReturnsPixQr = true;

function buildBillingResponse() {
  const allowed_billing_types = ["PIX", "BOLETO", "CREDIT_CARD"];
  if (serverState === "trial_clean") {
    return {
      organization: { id: 2, name: "Posto Pix", plan: "trial", status: "trial", max_stations: 1, billing_mode: "trial", billing_label: "Trial" },
      billing_mode: "trial", billing_label: "Trial", payment_pending: false, pending_billing_type: null, billing_type: null, allowed_billing_types,
      can_manage_billing: true, show_subscribe_cta: true, show_migrate_from_complimentary_cta: false,
      complimentary: { active: false, effective: false, expired: false },
      asaas: { configured: true, env: "sandbox", emit_nfse: false, subscription_id: "", invoice_url: "", pending_plan: "", last_event: "" },
      plans, station_count: 1,
      stations: [{ id: 10, name: "Posto 1", code: "P1", billing_status: "trial", integration_auto_send: false }]
    };
  }
  if (serverState === "pending_pix") {
    return {
      organization: { id: 2, name: "Posto Pix", plan: "trial", status: "trial", max_stations: 1, billing_mode: "trial", billing_label: "Trial", billing_subscription_id: "sub_pix_77", billing_invoice_url: "https://pay.exemplo/sub_pix_77", billing_pending_plan: "rede", billing_last_event: "SUBSCRIPTION_CREATED", billing_payment_method: "PIX" },
      billing_mode: "trial", billing_label: "Trial", payment_pending: true, pending_billing_type: "PIX", billing_type: "PIX", allowed_billing_types,
      can_manage_billing: true, show_subscribe_cta: true, show_migrate_from_complimentary_cta: false,
      complimentary: { active: false, effective: false, expired: false },
      asaas: { configured: true, env: "sandbox", emit_nfse: false, subscription_id: "sub_pix_77", invoice_url: "https://pay.exemplo/sub_pix_77", pending_plan: "rede", last_event: "SUBSCRIPTION_CREATED", cycle: "yearly", payment_method: "PIX" },
      plans, station_count: 1,
      stations: [{ id: 10, name: "Posto 1", code: "P1", billing_status: "trial", integration_auto_send: false }]
    };
  }
  if (serverState === "canceled") {
    return {
      organization: { id: 2, name: "Posto Pix", plan: "trial", status: "past_due", max_stations: 1, billing_mode: "past_due", billing_label: "Inadimplente", billing_subscription_id: "", billing_invoice_url: "", billing_pending_plan: "", billing_last_event: "SUBSCRIPTION_CANCELED" },
      billing_mode: "past_due", billing_label: "Inadimplente", payment_pending: false, pending_billing_type: null, billing_type: null, allowed_billing_types,
      can_manage_billing: true, show_subscribe_cta: true, show_migrate_from_complimentary_cta: false,
      complimentary: { active: false, effective: false, expired: false },
      asaas: { configured: true, env: "sandbox", emit_nfse: false, subscription_id: "", invoice_url: "", pending_plan: "", last_event: "SUBSCRIPTION_CANCELED", cycle: "yearly", payment_method: "" },
      plans, station_count: 1,
      stations: [{ id: 10, name: "Posto 1", code: "P1", billing_status: "suspended", integration_auto_send: false }]
    };
  }
  return {
    organization: { id: 2, name: "Posto Pix", plan: "rede", status: "active", max_stations: 5, billing_mode: "asaas_active", billing_label: "Assinatura Ativa", billing_subscription_id: "sub_pix_77", billing_invoice_url: "https://pay.exemplo/sub_pix_77", billing_pending_plan: "", billing_last_event: "PAYMENT_CONFIRMED", billing_payment_method: "PIX" },
    billing_mode: "asaas_active", billing_label: "Assinatura Ativa", payment_pending: false, pending_billing_type: null, billing_type: "PIX", allowed_billing_types,
    can_manage_billing: true, show_subscribe_cta: false, show_migrate_from_complimentary_cta: false,
    complimentary: { active: false, effective: false, expired: false },
    asaas: { configured: true, env: "sandbox", emit_nfse: false, subscription_id: "sub_pix_77", invoice_url: "https://pay.exemplo/sub_pix_77", pending_plan: "", last_event: "PAYMENT_CONFIRMED", cycle: "yearly", payment_method: "PIX" },
    plans, station_count: 1,
    stations: [{ id: 10, name: "Posto 1", code: "P1", billing_status: "active", integration_auto_send: false }]
  };
}

async function fakeFetch(url, opts) {
  fetchCalls.push({ url, method: (opts && opts.method) || "GET" });
  if (url === "/api/me") return { ok: false, status: 401, json: async () => ({}) };
  if (url === "/api/billing/status") return { ok: true, status: 200, json: async () => buildBillingResponse() };
  if (url === "/api/billing/pix-qrcode") {
    return {
      ok: true, status: 200,
      json: async () => ({
        billing_type: "PIX", plan: "rede", plan_name: "Rede (até 5 postos)", cycle: "yearly",
        pix_qr: {
          payment_id: "pay_pix_77",
          encoded_image: SAMPLE_B64,
          payload: SAMPLE_PAYLOAD,
          expiration_date: "2026-12-25 23:59:59",
          value: 4788,
          due_date: "2026-12-20"
        }
      })
    };
  }
  if (url === "/api/billing/asaas/subscribe") {
    serverState = "pending_pix";
    return {
      ok: true, status: 200,
      json: async () => ({
        ok: true, subscription_id: "sub_pix_77", invoice_url: "https://pay.exemplo/sub_pix_77",
        plan: "rede", plan_name: "Rede (até 5 postos)", cycle: "yearly", billing_type: "PIX",
        value: 4788, next_due_date: "2026-12-20",
        pix_qr: subscribeReturnsPixQr ? {
          payment_id: "pay_pix_77",
          encoded_image: SAMPLE_B64,
          payload: SAMPLE_PAYLOAD,
          expiration_date: "2026-12-25 23:59:59",
          value: 4788,
          due_date: "2026-12-20"
        } : null
      })
    };
  }
  if (url === "/api/billing/asaas/cancel") {
    serverState = "canceled";
    return { ok: true, status: 200, json: async () => ({ ok: true, canceled_subscription_id: "sub_pix_77" }) };
  }
  if (url === "/api/stations") return { ok: true, status: 200, json: async () => [] };
  if (url === "/api/users") return { ok: true, status: 200, json: async () => [] };
  return { ok: true, status: 200, json: async () => ({}) };
}

const sandbox = {
  console, document: doc, window: win,
  navigator: { clipboard: { writeText: async (txt) => { copiedTexts.push(txt); } } },
  location: { hash: "", search: "", pathname: "/app", reload() {} },
  localStorage: { getItem() { return null; }, setItem() {}, removeItem() {} },
  URLSearchParams,
  fetch: fakeFetch,
  setTimeout, clearTimeout,
  setInterval(fn, ms) { const id = nextIntervalId++; intervals.set(id, { fn, ms }); return id; },
  clearInterval(id) { intervals.delete(id); },
  Date, Math, JSON, Map, Set, Array, Object, Number, String, Boolean, RegExp, Promise,
  encodeURIComponent, decodeURIComponent,
};
sandbox.globalThis = sandbox;
const ctx = vm.createContext(sandbox);
vm.runInContext(fs.readFileSync(process.env.APP_JS_PATH, "utf8"), ctx, { filename: "static/app.js" });
ctx.showToast = (msg, type) => toasts.push({ msg: String(msg), type });

async function run() {
  await new Promise((r) => setTimeout(r, 20));

  // 1) Fluxo Pix nativo no checkout: exibe QR Code + Copia e Cola sem abrir aba externa nem mostrar botão de fatura externa
  await vm.runInContext(`
    currentUser = { id: 1, username: "admin_p", email: "fin@posto.com.br", role: "admin", organization: { name: "Posto Pix", plan: "trial", status: "trial", max_stations: 1, billing_mode: "trial" } };
    stations = [{ id: 10, name: "Posto 1", code: "P1", billing_status: "trial" }];
    carregarBillingStatus();
  `, ctx);

  await vm.runInContext(`
    abrirCheckoutAsaas("rede", "yearly");
    document.getElementById("asaasPayMethod").value = "PIX";
    document.getElementById("asaasPayerName").value = "Posto Pix";
    document.getElementById("asaasPayerEmail").value = "fin@posto.com.br";
    document.getElementById("asaasPayerCpfCnpj").value = "52998224725";
    document.getElementById("btnConfirmAsaasSub").onclick();
  `, ctx);

  const checkoutPixHtml = doc.getElementById("asaasCheckoutResult").innerHTML;
  const panelPixHtml = doc.getElementById("adminBillingBody").innerHTML;
  const pixQrCallsRightAfterSub = fetchCalls.filter((c) => c.url === "/api/billing/pix-qrcode").length;

  // Testa cópia integral do código Pix Copia e Cola
  doc.getElementById("pixPayloadCheckout").value = SAMPLE_PAYLOAD;
  const copyBtn = makeEl("copyBtn");
  copyBtn.textContent = "Copiar código Pix";
  ctx.copiarCodigoPix(copyBtn, "pixPayloadCheckout");
  await new Promise((r) => setTimeout(r, 10));
  const copyBtnTextAfter = copyBtn.textContent;
  const copyFeedbackText = doc.getElementById("pixPayloadCheckout_feedback").textContent;

  // Validação Base64: string maliciosa nunca monta data:image/png;base64,
  const invalidImgCardHtml = vm.runInContext(`
    _buildPixQrCardHtml({ encoded_image: "javascript:alert(1)", payload: "${SAMPLE_PAYLOAD}", cycle: "monthly", plan_name: "Posto Único", value: 149 })
  `, ctx);

  // 2) Trocar forma de pagamento limpa o card do QR Code Pix
  vm.runInContext(`
    const sel = document.getElementById("asaasPayMethod");
    sel.value = "BOLETO";
    sel.onchange();
  `, ctx);
  const checkoutAfterMethodChange = doc.getElementById("asaasCheckoutResult").innerHTML;
  const panelAfterMethodChange = doc.getElementById("adminBillingBody").innerHTML;

  // 3) Reload da página / retorno ao painel com payment_pending=true e Pix pendente: busca /api/billing/pix-qrcode 1 vez e reexibe card
  await vm.runInContext(`
    _clearBillingPixQrState();
    billingStatusCache = null;
    carregarBillingStatus();
  `, ctx);
  const pixQrCallsAfterReload = fetchCalls.filter((c) => c.url === "/api/billing/pix-qrcode").length;
  const panelAfterReloadHtml = doc.getElementById("adminBillingBody").innerHTML;

  // Tick de polling de 5s NÃO chama /api/billing/pix-qrcode novamente
  const firstTimer = Array.from(intervals.values())[0];
  await firstTimer.fn();
  const pixQrCallsAfterPollTick = fetchCalls.filter((c) => c.url === "/api/billing/pix-qrcode").length;

  // 4) Ativação automática (status -> active) oculta card Pix e exibe confirmação sem F5
  serverState = "active";
  await firstTimer.fn();
  await new Promise((r) => setTimeout(r, 20));
  const panelAfterActivationHtml = doc.getElementById("adminBillingBody").innerHTML;

  // 5) Cancelamento de assinatura pendente limpa card Pix
  serverState = "pending_pix";
  await vm.runInContext(`
    _clearBillingPixQrState();
    billingStatusCache = null;
    billingJustActivated = false;
    carregarBillingStatus();
  `, ctx);
  const hasPixBeforeCancel = doc.getElementById("adminBillingBody").innerHTML.includes('data-billing-pix-card="true"');
  await vm.runInContext(`
    cancelarAssinaturaAsaas();
    document.getElementById("btnConfirmCancelAsaas").onclick();
  `, ctx);
  await new Promise((r) => setTimeout(r, 20));
  const hasPixAfterCancel = doc.getElementById("adminBillingBody").innerHTML.includes('data-billing-pix-card="true"');

  process.stdout.write(JSON.stringify({
    openedUrls,
    checkoutPixHtml,
    panelPixHtml,
    pixQrCallsRightAfterSub,
    copiedTexts,
    copyBtnTextAfter,
    copyFeedbackText,
    invalidImgCardHtml,
    checkoutAfterMethodChange,
    panelAfterMethodChange,
    pixQrCallsAfterReload,
    panelAfterReloadHtml,
    pixQrCallsAfterPollTick,
    panelAfterActivationHtml,
    hasPixBeforeCancel,
    hasPixAfterCancel,
    toasts,
  }));
}
run().catch((e) => { console.error(e); process.exit(1); });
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

    # Não abre aba externa automaticamente no Pix
    assert out["openedUrls"] == []
    assert out["pixQrCallsRightAfterSub"] == 0

    # Card Pix nativo exibido com QR Code Base64, Copia e Cola integral, BRL, validade e ativação automática
    for html in (out["checkoutPixHtml"], out["panelPixHtml"]):
        assert 'data-billing-pix-card="true"' in html
        assert f'src="data:image/png;base64,{_SAMPLE_PNG_B64}"' in html
        assert "00020101021226730014br.gov.bcb.pix" in html
        assert "4788,00" in html
        assert "25/12/2026 às 23:59" in html
        assert "Copiar código Pix" in html
        assert "ativada automaticamente nesta tela" in html
        assert "Abrir Fatura" not in html
        assert "asaas" not in _strip_html_tags(html).lower()

    # Cópia integral do Pix Copia e Cola + confirmação visual
    assert out["copiedTexts"] == [
        "00020101021226730014br.gov.bcb.pix2551pix-h.exemplo.com.br/qr/v2/abc1235204000053039865802BR5913ESCALA LEGAL6009SAO PAULO62070503***6304ABCD"
    ]
    assert out["copyBtnTextAfter"] == "Código Pix copiado!"
    assert out["copyFeedbackText"] == "Código Pix copiado!"
    assert any("Código Pix copiado!" in t["msg"] for t in out["toasts"])

    # Base64 inválido nunca gera <img src="data:image/png;base64,...">
    assert "data:image/png;base64," not in out["invalidImgCardHtml"]
    assert "Copiar código Pix" in out["invalidImgCardHtml"]

    # Troca de forma de pagamento limpa card Pix
    assert out["checkoutAfterMethodChange"] == ""
    assert 'data-billing-pix-card="true"' not in out["panelAfterMethodChange"]

    # Reload com payment_pending=true busca /api/billing/pix-qrcode 1 única vez e polling de 5s não repete
    assert out["pixQrCallsAfterReload"] == 1
    assert 'data-billing-pix-card="true"' in out["panelAfterReloadHtml"]
    assert out["pixQrCallsAfterPollTick"] == 1

    # Ativação automática oculta card Pix e exibe confirmação sem F5
    assert 'data-billing-pix-card="true"' not in out["panelAfterActivationHtml"]
    assert "Assinatura Recorrente Ativa" in out["panelAfterActivationHtml"]
    assert "data-billing-activated-banner" in out["panelAfterActivationHtml"]

    # Cancelamento de cobrança pendente limpa card Pix
    assert out["hasPixBeforeCancel"] is True
    assert out["hasPixAfterCancel"] is False


# ---------------------------------------------------------------------------
# 9. Trava configurável de métodos de pagamento (BILLING_ALLOWED_METHODS)
# ---------------------------------------------------------------------------

def test_get_allowed_billing_types_normalizacao_ordem_canonica_e_fallback(monkeypatch):
    # Padrão sem variável definida -> apenas PIX
    monkeypatch.delenv("BILLING_ALLOWED_METHODS", raising=False)
    assert billing.get_allowed_billing_types() == ("PIX",)
    assert billing.get_asaas_provider_info()["allowed_billing_types"] == ["PIX"]

    # Vazia, apenas espaços ou apenas vírgulas -> fallback seguro ("PIX",)
    for raw in ("", "   ", ",,,", " , , "):
        monkeypatch.setenv("BILLING_ALLOWED_METHODS", raw)
        assert billing.get_allowed_billing_types() == ("PIX",)

    # Apenas valores inválidos (incluindo UNDEFINED) -> fallback seguro ("PIX",)
    for raw in ("INVALID", "FOO,BAR", "UNDEFINED", "dinheiro, transferencia"):
        monkeypatch.setenv("BILLING_ALLOWED_METHODS", raw)
        assert billing.get_allowed_billing_types() == ("PIX",)

    # Normalização de maiúsculas/espaços, deduplicação e ordem canônica (PIX, BOLETO, CREDIT_CARD)
    monkeypatch.setenv("BILLING_ALLOWED_METHODS", "  credit_card , pix , PIX , boleto , BOLETO  ")
    assert billing.get_allowed_billing_types() == ("PIX", "BOLETO", "CREDIT_CARD")
    assert billing.get_asaas_provider_info()["allowed_billing_types"] == ["PIX", "BOLETO", "CREDIT_CARD"]

    monkeypatch.setenv("BILLING_ALLOWED_METHODS", "credit_card, boleto")
    assert billing.get_allowed_billing_types() == ("BOLETO", "CREDIT_CARD")

    monkeypatch.setenv("BILLING_ALLOWED_METHODS", "invalido, boleto, UNDEFINED, pix")
    assert billing.get_allowed_billing_types() == ("PIX", "BOLETO")

    monkeypatch.setenv("BILLING_ALLOWED_METHODS", "boleto")
    assert billing.get_allowed_billing_types() == ("BOLETO",)


def test_trava_pix_only_default_e_reativacao_por_env_var(tmp_path, monkeypatch):
    _, main_mod, client = _load_app_with_tmp_db(tmp_path)
    monkeypatch.setenv("ASAAS_WEBHOOK_TOKEN", "wh_pix_lock_123")
    monkeypatch.delenv("BILLING_ALLOWED_METHODS", raising=False)
    fake_asaas = _FakeAsaasClient()
    monkeypatch.setattr(main_mod, "_get_asaas_client", lambda: fake_asaas)

    r_s = _signup_org(client, "Posto Pix Only", "Posto PO1", "admin_po1", "po1@posto.com.br")
    assert r_s.status_code == 200
    org_id = r_s.json()["organization"]["id"]

    # 1) Default (Pix-only): endpoints de status e signup-config expõem ["PIX"]
    pub_cfg = client.get("/api/public/signup-config").json()
    assert pub_cfg["allowed_billing_types"] == ["PIX"]

    bs_default = client.get("/api/billing/status").json()
    assert bs_default["allowed_billing_types"] == ["PIX"]

    # 2) BOLETO, CREDIT_CARD e UNDEFINED bloqueados com HTTP 400 em ambas as rotas, sem chamar provedor nem expor "Asaas"
    calls_before = len(fake_asaas.calls)
    for route in ("/api/billing/subscribe", "/api/billing/asaas/subscribe"):
        for blocked_bt in ("BOLETO", "CREDIT_CARD", "UNDEFINED"):
            r_blk = client.post(
                route,
                json={"plan": "posto_unico", "cycle": "monthly", "billing_type": blocked_bt},
            )
            assert r_blk.status_code == 400, f"{route} {blocked_bt}: {r_blk.status_code} {r_blk.text}"
            detail = r_blk.json()["detail"]
            assert "pix" in detail.lower()
            assert "asaas" not in detail.lower()
    assert len(fake_asaas.calls) == calls_before

    # 3) PIX segue funcionando normalmente no default
    r_pix = client.post(
        "/api/billing/subscribe",
        json={"plan": "posto_unico", "cycle": "monthly", "billing_type": "PIX", "cpf_cnpj": "52998224725"},
    )
    assert r_pix.status_code == 200, r_pix.text
    assert r_pix.json()["billing_type"] == "PIX"
    assert r_pix.json()["pix_qr"] is not None

    # 4) Fallback seguro quando BILLING_ALLOWED_METHODS for vazio ou inválido
    for bad_env in ("", "   ", "INVALIDO,UNDEFINED"):
        monkeypatch.setenv("BILLING_ALLOWED_METHODS", bad_env)
        assert client.get("/api/billing/status").json()["allowed_billing_types"] == ["PIX"]
        r_bad = client.post(
            "/api/billing/subscribe",
            json={"plan": "posto_unico", "cycle": "monthly", "billing_type": "BOLETO"},
        )
        assert r_bad.status_code == 400
        assert "asaas" not in r_bad.json()["detail"].lower()

    # 5) Subconjunto PIX,BOLETO libera BOLETO e bloqueia CREDIT_CARD sem mencionar Asaas
    monkeypatch.setenv("BILLING_ALLOWED_METHODS", "boleto, pix")
    assert client.get("/api/billing/status").json()["allowed_billing_types"] == ["PIX", "BOLETO"]
    r_card_blk = client.post(
        "/api/billing/subscribe",
        json={"plan": "posto_unico", "cycle": "monthly", "billing_type": "CREDIT_CARD"},
    )
    assert r_card_blk.status_code == 400
    assert "asaas" not in r_card_blk.json()["detail"].lower()
    assert "Pix" in r_card_blk.json()["detail"] and "Boleto" in r_card_blk.json()["detail"]

    r_bol_ok = client.post(
        "/api/billing/subscribe",
        json={"plan": "posto_unico", "cycle": "monthly", "billing_type": "BOLETO", "cpf_cnpj": "52998224725"},
    )
    assert r_bol_ok.status_code == 200, r_bol_ok.text
    bol_sub_id = r_bol_ok.json()["subscription_id"]
    assert r_bol_ok.json()["billing_type"] == "BOLETO"
    assert r_bol_ok.json()["pix_qr"] is None

    # 6) Reabilitação completa PIX,BOLETO,CREDIT_CARD libera CREDIT_CARD
    monkeypatch.setenv("BILLING_ALLOWED_METHODS", "PIX,BOLETO,CREDIT_CARD")
    assert client.get("/api/billing/status").json()["allowed_billing_types"] == ["PIX", "BOLETO", "CREDIT_CARD"]
    assert client.get("/api/public/signup-config").json()["allowed_billing_types"] == ["PIX", "BOLETO", "CREDIT_CARD"]
    r_cc_ok = client.post(
        "/api/billing/asaas/subscribe",
        json={"plan": "rede", "cycle": "yearly", "billing_type": "CREDIT_CARD", "cpf_cnpj": "52998224725"},
    )
    assert r_cc_ok.status_code == 200, r_cc_ok.text
    cc_sub_id = r_cc_ok.json()["subscription_id"]
    assert r_cc_ok.json()["billing_type"] == "CREDIT_CARD"
    assert r_cc_ok.json()["pix_qr"] is None

    # 7) Voltar para Pix-only NÃO quebra webhooks de assinaturas já existentes (ex.: CREDIT_CARD / BOLETO)
    monkeypatch.delenv("BILLING_ALLOWED_METHODS", raising=False)
    r_wh = client.post(
        "/api/billing/asaas/webhook",
        headers={"asaas-access-token": "wh_pix_lock_123"},
        json={
            "event": "PAYMENT_CONFIRMED",
            "payment": {
                "customer": "cus_fake_1",
                "subscription": cc_sub_id or bol_sub_id,
                "externalReference": f"org:{org_id}:plan:rede:cycle:yearly",
            },
        },
    )
    assert r_wh.status_code == 200
    bs_paid = client.get("/api/billing/status").json()
    assert bs_paid["billing_mode"] == "asaas_active"
    assert bs_paid["allowed_billing_types"] == ["PIX"]


def test_frontend_e_landing_respeitam_allowed_billing_types_sem_asaas():
    import shutil
    import subprocess
    from pathlib import Path

    repo_root = Path(__file__).resolve().parent.parent
    index_html = (repo_root / "static" / "index.html").read_text(encoding="utf-8")
    landing_html = (repo_root / "static" / "landing.html").read_text(encoding="utf-8")

    # 1) HTML estático não expõe "Asaas" nem promete Boleto/Cartão no default Pix-only
    assert "asaas" not in index_html.lower()
    assert "asaas" not in landing_html.lower()
    assert 'id="adminBillingSubtitle"' in index_html
    assert "Boleto" not in index_html
    assert "Boleto" not in landing_html
    assert "boleto" not in landing_html.lower()
    assert "data-billing-methods-note" in landing_html
    assert "data-billing-faq-note" in landing_html
    assert "Pix com QR Code" in landing_html

    node_bin = shutil.which("node")
    if not node_bin:
        pytest.skip("node não disponível no ambiente")

    # 2) SPA (/app): app.js respeita allowed_billing_types no painel e no modal de checkout
    app_js = repo_root / "static" / "app.js"
    app_harness = r"""
const fs = require("fs");
const vm = require("vm");

function makeClassList(initial = []) {
  const set = new Set(initial.filter(Boolean));
  return {
    add(...cls) { cls.forEach((c) => c && set.add(c)); },
    remove(...cls) { cls.forEach((c) => set.delete(c)); },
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
    querySelectorAll() { return []; }, addEventListener() {}, appendChild() {}, remove() {},
  };
}
const sentSubscribes = [];
const doc = {
  hidden: false,
  documentElement: { classList: makeClassList() },
  getElementById(id) { if (!elements[id]) elements[id] = makeEl(id); return elements[id]; },
  querySelector() { return makeEl("q"); },
  addEventListener() {},
};
const sandbox = {
  console, document: doc,
  window: { innerWidth: 1440, innerHeight: 900, location: { origin: "https://escalaposto.com.br" }, addEventListener() {} },
  location: { hash: "", search: "", pathname: "/app", reload() {} },
  localStorage: { getItem() { return null; }, setItem() {}, removeItem() {} },
  URLSearchParams,
  fetch: async (url, opts) => {
    if (url === "/api/me") return { ok: false, status: 401, json: async () => ({}) };
    if (url === "/api/billing/asaas/subscribe") {
      sentSubscribes.push(JSON.parse(opts.body));
      return {
        ok: true, status: 200,
        json: async () => ({ ok: true, subscription_id: "sub_1", invoice_url: "https://pay.exemplo/1", billing_type: JSON.parse(opts.body).billing_type, pix_qr: null })
      };
    }
    if (url === "/api/billing/status") {
      return { ok: true, status: 200, json: async () => ctx.billingStatusCache };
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

const plans = [
  { id: "posto_unico", name: "Posto Único", max_stations: 1, monthly_price: 149, yearly_monthly_equivalent: 119, yearly_price: 1428, features: [] },
  { id: "rede", name: "Rede (até 5 postos)", max_stations: 5, monthly_price: 499, yearly_monthly_equivalent: 399, yearly_price: 4788, popular: true, features: [] }
];

function makeStatus(allowed) {
  const base = {
    organization: { id: 2, name: "Posto UI", plan: "trial", status: "trial", max_stations: 1, billing_mode: "trial", billing_label: "Trial" },
    billing_mode: "trial", billing_label: "Trial", payment_pending: false,
    can_manage_billing: true, show_subscribe_cta: true, show_migrate_from_complimentary_cta: false,
    complimentary: { active: false, effective: false, expired: false },
    asaas: { configured: true, env: "sandbox", emit_nfse: false, subscription_id: "", invoice_url: "", pending_plan: "", last_event: "" },
    plans, station_count: 1, stations: []
  };
  if (allowed !== undefined) base.allowed_billing_types = allowed;
  return base;
}

let activeMockStatus = makeStatus(["PIX"]);
sandbox.fetch = async (url, opts) => {
  if (url === "/api/me") return { ok: false, status: 401, json: async () => ({}) };
  if (url === "/api/billing/asaas/subscribe") {
    const parsed = JSON.parse(opts.body);
    sentSubscribes.push(parsed);
    return {
      ok: true, status: 200,
      json: async () => ({ ok: true, subscription_id: "sub_1", invoice_url: "https://pay.exemplo/1", billing_type: parsed.billing_type, pix_qr: null })
    };
  }
  if (url === "/api/billing/status") {
    return { ok: true, status: 200, json: async () => activeMockStatus };
  }
  return { ok: true, status: 200, json: async () => ({}) };
};

function setStatusInCtx(allowed) {
  activeMockStatus = makeStatus(allowed);
  ctx.__nextStatus = activeMockStatus;
  vm.runInContext("billingStatusCache = __nextStatus;", ctx);
}

async function run() {
  await new Promise((r) => setTimeout(r, 20));
  vm.runInContext(`
    currentUser = { id: 1, username: "admin_ui", email: "fin@ui.com", role: "admin", organization: { name: "Posto UI", plan: "trial", status: "trial", max_stations: 1, billing_mode: "trial" } };
  `, ctx);

  // Caso A: default Pix-only (["PIX"])
  setStatusInCtx(["PIX"]);
  vm.runInContext(`renderBillingPanel("adminBillingBody");`, ctx);
  const pixOnlyPanel = doc.getElementById("adminBillingBody").innerHTML;
  const pixOnlySubtitle = doc.getElementById("adminBillingSubtitle").textContent;
  vm.runInContext(`abrirCheckoutAsaas("posto_unico", "monthly");`, ctx);
  const pixOnlyCheckout = doc.getElementById("genericModalBody").innerHTML;
  doc.getElementById("asaasPayerName").value = "Posto UI";
  doc.getElementById("asaasPayerEmail").value = "fin@ui.com";
  doc.getElementById("asaasPayerCpfCnpj").value = "52998224725";
  await doc.getElementById("btnConfirmAsaasSub").onclick();

  // Caso B: campo ausente -> fallback ["PIX"]
  setStatusInCtx(undefined);
  vm.runInContext(`abrirCheckoutAsaas("posto_unico", "monthly");`, ctx);
  const missingFieldCheckout = doc.getElementById("genericModalBody").innerHTML;

  // Caso C: reabilitação via env var ["PIX", "BOLETO", "CREDIT_CARD"]
  setStatusInCtx(["PIX", "BOLETO", "CREDIT_CARD"]);
  vm.runInContext(`renderBillingPanel("adminBillingBody");`, ctx);
  const allMethodsPanel = doc.getElementById("adminBillingBody").innerHTML;
  const allMethodsSubtitle = doc.getElementById("adminBillingSubtitle").textContent;
  vm.runInContext(`abrirCheckoutAsaas("posto_unico", "monthly");`, ctx);
  const allMethodsCheckout = doc.getElementById("genericModalBody").innerHTML;
  doc.getElementById("asaasPayMethod").value = "BOLETO";
  doc.getElementById("asaasPayerCpfCnpj").value = "52998224725";
  await doc.getElementById("btnConfirmAsaasSub").onclick();

  // Caso D: subconjunto ["PIX", "BOLETO"]
  setStatusInCtx(["PIX", "BOLETO"]);
  vm.runInContext(`abrirCheckoutAsaas("posto_unico", "monthly");`, ctx);
  const pixBoletoCheckout = doc.getElementById("genericModalBody").innerHTML;

  process.stdout.write(JSON.stringify({
    pixOnlyPanel, pixOnlySubtitle, pixOnlyCheckout, missingFieldCheckout,
    allMethodsPanel, allMethodsSubtitle, allMethodsCheckout, pixBoletoCheckout,
    sentSubscribes,
  }));
}
run().catch((e) => { console.error(e); process.exit(1); });
"""
    proc_app = subprocess.run(
        [node_bin, "-e", app_harness],
        env={"APP_JS_PATH": str(app_js)},
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc_app.returncode == 0, f"STDOUT: {proc_app.stdout}\nSTDERR: {proc_app.stderr}"
    app_out = json.loads(proc_app.stdout)

    # Pix-only: oculta Boleto/Cartão, usa apresentação limpa e envia PIX automaticamente
    assert "Boleto" not in app_out["pixOnlyPanel"]
    assert "Cartão" not in app_out["pixOnlyPanel"]
    assert "Pix com QR Code direto no app" in app_out["pixOnlyPanel"]
    assert "Boleto" not in app_out["pixOnlySubtitle"] and "Cartão" not in app_out["pixOnlySubtitle"]
    assert 'data-billing-single-method="PIX"' in app_out["pixOnlyCheckout"]
    assert "<select" not in app_out["pixOnlyCheckout"]
    assert "BOLETO" not in app_out["pixOnlyCheckout"]
    assert "CREDIT_CARD" not in app_out["pixOnlyCheckout"]
    assert "Boleto" not in app_out["pixOnlyCheckout"]
    assert "Cartão" not in app_out["pixOnlyCheckout"]
    assert "Pagamento via Pix com QR Code direto no app e liberação imediata" in app_out["pixOnlyCheckout"]
    assert 'data-billing-single-method="PIX"' in app_out["missingFieldCheckout"]
    assert app_out["sentSubscribes"][0]["billing_type"] == "PIX"

    # Todos os métodos habilitados: UI volta a exibir select com PIX, BOLETO e CREDIT_CARD
    assert "Boleto" in app_out["allMethodsPanel"] and "Cartão" in app_out["allMethodsPanel"]
    assert "Boleto" in app_out["allMethodsSubtitle"] and "Cartão" in app_out["allMethodsSubtitle"]
    assert "<select" in app_out["allMethodsCheckout"]
    assert 'value="PIX"' in app_out["allMethodsCheckout"]
    assert 'value="BOLETO"' in app_out["allMethodsCheckout"]
    assert 'value="CREDIT_CARD"' in app_out["allMethodsCheckout"]
    assert app_out["sentSubscribes"][1]["billing_type"] == "BOLETO"

    # Subconjunto PIX + BOLETO: exibe ambos e oculta CREDIT_CARD
    assert "<select" in app_out["pixBoletoCheckout"]
    assert 'value="PIX"' in app_out["pixBoletoCheckout"]
    assert 'value="BOLETO"' in app_out["pixBoletoCheckout"]
    assert 'value="CREDIT_CARD"' not in app_out["pixBoletoCheckout"]
    assert "Cartão" not in app_out["pixBoletoCheckout"]

    # Nenhum texto visível menciona "Asaas"
    for html in (
        app_out["pixOnlyPanel"],
        app_out["pixOnlyCheckout"],
        app_out["allMethodsPanel"],
        app_out["allMethodsCheckout"],
        app_out["pixBoletoCheckout"],
    ):
        assert "asaas" not in _strip_html_tags(html).lower()

    # 3) Landing Page (landing.js): hidratação de allowed_billing_types sem expor "Asaas"
    landing_js = repo_root / "static" / "landing.js"
    landing_harness = r"""
const fs = require("fs");
const vm = require("vm");
const code = fs.readFileSync(process.env.LANDING_JS_PATH, "utf8");

async function runCase(allowed) {
  const noteEl = { textContent: "Pagamento via Pix com QR Code direto no app e liberação imediata." };
  const faqEl = { textContent: "a assinatura é ativada via Pix com QR Code direto no app e liberação imediata" };
  const ctx = vm.createContext({
    window: { location: { hash: "", search: "", replace() {} } },
    URLSearchParams,
    document: {
      getElementById() { return null; },
      querySelectorAll(sel) {
        if (sel === "[data-billing-methods-note]") return [noteEl];
        if (sel === "[data-billing-faq-note]") return [faqEl];
        return [];
      },
    },
    fetch: async () => ({
      ok: true,
      json: async () => ({ default_trial_days: 14, allowed_billing_types: allowed }),
    }),
    encodeURIComponent,
  });
  vm.runInContext(code, ctx, { filename: "static/landing.js" });
  await new Promise((r) => setTimeout(r, 20));
  return { note: noteEl.textContent, faq: faqEl.textContent };
}

(async () => {
  const pixOnly = await runCase(["PIX"]);
  const allMethods = await runCase(["PIX", "BOLETO", "CREDIT_CARD"]);
  process.stdout.write(JSON.stringify({ pixOnly, allMethods }));
})();
"""
    proc_landing = subprocess.run(
        [node_bin, "-e", landing_harness],
        env={"LANDING_JS_PATH": str(landing_js)},
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc_landing.returncode == 0, f"STDOUT: {proc_landing.stdout}\nSTDERR: {proc_landing.stderr}"
    l_out = json.loads(proc_landing.stdout)
    assert "Pix" in l_out["pixOnly"]["note"] and "Boleto" not in l_out["pixOnly"]["note"] and "Cartão" not in l_out["pixOnly"]["note"]
    assert "Pix" in l_out["pixOnly"]["faq"] and "Boleto" not in l_out["pixOnly"]["faq"] and "Cartão" not in l_out["pixOnly"]["faq"]
    assert "Boleto" in l_out["allMethods"]["note"] and "Cartão" in l_out["allMethods"]["note"]
    assert "Boleto" in l_out["allMethods"]["faq"] and "Cartão" in l_out["allMethods"]["faq"]
    for bucket in (l_out["pixOnly"], l_out["allMethods"]):
        assert "asaas" not in bucket["note"].lower()
        assert "asaas" not in bucket["faq"].lower()


