import hmac
import json
import logging
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable, Optional

logger = logging.getLogger("escala.billing")

ASAAS_BASE_URLS: dict[str, str] = {
    "sandbox": "https://sandbox.asaas.com/api/v3",
    "production": "https://api.asaas.com/v3",
}

ALLOWED_BILLING_TYPES = frozenset({"PIX", "BOLETO", "CREDIT_CARD", "UNDEFINED"})
CANONICAL_BILLING_TYPES: tuple[str, ...] = ("PIX", "BOLETO", "CREDIT_CARD")
_CONFIGURABLE_BILLING_TYPES = frozenset(CANONICAL_BILLING_TYPES)
BILLING_TYPE_LABELS: dict[str, str] = {
    "PIX": "Pix",
    "BOLETO": "Boleto Bancário",
    "CREDIT_CARD": "Cartão de Crédito",
}
ALLOWED_BILLING_CYCLES = frozenset({"monthly", "yearly"})

BILLING_PLANS: dict[str, dict[str, Any]] = {
    "posto_unico": {
        "id": "posto_unico",
        "name": "Posto Único",
        "tagline": "Para dono de 1 posto independente",
        "max_stations": 1,
        "max_employees_per_station": 30,
        "max_shifts_per_station": 10,
        "max_distinct_employees_30d": 45,
        "monthly_price": 149.00,
        "yearly_monthly_equivalent": 119.00,
        "yearly_price": 1428.00,
        "annual_discount_percent": 20,
        "features": [
            "1 posto (até 30 frentistas)",
            "Escalas ilimitadas 5x2 e 12x36 com virada automática",
            "Publicação e congelamento com Laudo assinado SHA-256",
            "CSV Folha/Contabilidade e Ponto REP-P (Portaria 671)",
            "Webhooks HMAC-SHA256, API Pull e envio automático",
        ],
    },
    "rede": {
        "id": "rede",
        "name": "Rede (até 5 postos)",
        "tagline": "Mais popular para pequenas e médias redes",
        "max_stations": 5,
        "max_employees_per_station": 50,
        "max_shifts_per_station": 12,
        "max_distinct_employees_30d": 75,
        "monthly_price": 499.00,
        "yearly_monthly_equivalent": 399.00,
        "yearly_price": 4788.00,
        "annual_discount_percent": 20,
        "popular": True,
        "features": [
            "Até 5 postos independentes na mesma organização",
            "Gerente Multi-Posto (N:N) e painel consolidado",
            "Tudo do Posto Único + Laudo SHA-256 por competência",
            "Webhooks HMAC-SHA256, API Pull e envio automático",
            "Suporte prioritário para rede e contabilidade",
        ],
    },
}

PLAN_LIMITS: dict[str, dict[str, int]] = {
    "trial": {
        "max_stations": 1,
        "max_employees_per_station": 30,
        "max_shifts_per_station": 10,
        "max_distinct_employees_30d": 45,
    },
    "posto_unico": {
        "max_stations": 1,
        "max_employees_per_station": 30,
        "max_shifts_per_station": 10,
        "max_distinct_employees_30d": 45,
    },
    "rede": {
        "max_stations": 5,
        "max_employees_per_station": 50,
        "max_shifts_per_station": 12,
        "max_distinct_employees_30d": 75,
    },
    "corporativo": {
        "max_stations": 20,
        "max_employees_per_station": 100,
        "max_shifts_per_station": 20,
        "max_distinct_employees_30d": 150,
    },
}

ASAAS_EVENT_TO_BILLING_STATUS: dict[str, str] = {
    "PAYMENT_CONFIRMED": "active",
    "PAYMENT_RECEIVED": "active",
    "PAYMENT_OVERDUE": "past_due",
    "SUBSCRIPTION_DELETED": "suspended",
    "PAYMENT_REFUNDED": "suspended",
}


class AsaasConfigError(RuntimeError):
    """Configuração ausente ou inválida para comunicação com a API do Asaas."""


class AsaasAPIError(RuntimeError):
    """Erro retornado pela API v3 do Asaas ou falha de transporte HTTP."""

    def __init__(self, message: str, status_code: int = 502, errors: Optional[list[dict[str, Any]]] = None):
        super().__init__(message)
        self.status_code = status_code
        self.errors = errors or []


def is_invalid_customer_error(exc: AsaasAPIError) -> bool:
    """Identifica erros 400/404 do provedor que indicam cliente realmente inexistente ou removido."""
    if exc.status_code == 404:
        return True
    if exc.status_code != 400:
        return False

    doc_exclusions = ("cpf", "cnpj", "cpfcnpj", "documento")
    not_found_hints = (
        "not_found",
        "not found",
        "não encontrado",
        "nao encontrado",
        "inexist",
        "remov",
        "delet",
        "invalid_customer",
        "customer_not_found",
    )
    customer_tokens = ("customer", "cliente")
    invalid_tokens = ("inválid", "invalid")

    def _matches(text: str) -> bool:
        low = (text or "").lower()
        if any(d in low for d in doc_exclusions):
            return False
        if any(h in low for h in not_found_hints):
            return True
        if any(c in low for c in customer_tokens) and any(inv in low for inv in invalid_tokens):
            return True
        return False

    if exc.errors:
        for err in exc.errors:
            if not isinstance(err, dict):
                continue
            combined = f"{err.get('code') or ''} {err.get('description') or ''}"
            if _matches(combined):
                return True
        return False
    return _matches(str(exc))


def get_asaas_env() -> str:
    raw = (os.environ.get("ASAAS_ENV") or "sandbox").strip().lower()
    return "production" if raw in ("production", "prod") else "sandbox"


def get_asaas_base_url(env: Optional[str] = None) -> str:
    resolved = (env or get_asaas_env()).strip().lower()
    if resolved in ("production", "prod"):
        return ASAAS_BASE_URLS["production"]
    return ASAAS_BASE_URLS["sandbox"]


def get_asaas_api_key() -> str:
    return (os.environ.get("ASAAS_API_KEY") or "").strip()


def get_asaas_webhook_token() -> str:
    return (os.environ.get("ASAAS_WEBHOOK_TOKEN") or "").strip()


def is_asaas_nfse_enabled() -> bool:
    return (os.environ.get("ASAAS_EMIT_NFSE") or "false").strip().lower() in ("1", "true", "yes", "on")


def get_allowed_billing_types() -> tuple[str, ...]:
    """Retorna os métodos de pagamento habilitados em ordem canônica (PIX, BOLETO, CREDIT_CARD).

    Lê a variável de ambiente BILLING_ALLOWED_METHODS (padrão: "PIX"), normaliza
    maiúsculas/espaços, remove duplicatas mantendo a ordem canônica e faz fallback
    seguro para ("PIX",) quando vazia ou sem nenhum método válido.
    """
    raw = (os.environ.get("BILLING_ALLOWED_METHODS") or "").strip()
    if not raw:
        return ("PIX",)
    seen: set[str] = set()
    for token in raw.split(","):
        normalized = token.strip().upper()
        if normalized in _CONFIGURABLE_BILLING_TYPES:
            seen.add(normalized)
    if not seen:
        return ("PIX",)
    return tuple(bt for bt in CANONICAL_BILLING_TYPES if bt in seen)


def get_asaas_provider_info() -> dict[str, Any]:
    env = get_asaas_env()
    return {
        "provider": "asaas",
        "env": env,
        "base_url": get_asaas_base_url(env),
        "configured": bool(get_asaas_api_key()),
        "webhook_configured": bool(get_asaas_webhook_token()),
        "emit_nfse": is_asaas_nfse_enabled(),
        "allowed_billing_types": list(get_allowed_billing_types()),
    }


def verify_asaas_webhook_token(provided_token: Optional[str]) -> tuple[bool, int, str]:
    """Valida o header asaas-access-token contra ASAAS_WEBHOOK_TOKEN.

    Retorna (ok, http_status_if_failed, detail_message).
    """
    expected = get_asaas_webhook_token()
    if not expected:
        return False, 403, "Webhook de pagamento não configurado no servidor."
    provided = (provided_token or "").strip()
    if not provided or not hmac.compare_digest(provided, expected):
        return False, 401, "Token de autenticação do webhook de pagamento inválido ou ausente."
    return True, 200, ""


def _sanitize_payment_error_text(text: str) -> str:
    cleaned = re.sub(r"https?://[^\s]*asaas[^\s]*", "provedor de pagamento", text or "", flags=re.IGNORECASE)
    cleaned = re.sub(r"\b[\w.-]*asaas\.com(?:/[^\s]*)?", "provedor de pagamento", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\basaas\b", "provedor de pagamento", cleaned, flags=re.IGNORECASE)
    return cleaned.strip()


def sanitize_base64_image(raw: Any) -> str:
    """Valida e limpa uma string Base64 de imagem PNG (sem prefixo data:)."""
    if not isinstance(raw, str):
        return ""
    cleaned = re.sub(r"^data:image/png;base64,", "", raw.strip(), flags=re.IGNORECASE)
    cleaned = re.sub(r"\s+", "", cleaned)
    if len(cleaned) < 4 or len(cleaned) % 4 == 1:
        return ""
    if not re.fullmatch(r"[A-Za-z0-9+/]+={0,2}", cleaned):
        return ""
    return cleaned


def list_billing_plans() -> list[dict[str, Any]]:
    return [dict(BILLING_PLANS["posto_unico"]), dict(BILLING_PLANS["rede"])]


def get_plan_limits(plan: Optional[str]) -> dict[str, int]:
    """Retorna os limites operacionais do plano (postos, frentistas/posto, turnos/posto e pessoas distintas em 30d)."""
    key = (plan or "trial").strip().lower()
    return dict(PLAN_LIMITS.get(key) or PLAN_LIMITS["posto_unico"])


def get_plan_charge_spec(plan_id: str, cycle: str = "monthly") -> dict[str, Any]:
    plan = BILLING_PLANS.get(plan_id)
    if not plan:
        raise ValueError(f"Plano inválido: '{plan_id}'.")
    cycle_norm = (cycle or "monthly").strip().lower()
    if cycle_norm not in ALLOWED_BILLING_CYCLES:
        raise ValueError(f"Ciclo de cobrança inválido: '{cycle}'.")
    is_yearly = cycle_norm == "yearly"
    value = float(plan["yearly_price"] if is_yearly else plan["monthly_price"])
    asaas_cycle = "YEARLY" if is_yearly else "MONTHLY"
    cycle_label = "Anual" if is_yearly else "Mensal"
    return {
        "plan_id": plan["id"],
        "plan_name": plan["name"],
        "max_stations": int(plan["max_stations"]),
        "cycle": cycle_norm,
        "asaas_cycle": asaas_cycle,
        "value": value,
        "description": f"Escala Legal — Plano {plan['name']} ({cycle_label})",
    }


def build_external_reference(org_id: int, plan_id: str = "", cycle: str = "") -> str:
    parts = [f"org:{org_id}"]
    if plan_id:
        parts.append(f"plan:{plan_id}")
    if cycle:
        parts.append(f"cycle:{cycle}")
    return ":".join(parts)


def parse_external_reference(raw: Optional[str]) -> dict[str, Any]:
    text = (raw or "").strip()
    out: dict[str, Any] = {"org_id": None, "plan": "", "cycle": ""}
    if not text:
        return out
    m_org = re.search(r"\borg:(\d+)\b", text)
    if m_org:
        out["org_id"] = int(m_org.group(1))
    m_plan = re.search(r"\bplan:([a-z0-9_]+)\b", text)
    if m_plan:
        out["plan"] = m_plan.group(1)
    m_cycle = re.search(r"\bcycle:(monthly|yearly)\b", text)
    if m_cycle:
        out["cycle"] = m_cycle.group(1)
    return out


def clean_cpf_cnpj(raw: Optional[str]) -> str:
    return re.sub(r"\D+", "", raw or "")


def customer_belongs_to_other_org(customer: dict[str, Any], expected_external_reference: str) -> bool:
    """Retorna True se o cliente remoto possuir externalReference vinculada a outra organização."""
    expected_org_id = parse_external_reference(expected_external_reference).get("org_id")
    if expected_org_id is None:
        return False
    cust_ref = str((customer or {}).get("externalReference") or "").strip()
    if not cust_ref:
        return False
    cust_org_id = parse_external_reference(cust_ref).get("org_id")
    if cust_org_id is not None and cust_org_id != expected_org_id:
        return True
    return False


class AsaasClient:
    """Cliente HTTP enxuto para a API v3 do Asaas (sandbox e produção)."""

    def __init__(
        self,
        api_key: Optional[str] = None,
        env: Optional[str] = None,
        emit_nfse: Optional[bool] = None,
        timeout: int = 15,
        opener: Optional[Callable[..., Any]] = None,
    ):
        self.api_key = get_asaas_api_key() if api_key is None else api_key.strip()
        self.env = get_asaas_env() if env is None else ("production" if env.strip().lower() in ("production", "prod") else "sandbox")
        self.base_url = get_asaas_base_url(self.env)
        self.emit_nfse = is_asaas_nfse_enabled() if emit_nfse is None else bool(emit_nfse)
        self.timeout = timeout
        self._opener = opener or urllib.request.urlopen

    def _require_configured(self) -> None:
        if not self.api_key:
            raise AsaasConfigError("Cobrança online indisponível no momento. Tente novamente mais tarde ou contate o suporte.")

    def _request(
        self,
        method: str,
        path: str,
        payload: Optional[dict[str, Any]] = None,
        params: Optional[dict[str, Any]] = None,
    ) -> dict[str, Any]:
        self._require_configured()
        url = f"{self.base_url}/{path.lstrip('/')}"
        if params:
            clean_params = {k: str(v) for k, v in params.items() if v is not None and str(v).strip() != ""}
            if clean_params:
                url = f"{url}?{urllib.parse.urlencode(clean_params)}"

        data_bytes = None
        if payload is not None:
            data_bytes = json.dumps(payload).encode("utf-8")

        headers = {
            "access_token": self.api_key,
            "Accept": "application/json",
            "User-Agent": "EscalaLegal-Billing/1.0",
        }
        if data_bytes is not None:
            headers["Content-Type"] = "application/json"

        req = urllib.request.Request(url, data=data_bytes, headers=headers, method=method.upper())
        try:
            with self._opener(req, timeout=self.timeout) as resp:
                raw_body = resp.read().decode("utf-8", errors="replace").strip()
                if not raw_body:
                    return {}
                return json.loads(raw_body)
        except urllib.error.HTTPError as exc:
            raw_err = ""
            try:
                raw_err = exc.read().decode("utf-8", errors="replace")
            except Exception:
                pass
            errors_list: list[dict[str, Any]] = []
            detail = f"Erro no provedor de pagamento (HTTP {exc.code})."
            try:
                parsed = json.loads(raw_err) if raw_err else {}
                if isinstance(parsed, dict) and isinstance(parsed.get("errors"), list) and parsed["errors"]:
                    errors_list = parsed["errors"]
                    descriptions = [str(e.get("description") or e.get("code") or "").strip() for e in errors_list]
                    joined = _sanitize_payment_error_text("; ".join(d for d in descriptions if d))
                    if joined:
                        detail = f"Não foi possível processar a cobrança: {joined}"
            except Exception:
                pass
            logger.warning("Asaas API error %s %s -> HTTP %s (%s)", method, path, exc.code, raw_err[:200] or detail)
            raise AsaasAPIError(detail, status_code=exc.code, errors=errors_list) from exc
        except urllib.error.URLError as exc:
            logger.warning("Asaas connection error %s %s -> %s", method, path, exc.reason)
            raise AsaasAPIError(
                "Não foi possível conectar ao provedor de pagamento. Tente novamente em instantes.",
                status_code=502,
            ) from exc
        except json.JSONDecodeError as exc:
            raise AsaasAPIError("Resposta inválida recebida do provedor de pagamento.", status_code=502) from exc

    def find_customer(
        self,
        *,
        email: str = "",
        cpf_cnpj: str = "",
        external_reference: str = "",
    ) -> Optional[dict[str, Any]]:
        queries: list[tuple[dict[str, str], int]] = []
        ext_ref_clean = external_reference.strip()
        if ext_ref_clean:
            queries.append(({"externalReference": ext_ref_clean}, 1))
        digits = clean_cpf_cnpj(cpf_cnpj)
        if digits:
            queries.append(({"cpfCnpj": digits}, 10))
        if email.strip():
            queries.append(({"email": email.strip().lower()}, 10))

        for q, lim in queries:
            res = self._request("GET", "/customers", params={**q, "limit": lim})
            items = res.get("data") if isinstance(res, dict) else None
            if not isinstance(items, list) or not items:
                continue
            for item in items:
                if not isinstance(item, dict):
                    continue
                if ext_ref_clean and customer_belongs_to_other_org(item, ext_ref_clean):
                    logger.warning(
                        "Ignoring Asaas customer %s matched by %s because externalReference=%s belongs to another org (expected %s).",
                        item.get("id"),
                        list(q.keys()),
                        item.get("externalReference"),
                        ext_ref_clean,
                    )
                    continue
                return item
        return None

    def create_customer(
        self,
        *,
        name: str,
        email: str = "",
        cpf_cnpj: str = "",
        phone: str = "",
        external_reference: str = "",
    ) -> dict[str, Any]:
        body: dict[str, Any] = {
            "name": name.strip(),
            "notificationDisabled": False,
        }
        if email.strip():
            body["email"] = email.strip().lower()
        digits = clean_cpf_cnpj(cpf_cnpj)
        if digits:
            body["cpfCnpj"] = digits
        phone_digits = re.sub(r"\D+", "", phone or "")
        if phone_digits:
            body["mobilePhone"] = phone_digits
        if external_reference.strip():
            body["externalReference"] = external_reference.strip()
        return self._request("POST", "/customers", payload=body)

    def update_customer(
        self,
        customer_id: str,
        *,
        name: str = "",
        email: str = "",
        cpf_cnpj: str = "",
        mobile_phone: str = "",
    ) -> dict[str, Any]:
        cid = (customer_id or "").strip()
        if not cid:
            raise ValueError("Identificador do cliente inválido.")
        body: dict[str, Any] = {}
        if name.strip():
            body["name"] = name.strip()
        if email.strip():
            body["email"] = email.strip().lower()
        digits = clean_cpf_cnpj(cpf_cnpj)
        if digits:
            body["cpfCnpj"] = digits
        phone_digits = re.sub(r"\D+", "", mobile_phone or "")
        if phone_digits:
            body["mobilePhone"] = phone_digits
        if not body:
            return {"id": cid}
        return self._request("PUT", f"/customers/{urllib.parse.quote(cid, safe='')}", payload=body)

    def get_or_create_customer(
        self,
        *,
        name: str,
        email: str = "",
        cpf_cnpj: str = "",
        phone: str = "",
        mobile_phone: str = "",
        external_reference: str = "",
        existing_customer_id: str = "",
    ) -> dict[str, Any]:
        digits = clean_cpf_cnpj(cpf_cnpj)
        resolved_phone = mobile_phone or phone
        existing_cid = existing_customer_id.strip()
        if existing_cid:
            if not digits:
                return {"id": existing_cid}
            try:
                updated = self.update_customer(
                    existing_cid,
                    name=name,
                    email=email,
                    cpf_cnpj=digits,
                    mobile_phone=resolved_phone,
                )
                return updated if (isinstance(updated, dict) and updated.get("id")) else {"id": existing_cid}
            except AsaasAPIError as exc:
                if not is_invalid_customer_error(exc):
                    raise
                logger.warning(
                    "Asaas update_customer rejected stale customer %s (%s); falling back to find/create.",
                    existing_cid,
                    exc,
                )
        found = self.find_customer(
            email=email,
            cpf_cnpj=digits,
            external_reference=external_reference,
        )
        if found and found.get("id"):
            found_cid = str(found["id"]).strip()
            found_cpf = clean_cpf_cnpj(found.get("cpfCnpj"))
            if digits and found_cpf != digits:
                updated = self.update_customer(
                    found_cid,
                    name=name,
                    email=email,
                    cpf_cnpj=digits,
                    mobile_phone=resolved_phone,
                )
                return updated if (isinstance(updated, dict) and updated.get("id")) else found
            return found
        return self.create_customer(
            name=name,
            email=email,
            cpf_cnpj=digits,
            phone=resolved_phone,
            external_reference=external_reference,
        )

    def create_subscription(
        self,
        *,
        customer_id: str,
        billing_type: str,
        value: float,
        cycle: str,
        next_due_date: str,
        description: str,
        external_reference: str = "",
    ) -> dict[str, Any]:
        bt = (billing_type or "PIX").strip().upper()
        if bt not in ALLOWED_BILLING_TYPES:
            raise ValueError(f"Forma de pagamento inválida: '{billing_type}'.")
        body: dict[str, Any] = {
            "customer": customer_id.strip(),
            "billingType": bt,
            "value": round(float(value), 2),
            "nextDueDate": next_due_date.strip(),
            "cycle": cycle.strip().upper(),
            "description": description.strip(),
        }
        if external_reference.strip():
            body["externalReference"] = external_reference.strip()
        # NFS-e desativada por padrão (ASAAS_EMIT_NFSE=false): não aciona emissão automática de nota fiscal.
        return self._request("POST", "/subscriptions", payload=body)

    def get_subscription(self, subscription_id: str) -> dict[str, Any]:
        return self._request("GET", f"/subscriptions/{urllib.parse.quote(subscription_id.strip(), safe='')}")

    def list_subscription_payments(self, subscription_id: str, limit: int = 5) -> list[dict[str, Any]]:
        res = self._request(
            "GET",
            f"/subscriptions/{urllib.parse.quote(subscription_id.strip(), safe='')}/payments",
            params={"limit": limit},
        )
        items = res.get("data") if isinstance(res, dict) else None
        return items if isinstance(items, list) else []

    def get_payment_pix_qrcode(self, payment_id: str) -> dict[str, Any]:
        pid = (payment_id or "").strip()
        if not pid:
            raise ValueError("Identificador da cobrança Pix inválido.")
        # Asaas v3 retorna HTTP 403 se houver corpo em requisições GET; manter payload=None.
        res = self._request(
            "GET",
            f"/payments/{urllib.parse.quote(pid, safe='')}/pixQrCode",
            payload=None,
        )
        data = res if isinstance(res, dict) else {}
        encoded_image = sanitize_base64_image(data.get("encodedImage") or data.get("encoded_image") or "")
        payload_str = str(data.get("payload") or "").strip()
        expiration_date = str(data.get("expirationDate") or data.get("expiration_date") or "").strip() or None
        return {
            "payment_id": pid,
            "encoded_image": encoded_image,
            "payload": payload_str,
            "expiration_date": expiration_date,
        }

    def cancel_subscription(self, subscription_id: str) -> dict[str, Any]:
        return self._request("DELETE", f"/subscriptions/{urllib.parse.quote(subscription_id.strip(), safe='')}")


_PIX_PENDING_STATUSES = frozenset({"PENDING", "OVERDUE"})
_PIX_COMPATIBLE_BILLING_TYPES = frozenset({"PIX", "UNDEFINED", ""})


def find_pending_pix_payment(payments: list[dict[str, Any]]) -> Optional[dict[str, Any]]:
    """Seleciona a cobrança pendente mais adequada para geração de QR Code Pix.

    Prioridade:
    1) status PENDING/OVERDUE com billingType == 'PIX';
    2) status PENDING/OVERDUE compatível com Pix (UNDEFINED ou billingType ausente);
    3) cobrança sem status preenchido e compatível com Pix (PIX/UNDEFINED/ausente).
    """
    valid = [p for p in (payments or []) if isinstance(p, dict) and str(p.get("id") or "").strip()]
    if not valid:
        return None

    for p in valid:
        status = str(p.get("status") or "").strip().upper()
        bt = str(p.get("billingType") or p.get("billing_type") or "").strip().upper()
        if status in _PIX_PENDING_STATUSES and bt == "PIX":
            return p

    for p in valid:
        status = str(p.get("status") or "").strip().upper()
        bt = str(p.get("billingType") or p.get("billing_type") or "").strip().upper()
        if status in _PIX_PENDING_STATUSES and bt in _PIX_COMPATIBLE_BILLING_TYPES:
            return p

    for p in valid:
        status = str(p.get("status") or "").strip().upper()
        bt = str(p.get("billingType") or p.get("billing_type") or "").strip().upper()
        if status == "" and bt in _PIX_COMPATIBLE_BILLING_TYPES:
            return p

    return None


def extract_payment_link(subscription: dict[str, Any], payments: list[dict[str, Any]]) -> tuple[str, str]:
    """Extrai (invoice_url, bank_slip_url) da primeira cobrança ou da assinatura."""
    for p in payments:
        inv = str(p.get("invoiceUrl") or "").strip()
        slip = str(p.get("bankSlipUrl") or "").strip()
        if inv or slip:
            return inv or slip, slip
    inv = str(subscription.get("invoiceUrl") or "").strip()
    slip = str(subscription.get("bankSlipUrl") or "").strip()
    return inv or slip, slip
