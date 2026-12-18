"""Testes das travas comerciais, fechamento da brecha past_due, auto-recuperação Asaas e reset administrativo de cobrança."""

from datetime import datetime, timedelta, timezone
import importlib
import io
import json
import shutil
import subprocess
import urllib.error
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import billing
import mailer

REPO_ROOT = Path(__file__).resolve().parent.parent
APP_JS_PATH = REPO_ROOT / "static" / "app.js"
INDEX_HTML_PATH = REPO_ROOT / "static" / "index.html"


def _load_app(tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("ADMIN_INITIAL_PASSWORD", "AdminGuard123!")
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("SIGNUP_ORG_LIMIT", raising=False)
    monkeypatch.delenv("ASAAS_API_KEY", raising=False)
    monkeypatch.delenv("ASAAS_WEBHOOK_TOKEN", raising=False)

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


def _signup_client(client: TestClient, idx: int):
    r = client.post(
        "/api/signup",
        json={
            "organization_name": f"Rede Guard {idx}",
            "station_name": f"Posto Guard {idx}",
            "station_code": f"PG{idx:02d}",
            "username": f"gestor_guard_{idx}",
            "email": f"gestor.guard{idx}@posto.com.br",
            "password": "SenhaSegura123",
            "accepted_terms": True,
        },
    )
    assert r.status_code == 200, r.text
    return r.json()


def _make_shifts(count: int = 1):
    return [
        {
            "name": f"Turno {i + 1}",
            "start_hhmm": f"{(5 + (i % 12)):02d}:00",
            "end_hhmm": f"{(13 + (i % 10)):02d}:00",
            "break_minutes": 60,
            "min_staff": 1,
        }
        for i in range(count)
    ]


def _make_employees(count: int = 2, *, shift_name: str = "Turno 1", prefix: str = "Frentista", start_idx: int = 1):
    return [
        {
            "id": f"e_{prefix}_{start_idx + i}",
            "name": f"{prefix} {start_idx + i}",
            "gender": "F" if i % 2 else "M",
            "fixed_shift": shift_name,
            "prev_sundays_streak": 0,
            "prev_consecutive_days": 0,
            "absences": [],
        }
        for i in range(count)
    ]


def _minimal_generate_payload(*, shifts=None, employees=None, start_date: str = "2026-12-21", num_days: int = 30):
    s = shifts if shifts is not None else _make_shifts(1)
    e = employees if employees is not None else _make_employees(2, shift_name=s[0]["name"])
    return {
        "start_date": start_date,
        "num_days": num_days,
        "holidays": [],
        "shifts": s,
        "employees": e,
        "save_to_history": True,
    }


def _assert_no_asaas_leak(text: str):
    assert "asaas" not in (text or "").lower(), f"Texto voltado ao usuário vazou 'asaas': {text}"


class _FakeAsaasClient:
    env = "sandbox"
    emit_nfse = False

    def __init__(self, *, create_sub_side_effects=None, cancel_error=None, recreated_customer_id="cus_new_1"):
        self.create_sub_side_effects = list(create_sub_side_effects or [])
        self.cancel_error = cancel_error
        self.recreated_customer_id = recreated_customer_id
        self.customer_calls = []
        self.create_customer_calls = []
        self.sub_calls = []
        self.cancel_calls = []

    def get_or_create_customer(self, **kwargs):
        self.customer_calls.append(kwargs)
        existing = (kwargs.get("existing_customer_id") or "").strip()
        if existing:
            return {"id": existing}
        return {"id": self.recreated_customer_id}

    def create_customer(self, **kwargs):
        self.create_customer_calls.append(kwargs)
        return {"id": self.recreated_customer_id}

    def create_subscription(self, **kwargs):
        self.sub_calls.append(kwargs)
        if self.create_sub_side_effects:
            effect = self.create_sub_side_effects.pop(0)
            if isinstance(effect, Exception):
                raise effect
            return effect
        return {"id": f"sub_fake_{len(self.sub_calls)}", "status": "ACTIVE", "invoiceUrl": "https://pay.test/inv/1"}

    def list_subscription_payments(self, subscription_id, limit=5):
        return [
            {
                "id": f"pay_{subscription_id}",
                "status": "PENDING",
                "billingType": "PIX",
                "invoiceUrl": f"https://pay.test/inv/{subscription_id}",
                "value": 149.0,
                "dueDate": "2026-12-21",
            }
        ]

    def get_payment_pix_qrcode(self, payment_id):
        return {"encodedImage": "iVBORw0KGgo=", "payload": "000201PIX", "expirationDate": "2026-12-31"}

    def cancel_subscription(self, subscription_id):
        self.cancel_calls.append(subscription_id)
        if self.cancel_error is not None:
            raise self.cancel_error
        return {"deleted": True, "id": subscription_id}


# =============================================================================
# 1. BRECHA CRÍTICA past_due, REBAIXAMENTO max_stations E VETOR B
# =============================================================================


def test_past_due_bloqueia_com_402_e_rebaixa_max_stations(tmp_path, monkeypatch):
    database, main, client = _load_app(tmp_path, monkeypatch)
    monkeypatch.setenv("ASAAS_WEBHOOK_TOKEN", "wh_guard_123")
    fake_asaas = _FakeAsaasClient()
    monkeypatch.setattr(main, "_get_asaas_client", lambda: fake_asaas)

    created = _signup_client(client, 1)
    org_id = created["organization"]["id"]
    station_id = created["station"]["id"]

    # 1) Assina plano Rede e confirma pagamento -> libera 5 postos e gera escala normalmente
    assert client.post(
        "/api/billing/asaas/subscribe",
        json={"plan": "rede", "cycle": "monthly", "billing_type": "PIX", "cpf_cnpj": "52998224725"},
    ).status_code == 200
    assert client.post(
        "/api/billing/asaas/webhook",
        headers={"asaas-access-token": "wh_guard_123"},
        json={
            "event": "PAYMENT_CONFIRMED",
            "payment": {
                "customer": "cus_new_1",
                "subscription": "sub_fake_1",
                "externalReference": f"org:{org_id}:plan:rede:cycle:monthly",
            },
        },
    ).status_code == 200

    # Cria um segundo posto enquanto Rede está ativa
    r_st2 = client.post("/api/stations", json={"name": "Posto Guard 1B", "code": "PG1B"})
    assert r_st2.status_code == 200, r_st2.text
    assert client.post(f"/api/stations/{station_id}/generate", json=_minimal_generate_payload()).status_code == 200

    # 2) PAYMENT_OVERDUE -> past_due agora dispara HTTP 402
    r_ov = client.post(
        "/api/billing/asaas/webhook",
        headers={"asaas-access-token": "wh_guard_123"},
        json={"event": "PAYMENT_OVERDUE", "payment": {"customer": "cus_new_1", "subscription": "sub_fake_1"}},
    )
    assert r_ov.status_code == 200

    bs_ov = client.get("/api/billing/status").json()
    assert bs_ov["organization"]["status"] == "past_due"
    assert bs_ov["billing_expired_lock"] is True
    assert client.get("/api/me").json()["billing_expired_lock"] is True

    r_gen_blocked = client.post(f"/api/stations/{station_id}/generate", json=_minimal_generate_payload())
    assert r_gen_blocked.status_code == 402
    detail = r_gen_blocked.json()["detail"]
    assert "Plano & Assinatura" in detail
    _assert_no_asaas_leak(detail)

    # 3) Cancelamento de assinatura que teve pagamento -> past_due + rebaixa max_stations=1 sem apagar postos
    r_cancel = client.post("/api/billing/asaas/cancel")
    assert r_cancel.status_code == 200, r_cancel.text
    org_after_cancel = r_cancel.json()["organization"]
    assert org_after_cancel["status"] == "past_due"
    assert org_after_cancel["max_stations"] == 1
    assert org_after_cancel["billing_subscription_id"] == ""
    assert org_after_cancel["billing_last_event"] == "SUBSCRIPTION_CANCELED"

    with database.get_conn() as conn:
        st_rows = conn.execute("SELECT billing_status FROM stations WHERE organization_id = ?", (org_id,)).fetchall()
    assert len(st_rows) == 2  # nenhum posto apagado
    assert all(r["billing_status"] == "suspended" for r in st_rows)

    # Ainda bloqueado com 402
    assert client.post(f"/api/stations/{station_id}/generate", json=_minimal_generate_payload()).status_code == 402

    # 4) Reativa via PAYMENT_CONFIRMED e testa SUBSCRIPTION_DELETED e PAYMENT_REFUNDED rebaixando max_stations=1
    for evt in ("SUBSCRIPTION_DELETED", "PAYMENT_REFUNDED"):
        assert client.post(
            "/api/billing/asaas/webhook",
            headers={"asaas-access-token": "wh_guard_123"},
            json={
                "event": "PAYMENT_CONFIRMED",
                "payment": {
                    "customer": "cus_new_1",
                    "subscription": "sub_fake_1",
                    "externalReference": f"org:{org_id}:plan:rede:cycle:monthly",
                },
            },
        ).status_code == 200
        assert client.get("/api/billing/status").json()["organization"]["max_stations"] == 5

        assert client.post(
            "/api/billing/asaas/webhook",
            headers={"asaas-access-token": "wh_guard_123"},
            json={"event": evt, "payment": {"customer": "cus_new_1", "subscription": "sub_fake_1"}},
        ).status_code == 200
        bs_evt = client.get("/api/billing/status").json()
        assert bs_evt["organization"]["status"] == "past_due"
        assert bs_evt["organization"]["max_stations"] == 1
        assert bs_evt["billing_expired_lock"] is True
        assert bs_evt["station_count"] == 2
        assert client.post(f"/api/stations/{station_id}/generate", json=_minimal_generate_payload()).status_code == 402


def test_vetor_b_trial_expirado_subscribe_cancel_permanece_bloqueado_402(tmp_path, monkeypatch):
    database, main, client = _load_app(tmp_path, monkeypatch)
    fake_asaas = _FakeAsaasClient()
    monkeypatch.setattr(main, "_get_asaas_client", lambda: fake_asaas)

    created = _signup_client(client, 2)
    org_id = created["organization"]["id"]
    station_id = created["station"]["id"]

    # Expira o trial no passado
    expired_iso = (datetime.now(timezone.utc) - timedelta(days=3)).isoformat()
    with database.get_conn() as conn:
        conn.execute("UPDATE organizations SET trial_ends_at = ? WHERE id = ?", (expired_iso, org_id))

    assert client.post(f"/api/stations/{station_id}/generate", json=_minimal_generate_payload()).status_code == 402

    # Vetor B: inicia checkout sem pagar e depois cancela
    r_sub = client.post(
        "/api/billing/asaas/subscribe",
        json={"plan": "posto_unico", "cycle": "monthly", "billing_type": "PIX", "cpf_cnpj": "52998224725"},
    )
    assert r_sub.status_code == 200
    assert client.post(f"/api/stations/{station_id}/generate", json=_minimal_generate_payload()).status_code == 402

    r_cancel = client.post("/api/billing/asaas/cancel")
    assert r_cancel.status_code == 200, r_cancel.text
    org_after = r_cancel.json()["organization"]
    assert org_after["status"] == "trial"
    assert org_after["trial_ends_at"] == expired_iso
    assert org_after["trial_expired"] is True
    assert org_after["billing_subscription_id"] == ""
    assert org_after["billing_invoice_url"] == ""
    assert org_after["billing_pending_plan"] == ""
    assert org_after["billing_last_event"] == "SUBSCRIPTION_CANCELED"

    with database.get_conn() as conn:
        st = conn.execute("SELECT billing_status FROM stations WHERE id = ?", (station_id,)).fetchone()
    assert st["billing_status"] == "trial"

    # Continua bloqueado com HTTP 402
    assert client.get("/api/billing/status").json()["billing_expired_lock"] is True
    assert client.post(f"/api/stations/{station_id}/generate", json=_minimal_generate_payload()).status_code == 402


def test_trial_ativo_subscribe_sem_pagar_e_cancel_preserva_trial_ativo(tmp_path, monkeypatch):
    _, main, client = _load_app(tmp_path, monkeypatch)
    fake_asaas = _FakeAsaasClient()
    monkeypatch.setattr(main, "_get_asaas_client", lambda: fake_asaas)

    created = _signup_client(client, 3)
    station_id = created["station"]["id"]

    assert client.post(
        "/api/billing/asaas/subscribe",
        json={"plan": "posto_unico", "cycle": "monthly", "billing_type": "PIX", "cpf_cnpj": "52998224725"},
    ).status_code == 200
    r_cancel = client.post("/api/billing/asaas/cancel")
    assert r_cancel.status_code == 200
    assert r_cancel.json()["organization"]["status"] == "trial"
    assert client.get("/api/billing/status").json()["billing_expired_lock"] is False
    assert client.post(f"/api/stations/{station_id}/generate", json=_minimal_generate_payload()).status_code == 200


# =============================================================================
# 2. AUTO-RECUPERAÇÃO DE billing_customer_id INVÁLIDO / APAGADO
# =============================================================================


@pytest.mark.parametrize(
    "status_code,err_msg",
    [
        (404, "Cliente não encontrado no provedor de pagamento."),
        (400, "O campo customer informado é inválido ou foi removido."),
    ],
)
def test_auto_recuperacao_customer_invalido_recria_e_retenta_uma_vez(tmp_path, monkeypatch, status_code, err_msg):
    database, main, client = _load_app(tmp_path, monkeypatch)
    created = _signup_client(client, 4)
    org_id = created["organization"]["id"]

    with database.get_conn() as conn:
        conn.execute("UPDATE organizations SET billing_customer_id = 'cus_stale_old' WHERE id = ?", (org_id,))

    fake_asaas = _FakeAsaasClient(
        create_sub_side_effects=[
            billing.AsaasAPIError(err_msg, status_code=status_code),
            {"id": "sub_recovered_ok", "status": "PENDING", "invoiceUrl": "https://pay.test/inv/recovered"},
        ],
        recreated_customer_id="cus_recovered_99",
    )
    monkeypatch.setattr(main, "_get_asaas_client", lambda: fake_asaas)

    r_sub = client.post(
        "/api/billing/asaas/subscribe",
        json={"plan": "posto_unico", "cycle": "monthly", "billing_type": "PIX", "cpf_cnpj": "52998224725"},
    )
    assert r_sub.status_code == 200, r_sub.text
    body = r_sub.json()
    assert body["customer_id"] == "cus_recovered_99"
    assert body["subscription_id"] == "sub_recovered_ok"
    assert len(fake_asaas.sub_calls) == 2
    assert fake_asaas.sub_calls[0]["customer_id"] == "cus_stale_old"
    assert fake_asaas.sub_calls[1]["customer_id"] == "cus_recovered_99"
    assert fake_asaas.customer_calls[1]["existing_customer_id"] == ""

    with database.get_conn() as conn:
        org_db = conn.execute("SELECT billing_customer_id, billing_subscription_id FROM organizations WHERE id = ?", (org_id,)).fetchone()
    assert org_db["billing_customer_id"] == "cus_recovered_99"
    assert org_db["billing_subscription_id"] == "sub_recovered_ok"


def test_erro_400_nao_relacionado_a_cliente_nao_recria_cliente(tmp_path, monkeypatch):
    database, main, client = _load_app(tmp_path, monkeypatch)
    created = _signup_client(client, 5)
    org_id = created["organization"]["id"]

    with database.get_conn() as conn:
        conn.execute("UPDATE organizations SET billing_customer_id = 'cus_ok_keep' WHERE id = ?", (org_id,))

    fake_asaas = _FakeAsaasClient(
        create_sub_side_effects=[
            billing.AsaasAPIError("O valor da assinatura está abaixo do mínimo permitido.", status_code=400),
        ]
    )
    monkeypatch.setattr(main, "_get_asaas_client", lambda: fake_asaas)

    r_sub = client.post(
        "/api/billing/asaas/subscribe",
        json={"plan": "posto_unico", "cycle": "monthly", "billing_type": "PIX", "cpf_cnpj": "52998224725"},
    )
    assert r_sub.status_code == 400
    assert len(fake_asaas.sub_calls) == 1
    assert len(fake_asaas.customer_calls) == 1


# =============================================================================
# 3. SUPERADMIN RESETAR COBRANÇA (RBAC, PLATAFORMA, 404 BEST-EFFORT, CAMPOS)
# =============================================================================


def test_superadmin_reset_billing_completo_rbac_e_tolerancia_404(tmp_path, monkeypatch):
    database, main, client = _load_app(tmp_path, monkeypatch)
    created = _signup_client(client, 6)
    org_id = created["organization"]["id"]

    # Admin comum não pode chamar reset-billing -> 403
    assert client.post(f"/api/superadmin/organizations/{org_id}/reset-billing").status_code == 403

    # Cria 2º posto e simula conta paga + cortesia + trial vencido + todos campos de billing preenchidos
    past_iso = (datetime.now(timezone.utc) - timedelta(days=10)).isoformat()
    with database.get_conn() as conn:
        conn.execute(
            """
            UPDATE organizations
            SET plan = 'rede',
                status = 'active',
                max_stations = 5,
                trial_ends_at = ?,
                billing_customer_id = 'cus_old_reset',
                billing_subscription_id = 'sub_old_reset',
                billing_provider = 'asaas',
                billing_cycle = 'yearly',
                billing_payment_method = 'PIX',
                billing_invoice_url = 'https://pay.test/inv/old',
                billing_pending_plan = 'rede',
                billing_last_event = 'PAYMENT_CONFIRMED',
                billing_last_event_at = ?,
                complimentary_active = 1,
                complimentary_until = ?,
                complimentary_reason = 'Piloto',
                complimentary_granted_by = 'admin',
                complimentary_granted_at = ?
            WHERE id = ?
            """,
            (past_iso, past_iso, (datetime.now(timezone.utc) + timedelta(days=30)).isoformat(), past_iso, org_id),
        )
        conn.execute(
            "INSERT INTO stations (organization_id, name, code, holidays_json, default_start_date, default_num_days, billing_status, created_at) VALUES (?, 'Posto Reset B', 'PRB', '[]', '2026-12-21', 35, 'active', ?)",
            (org_id, past_iso),
        )
        conn.execute("UPDATE stations SET billing_status = 'active' WHERE organization_id = ?", (org_id,))
        platform_org_id = conn.execute("SELECT organization_id FROM users WHERE role = 'superadmin' LIMIT 1").fetchone()["organization_id"]

    # Login como superadmin
    _login(client, "admin", "AdminGuard123!")

    # Conta técnica da plataforma -> 400
    r_plat = client.post(f"/api/superadmin/organizations/{platform_org_id}/reset-billing")
    assert r_plat.status_code == 400
    _assert_no_asaas_leak(r_plat.json()["detail"])

    # Organização inexistente -> 404
    assert client.post("/api/superadmin/organizations/999999/reset-billing").status_code == 404

    # Caso A: cancelamento no Asaas funciona
    fake_ok = _FakeAsaasClient()
    monkeypatch.setattr(main, "_get_asaas_client", lambda: fake_ok)
    r_reset = client.post(f"/api/superadmin/organizations/{org_id}/reset-billing")
    assert r_reset.status_code == 200, r_reset.text
    res_body = r_reset.json()
    assert res_body["ok"] is True
    assert res_body["asaas_canceled"] is True
    assert res_body["previous_subscription_id"] == "sub_old_reset"
    assert res_body["trial_renewed"] is True
    assert res_body["complimentary_reset"] is True
    assert fake_ok.cancel_calls == ["sub_old_reset"]
    _assert_no_asaas_leak(res_body["asaas_note"])

    org_out = res_body["organization"]
    assert org_out["plan"] == "trial"
    assert org_out["status"] == "trial"
    assert org_out["max_stations"] == 1
    assert org_out["trial_expired"] is False
    assert org_out["complimentary_active"] is False
    assert org_out["billing_customer_id"] == ""
    assert org_out["billing_subscription_id"] == ""
    assert org_out["billing_provider"] == ""
    assert org_out["billing_payment_method"] == ""
    assert org_out["billing_invoice_url"] == ""
    assert org_out["billing_pending_plan"] == ""
    assert org_out["billing_last_event"] == ""
    assert org_out["billing_last_event_at"] is None

    with database.get_conn() as conn:
        org_db = conn.execute("SELECT * FROM organizations WHERE id = ?", (org_id,)).fetchone()
        st_rows = conn.execute("SELECT billing_status FROM stations WHERE organization_id = ?", (org_id,)).fetchall()
    assert org_db["billing_customer_id"] == ""
    assert org_db["billing_subscription_id"] == ""
    assert org_db["billing_provider"] == ""
    assert org_db["billing_cycle"] == ""
    assert org_db["billing_payment_method"] == ""
    assert org_db["billing_invoice_url"] == ""
    assert org_db["billing_pending_plan"] == ""
    assert org_db["billing_last_event"] == ""
    assert org_db["billing_last_event_at"] is None
    assert len(st_rows) == 2  # postos preservados
    assert all(r["billing_status"] == "trial" for r in st_rows)

    # Caso B: assinatura inexistente (404 no Asaas) não impede o reset
    with database.get_conn() as conn:
        conn.execute(
            "UPDATE organizations SET billing_subscription_id = 'sub_gone_404', status = 'past_due', plan = 'posto_unico' WHERE id = ?",
            (org_id,),
        )
    fake_404 = _FakeAsaasClient(cancel_error=billing.AsaasAPIError("Assinatura não encontrada.", status_code=404))
    monkeypatch.setattr(main, "_get_asaas_client", lambda: fake_404)
    r_reset_404 = client.post(f"/api/superadmin/organizations/{org_id}/reset-billing")
    assert r_reset_404.status_code == 200, r_reset_404.text
    b404 = r_reset_404.json()
    assert b404["ok"] is True
    assert b404["asaas_canceled"] is False
    assert b404["organization"]["status"] == "trial"
    assert b404["organization"]["billing_subscription_id"] == ""
    _assert_no_asaas_leak(b404["asaas_note"])


# =============================================================================
# 4. LIMITES COMERCIAIS (MEGA-POSTO, POSTO GIRATÓRIO 30D) E ISENÇÃO SUPERADMIN
# =============================================================================


def test_limites_comerciais_equipe_turnos_30d_e_isencao_superadmin(tmp_path, monkeypatch):
    database, main, client = _load_app(tmp_path, monkeypatch)
    created = _signup_client(client, 7)
    org_id = created["organization"]["id"]
    station_id = created["station"]["id"]

    # Verifica exposição aditiva em GET /api/billing/status
    bs = client.get("/api/billing/status").json()
    assert bs["plan_limits"]["max_employees_per_station"] == 30
    assert bs["plan_limits"]["max_shifts_per_station"] == 10
    assert bs["plan_limits"]["max_distinct_employees_30d"] == 45
    by_plan = {p["id"]: p for p in bs["plans"]}
    assert by_plan["posto_unico"]["max_employees_per_station"] == 30
    assert by_plan["posto_unico"]["max_shifts_per_station"] == 10
    assert by_plan["posto_unico"]["max_distinct_employees_30d"] == 45
    assert by_plan["rede"]["max_employees_per_station"] == 50
    assert by_plan["rede"]["max_shifts_per_station"] == 12
    assert by_plan["rede"]["max_distinct_employees_30d"] == 75
    assert billing.get_plan_limits("corporativo") == {
        "max_stations": 20,
        "max_employees_per_station": 100,
        "max_shifts_per_station": 20,
        "max_distinct_employees_30d": 150,
    }

    # 1) Mega-posto: 31 frentistas bloqueado em PUT /config e POST /generate (HTTP 402)
    r_cfg_31 = client.put(
        f"/api/stations/{station_id}/config",
        json={"shifts": _make_shifts(1), "employees": _make_employees(31)},
    )
    assert r_cfg_31.status_code == 402
    assert "30 frentista" in r_cfg_31.json()["detail"]
    _assert_no_asaas_leak(r_cfg_31.json()["detail"])

    r_gen_31 = client.post(
        f"/api/stations/{station_id}/generate",
        json=_minimal_generate_payload(shifts=_make_shifts(1), employees=_make_employees(31)),
    )
    assert r_gen_31.status_code == 402
    _assert_no_asaas_leak(r_gen_31.json()["detail"])

    # 11 turnos bloqueado em PUT /config e POST /generate (HTTP 402)
    r_cfg_11s = client.put(
        f"/api/stations/{station_id}/config",
        json={"shifts": _make_shifts(11), "employees": _make_employees(2)},
    )
    assert r_cfg_11s.status_code == 402
    assert "10 turno" in r_cfg_11s.json()["detail"]
    _assert_no_asaas_leak(r_cfg_11s.json()["detail"])

    # No limite (30 frentistas e 10 turnos) é aceito em /config
    r_cfg_ok = client.put(
        f"/api/stations/{station_id}/config",
        json={"shifts": _make_shifts(10), "employees": _make_employees(30)},
    )
    assert r_cfg_ok.status_code == 200, r_cfg_ok.text

    # 2) Posto giratório (max_distinct_employees_30d = 45):
    # Registra histórico recente (últimos 30 dias) com 25 frentistas distintos (Posto A)
    recent_iso = (datetime.now(timezone.utc) - timedelta(days=5)).isoformat()
    old_iso = (datetime.now(timezone.utc) - timedelta(days=45)).isoformat()
    recent_summary = [{"id": f"hist_{i}", "name": f"Equipe Posto A {i}", "cpf": ""} for i in range(25)]
    old_summary = [{"id": f"old_{i}", "name": f"Equipe Antiga {i}", "cpf": ""} for i in range(40)]
    with database.get_conn() as conn:
        conn.execute(
            "INSERT INTO schedules (station_id, start_date, num_days, holidays_json, status, created_by, created_at, result_json) VALUES (?, '2026-12-01', 30, '[]', 'draft', 'gestor_guard_7', ?, ?)",
            (station_id, recent_iso, json.dumps({"employee_summary": recent_summary})),
        )
        conn.execute(
            "INSERT INTO schedules (station_id, start_date, num_days, holidays_json, status, created_by, created_at, result_json) VALUES (?, '2026-10-01', 30, '[]', 'draft', 'gestor_guard_7', ?, ?)",
            (station_id, old_iso, json.dumps({"employee_summary": old_summary})),
        )

    # Regenerar com a MESMA equipe (25 já conhecidos -> total 25 <= 45) funciona; escalas >30d (40 pessoas) NÃO entram na conta!
    same_team = _make_employees(2, prefix="Equipe Posto A", start_idx=0)
    assert client.post(
        f"/api/stations/{station_id}/generate",
        json=_minimal_generate_payload(shifts=_make_shifts(1), employees=same_team),
    ).status_code == 200

    # Rodar uma segunda equipe de 21 pessoas diferentes (25 + 21 = 46 > 45) -> bloqueia com HTTP 402!
    rotating_team = _make_employees(21, prefix="Equipe Posto B", start_idx=1)
    r_rot = client.post(
        f"/api/stations/{station_id}/generate",
        json=_minimal_generate_payload(shifts=_make_shifts(1), employees=rotating_team),
    )
    assert r_rot.status_code == 402
    assert "45" in r_rot.json()["detail"]
    _assert_no_asaas_leak(r_rot.json()["detail"])

    # 3) Isenção de superadmin: superadmin não sofre bloqueio de cota em seu posto (mesmo acima de 30 frentistas, 10 turnos e 45 distintos em 30d)
    _login(client, "admin", "AdminGuard123!")
    sa_station_id = client.get("/api/stations").json()[0]["id"]
    with database.get_conn() as conn:
        conn.execute(
            "INSERT INTO schedules (station_id, start_date, num_days, holidays_json, status, created_by, created_at, result_json) VALUES (?, '2026-12-01', 30, '[]', 'draft', 'admin', ?, ?)",
            (sa_station_id, recent_iso, json.dumps({"employee_summary": [{"id": f"sa_{i}", "name": f"SA Hist {i}", "cpf": ""} for i in range(40)]})),
        )
    assert client.put(
        f"/api/stations/{sa_station_id}/config",
        json={"shifts": _make_shifts(11), "employees": _make_employees(31)},
    ).status_code == 200
    assert client.post(
        f"/api/stations/{sa_station_id}/generate",
        json=_minimal_generate_payload(shifts=_make_shifts(1), employees=rotating_team),
    ).status_code == 200

    # 4) Upgrade para plano Rede amplia limites (50 frentistas, 12 turnos, 75 distintos em 30d)
    with database.get_conn() as conn:
        conn.execute("UPDATE organizations SET plan = 'rede', status = 'active', max_stations = 5 WHERE id = ?", (org_id,))
    _login(client, "gestor_guard_7", "SenhaSegura123")
    bs_rede = client.get("/api/billing/status").json()
    assert bs_rede["plan_limits"]["max_employees_per_station"] == 50
    assert bs_rede["plan_limits"]["max_shifts_per_station"] == 12
    assert bs_rede["plan_limits"]["max_distinct_employees_30d"] == 75
    assert client.put(
        f"/api/stations/{station_id}/config",
        json={"shifts": _make_shifts(12), "employees": _make_employees(35)},
    ).status_code == 200


# =============================================================================
# 5. ESCAPES SECUNDÁRIOS DO HTTP 402 E PRESERVAÇÃO DE ROTAS PERMITIDAS
# =============================================================================


def test_escapes_secundarios_402_bloqueados_e_leitura_preservada(tmp_path, monkeypatch):
    database, _, client = _load_app(tmp_path, monkeypatch)
    created = _signup_client(client, 8)
    org_id = created["organization"]["id"]
    station_id = created["station"]["id"]

    # Setup prévio com trial ativo: gera escala, cria link da equipe e abre solicitação do frentista
    r_gen = client.post(f"/api/stations/{station_id}/generate", json=_minimal_generate_payload())
    assert r_gen.status_code == 200
    schedule_id = r_gen.json()["schedule_id"]

    r_link = client.post(f"/api/stations/{station_id}/crew/e_Frentista_1/link")
    assert r_link.status_code == 200, r_link.text
    crew_token = r_link.json()["token"]

    r_creq = client.post(
        "/api/crew/requests",
        headers={"X-Crew-Token": crew_token},
        json={"type": "folga", "start": "2026-12-23", "end": "2026-12-23", "note": "Consulta"},
    )
    assert r_creq.status_code == 200, r_creq.text
    crew_req_body = r_creq.json()
    crew_req_id = crew_req_body["id"] if "id" in crew_req_body else crew_req_body["request"]["id"]

    # Expira trial (e valida também o estado past_due)
    expired_iso = (datetime.now(timezone.utc) - timedelta(days=2)).isoformat()
    for state_name, sql, params in [
        ("trial_expired", "UPDATE organizations SET status = 'trial', trial_ends_at = ? WHERE id = ?", (expired_iso, org_id)),
        ("past_due", "UPDATE organizations SET status = 'past_due' WHERE id = ?", (org_id,)),
    ]:
        with database.get_conn() as conn:
            conn.execute(sql, params)

        # Todos os escapes secundários devem responder 402
        r_new_st = client.post("/api/stations", json={"name": f"Posto Bloq {state_name}", "code": "BLQ"})
        assert r_new_st.status_code == 402, (state_name, r_new_st.text)

        r_cfg = client.put(
            f"/api/stations/{station_id}/config",
            json={"shifts": _make_shifts(1), "employees": _make_employees(2)},
        )
        assert r_cfg.status_code == 402, (state_name, r_cfg.text)

        r_abs_post = client.post(
            f"/api/stations/{station_id}/absences",
            json={"employee_id": "e_Frentista_1", "start": "2026-12-24", "end": "2026-12-24", "type": "folga"},
        )
        assert r_abs_post.status_code == 402, (state_name, r_abs_post.text)

        r_abs_del = client.request(
            "DELETE",
            f"/api/stations/{station_id}/absences",
            json={"employee_id": "e_Frentista_1", "start": "2026-12-24", "end": "2026-12-24", "type": "folga"},
        )
        assert r_abs_del.status_code == 402, (state_name, r_abs_del.text)

        r_dec = client.post(
            f"/api/crew-requests/{crew_req_id}/decision",
            json={"decision": "reject", "response_note": "Teste"},
        )
        assert r_dec.status_code == 402, (state_name, r_dec.text)

        r_relink = client.post(f"/api/stations/{station_id}/crew/e_Frentista_1/link")
        assert r_relink.status_code == 402, (state_name, r_relink.text)

        r_del_sched = client.delete(f"/api/schedules/{schedule_id}")
        assert r_del_sched.status_code == 402, (state_name, r_del_sched.text)

        # Rotas preservadas continuam acessíveis (200)
        assert client.get("/api/stations").status_code == 200
        assert client.get(f"/api/stations/{station_id}/config").status_code == 200
        assert client.get(f"/api/stations/{station_id}/crew").status_code == 200
        assert client.get(f"/api/stations/{station_id}/crew-requests").status_code == 200
        assert client.get(f"/api/schedules/{schedule_id}").status_code == 200
        assert client.get("/api/billing/status").status_code == 200
        assert client.get("/api/support/requests/mine").status_code == 200
        assert client.post(
            "/api/support/requests",
            json={"category": "cobranca", "subject": f"Dúvida {state_name}", "message": "Como regularizar a assinatura?"},
        ).status_code in (200, 201)
        assert client.post(
            "/api/beta-feedback",
            json={"rating": 4, "would_subscribe": "sim", "comment": "Ótimo sistema", "source": "trial_expired"},
        ).status_code in (200, 201)
        assert client.get("/api/crew/me", headers={"X-Crew-Token": crew_token}).status_code == 200


# =============================================================================
# 6. FRONTEND: past_due, 402 DE COTA E BOTÃO RESETAR COBRANÇA NO SUPERADMIN
# =============================================================================


def test_frontend_past_due_quota_402_e_reset_cobranca_ui():
    node_bin = shutil.which("node")
    if not node_bin:
        pytest.skip("node não disponível no ambiente")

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
    id, innerHTML: "", textContent: "", value: "", checked: true, disabled: false,
    className: "", classList: makeClassList(), dataset: {}, onclick: null,
    setAttribute() {}, getAttribute() { return null; },
    querySelectorAll() { return []; }, addEventListener() {}, appendChild() {}, remove() {},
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
const sandbox = {
  console, document: doc,
  window: { innerWidth: 1440, innerHeight: 900, location: { origin: "https://escalaposto.com.br" }, addEventListener() {} },
  location: { hash: "", search: "", pathname: "/app", reload() {} },
  localStorage: { getItem() { return null; }, setItem() {}, removeItem() {} },
  sessionStorage: { getItem() { return null; }, setItem() {}, removeItem() {} },
  URLSearchParams,
  fetch: async (url, opts) => {
    fetchCalls.push({ url, opts });
    if (String(url).includes("/reset-billing")) {
      return { ok: true, status: 200, json: async () => ({ ok: true, asaas_canceled: true, asaas_note: "Assinatura anterior cancelada no gateway de pagamento." }) };
    }
    return { ok: false, status: 401, json: async () => ({}) };
  },
  setTimeout, clearTimeout, setInterval: () => 1, clearInterval() {},
  Date, Math, JSON, Map, Set, Array, Object, Number, String, Boolean, RegExp, Promise,
  encodeURIComponent, decodeURIComponent,
};
vm.createContext(sandbox);
vm.runInContext(fs.readFileSync(process.argv[1], "utf8"), sandbox);

const toasts = [];
sandbox.showToast = (msg, type) => toasts.push({ msg, type });
let lastModal = null;
sandbox.openGenericModal = (cfg) => { lastModal = cfg; };
sandbox.closeGenericModal = () => {};
sandbox.carregarSuperadminDados = async () => {};

// 1) past_due dispara lock, banner e modal sem mencionar Asaas
vm.runInContext(`
  currentUser = {
    role: "admin",
    organization: { id: 10, name: "Posto X", status: "past_due", billing_mode: "past_due" },
    beta_feedback_submitted: false
  };
`, sandbox);
if (!sandbox.isBillingExpiredLock()) throw new Error("past_due deve retornar isBillingExpiredLock() === true");
sandbox.renderBillingTrialBanners();
const bannerText = elements.billingExpiredBannerText.textContent;
if (!bannerText.includes("pendente ou cancelada") || bannerText.toLowerCase().includes("asaas")) {
  throw new Error("Banner past_due inesperado: " + bannerText);
}
sandbox.abrirModalBillingExpirado();
const modalTitle = elements.billingExpiredModalTitle.textContent;
const modalDesc = elements.billingExpiredModalDesc.textContent;
if (!modalTitle.includes("pendente") || modalDesc.toLowerCase().includes("asaas")) {
  throw new Error("Modal past_due inesperado: " + modalTitle + " | " + modalDesc);
}

// 2) HTTP 402 por Limite do plano NÃO trava currentUser.billing_expired_lock
vm.runInContext(`
  currentUser = {
    role: "admin",
    billing_expired_lock: false,
    organization: { id: 10, name: "Posto X", status: "trial", billing_mode: "trial", trial_expired: false }
  };
`, sandbox);
const handledQuota = sandbox.tratarErro402Vencimento(
  { status: 402 },
  { detail: "Limite do plano atingido: seu plano permite até 30 frentista(s) por posto." }
);
if (!handledQuota) throw new Error("tratarErro402Vencimento deve retornar true");
if (vm.runInContext("currentUser.billing_expired_lock", sandbox) !== false) {
  throw new Error("402 de cota não deve marcar billing_expired_lock = true");
}
if (!toasts.some((t) => t.type === "warning" && t.msg.includes("Limite do plano atingido"))) {
  throw new Error("Toast de aviso de limite do plano não disparado");
}

// 3) Superadmin exibe Resetar cobrança para cliente e omite para conta plataforma
vm.runInContext(`
  currentUser = { role: "superadmin", organization: { id: 1, name: "Plataforma" } };
  superadminOrgs = [
    { id: 1, name: "Plataforma", status: "active", plan: "corporativo", is_platform_org: true, max_stations: 999, station_count: 1, user_count: 1, legal_accepted_count: 1, admins: [] },
    { id: 2, name: "Posto Cliente", status: "active", plan: "rede", is_platform_org: false, max_stations: 5, station_count: 2, user_count: 2, legal_accepted_count: 2, admins: [] }
  ];
`, sandbox);
sandbox.renderSuperadminOrgs();
const orgHtml = elements.saOrgsList.innerHTML;
if (!orgHtml.includes("abrirModalResetarCobrancaOrg(2)")) {
  throw new Error("Botão Resetar cobrança ausente para organização cliente");
}
if (orgHtml.includes("abrirModalResetarCobrancaOrg(1)")) {
  throw new Error("Botão Resetar cobrança não deve aparecer para conta técnica da plataforma");
}
if (orgHtml.toLowerCase().includes("asaas")) {
  throw new Error("UI do Superadmin mencionou Asaas");
}

// Abre modal de confirmação e confirma o reset
sandbox.abrirModalResetarCobrancaOrg(2);
if (!lastModal || !lastModal.title.includes("Resetar cobrança") || lastModal.bodyHtml.toLowerCase().includes("asaas")) {
  throw new Error("Modal de Resetar cobrança inválido");
}
(async () => {
  await elements.btnSaConfirmResetBilling.onclick();
  const hit = fetchCalls.find((c) => c.url === "/api/superadmin/organizations/2/reset-billing" && c.opts.method === "POST");
  if (!hit) throw new Error("Endpoint /reset-billing não foi chamado");
  const sentBody = JSON.parse(hit.opts.body);
  if (sentBody.reset_complimentary !== true || sentBody.renew_trial !== true) {
    throw new Error("Payload de reset-billing inesperado: " + hit.opts.body);
  }
  console.log("FRONTEND_GUARDS_OK");
})().catch((err) => { console.error(err); process.exit(1); });
"""
    proc = subprocess.run(
        [node_bin, "-e", harness, str(APP_JS_PATH)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    assert "FRONTEND_GUARDS_OK" in proc.stdout
    assert "reset administrativo de cobrança" in INDEX_HTML_PATH.read_text(encoding="utf-8").lower()


# =============================================================================
# 7. SINCRONIZAÇÃO DE CPF/CNPJ NO ASAAS (PUT /customers/{id}) E OBRIGATORIEDADE
# =============================================================================


class _FakeHTTPResponse:
    def __init__(self, payload: dict):
        self._raw = json.dumps(payload).encode("utf-8")

    def read(self):
        return self._raw

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


def test_get_or_create_customer_atualiza_cpf_cnpj_via_put_quando_encontrado_sem_documento():
    requests_log: list[tuple[str, str, dict | None]] = []

    def fake_opener(req, timeout=15):
        body = json.loads(req.data.decode("utf-8")) if req.data else None
        requests_log.append((req.get_method(), req.full_url, body))
        if req.get_method() == "GET" and "/customers" in req.full_url:
            return _FakeHTTPResponse(
                {
                    "data": [
                        {
                            "id": "cus_legacy_sem_cpf",
                            "name": "Marcelo",
                            "email": "mdanelon@gmail.com",
                            "cpfCnpj": None,
                        }
                    ]
                }
            )
        if req.get_method() == "PUT" and req.full_url.endswith("/customers/cus_legacy_sem_cpf"):
            return _FakeHTTPResponse(
                {
                    "id": "cus_legacy_sem_cpf",
                    "name": body.get("name"),
                    "email": body.get("email"),
                    "cpfCnpj": body.get("cpfCnpj"),
                }
            )
        raise AssertionError(f"Chamada inesperada: {req.get_method()} {req.full_url}")

    cli = billing.AsaasClient(api_key="test_key", env="production", opener=fake_opener)
    cust = cli.get_or_create_customer(
        name="Marcelo Danelon",
        email="mdanelon@gmail.com",
        cpf_cnpj="13189923892",
        mobile_phone="(11) 99999-8888",
        external_reference="org:12",
    )

    assert cust["id"] == "cus_legacy_sem_cpf"
    assert cust["cpfCnpj"] == "13189923892"
    put_calls = [(m, u, b) for m, u, b in requests_log if m == "PUT"]
    assert len(put_calls) == 1
    assert put_calls[0][1].endswith("/customers/cus_legacy_sem_cpf")
    assert put_calls[0][2] == {
        "name": "Marcelo Danelon",
        "email": "mdanelon@gmail.com",
        "cpfCnpj": "13189923892",
        "mobilePhone": "11999998888",
    }

    # Se o cliente remoto já tiver o mesmo CPF/CNPJ (mesmo com máscara), NÃO dispara PUT desnecessário
    requests_log.clear()

    def fake_opener_same_cpf(req, timeout=15):
        body = json.loads(req.data.decode("utf-8")) if req.data else None
        requests_log.append((req.get_method(), req.full_url, body))
        if req.get_method() == "GET" and "/customers" in req.full_url:
            return _FakeHTTPResponse(
                {"data": [{"id": "cus_already_synced", "cpfCnpj": "131.899.238-92"}]}
            )
        raise AssertionError(f"Não deveria chamar {req.get_method()} {req.full_url}")

    cli_same = billing.AsaasClient(api_key="test_key", env="production", opener=fake_opener_same_cpf)
    cust_same = cli_same.get_or_create_customer(
        name="Marcelo Danelon",
        email="mdanelon@gmail.com",
        cpf_cnpj="13189923892",
        external_reference="org:12",
    )
    assert cust_same["id"] == "cus_already_synced"
    assert not any(m == "PUT" for m, _, _ in requests_log)


def test_get_or_create_customer_existing_id_sincroniza_cpf_e_recupera_de_404():
    # Caso A: existing_customer_id + cpf_cnpj -> sincroniza via PUT /customers/{id}
    calls_a: list[tuple[str, str, dict | None]] = []

    def opener_a(req, timeout=15):
        body = json.loads(req.data.decode("utf-8")) if req.data else None
        calls_a.append((req.get_method(), req.full_url, body))
        if req.get_method() == "PUT" and req.full_url.endswith("/customers/cus_existing_1"):
            return _FakeHTTPResponse({"id": "cus_existing_1", "cpfCnpj": body["cpfCnpj"]})
        raise AssertionError(f"Chamada inesperada: {req.get_method()} {req.full_url}")

    cli_a = billing.AsaasClient(api_key="k", env="sandbox", opener=opener_a)
    res_a = cli_a.get_or_create_customer(
        name="Posto Alfa",
        email="fin@alfa.com",
        cpf_cnpj="131.899.238-92",
        existing_customer_id="cus_existing_1",
    )
    assert res_a["id"] == "cus_existing_1"
    assert len(calls_a) == 1
    assert calls_a[0][0] == "PUT"
    assert calls_a[0][2]["cpfCnpj"] == "13189923892"

    # Caso B: existing_customer_id sem cpf_cnpj -> preserva comportamento atual sem chamada HTTP extra
    def opener_never(req, timeout=15):
        raise AssertionError("Não deve fazer chamada HTTP quando existing_customer_id não tem cpf_cnpj")

    cli_b = billing.AsaasClient(api_key="k", env="sandbox", opener=opener_never)
    assert cli_b.get_or_create_customer(name="Posto Alfa", existing_customer_id="cus_existing_1") == {"id": "cus_existing_1"}

    # Caso C: existing_customer_id retorna 404 no PUT -> fallback automático para find_customer / create_customer
    calls_c: list[tuple[str, str, dict | None]] = []

    def opener_c(req, timeout=15):
        body = json.loads(req.data.decode("utf-8")) if req.data else None
        calls_c.append((req.get_method(), req.full_url, body))
        if req.get_method() == "PUT" and req.full_url.endswith("/customers/cus_deleted_404"):
            err_body = json.dumps({"errors": [{"code": "not_found", "description": "Cliente não encontrado."}]}).encode("utf-8")
            raise urllib.error.HTTPError(req.full_url, 404, "Not Found", {}, io.BytesIO(err_body))
        if req.get_method() == "GET" and "/customers" in req.full_url:
            return _FakeHTTPResponse({"data": []})
        if req.get_method() == "POST" and req.full_url.endswith("/customers"):
            return _FakeHTTPResponse({"id": "cus_recreated_after_404", "cpfCnpj": body["cpfCnpj"]})
        raise AssertionError(f"Chamada inesperada: {req.get_method()} {req.full_url}")

    cli_c = billing.AsaasClient(api_key="k", env="sandbox", opener=opener_c)
    res_c = cli_c.get_or_create_customer(
        name="Posto Alfa",
        email="fin@alfa.com",
        cpf_cnpj="13189923892",
        external_reference="org:55",
        existing_customer_id="cus_deleted_404",
    )
    assert res_c["id"] == "cus_recreated_after_404"
    assert [m for m, _, _ in calls_c][0] == "PUT"
    assert any(m == "POST" and u.endswith("/customers") and b["cpfCnpj"] == "13189923892" for m, u, b in calls_c)

    # Caso D: PUT retorna 400 por CPF inválido -> NÃO mascarar com fallback; propagar AsaasAPIError
    def opener_d(req, timeout=15):
        err_body = json.dumps(
            {"errors": [{"code": "invalid_cpfCnpj", "description": "O CPF ou CNPJ informado é inválido."}]}
        ).encode("utf-8")
        raise urllib.error.HTTPError(req.full_url, 400, "Bad Request", {}, io.BytesIO(err_body))

    cli_d = billing.AsaasClient(api_key="k", env="sandbox", opener=opener_d)
    with pytest.raises(billing.AsaasAPIError) as exc_d:
        cli_d.get_or_create_customer(
            name="Posto Alfa",
            email="fin@alfa.com",
            cpf_cnpj="11111111111",
            existing_customer_id="cus_existing_1",
        )
    assert exc_d.value.status_code == 400


def test_is_invalid_customer_error_nao_da_falso_positivo_em_cpf_ausente():
    # Erro real de produção no Asaas quando o cliente existe mas está sem CPF/CNPJ -> False!
    err_missing_doc = billing.AsaasAPIError(
        "Não foi possível processar a cobrança: Para criar esta cobrança é necessário preencher o CPF ou CNPJ do cliente.",
        status_code=400,
        errors=[
            {
                "code": "invalid_action",
                "description": "Para criar esta cobrança é necessário preencher o CPF ou CNPJ do cliente.",
            }
        ],
    )
    assert billing.is_invalid_customer_error(err_missing_doc) is False

    # Sem errors[] estruturado, apenas string com menção a CPF/CNPJ e "cliente" -> False!
    err_missing_doc_plain = billing.AsaasAPIError(
        "Para criar esta cobrança é necessário preencher o CPF ou CNPJ do cliente.",
        status_code=400,
    )
    assert billing.is_invalid_customer_error(err_missing_doc_plain) is False

    # Erro de CPF/CNPJ inválido -> False!
    err_bad_doc = billing.AsaasAPIError(
        "Não foi possível processar a cobrança: O campo cpfCnpj do cliente é inválido.",
        status_code=400,
        errors=[{"code": "invalid_cpfCnpj", "description": "O campo cpfCnpj do cliente é inválido."}],
    )
    assert billing.is_invalid_customer_error(err_bad_doc) is False

    # HTTP 404 -> True!
    assert billing.is_invalid_customer_error(billing.AsaasAPIError("Não encontrado", status_code=404)) is True

    # Cliente realmente inexistente/removido -> True!
    assert (
        billing.is_invalid_customer_error(
            billing.AsaasAPIError(
                "Cliente removido",
                status_code=400,
                errors=[{"code": "customer_not_found", "description": "O customer informado foi removido."}],
            )
        )
        is True
    )
    assert (
        billing.is_invalid_customer_error(
            billing.AsaasAPIError("O campo customer informado é inválido ou foi removido.", status_code=400)
        )
        is True
    )


def test_subscribe_exige_cpf_cnpj_valido_com_400_sem_chamar_provedor(tmp_path, monkeypatch):
    _, main, client = _load_app(tmp_path, monkeypatch)
    fake_asaas = _FakeAsaasClient()
    monkeypatch.setattr(main, "_get_asaas_client", lambda: fake_asaas)

    _signup_client(client, 9)

    for route in ("/api/billing/subscribe", "/api/billing/asaas/subscribe"):
        for invalid_cpf in (None, "", "   ", "12345", "123456789012", "123456789012345"):
            payload = {"plan": "posto_unico", "cycle": "monthly", "billing_type": "PIX"}
            if invalid_cpf is not None:
                payload["cpf_cnpj"] = invalid_cpf
            r = client.post(route, json=payload)
            assert r.status_code == 400, (route, invalid_cpf, r.status_code, r.text)
            detail = r.json()["detail"]
            assert "11 dígitos" in detail and "14 dígitos" in detail
            _assert_no_asaas_leak(detail)

    assert len(fake_asaas.customer_calls) == 0
    assert len(fake_asaas.sub_calls) == 0

    # CPF sem máscara (11 dígitos), CPF com máscara e CNPJ (14 dígitos) passam
    for valid_doc, expected_digits in (
        ("13189923892", "13189923892"),
        ("131.899.238-92", "13189923892"),
        ("11.222.333/0001-81", "11222333000181"),
    ):
        r_ok = client.post(
            "/api/billing/subscribe",
            json={"plan": "posto_unico", "cycle": "monthly", "billing_type": "PIX", "cpf_cnpj": valid_doc},
        )
        assert r_ok.status_code == 200, (valid_doc, r_ok.text)
        assert fake_asaas.customer_calls[-1]["cpf_cnpj"] == expected_digits


def test_frontend_modal_checkout_exige_cpf_cnpj_valido_sem_mencionar_asaas():
    node_bin = shutil.which("node")
    if not node_bin:
        pytest.skip("node não disponível no ambiente")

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
    className: "", classList: makeClassList(), dataset: {}, onclick: null, focused: false,
    focus() { this.focused = true; },
    setAttribute() {}, getAttribute() { return null; },
    querySelectorAll() { return []; }, addEventListener() {}, appendChild() {}, remove() {},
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
const sandbox = {
  console, document: doc,
  window: { innerWidth: 1440, innerHeight: 900, location: { origin: "https://escalaposto.com.br" }, addEventListener() {} },
  location: { hash: "", search: "", pathname: "/app", reload() {} },
  localStorage: { getItem() { return null; }, setItem() {}, removeItem() {} },
  sessionStorage: { getItem() { return null; }, setItem() {}, removeItem() {} },
  URLSearchParams,
  fetch: async (url, opts) => {
    fetchCalls.push({ url, opts });
    if (url === "/api/billing/asaas/subscribe") {
      return {
        ok: true,
        status: 200,
        json: async () => ({
          ok: true,
          subscription_id: "sub_ui_1",
          plan: "posto_unico",
          plan_name: "Posto Único",
          cycle: "monthly",
          billing_type: "PIX",
          value: 149.0,
          next_due_date: "2026-12-21",
          invoice_url: "https://pay.test/inv/1",
          pix_qr: null,
        }),
      };
    }
    return { ok: false, status: 401, json: async () => ({}) };
  },
  setTimeout, clearTimeout, setInterval: () => 1, clearInterval() {},
  Date, Math, JSON, Map, Set, Array, Object, Number, String, Boolean, RegExp, Promise,
  encodeURIComponent, decodeURIComponent,
};
vm.createContext(sandbox);
vm.runInContext(fs.readFileSync(process.argv[1], "utf8"), sandbox);

const toasts = [];
let modalCfg = null;
sandbox.showToast = (msg, type) => toasts.push({ msg, type });
sandbox.openGenericModal = (cfg) => { modalCfg = cfg; };
sandbox.carregarBillingStatus = async () => ({});

vm.runInContext(`
  currentUser = { role: "admin", email: "mdanelon@gmail.com", organization: { id: 12, name: "Posto Marcelo" } };
  billingStatusCache = {
    organization: { id: 12, name: "Posto Marcelo" },
    allowed_billing_types: ["PIX"],
    plans: [{ id: "posto_unico", name: "Posto Único", monthly_price: 149, yearly_price: 1428, yearly_monthly_equivalent: 119 }],
  };
`, sandbox);

sandbox.abrirCheckoutAsaas("posto_unico", "monthly");
if (!modalCfg || !modalCfg.bodyHtml.includes("CPF ou CNPJ *") || !modalCfg.bodyHtml.includes('id="asaasPayerCpfCnpj" required')) {
  throw new Error("Modal de checkout não marcou CPF ou CNPJ como obrigatório");
}
if (modalCfg.bodyHtml.toLowerCase().includes("asaas")) {
  // ids técnicos são permitidos no HTML, mas texto visível não deve citar Asaas
  const visible = modalCfg.bodyHtml.replace(/<[^>]+>/g, " ").toLowerCase();
  if (visible.includes("asaas")) throw new Error("Texto visível do modal citou Asaas");
}

(async () => {
  doc.getElementById("asaasPayerName").value = "Marcelo Danelon";
  doc.getElementById("asaasPayerEmail").value = "mdanelon@gmail.com";

  // 1) Vazio e incompleto bloqueiam antes do fetch
  for (const bad of ["", "12345", "123.456.789-0"]) {
    doc.getElementById("asaasPayerCpfCnpj").value = bad;
    await doc.getElementById("btnConfirmAsaasSub").onclick();
  }
  const subCallsBefore = fetchCalls.filter((c) => c.url === "/api/billing/asaas/subscribe").length;
  if (subCallsBefore !== 0) throw new Error("fetch foi disparado com CPF/CNPJ inválido");
  if (toasts.length !== 3 || !toasts.every((t) => t.type === "warning" && !t.msg.toLowerCase().includes("asaas"))) {
    throw new Error("Toasts de validação CPF/CNPJ inesperados: " + JSON.stringify(toasts));
  }

  // 2) CPF válido de 11 dígitos sem máscara dispara fetch normalmente
  doc.getElementById("asaasPayerCpfCnpj").value = "13189923892";
  await doc.getElementById("btnConfirmAsaasSub").onclick();
  const subCall = fetchCalls.find((c) => c.url === "/api/billing/asaas/subscribe");
  if (!subCall) throw new Error("fetch não foi chamado com CPF válido");
  const sent = JSON.parse(subCall.opts.body);
  if (sent.cpf_cnpj !== "13189923892") throw new Error("cpf_cnpj enviado incorreto: " + sent.cpf_cnpj);
  console.log("FRONTEND_CPF_MODAL_OK");
})().catch((err) => { console.error(err); process.exit(1); });
"""
    proc = subprocess.run(
        [node_bin, "-e", harness, str(APP_JS_PATH)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    assert "FRONTEND_CPF_MODAL_OK" in proc.stdout
