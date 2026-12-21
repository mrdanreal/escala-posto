import base64
import csv
import hashlib
import hmac
import html as html_lib
import io
import ipaddress
import json
import logging
import os
import re
import secrets
import socket
import threading
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone
from typing import Any, Optional, Union
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, model_validator

from database import (
    BETA_FEEDBACK_VALID_INTENTS,
    BETA_FEEDBACK_VALID_TRIGGERS,
    DB_INTEGRITY_ERRORS,
    DEFAULT_APP_SETTINGS,
    STATION_VALID_UNIT_TYPES,
    SUPPORT_VALID_CATEGORIES,
    SUPPORT_VALID_PRIORITIES,
    SUPPORT_VALID_STATUSES,
    WAITLIST_VALID_STATUSES,
    canonicalize_email,
    check_db_connection,
    delete_organization_cascade,
    get_app_secret,
    get_conn,
    get_db_backend,
    hash_password,
    init_db,
    verify_password,
)
from legal import DEFAULT_TERMS_VERSION, get_legal_terms_document
from billing import (
    ASAAS_EVENT_TO_BILLING_STATUS,
    BILLING_PLANS,
    BILLING_TYPE_LABELS,
    AsaasAPIError,
    AsaasClient,
    AsaasConfigError,
    build_external_reference,
    clean_cpf_cnpj,
    extract_payment_link,
    find_pending_pix_payment,
    get_allowed_billing_types,
    get_asaas_provider_info,
    get_plan_charge_spec,
    get_plan_limits,
    is_invalid_customer_error,
    list_billing_plans,
    parse_external_reference,
    sanitize_base64_image,
    verify_asaas_webhook_token,
)
from mailer import (
    get_email_provider_info,
    send_beta_feedback_invitation_email,
    send_beta_feedback_notification_email,
    send_email_verification_email,
    send_password_reset_email,
    send_schedule_published_email,
    send_support_request_notification_email,
    send_waitlist_admin_notification_email,
    send_waitlist_confirmation_email,
    send_welcome_email,
)
from solver import (
    ABSENCE_LABELS,
    CLOSED_DAY_LABEL,
    DEFAULT_MAX_12X36_SHIFT_MIN,
    LEGAL_RULESET_VERSION,
    MIN_MAX_12X36_SHIFT_MIN,
    WEEKDAY_LABELS_PT,
    EmployeeConfig,
    ShiftConfig,
    apply_carryover_snapshot_to_employees,
    audit_schedule_consistency,
    build_carryover_snapshot,
    compute_schedule_legal_hash,
    compute_shift_metrics,
    generate_schedule,
    is_role_eligible_for_tag,
    normalize_allowed_roles,
    normalize_role_label,
    normalize_weekday_staff_map,
    verify_schedule_legal_hash,
)
from repair import (
    REPAIR_LADDER,
    REPAIR_MODE_LABELS,
    REPAIR_MODES,
    coverage_candidates,
    diff_schedules,
    plan_schedule_repair,
)

init_db()
app = FastAPI(title="Escala Legal 5x2 - Multi-Posto")
app.mount("/static", StaticFiles(directory="static"), name="static")

COOKIE_NAME = "escala_session"
NON_WORK_LABELS = {"FOLGA", "", CLOSED_DAY_LABEL, *ABSENCE_LABELS.values()}
# Alterações que entram em vigor antes disso exigem contato direto com o frentista (CCTs costumam fixar 48–72h).
MIN_NOTICE_HOURS = 48
try:
    LOCAL_TZ = ZoneInfo("America/Sao_Paulo")
except ZoneInfoNotFoundError:
    LOCAL_TZ = timezone(timedelta(hours=-3))


def _today_local() -> date:
    return datetime.now(LOCAL_TZ).date()

_login_failures: dict[str, list[float]] = {}
_public_rate_hits: dict[str, list[float]] = {}
MAX_LOGIN_ATTEMPTS = 5
MAX_IP_ATTEMPTS = 15
LOGIN_WINDOW_SEC = 300
# Limite por conta, independente do IP: barra brute force distribuído (botnet/proxies residenciais).
MAX_ACCOUNT_LOGIN_FAILURES = 10
ACCOUNT_LOCK_WINDOW_SEC = 900
MIN_PASSWORD_LENGTH = 8
PUBLIC_ACTION_WINDOW_SEC = 600
MAX_SIGNUPS_PER_IP = 10
MAX_WAITLIST_PER_IP = 10
MAX_SUPPORT_PER_IP = 10
MAX_FEEDBACK_PER_IP = 10
MAX_PASSWORD_RESETS_PER_IP = 10
MAX_VERIFY_RESENDS_PER_IP = 10
PASSWORD_RESET_TTL_MINUTES = 60
EMAIL_VERIFICATION_TTL_HOURS = 24
TRIAL_MAX_NUM_DAYS = 35
TRIAL_MAX_START_OFFSET_AFTER_END_DAYS = 7
TRIAL_MAX_FUTURE_SAVED_SCHEDULES = 1
_TURNSTILE_VERIFY_URL = "https://challenges.cloudflare.com/turnstile/v0/siteverify"
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_TRUSTED_PROXY_NETWORKS = (
    ipaddress.ip_network("127.0.0.0/8"),
    ipaddress.ip_network("::1/128"),
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("100.64.0.0/10"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("fc00::/7"),
    ipaddress.ip_network("fe80::/10"),
)


# Faixas publicadas em https://www.cloudflare.com/ips/ — só confiamos em CF-Connecting-IP quando a
# conexão chegou de fato por uma delas; com o proxy desligado, o header seria forjável pelo cliente.
_CLOUDFLARE_PROXY_NETWORKS = tuple(
    ipaddress.ip_network(cidr)
    for cidr in (
        "173.245.48.0/20", "103.21.244.0/22", "103.22.200.0/22", "103.31.4.0/22",
        "141.101.64.0/18", "108.162.192.0/18", "190.93.240.0/20", "188.114.96.0/20",
        "197.234.240.0/22", "198.41.128.0/17", "162.158.0.0/15", "104.16.0.0/13",
        "104.24.0.0/14", "172.64.0.0/13", "131.0.72.0/22",
        "2400:cb00::/32", "2606:4700::/32", "2803:f800::/32", "2405:b500::/32",
        "2405:8100::/32", "2a06:98c0::/29", "2c0f:f248::/32",
    )
)


def _parse_ip(host: Optional[str]):
    try:
        return ipaddress.ip_address((host or "").strip())
    except ValueError:
        return None


def _is_trusted_proxy_ip(host: str) -> bool:
    addr = _parse_ip(host)
    return addr is not None and any(addr in net for net in _TRUSTED_PROXY_NETWORKS)


def _is_cloudflare_ip(host: str) -> bool:
    addr = _parse_ip(host)
    return addr is not None and any(addr in net for net in _CLOUDFLARE_PROXY_NETWORKS)


def _cloudflare_client_ip(request: Request) -> Optional[str]:
    cf_ip = (request.headers.get("cf-connecting-ip") or "").strip()
    return cf_ip if _parse_ip(cf_ip) is not None else None


def _get_client_ip(request: Request) -> str:
    direct_ip = request.client.host if request.client else "unknown"
    if _is_cloudflare_ip(direct_ip):
        return _cloudflare_client_ip(request) or direct_ip
    xff = request.headers.get("x-forwarded-for")
    if xff and _is_trusted_proxy_ip(direct_ip):
        hops = [part.strip() for part in xff.split(",") if part.strip()]
        for pos in range(len(hops) - 1, -1, -1):
            hop = hops[pos]
            if _is_trusted_proxy_ip(hop):
                continue
            if _is_cloudflare_ip(hop):
                cf_ip = _cloudflare_client_ip(request)
                if cf_ip:
                    return cf_ip
                for left in reversed(hops[:pos]):
                    if not _is_cloudflare_ip(left) and not _is_trusted_proxy_ip(left):
                        return left
            return hop
        if hops:
            return hops[0]
    return direct_ip


# Widget do Cloudflare Turnstile (captcha do signup/waitlist) carrega script e iframe deste domínio.
_TURNSTILE_ORIGIN = "https://challenges.cloudflare.com"
_CSP_BASE_DIRECTIVES = (
    "default-src 'self'",
    "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com",
    "font-src 'self' https://fonts.gstatic.com data:",
    "img-src 'self' data: blob:",
    "media-src 'self' blob:",
    f"frame-src {_TURNSTILE_ORIGIN}",
    "object-src 'none'",
    "base-uri 'self'",
    "form-action 'self'",
    "frame-ancestors 'none'",
)
CSP_STRICT = "; ".join(
    (
        f"script-src 'self' https://cdn.tailwindcss.com {_TURNSTILE_ORIGIN}",
        "connect-src 'self'",
    )
    + _CSP_BASE_DIRECTIVES
)
# O painel (/app) ainda usa handlers inline estáticos (onclick="fn(123)") no HTML: liberamos só atributos
# inline; <script> inline/externo de terceiros e exfiltração (connect/img/form fora do domínio) seguem bloqueados.
CSP_APP_PANEL = "; ".join(
    (
        f"script-src 'self' https://cdn.tailwindcss.com {_TURNSTILE_ORIGIN} 'unsafe-inline'",
        f"script-src-elem 'self' https://cdn.tailwindcss.com {_TURNSTILE_ORIGIN}",
        "script-src-attr 'unsafe-inline'",
        f"connect-src 'self' {_TURNSTILE_ORIGIN}",
    )
    + _CSP_BASE_DIRECTIVES
)
_CSP_APP_PANEL_PATHS = frozenset({"/app", "/app/", "/static/index.html"})
_CSP_EXEMPT_PATHS = frozenset({"/docs", "/docs/oauth2-redirect", "/redoc"})


def _content_security_policy_for(path: str) -> Optional[str]:
    if path in _CSP_EXEMPT_PATHS:
        return None
    if path in _CSP_APP_PANEL_PATHS:
        return CSP_APP_PANEL
    return CSP_STRICT


@app.middleware("http")
async def security_headers_middleware(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    csp = _content_security_policy_for(request.url.path)
    if csp:
        response.headers["Content-Security-Policy"] = csp
    if request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https":
        response.headers["Strict-Transport-Security"] = "max-age=31536000"
    if request.url.path.startswith("/api/") or request.url.path == "/health":
        response.headers["Cache-Control"] = "no-store"
    elif request.url.path.startswith("/static/media/"):
        response.headers["Cache-Control"] = "public, max-age=86400"
    elif request.url.path in ("/", "/app", "/app/", "/equipe") or request.url.path.startswith("/static/"):
        response.headers["Cache-Control"] = "no-cache"
    return response


def _retry_after_seconds(recent: list[float], window: int, now: float) -> int:
    return max(1, int(window - (now - min(recent))) + 1) if recent else window


def _check_rate_limit(key: str, limit: int, window: int = LOGIN_WINDOW_SEC, detail: Optional[str] = None):
    now = time.time()
    recent = [t for t in _login_failures.get(key, []) if now - t < window]
    _login_failures[key] = recent
    if len(recent) >= limit:
        retry_after = _retry_after_seconds(recent, window, now)
        raise HTTPException(
            status_code=429,
            detail=detail or "Muitas tentativas de login. Aguarde alguns minutos antes de tentar novamente.",
            headers={"Retry-After": str(retry_after)},
        )


def _record_failure(key: str, window: int = LOGIN_WINDOW_SEC):
    now = time.time()
    recent = [t for t in _login_failures.get(key, []) if now - t < window]
    recent.append(now)
    _login_failures[key] = recent


def _check_account_login_lock(account_key: str) -> None:
    minutes = max(1, ACCOUNT_LOCK_WINDOW_SEC // 60)
    _check_rate_limit(
        account_key,
        MAX_ACCOUNT_LOGIN_FAILURES,
        window=ACCOUNT_LOCK_WINDOW_SEC,
        detail=(
            "Esta conta foi bloqueada temporariamente por excesso de tentativas de login com senha incorreta. "
            f"Por segurança, aguarde até {minutes} minutos ou use \"Esqueci minha senha\"."
        ),
    )


def _check_public_rate_limit(bucket: str, ip: str, limit: int, message: str):
    key = f"{bucket}:{ip}"
    now = time.time()
    recent = [t for t in _public_rate_hits.get(key, []) if now - t < PUBLIC_ACTION_WINDOW_SEC]
    if len(recent) >= limit:
        raise HTTPException(status_code=429, detail=message)
    recent.append(now)
    _public_rate_hits[key] = recent


def _sign_token(payload: dict) -> str:
    raw = base64.urlsafe_b64encode(json.dumps(payload).encode("utf-8")).decode("utf-8").rstrip("=")
    sig = hmac.new(get_app_secret(), raw.encode("utf-8"), hashlib.sha256).hexdigest()
    return f"{raw}.{sig}"


def _verify_token(token: str) -> Optional[dict]:
    try:
        raw, sig = token.split(".", 1)
        expected = hmac.new(get_app_secret(), raw.encode("utf-8"), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(sig, expected):
            return None
        padded = raw + "=" * (-len(raw) % 4)
        data = json.loads(base64.urlsafe_b64decode(padded.encode("utf-8")).decode("utf-8"))
        if data.get("exp", 0) < time.time():
            return None
        return data
    except Exception:
        return None


def _parse_signup_org_limit_env() -> int:
    raw = (os.environ.get("SIGNUP_ORG_LIMIT") or "").strip()
    if not raw:
        return 0
    try:
        return max(0, min(1_000_000, int(raw)))
    except Exception:
        return 0


def _count_customer_organizations(conn) -> int:
    """Conta organizações de clientes (exclui a organização técnica da plataforma vinculada a superadmin)."""
    row = conn.execute(
        """
        SELECT COUNT(*) AS c
        FROM organizations o
        WHERE NOT EXISTS (
            SELECT 1 FROM users u
            WHERE u.organization_id = o.id AND u.role = 'superadmin'
        )
        """
    ).fetchone()
    return int(row["c"] or 0) if row else 0


def _resolve_signup_org_limit(conn, raw_settings: dict[str, str]) -> dict:
    env_raw = (os.environ.get("SIGNUP_ORG_LIMIT") or "").strip()
    env_limit = _parse_signup_org_limit_env()
    panel_val = raw_settings.get("signup_org_limit")
    if panel_val is not None and str(panel_val).strip() != "":
        try:
            limit = max(0, min(1_000_000, int(str(panel_val).strip())))
        except Exception:
            limit = 0
        source = "panel"
    else:
        limit = env_limit
        source = "env" if env_raw else "default"

    org_count = _count_customer_organizations(conn)
    limit_reached = bool(limit > 0 and org_count >= limit)
    remaining = max(0, limit - org_count) if limit > 0 else None
    return {
        "signup_org_limit": limit,
        "signup_org_limit_source": source,
        "signup_org_limit_env": env_limit,
        "signup_org_count": org_count,
        "signup_org_remaining": remaining,
        "signup_limit_reached": limit_reached,
    }


def _get_app_settings_raw(conn) -> dict[str, str]:
    settings = dict(DEFAULT_APP_SETTINGS)
    for r in conn.execute("SELECT key, value FROM app_settings").fetchall():
        settings[r["key"]] = r["value"]
    return settings


def _get_parsed_app_settings(conn) -> dict:
    raw = _get_app_settings_raw(conn)
    try:
        trial_days = max(1, min(365, int(raw.get("default_trial_days", "14"))))
    except Exception:
        trial_days = 14
    try:
        max_st = max(1, min(100, int(raw.get("default_max_stations_trial", "1"))))
    except Exception:
        max_st = 1
    signup_enabled = str(raw.get("public_signup_enabled", "true")).strip().lower() in ("1", "true", "yes", "on")
    active_terms = (raw.get("active_terms_version") or DEFAULT_TERMS_VERSION).strip() or DEFAULT_TERMS_VERSION
    support_email = (raw.get("support_email") or "suporte@escalalegal.com.br").strip()
    quota = _resolve_signup_org_limit(conn, raw)
    return {
        "default_trial_days": trial_days,
        "public_signup_enabled": signup_enabled,
        "active_terms_version": active_terms,
        "default_max_stations_trial": max_st,
        "support_email": support_email,
        **quota,
        "email_provider": get_email_provider_info(),
        "asaas": get_asaas_provider_info(),
        "db_backend": get_db_backend(),
    }


def _set_app_setting(conn, key: str, value: str, updated_by: str) -> None:
    now_iso = datetime.now(timezone.utc).isoformat()
    cur = conn.execute(
        "UPDATE app_settings SET value = ?, updated_at = ?, updated_by = ? WHERE key = ?",
        (value, now_iso, updated_by, key),
    )
    if cur.rowcount == 0:
        conn.execute(
            "INSERT INTO app_settings (key, value, updated_at, updated_by) VALUES (?, ?, ?, ?)",
            (key, value, now_iso, updated_by),
        )


_BETA_COUPON_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
_PLAN_DEFAULT_MAX_STATIONS: dict[str, int] = {
    "trial": 1,
    "posto_unico": 1,
    "rede": 5,
    "corporativo": 20,
}


def _parse_utc_deadline(raw: Optional[str]) -> Optional[datetime]:
    if not raw:
        return None
    text = str(raw).strip()
    if not text:
        return None
    try:
        if len(text) == 10:
            return datetime.fromisoformat(f"{text}T23:59:59+00:00")
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except Exception:
        return None


def _normalize_deadline_iso(raw: str, *, field_label: str = "Data de validade") -> str:
    text = (raw or "").strip()
    if not text:
        raise HTTPException(status_code=400, detail=f"{field_label} obrigatória.")
    try:
        if len(text) == 10:
            date.fromisoformat(text)
            return f"{text}T23:59:59+00:00"
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.isoformat()
    except Exception:
        raise HTTPException(status_code=400, detail=f"{field_label} inválida. Use o formato YYYY-MM-DD.")


def _has_confirmed_asaas_subscription(org_dict: dict) -> bool:
    if (org_dict.get("billing_provider") or "") != "asaas":
        return False
    if (org_dict.get("status") or "") != "active":
        return False
    if org_dict.get("first_paid_at"):
        return True
    return (org_dict.get("billing_last_event") or "").upper() in ("PAYMENT_CONFIRMED", "PAYMENT_RECEIVED")


def _evaluate_org_complimentary(org_row, now_dt: Optional[datetime] = None) -> dict:
    if not org_row:
        return {
            "raw_active": False,
            "effective": False,
            "expired": False,
            "until": None,
            "days_remaining": None,
            "expiring_soon": False,
            "reason": "",
            "granted_by": "",
            "granted_at": None,
            "beta_coupon_code": "",
        }
    d = dict(org_row)
    now = now_dt or datetime.now(timezone.utc)
    raw_active = bool(d.get("complimentary_active"))
    until_raw = d.get("complimentary_until")
    until_dt = _parse_utc_deadline(until_raw)
    has_paid_asaas = _has_confirmed_asaas_subscription(d)

    expired = False
    days_remaining = None
    effective = False
    if raw_active:
        if until_dt is not None:
            delta = (until_dt - now).total_seconds()
            if delta <= 0:
                expired = not has_paid_asaas
                days_remaining = 0
                effective = False
            else:
                effective = True
                days_remaining = max(1, int((delta + 86399) // 86400))
        else:
            effective = True
    elif until_dt is not None and not has_paid_asaas:
        # Mantemos complimentary_until após expiração automática para sinalizar estado "Cortesia Beta Expirada" na UI
        if now > until_dt:
            expired = True
            days_remaining = 0

    expiring_soon = bool(effective and days_remaining is not None and days_remaining <= 7)
    return {
        "raw_active": raw_active,
        "effective": effective,
        "expired": expired,
        "until": until_raw,
        "days_remaining": days_remaining,
        "expiring_soon": expiring_soon,
        "reason": d.get("complimentary_reason") or "",
        "granted_by": d.get("complimentary_granted_by") or "",
        "granted_at": d.get("complimentary_granted_at"),
        "beta_coupon_code": d.get("beta_coupon_code") or "",
    }


def _sync_expired_complimentary_if_needed(conn, org_row):
    """Expira automaticamente cortesias vencidas sem intervenção manual, reativando o gate HTTP 402."""
    if not org_row:
        return org_row
    d = dict(org_row)
    if not bool(d.get("complimentary_active")):
        return org_row
    until_dt = _parse_utc_deadline(d.get("complimentary_until"))
    if until_dt is None or datetime.now(timezone.utc) <= until_dt:
        return org_row

    org_id = d["id"]
    if _has_confirmed_asaas_subscription(d):
        conn.execute(
            "UPDATE organizations SET complimentary_active = 0, complimentary_until = NULL WHERE id = ?",
            (org_id,),
        )
    else:
        next_status = "suspended" if d.get("status") == "suspended" else "trial"
        conn.execute(
            "UPDATE organizations SET complimentary_active = 0, status = ? WHERE id = ?",
            (next_status, org_id),
        )
        conn.execute(
            "UPDATE stations SET billing_status = 'trial' WHERE organization_id = ? AND billing_status = 'active'",
            (org_id,),
        )
    return conn.execute("SELECT * FROM organizations WHERE id = ?", (org_id,)).fetchone()


def _resolve_station_effective_billing_status(station_billing_status: Optional[str], org_row) -> str:
    raw_st = (station_billing_status or "trial").strip() or "trial"
    if not org_row:
        return raw_st
    d = dict(org_row)
    if d.get("status") == "suspended":
        return raw_st
    comp = _evaluate_org_complimentary(d)
    if comp["effective"]:
        return "active"
    if comp["expired"] and not _has_confirmed_asaas_subscription(d):
        return "trial"
    return raw_st


def _format_org_summary(org_row) -> Optional[dict]:
    if not org_row:
        return None
    d = dict(org_row)
    comp = _evaluate_org_complimentary(d)
    status = d["status"]
    if comp["raw_active"] and comp["expired"] and status == "active" and not _has_confirmed_asaas_subscription(d):
        status = "trial"

    trial_ends = d.get("trial_ends_at")
    trial_days_remaining = None
    trial_expired = False
    if status == "trial" and trial_ends:
        try:
            end_dt = _parse_utc_deadline(trial_ends)
            if end_dt is not None:
                delta = (end_dt - datetime.now(timezone.utc)).total_seconds()
                trial_days_remaining = max(0, int((delta + 86399) // 86400)) if delta > 0 else 0
                trial_expired = delta <= 0
        except Exception:
            pass

    billing_provider = d.get("billing_provider") or ""
    if status == "suspended":
        billing_mode = "suspended"
        billing_label = "Suspenso"
    elif comp["effective"]:
        billing_mode = "complimentary"
        billing_label = "Cortesia Beta"
    elif status == "active" and billing_provider == "asaas":
        billing_mode = "asaas_active"
        billing_label = "Assinatura Ativa"
    elif status == "active":
        billing_mode = "active"
        billing_label = "Ativo"
    elif status == "past_due":
        billing_mode = "past_due"
        billing_label = "Inadimplente"
    elif comp["expired"]:
        billing_mode = "complimentary_expired"
        billing_label = "Cortesia Beta Expirada"
    else:
        billing_mode = "trial"
        billing_label = "Trial"

    return {
        "id": d["id"],
        "name": d["name"],
        "plan": d["plan"],
        "status": status,
        "billing_mode": billing_mode,
        "billing_label": billing_label,
        "trial_ends_at": trial_ends,
        "trial_days_remaining": trial_days_remaining,
        "trial_expired": trial_expired,
        "max_stations": int(d.get("max_stations") or 1),
        "promo_code": d.get("promo_code") or "",
        "billing_customer_id": d.get("billing_customer_id") or "",
        "billing_subscription_id": d.get("billing_subscription_id") or "",
        "billing_provider": billing_provider,
        "billing_cycle": d.get("billing_cycle") or "monthly",
        "billing_payment_method": d.get("billing_payment_method") or "",
        "billing_invoice_url": d.get("billing_invoice_url") or "",
        "billing_pending_plan": d.get("billing_pending_plan") or "",
        "billing_last_event": d.get("billing_last_event") or "",
        "billing_last_event_at": d.get("billing_last_event_at"),
        "first_paid_at": d.get("first_paid_at"),
        "has_confirmed_payment": bool(d.get("first_paid_at")),
        "complimentary_active": comp["effective"],
        "complimentary_until": comp["until"],
        "complimentary_days_remaining": comp["days_remaining"],
        "complimentary_expiring_soon": comp["expiring_soon"],
        "complimentary_expired": comp["expired"],
        "complimentary_reason": comp["reason"],
        "complimentary_granted_by": comp["granted_by"],
        "complimentary_granted_at": comp["granted_at"],
        "beta_coupon_code": comp["beta_coupon_code"],
        "feedback_email_sent_at": d.get("feedback_email_sent_at"),
        "created_at": d.get("created_at"),
        "suspended_reason": d.get("suspended_reason") or "",
        "suspended_at": d.get("suspended_at"),
    }


def _is_payment_pending(org_summary: dict) -> bool:
    billing_mode = org_summary.get("billing_mode") or ""
    last_event = (org_summary.get("billing_last_event") or "").strip().upper()
    terminal_non_pending_events = {"SUBSCRIPTION_CANCELED", "SUBSCRIPTION_DELETED", "PAYMENT_REFUNDED"}
    return (
        billing_mode not in ("asaas_active", "active")
        and last_event not in terminal_non_pending_events
        and (
            bool(org_summary.get("billing_pending_plan"))
            or last_event == "SUBSCRIPTION_CREATED"
            or bool(org_summary.get("billing_invoice_url"))
            or (billing_mode == "past_due" and bool(org_summary.get("billing_subscription_id")))
        )
    )


def _get_user_station_ids(conn, user_id: int, legacy_station_id: Optional[int], role: str, org_id: Optional[int] = None) -> list[int]:
    if role in ("admin", "superadmin"):
        return []
    if org_id is not None:
        rows = conn.execute(
            """
            SELECT us.station_id
            FROM user_stations us
            INNER JOIN stations s ON s.id = us.station_id
            WHERE us.user_id = ? AND s.organization_id = ?
            ORDER BY us.station_id
            """,
            (user_id, org_id),
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT station_id FROM user_stations WHERE user_id = ? ORDER BY station_id",
            (user_id,),
        ).fetchall()
    ids = [int(r["station_id"]) for r in rows]
    if not ids and legacy_station_id is not None:
        if org_id is None:
            return [int(legacy_station_id)]
        st = conn.execute(
            "SELECT id FROM stations WHERE id = ? AND organization_id = ?",
            (legacy_station_id, org_id),
        ).fetchone()
        if st:
            return [int(legacy_station_id)]
    return ids


def _resolve_requested_station_ids(
    conn,
    role: str,
    station_id: Optional[int],
    station_ids: Optional[list[int]],
    organization_id: int,
) -> list[int]:
    if role in ("admin", "superadmin"):
        return []
    raw: list[int] = []
    if station_ids is not None:
        raw = [int(s) for s in station_ids if s is not None]
    elif station_id is not None:
        raw = [int(station_id)]
    dedup = sorted(set(raw))
    if dedup:
        placeholders = ",".join("?" for _ in dedup)
        existing = {
            int(r["id"])
            for r in conn.execute(
                f"SELECT id FROM stations WHERE organization_id = ? AND id IN ({placeholders})",
                [organization_id, *dedup],
            ).fetchall()
        }
        missing = [sid for sid in dedup if sid not in existing]
        if missing:
            raise HTTPException(status_code=400, detail=f"Posto(s) não encontrado(s) nesta organização: {missing}.")
    return dedup


def _is_superadmin(user: Optional[dict]) -> bool:
    return bool(user and user.get("role") == "superadmin")


def _is_platform_org(conn, org_id: Optional[int]) -> bool:
    if org_id is None:
        return False
    row = conn.execute(
        "SELECT 1 FROM users WHERE organization_id = ? AND role = 'superadmin' LIMIT 1",
        (org_id,),
    ).fetchone()
    return row is not None


def _compute_billing_expired_lock(org_summary: Optional[dict], *, is_exempt: bool = False) -> bool:
    if is_exempt or not org_summary:
        return False
    status = org_summary.get("status") or ""
    billing_mode = org_summary.get("billing_mode") or ""
    if status in ("active", "suspended") or billing_mode in ("active", "asaas_active", "complimentary", "suspended"):
        return False
    if status == "past_due" or billing_mode == "past_due":
        return True
    if status == "trial" and bool(org_summary.get("trial_expired")):
        return True
    if billing_mode == "complimentary_expired" or (bool(org_summary.get("complimentary_expired")) and status != "active"):
        return True
    return False


def _has_org_submitted_beta_feedback(conn, org_id: Optional[int]) -> bool:
    if org_id is None:
        return False
    row = conn.execute(
        "SELECT 1 FROM beta_feedback WHERE organization_id = ? LIMIT 1",
        (org_id,),
    ).fetchone()
    return row is not None


def _assert_org_not_billing_expired(conn, user: dict) -> None:
    if _is_superadmin(user):
        return
    org_id = user.get("organization_id")
    if org_id is None or _is_platform_org(conn, org_id):
        return
    org_row = conn.execute("SELECT * FROM organizations WHERE id = ?", (org_id,)).fetchone()
    if not org_row:
        return
    org_row = _sync_expired_complimentary_if_needed(conn, org_row)
    org_summary = _format_org_summary(org_row)
    if not _compute_billing_expired_lock(org_summary, is_exempt=False):
        return
    if org_summary.get("status") == "past_due" or org_summary.get("billing_mode") == "past_due":
        detail = (
            "Sua assinatura está pendente ou cancelada. Regularize o pagamento em Plano & Assinatura "
            "para voltar a gerar e publicar escalas."
        )
    elif org_summary.get("billing_mode") == "complimentary_expired" or org_summary.get("complimentary_expired"):
        detail = (
            "Seu período de cortesia beta foi encerrado. Seu histórico continua disponível para consulta, "
            "mas gerar, editar, publicar ou exportar escalas exige efetivar uma assinatura em Plano & Assinatura."
        )
    else:
        detail = (
            "Seu período de teste gratuito foi encerrado. Seu histórico continua disponível para consulta, "
            "mas gerar, editar, publicar ou exportar escalas exige efetivar uma assinatura em Plano & Assinatura."
        )
    raise HTTPException(status_code=402, detail=detail)


def _strip_accents(raw: Optional[str]) -> str:
    text = unicodedata.normalize("NFKD", str(raw or ""))
    return "".join(ch for ch in text if not unicodedata.combining(ch))


def _normalize_employee_name_key(raw_name: Optional[str]) -> str:
    cleaned = _strip_accents(raw_name).strip().lower()
    return re.sub(r"\s+", " ", cleaned)


def _normalize_cpf_digits_safe(raw_cpf: Optional[str]) -> str:
    digits = re.sub(r"\D+", "", str(raw_cpf or "").strip())
    return digits if len(digits) == 11 else ""


def _normalize_registration_key(raw_reg: Optional[str]) -> str:
    cleaned = _strip_accents(raw_reg).strip().lower()
    return re.sub(r"[^a-z0-9]+", "", cleaned)


def _extract_employee_identity_tuple(emp_obj: Any) -> tuple[str, str, str]:
    if isinstance(emp_obj, dict):
        raw_cpf = emp_obj.get("cpf") or ""
        raw_reg = emp_obj.get("registration_code") or ""
        raw_name = emp_obj.get("name") or ""
    else:
        raw_cpf = getattr(emp_obj, "cpf", "") or ""
        raw_reg = getattr(emp_obj, "registration_code", "") or ""
        raw_name = getattr(emp_obj, "name", "") or ""
    return (
        _normalize_cpf_digits_safe(raw_cpf),
        _normalize_registration_key(raw_reg),
        _normalize_employee_name_key(raw_name),
    )


def _build_employee_identity_key(cpf_norm: str, reg_norm: str, name_norm: str) -> str:
    if cpf_norm:
        return f"cpf:{cpf_norm}"
    if reg_norm:
        return f"reg:{reg_norm}"
    if name_norm:
        return f"name:{name_norm}"
    return ""


def _count_distinct_employee_identities(records: list[tuple]) -> int:
    cpf_set: set[str] = set()
    regs_with_cpf: set[str] = set()
    reg_only_set: set[str] = set()
    names_with_strong_id: set[str] = set()
    name_only_set: set[str] = set()
    for rec in records:
        if len(rec) >= 3:
            raw_cpf, raw_reg, raw_name = rec[0], rec[1], rec[2]
        else:
            raw_cpf, raw_reg, raw_name = rec[0], "", rec[1]
        cpf_digits = _normalize_cpf_digits_safe(raw_cpf)
        reg_key = _normalize_registration_key(raw_reg)
        name_key = _normalize_employee_name_key(raw_name)
        if cpf_digits:
            cpf_set.add(cpf_digits)
            if reg_key:
                regs_with_cpf.add(reg_key)
            if name_key:
                names_with_strong_id.add(name_key)
        elif reg_key:
            reg_only_set.add(reg_key)
            if name_key:
                names_with_strong_id.add(name_key)
        elif name_key:
            name_only_set.add(name_key)
    return (
        len(cpf_set)
        + len(reg_only_set - regs_with_cpf)
        + len(name_only_set - names_with_strong_id)
    )


def _record_station_employee_usage(
    conn,
    station_id: int,
    employees: list[Any],
    *,
    seen_at: Optional[str] = None,
) -> None:
    """Registra uso persistente de identidades de frentistas por posto (sobrevive a DELETE e save_to_history=false)."""
    ts = seen_at or datetime.now(timezone.utc).isoformat()
    seen_keys: set[str] = set()
    for emp_obj in employees or []:
        cpf_norm, reg_norm, name_norm = _extract_employee_identity_tuple(emp_obj)
        ident_key = _build_employee_identity_key(cpf_norm, reg_norm, name_norm)
        if not ident_key or ident_key in seen_keys:
            continue
        seen_keys.add(ident_key)
        cur = conn.execute(
            """
            UPDATE station_employee_usage
            SET cpf_norm = CASE WHEN ? != '' THEN ? ELSE cpf_norm END,
                reg_norm = CASE WHEN ? != '' THEN ? ELSE reg_norm END,
                name_norm = CASE WHEN ? != '' THEN ? ELSE name_norm END,
                last_seen_at = CASE WHEN last_seen_at < ? THEN ? ELSE last_seen_at END
            WHERE station_id = ? AND identity_key = ?
            """,
            (cpf_norm, cpf_norm, reg_norm, reg_norm, name_norm, name_norm, ts, ts, station_id, ident_key),
        )
        if cur.rowcount == 0:
            conn.execute(
                """
                INSERT OR IGNORE INTO station_employee_usage (
                    station_id, identity_key, cpf_norm, reg_norm, name_norm, first_seen_at, last_seen_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (station_id, ident_key, cpf_norm, reg_norm, name_norm, ts, ts),
            )


def _snapshot_schedule_employee_usage(conn, schedule_row) -> None:
    """Preserva em station_employee_usage os frentistas de uma escala antes de sua exclusão."""
    if not schedule_row:
        return
    created_dt = _parse_utc_deadline(schedule_row["created_at"])
    cutoff_dt = datetime.now(timezone.utc) - timedelta(days=30)
    if created_dt is None or created_dt < cutoff_dt:
        return
    try:
        data = json.loads(schedule_row["result_json"] or "{}")
    except Exception:
        return
    summary = data.get("employee_summary") or []
    if summary:
        _record_station_employee_usage(
            conn,
            int(schedule_row["station_id"]),
            summary,
            seen_at=schedule_row["created_at"],
        )


def _get_org_plan_limits(conn, user: dict) -> Optional[dict[str, int]]:
    if _is_superadmin(user):
        return None
    org_id = user.get("organization_id")
    if org_id is None or _is_platform_org(conn, org_id):
        return None
    org_row = conn.execute("SELECT plan, max_stations FROM organizations WHERE id = ?", (org_id,)).fetchone()
    if not org_row:
        return None
    limits = get_plan_limits(org_row["plan"])
    limits["max_stations"] = int(org_row["max_stations"] or limits["max_stations"])
    return limits


def _get_active_trial_org_summary(conn, user: dict) -> Optional[dict]:
    if _is_superadmin(user):
        return None
    org_id = user.get("organization_id")
    if org_id is None or _is_platform_org(conn, org_id):
        return None
    org_row = conn.execute("SELECT * FROM organizations WHERE id = ?", (org_id,)).fetchone()
    if not org_row:
        return None
    org_row = _sync_expired_complimentary_if_needed(conn, org_row)
    org_summary = _format_org_summary(org_row)
    if not org_summary or org_summary.get("billing_mode") != "trial":
        return None
    return org_summary


def _should_require_email_verification() -> bool:
    raw = (os.environ.get("REQUIRE_EMAIL_VERIFICATION") or "").strip().lower()
    if raw in ("0", "false", "no", "off"):
        return False
    if raw in ("1", "true", "yes", "on"):
        return True
    return bool(get_email_provider_info().get("configured"))


def _assert_email_verified(user: dict) -> None:
    if _is_superadmin(user):
        return
    if not user.get("email_verified", True):
        raise HTTPException(
            status_code=403,
            detail=(
                "Confirme seu e-mail pelo link enviado no cadastro antes de gerar ou publicar escalas. "
                "Você pode solicitar um novo link de confirmação em /api/auth/resend-verification."
            ),
        )


def _create_email_verification_token(conn, user_id: int) -> str:
    now_dt = datetime.now(timezone.utc)
    now_iso = now_dt.isoformat()
    expires_iso = (now_dt + timedelta(hours=EMAIL_VERIFICATION_TTL_HOURS)).isoformat()
    raw_token = secrets.token_urlsafe(32)
    token_hash = _hash_reset_token(raw_token)
    conn.execute(
        "UPDATE email_verification_tokens SET used_at = ? WHERE user_id = ? AND used_at IS NULL",
        (now_iso, user_id),
    )
    conn.execute(
        """
        INSERT INTO email_verification_tokens (user_id, token_hash, expires_at, used_at, created_at)
        VALUES (?, ?, ?, NULL, ?)
        """,
        (user_id, token_hash, expires_iso, now_iso),
    )
    return raw_token


def _get_turnstile_site_key() -> str:
    return (os.environ.get("TURNSTILE_SITE_KEY") or "").strip()


def _get_turnstile_secret_key() -> str:
    return (os.environ.get("TURNSTILE_SECRET_KEY") or "").strip()


def _call_turnstile_siteverify(secret: str, token: str, remote_ip: str = "") -> dict[str, Any]:
    form_data: dict[str, str] = {"secret": secret, "response": token}
    if remote_ip and remote_ip != "unknown":
        form_data["remoteip"] = remote_ip
    encoded = urllib.parse.urlencode(form_data).encode("utf-8")
    req = urllib.request.Request(
        _TURNSTILE_VERIFY_URL,
        data=encoded,
        headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "Accept": "application/json",
            "User-Agent": "EscalaLegal-Turnstile/1.0",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=8) as resp:
        raw = resp.read().decode("utf-8", errors="replace").strip()
        return json.loads(raw) if raw else {}


def _verify_turnstile_token(token: Optional[str], remote_ip: str = "") -> None:
    secret = _get_turnstile_secret_key()
    if not secret:
        return
    clean_token = (token or "").strip()
    if not clean_token:
        raise HTTPException(
            status_code=400,
            detail="Verificação anti-robô obrigatória. Conclua o desafio de segurança e tente novamente.",
        )
    try:
        res = _call_turnstile_siteverify(secret, clean_token, remote_ip)
    except Exception as exc:
        logging.getLogger("escala.security").warning("Turnstile siteverify failed: %s", exc)
        raise HTTPException(
            status_code=503,
            detail="Não foi possível validar a verificação anti-robô no momento. Tente novamente em instantes.",
        )
    if not isinstance(res, dict) or not bool(res.get("success")):
        raise HTTPException(
            status_code=400,
            detail="Falha na verificação anti-robô. Atualize o desafio de segurança e tente novamente.",
        )


def _assert_trial_generate_limits(conn, user: dict, station_id: int, req: Any) -> None:
    trial_org = _get_active_trial_org_summary(conn, user)
    if not trial_org:
        return
    if int(req.num_days) > TRIAL_MAX_NUM_DAYS:
        raise HTTPException(
            status_code=402,
            detail=(
                f"Limite do plano atingido: durante o período de teste gratuito, você pode gerar escalas de até "
                f"{TRIAL_MAX_NUM_DAYS} dias (você solicitou {req.num_days} dias). "
                "Assine um plano em Plano & Assinatura para liberar escalas de até 90 dias."
            ),
        )
    trial_end_dt = _parse_utc_deadline(trial_org.get("trial_ends_at"))
    if trial_end_dt is not None:
        base_end_date = max(trial_end_dt.date(), trial_end_dt.astimezone(LOCAL_TZ).date())
    else:
        base_end_date = _today_local() + timedelta(days=14)
    max_start_date = base_end_date + timedelta(days=TRIAL_MAX_START_OFFSET_AFTER_END_DAYS)
    if req.start_date > max_start_date:
        raise HTTPException(
            status_code=402,
            detail=(
                f"Limite do plano atingido: durante o período de teste gratuito, a data de início da escala pode ir "
                f"até {max_start_date.strftime('%d/%m/%Y')} ({TRIAL_MAX_START_OFFSET_AFTER_END_DAYS} dias após o fim do teste). "
                "Assine um plano em Plano & Assinatura para planejar meses futuros."
            ),
        )
    today_local = _today_local()
    if bool(getattr(req, "save_to_history", True)) and req.start_date >= today_local:
        future_count = int(
            conn.execute(
                "SELECT COUNT(*) AS c FROM schedules WHERE station_id = ? AND start_date >= ?",
                (station_id, today_local.isoformat()),
            ).fetchone()["c"]
        )
        if future_count >= TRIAL_MAX_FUTURE_SAVED_SCHEDULES:
            raise HTTPException(
                status_code=402,
                detail=(
                    f"Limite do plano atingido: durante o período de teste gratuito, é permitido manter no máximo "
                    f"{TRIAL_MAX_FUTURE_SAVED_SCHEDULES} escala futura salva por posto. "
                    "Exclua a escala futura existente para substituí-la ou assine um plano em Plano & Assinatura "
                    "para salvar escalas futuras ilimitadas."
                ),
            )


def _assert_not_trial_export(conn, user: dict) -> None:
    trial_org = _get_active_trial_org_summary(conn, user)
    if trial_org is not None:
        raise HTTPException(
            status_code=402,
            detail=(
                "Limite do plano atingido: a exportação de arquivos Folha (CSV), Ponto REP-P e JSON está "
                "disponível nos planos pagos. Durante o teste gratuito, você pode avaliar normalmente a prévia, "
                "o mural, a auditoria CLT e o App da Equipe. Assine em Plano & Assinatura para liberar as exportações."
            ),
        )


def _assert_station_within_org_max_stations(conn, user: dict, station_id: int) -> None:
    if _is_superadmin(user):
        return
    org_id = user.get("organization_id")
    if org_id is None or _is_platform_org(conn, org_id):
        return
    org_row = conn.execute("SELECT max_stations FROM organizations WHERE id = ?", (org_id,)).fetchone()
    if not org_row:
        return
    max_stations = max(1, int(org_row["max_stations"] or 1))
    st_rows = conn.execute(
        "SELECT id FROM stations WHERE organization_id = ? ORDER BY id ASC",
        (org_id,),
    ).fetchall()
    st_ids = [int(r["id"]) for r in st_rows]
    if len(st_ids) > max_stations and int(station_id) not in st_ids[:max_stations]:
        raise HTTPException(
            status_code=402,
            detail=(
                f"Limite do plano atingido: sua organização possui {len(st_ids)} posto(s) cadastrado(s), acima do "
                f"limite atual do plano ({max_stations} posto(s)). Remova os postos excedentes ou faça upgrade em "
                "Plano & Assinatura para operar este posto."
            ),
        )


def _assert_station_plan_limits(conn, user: dict, *, shift_count: int, employee_count: int) -> None:
    limits = _get_org_plan_limits(conn, user)
    if not limits:
        return
    max_emps = limits["max_employees_per_station"]
    if employee_count > max_emps:
        raise HTTPException(
            status_code=402,
            detail=(
                f"Limite do plano atingido: seu plano permite até {max_emps} frentista(s) por posto "
                f"(você informou {employee_count}). Faça upgrade em Plano & Assinatura para ampliar a capacidade da equipe."
            ),
        )
    max_shifts = limits["max_shifts_per_station"]
    if shift_count > max_shifts:
        raise HTTPException(
            status_code=402,
            detail=(
                f"Limite do plano atingido: seu plano permite até {max_shifts} turno(s) por posto "
                f"(você informou {shift_count}). Faça upgrade em Plano & Assinatura para configurar mais turnos."
            ),
        )


def _assert_station_distinct_employees_30d(
    conn,
    user: dict,
    station_id: int,
    requested_employees: list[Any],
) -> None:
    limits = _get_org_plan_limits(conn, user)
    if not limits:
        return
    max_distinct = limits["max_distinct_employees_30d"]
    cutoff_dt = datetime.now(timezone.utc) - timedelta(days=30)

    records: list[tuple[str, str, str]] = []

    usage_rows = conn.execute(
        "SELECT cpf_norm, reg_norm, name_norm, last_seen_at FROM station_employee_usage WHERE station_id = ?",
        (station_id,),
    ).fetchall()
    for ur in usage_rows:
        seen_dt = _parse_utc_deadline(ur["last_seen_at"])
        if seen_dt is None or seen_dt < cutoff_dt:
            continue
        records.append((str(ur["cpf_norm"] or ""), str(ur["reg_norm"] or ""), str(ur["name_norm"] or "")))

    sched_rows = conn.execute(
        "SELECT created_at, result_json FROM schedules WHERE station_id = ? ORDER BY id DESC LIMIT 120",
        (station_id,),
    ).fetchall()
    for sr in sched_rows:
        created_dt = _parse_utc_deadline(sr["created_at"])
        if created_dt is None or created_dt < cutoff_dt:
            continue
        try:
            data = json.loads(sr["result_json"] or "{}")
        except Exception:
            continue
        for emp_item in data.get("employee_summary") or []:
            if not isinstance(emp_item, dict):
                continue
            records.append(_extract_employee_identity_tuple(emp_item))

    for req_emp in requested_employees or []:
        records.append(_extract_employee_identity_tuple(req_emp))

    distinct_count = _count_distinct_employee_identities(records)
    if distinct_count > max_distinct:
        raise HTTPException(
            status_code=402,
            detail=(
                f"Limite do plano atingido: este posto atingiu {distinct_count} frentista(s) distintos nas escalas "
                f"dos últimos 30 dias (limite do plano: {max_distinct} por posto, incluindo margem de rotatividade). "
                "Para gerenciar mais de um posto ou equipe maior, faça upgrade em Plano & Assinatura."
            ),
        )


def _build_user_context(conn, user_row) -> dict:
    raw = dict(user_row)
    email_verified = bool(raw.get("email_verified", 1))
    u_dict = {
        "id": raw["id"],
        "username": raw["username"],
        "email": raw.get("email") or "",
        "role": raw["role"],
        "organization_id": raw.get("organization_id"),
        "station_id": raw.get("station_id"),
        "must_change_password": bool(raw.get("must_change_password")),
        "email_verified": email_verified,
        "last_login_at": raw.get("last_login_at"),
    }
    org_id = u_dict.get("organization_id")
    org_row = (
        conn.execute("SELECT * FROM organizations WHERE id = ?", (org_id,)).fetchone()
        if org_id is not None
        else None
    )
    if org_row is not None:
        org_row = _sync_expired_complimentary_if_needed(conn, org_row)
    settings = _get_parsed_app_settings(conn)
    active_terms = settings["active_terms_version"]

    active_acc = conn.execute(
        "SELECT terms_version, accepted_at FROM legal_acceptances WHERE user_id = ? AND terms_version = ? ORDER BY id DESC LIMIT 1",
        (u_dict["id"], active_terms),
    ).fetchone()
    latest_acc = active_acc or conn.execute(
        "SELECT terms_version, accepted_at FROM legal_acceptances WHERE user_id = ? ORDER BY id DESC LIMIT 1",
        (u_dict["id"],),
    ).fetchone()

    is_superadmin = u_dict["role"] == "superadmin"
    is_exempt = is_superadmin or _is_platform_org(conn, org_id)
    org_summary = _format_org_summary(org_row)
    u_dict["station_ids"] = _get_user_station_ids(conn, u_dict["id"], u_dict["station_id"], u_dict["role"], org_id)
    u_dict["organization"] = org_summary
    u_dict["is_superadmin"] = is_superadmin
    u_dict["is_org_admin"] = u_dict["role"] in ("admin", "superadmin")
    u_dict["station_limit_exempt"] = is_superadmin
    u_dict["email_verification_required"] = (not is_superadmin) and (not email_verified)
    u_dict["billing_expired_lock"] = _compute_billing_expired_lock(org_summary, is_exempt=is_exempt)
    u_dict["trial_days_remaining"] = org_summary["trial_days_remaining"] if org_summary else None
    u_dict["complimentary_days_remaining"] = org_summary["complimentary_days_remaining"] if org_summary else None
    u_dict["beta_feedback_submitted"] = _has_org_submitted_beta_feedback(conn, org_id)
    u_dict["active_terms_version"] = active_terms
    u_dict["accepted_terms_version"] = latest_acc["terms_version"] if latest_acc else None
    u_dict["accepted_terms_at"] = latest_acc["accepted_at"] if latest_acc else None
    u_dict["legal_acceptance_required"] = (u_dict["role"] != "superadmin") and (active_acc is None)
    u_dict["support_email"] = settings["support_email"]
    return u_dict


MUST_CHANGE_PASSWORD_ALLOWED_PATHS = frozenset({"/api/me", "/api/change-password", "/api/logout"})


def get_current_user(request: Request) -> dict:
    token = request.cookies.get(COOKIE_NAME)
    if not token:
        raise HTTPException(status_code=401, detail="Não autenticado.")
    data = _verify_token(token)
    if not data:
        raise HTTPException(status_code=401, detail="Sessão expirada.")
    with get_conn() as conn:
        user = conn.execute(
            "SELECT id, username, email, role, organization_id, station_id, must_change_password, email_verified, last_login_at FROM users WHERE id = ?",
            (data["uid"],),
        ).fetchone()
        if not user:
            raise HTTPException(status_code=401, detail="Usuário não encontrado.")
        ctx = _build_user_context(conn, user)
    if ctx.get("must_change_password") and request.url.path not in MUST_CHANGE_PASSWORD_ALLOWED_PATHS:
        raise HTTPException(
            status_code=403,
            detail=(
                "Troca de senha obrigatória: defina uma nova senha pessoal antes de continuar "
                "(menu do usuário → Alterar senha)."
            ),
            headers={"X-Password-Change-Required": "1"},
        )
    return ctx


def _env_positive_int(name: str, default: int) -> int:
    try:
        return max(1, int((os.environ.get(name) or "").strip() or default))
    except ValueError:
        return default


SOLVER_RATE_WINDOW_SEC = 600
SOLVER_MAX_CALLS_PER_ORG = _env_positive_int("SOLVER_RATE_LIMIT_PER_ORG", 30)
SOLVER_MAX_CALLS_PER_IP = _env_positive_int("SOLVER_RATE_LIMIT_PER_IP", 40)
SOLVER_MAX_CONCURRENT_PER_ORG = _env_positive_int("SOLVER_MAX_CONCURRENT_PER_ORG", 2)
_solver_rate_hits: dict[str, list[float]] = {}
_solver_in_flight: dict[str, int] = {}
_solver_lock = threading.Lock()


def _solver_rate_limited_user(request: Request, user: dict = Depends(get_current_user)):
    """Gera/repara/retifica rodam CP-SAT por vários segundos: limita por organização (ou usuário) e por IP."""
    org_id = user.get("organization_id")
    scope_key = f"org:{org_id}" if org_id is not None else f"user:{user['id']}"
    ip_key = f"ip:{_get_client_ip(request)}"
    now = time.time()
    with _solver_lock:
        for key, limit in ((scope_key, SOLVER_MAX_CALLS_PER_ORG), (ip_key, SOLVER_MAX_CALLS_PER_IP)):
            recent = [t for t in _solver_rate_hits.get(key, []) if now - t < SOLVER_RATE_WINDOW_SEC]
            _solver_rate_hits[key] = recent
            if len(recent) >= limit:
                retry_after = _retry_after_seconds(recent, SOLVER_RATE_WINDOW_SEC, now)
                raise HTTPException(
                    status_code=429,
                    detail=(
                        "Muitas gerações, reparos ou retificações de escala em pouco tempo. "
                        f"Aguarde cerca de {max(1, (retry_after + 59) // 60)} minuto(s) e tente novamente."
                    ),
                    headers={"Retry-After": str(retry_after)},
                )
        if _solver_in_flight.get(scope_key, 0) >= SOLVER_MAX_CONCURRENT_PER_ORG:
            raise HTTPException(
                status_code=429,
                detail="Já existe uma geração ou reparo de escala em andamento para esta conta. Aguarde terminar e tente de novo.",
                headers={"Retry-After": "15"},
            )
        _solver_rate_hits[scope_key].append(now)
        _solver_rate_hits[ip_key].append(now)
        _solver_in_flight[scope_key] = _solver_in_flight.get(scope_key, 0) + 1
    try:
        yield user
    finally:
        with _solver_lock:
            remaining = _solver_in_flight.get(scope_key, 1) - 1
            if remaining > 0:
                _solver_in_flight[scope_key] = remaining
            else:
                _solver_in_flight.pop(scope_key, None)


def _assert_org_not_suspended(user: dict) -> None:
    if user.get("role") == "superadmin":
        return
    org = user.get("organization") or {}
    if org.get("status") == "suspended":
        reason = (org.get("suspended_reason") or "").strip()
        detail = f"Conta suspensa: {reason}" if reason else "Conta suspensa pela administração da plataforma."
        support = user.get("support_email") or "suporte@escalalegal.com.br"
        raise HTTPException(
            status_code=403,
            detail=f"{detail} Entre em contato com {support} para regularização.",
        )


def _assert_legal_accepted(user: dict) -> None:
    if user.get("role") == "superadmin":
        return
    if user.get("legal_acceptance_required"):
        ver = user.get("active_terms_version") or DEFAULT_TERMS_VERSION
        raise HTTPException(
            status_code=428,
            detail=(
                f"Aceite obrigatório dos Termos de Uso e Marco Legal (versão {ver}) pendente. "
                "Aceite os termos vigentes para liberar o acesso operacional."
            ),
        )


def get_operational_user(user: dict = Depends(get_current_user)) -> dict:
    _assert_org_not_suspended(user)
    _assert_legal_accepted(user)
    return user


def require_admin(user: dict = Depends(get_current_user)) -> dict:
    _assert_org_not_suspended(user)
    if user["role"] not in ("admin", "superadmin"):
        raise HTTPException(status_code=403, detail="Acesso restrito ao administrador.")
    _assert_legal_accepted(user)
    return user


def require_superadmin(user: dict = Depends(get_current_user)) -> dict:
    if user["role"] != "superadmin":
        raise HTTPException(status_code=403, detail="Acesso restrito ao superadmin da plataforma.")
    return user


def check_station_access(user: dict, station_id: int, write: bool = False):
    _assert_org_not_suspended(user)
    with get_conn() as conn:
        st = conn.execute("SELECT id, organization_id FROM stations WHERE id = ?", (station_id,)).fetchone()
    if not st:
        raise HTTPException(status_code=404, detail="Posto não encontrado.")
    if st["organization_id"] != user.get("organization_id"):
        raise HTTPException(status_code=403, detail="Sem permissão para este posto.")
    if user["role"] not in ("admin", "superadmin"):
        allowed_ids = user.get("station_ids")
        if allowed_ids is None:
            allowed_ids = [user["station_id"]] if user.get("station_id") is not None else []
        if station_id not in allowed_ids:
            raise HTTPException(status_code=403, detail="Sem permissão para este posto.")
        if write and user["role"] == "usuario":
            raise HTTPException(status_code=403, detail="Usuário comum possui acesso apenas de leitura.")
    _assert_legal_accepted(user)


class HolidayPayload(BaseModel):
    date: date
    name: str = ""
    closed: bool = False


class AbsencePayload(BaseModel):
    start: date
    end: date
    type: str = Field("ferias", pattern="^(ferias|atestado|folga)$")
    note: str = ""


def _normalize_holidays_payload(
    items: list[Union[HolidayPayload, date]],
    closed_dates: Optional[list[date]] = None,
) -> list[dict]:
    by_date: dict[str, dict] = {}
    for item in items:
        if isinstance(item, date):
            iso = item.isoformat()
            prev = by_date.get(iso)
            by_date[iso] = {
                "name": prev["name"] if prev else "",
                "closed": prev["closed"] if prev else False,
            }
        else:
            by_date[item.date.isoformat()] = {
                "name": item.name.strip(),
                "closed": bool(item.closed),
            }
    for cd in closed_dates or []:
        iso = cd.isoformat()
        prev = by_date.get(iso)
        by_date[iso] = {
            "name": prev["name"] if prev else "",
            "closed": True,
        }
    return [
        {"date": d, "name": by_date[d]["name"], "closed": bool(by_date[d]["closed"])}
        for d in sorted(by_date.keys())
    ]


def _normalize_holidays_from_db(raw_json: Optional[str]) -> list[dict]:
    if not raw_json:
        return []
    raw = json.loads(raw_json)
    by_date: dict[str, dict] = {}
    for item in raw:
        if isinstance(item, str):
            prev = by_date.get(item)
            by_date[item] = {
                "name": prev["name"] if prev else "",
                "closed": prev["closed"] if prev else False,
            }
        elif isinstance(item, dict) and "date" in item:
            by_date[item["date"]] = {
                "name": str(item.get("name", "")).strip(),
                "closed": bool(item.get("closed", False)),
            }
    return [
        {"date": d, "name": by_date[d]["name"], "closed": bool(by_date[d]["closed"])}
        for d in sorted(by_date.keys())
    ]


def _parse_shift_row(row) -> dict:
    sd = dict(row)
    sd["regime"] = sd.get("regime") or "5x2"
    sd["intrajornada_mode"] = sd.get("intrajornada_mode") or "granted"
    sd["role_tag"] = normalize_role_label(sd.get("role_tag") or "")
    raw_des = sd.get("desired_staff")
    sd["desired_staff"] = int(raw_des) if raw_des is not None else None
    raw_min_wd = sd.pop("min_staff_by_weekday_json", "{}") or "{}"
    raw_des_wd = sd.pop("desired_staff_by_weekday_json", "{}") or "{}"
    try:
        sd["min_staff_by_weekday"] = normalize_weekday_staff_map(json.loads(raw_min_wd))
    except Exception:
        sd["min_staff_by_weekday"] = {}
    try:
        sd["desired_staff_by_weekday"] = normalize_weekday_staff_map(json.loads(raw_des_wd))
    except Exception:
        sd["desired_staff_by_weekday"] = {}
    return sd


def _parse_employee_roles(raw_primary: Optional[str], raw_allowed_json: Optional[str]) -> tuple[str, list[str]]:
    primary = normalize_role_label(raw_primary or "")
    try:
        parsed_allowed = json.loads(raw_allowed_json or "[]")
        if not isinstance(parsed_allowed, list):
            parsed_allowed = []
    except Exception:
        parsed_allowed = []
    return primary, normalize_allowed_roles(parsed_allowed)


def _validate_parent_station_id(
    conn,
    org_id: int,
    parent_station_id: Optional[int],
    station_id: Optional[int] = None,
) -> Optional[int]:
    if parent_station_id is None:
        return None
    pid = int(parent_station_id)
    if station_id is not None and pid == int(station_id):
        raise HTTPException(status_code=400, detail="Uma unidade não pode ser vinculada a si mesma.")
    parent = conn.execute(
        "SELECT id, organization_id, parent_station_id FROM stations WHERE id = ?",
        (pid,),
    ).fetchone()
    if not parent or int(parent["organization_id"] or 0) != int(org_id):
        raise HTTPException(status_code=400, detail="Unidade principal inválida ou pertencente a outra organização.")
    # Impede ciclos na cadeia de parent_station_id
    visited: set[int] = {int(station_id)} if station_id is not None else set()
    cur_id: Optional[int] = pid
    while cur_id is not None:
        if cur_id in visited:
            raise HTTPException(status_code=400, detail="Vínculo inválido: geraria referência circular entre unidades.")
        visited.add(cur_id)
        row = conn.execute(
            "SELECT organization_id, parent_station_id FROM stations WHERE id = ?",
            (cur_id,),
        ).fetchone()
        if not row or int(row["organization_id"] or 0) != int(org_id):
            break
        nxt = row["parent_station_id"]
        cur_id = int(nxt) if nxt is not None else None
    return pid


def compute_carryover_for_station(station_id: int, target_start_date: date) -> dict:
    with get_conn() as conn:
        emps = conn.execute(
            "SELECT ext_id AS id, name, cpf, registration_code, work_regime FROM employees WHERE station_id = ?",
            (station_id,),
        ).fetchall()
        cur_shifts_rows = conn.execute(
            "SELECT name, start_hhmm, end_hhmm, break_minutes, min_staff, desired_staff, min_staff_by_weekday_json, desired_staff_by_weekday_json, regime, intrajornada_mode, role_tag FROM shifts WHERE station_id = ?",
            (station_id,),
        ).fetchall()
        scheds = conn.execute(
            "SELECT id, start_date, num_days, status, result_json FROM schedules WHERE station_id = ? ORDER BY id DESC LIMIT 15",
            (station_id,),
        ).fetchall()

    prev_day_iso = (target_start_date - timedelta(days=1)).isoformat()
    target_iso = target_start_date.isoformat()

    # Prioriza a escala publicada mais recente que encerra em target_start_date - 1; fallback para draft mais recente
    chosen_sched = None
    days_before: list[dict] = []
    draft_fallback = None
    for sc in scheds:
        res = json.loads(sc["result_json"])
        db_days = [d for d in res.get("days", []) if d["date"] < target_iso]
        if db_days and db_days[-1]["date"] == prev_day_iso:
            sc_status = (sc["status"] or "draft").strip().lower()
            if sc_status == "published":
                chosen_sched = (sc, res)
                days_before = db_days
                break
            if draft_fallback is None:
                draft_fallback = (sc, res, db_days)

    if not chosen_sched and draft_fallback is not None:
        chosen_sched = (draft_fallback[0], draft_fallback[1])
        days_before = draft_fallback[2]

    if not chosen_sched:
        return {"found": False, "carryover": {}}

    chosen_row, res = chosen_sched
    source_status = (chosen_row["status"] or "draft").strip().lower()
    apply_reduced_prorog = bool(res.get("apply_reduced_hour_on_prorogation", True))
    shift_defs: dict[str, ShiftConfig] = {}
    for sr in cur_shifts_rows:
        try:
            sc_obj = ShiftConfig(**_parse_shift_row(sr))
            shift_defs[sc_obj.name] = sc_obj
        except Exception:
            pass
    for snap in res.get("shifts_snapshot") or []:
        try:
            sc_obj = ShiftConfig(
                name=snap["name"],
                start_hhmm=snap["start_hhmm"],
                end_hhmm=snap["end_hhmm"],
                break_minutes=int(snap.get("break_minutes", 60)),
                min_staff=int(snap.get("min_staff", 2)),
                desired_staff=int(snap["desired_staff"]) if snap.get("desired_staff") is not None else None,
                min_staff_by_weekday=snap.get("min_staff_by_weekday") or {},
                desired_staff_by_weekday=snap.get("desired_staff_by_weekday") or {},
                regime=str(snap.get("regime") or "5x2"),
                intrajornada_mode=str(snap.get("intrajornada_mode") or "granted"),
                role_tag=str(snap.get("role_tag") or ""),
            )
            shift_defs[sc_obj.name] = sc_obj
        except Exception:
            pass

    shift_units_map: dict[str, int] = {}
    for s_name, sc_obj in shift_defs.items():
        try:
            shift_units_map[s_name] = int(
                compute_shift_metrics(
                    sc_obj.start_min,
                    sc_obj.end_min,
                    sc_obj.break_minutes,
                    regime=sc_obj.regime,
                    intrajornada_mode=sc_obj.intrajornada_mode,
                    apply_reduced_hour_on_prorogation=apply_reduced_prorog,
                )["units"]
            )
        except Exception:
            pass

    summary_list = res.get("employee_summary", [])
    cpf_to_old_id = {s["cpf"]: s["id"] for s in summary_list if s.get("cpf")}
    reg_to_old_id = {s["registration_code"]: s["id"] for s in summary_list if s.get("registration_code")}
    name_to_old_id = {s["name"]: s["id"] for s in summary_list}
    sundays_before = [d for d in days_before if d.get("is_sunday")]

    target_iso_cal = target_start_date.isocalendar()
    target_iso_week_key = (target_iso_cal.year, target_iso_cal.week)
    same_iso_week_days = (
        [
            d for d in days_before
            if date.fromisoformat(d["date"]).isocalendar()[:2] == target_iso_week_key
        ]
        if target_start_date.weekday() != 0
        else []
    )
    days_by_iso = {d["date"]: d for d in days_before}
    prev_6_isos = [(target_start_date - timedelta(days=offset)).isoformat() for offset in range(6, 0, -1)]

    carryover = {}
    for emp in emps:
        emp_id = emp["id"]
        emp_cpf = (emp["cpf"] or "").strip()
        emp_reg = (emp["registration_code"] or "").strip()
        # Prioriza chave forte de integração (CPF -> Matrícula -> ID interno -> Nome)
        lookup_id = None
        if emp_cpf and emp_cpf in cpf_to_old_id:
            lookup_id = cpf_to_old_id[emp_cpf]
        elif emp_reg and emp_reg in reg_to_old_id:
            lookup_id = reg_to_old_id[emp_reg]
        elif days_before and emp_id in days_before[0].get("assignments", {}):
            lookup_id = emp_id
        else:
            lookup_id = name_to_old_id.get(emp["name"], emp_id)

        consec = 0
        for d in reversed(days_before):
            val = d.get("assignments", {}).get(lookup_id, "FOLGA")
            if val not in NON_WORK_LABELS:
                consec += 1
            else:
                break
        consec = min(6, consec)

        streak = 0
        if sundays_before:
            s1_val = sundays_before[-1].get("assignments", {}).get(lookup_id, "FOLGA")
            if s1_val not in NON_WORK_LABELS:
                streak = 1
                if len(sundays_before) >= 2:
                    s2_val = sundays_before[-2].get("assignments", {}).get(lookup_id, "FOLGA")
                    if s2_val not in NON_WORK_LABELS:
                        streak = 2

        # Carryover preciso (inspeciona os últimos 3 dias para capturar interjornada 11h, Súmula 110 e plantão noturno 12x36)
        prev_worked_last_day = False
        prev_last_shift_name = ""
        prev_last_shift_end_offset_min: Optional[int] = None
        prev_last_work_days_ago = 0
        tail_days = days_before[-3:]
        for rev_idx, d in enumerate(reversed(tail_days)):
            val = d.get("assignments", {}).get(lookup_id, "FOLGA")
            if val not in NON_WORK_LABELS:
                days_ago = rev_idx + 1  # 1 = prev_day_iso (day -1), 2 = day -2, 3 = day -3
                prev_last_work_days_ago = days_ago
                prev_worked_last_day = (days_ago == 1)
                prev_last_shift_name = val
                sh_obj = shift_defs.get(val)
                if sh_obj is not None:
                    prev_last_shift_end_offset_min = -1440 * days_ago + sh_obj.end_min
                break

        prev_iso_week_days_worked = 0
        prev_iso_week_units_worked = 0
        for wd in same_iso_week_days:
            w_val = wd.get("assignments", {}).get(lookup_id, "FOLGA")
            if w_val not in NON_WORK_LABELS:
                prev_iso_week_days_worked += 1
                prev_iso_week_units_worked += shift_units_map.get(w_val, 0)

        prev_6_days_worked = [
            (days_by_iso.get(iso, {}).get("assignments", {}).get(lookup_id, "FOLGA") not in NON_WORK_LABELS)
            for iso in prev_6_isos
        ]

        carryover[emp_id] = {
            "prev_consecutive_days": consec,
            "prev_sundays_streak": streak,
            "prev_worked_last_day": prev_worked_last_day,
            "prev_last_shift_name": prev_last_shift_name,
            "prev_last_shift_end_offset_min": prev_last_shift_end_offset_min,
            "prev_last_work_days_ago": prev_last_work_days_ago,
            "prev_iso_week_days_worked": prev_iso_week_days_worked,
            "prev_iso_week_units_worked": prev_iso_week_units_worked,
            "prev_6_days_worked": prev_6_days_worked,
        }

    return {
        "found": True,
        "source_schedule_id": chosen_row["id"],
        "source_status": source_status,
        "source_end_date": prev_day_iso,
        "carryover": carryover,
    }


class LoginPayload(BaseModel):
    username: str
    password: str


class ChangePasswordPayload(BaseModel):
    current_password: str
    new_password: str = Field(..., min_length=MIN_PASSWORD_LENGTH, max_length=128)


class AdminResetPasswordPayload(BaseModel):
    new_password: str = Field(..., min_length=MIN_PASSWORD_LENGTH, max_length=128)


class StationPayload(BaseModel):
    name: str = Field(..., min_length=2)
    code: str = ""
    unit_type: Optional[str] = Field(None, pattern="^(posto_pista|conveniencia|comercio)$")
    parent_station_id: Optional[int] = Field(None, ge=1)


class StationHolidaysPayload(BaseModel):
    holidays: list[Union[HolidayPayload, date]]
    closed_dates: Optional[list[date]] = None
    default_start_date: Optional[date] = None
    default_num_days: Optional[int] = Field(None, ge=30, le=90)


class UserCreatePayload(BaseModel):
    username: str = Field(..., min_length=3, max_length=60)
    email: str = Field("", max_length=160)
    password: str = Field(..., min_length=MIN_PASSWORD_LENGTH, max_length=128)
    role: str = Field(..., pattern="^(admin|gerente|usuario)$")
    station_id: Optional[int] = None
    station_ids: Optional[list[int]] = None


class SignupPayload(BaseModel):
    organization_name: str = Field(..., min_length=2, max_length=120)
    station_name: str = Field(..., min_length=2, max_length=120)
    station_code: str = Field("", max_length=20)
    username: str = Field(..., min_length=3, max_length=60)
    email: str = Field(..., min_length=5, max_length=160)
    password: str = Field(..., min_length=MIN_PASSWORD_LENGTH, max_length=128)
    promo_code: str = Field("", max_length=40)
    invite_code: str = Field("", max_length=40)
    accepted_terms: bool = False
    terms_version: Optional[str] = None
    turnstile_token: str = Field("", max_length=4096)


class VerifyEmailPayload(BaseModel):
    token: str = Field(..., min_length=16, max_length=256)


class AsaasSubscribePayload(BaseModel):
    plan: str = Field(..., pattern="^(posto_unico|rede)$")
    cycle: str = Field("monthly", pattern="^(monthly|yearly)$")
    billing_type: str = Field("PIX", pattern="^(PIX|BOLETO|CREDIT_CARD|UNDEFINED)$")
    cpf_cnpj: str = Field("", max_length=20)
    payer_name: str = Field("", max_length=120)
    payer_email: str = Field("", max_length=160)
    phone: str = Field("", max_length=25)


class SuperadminComplimentaryPayload(BaseModel):
    active: bool = True
    complimentary_until: Optional[str] = None
    complimentary_days: Optional[int] = Field(None, ge=1, le=730)
    reason: str = Field("", max_length=400)
    plan: Optional[str] = Field(None, pattern="^(posto_unico|rede|corporativo)$")
    max_stations: Optional[int] = Field(None, ge=1, le=10000)


class BetaCouponCreatePayload(BaseModel):
    prefix: str = Field("BETA", max_length=12)
    code: Optional[str] = Field(None, max_length=40)
    description: str = Field("", max_length=250)
    plan: str = Field("posto_unico", pattern="^(posto_unico|rede|corporativo)$")
    max_stations: Optional[int] = Field(None, ge=1, le=500)
    max_uses: int = Field(1, ge=1, le=10000)
    valid_until: Optional[str] = None
    redeem_days: Optional[int] = Field(None, ge=1, le=365)
    complimentary_days: int = Field(..., ge=1, le=730)
    active: bool = True

    @model_validator(mode="after")
    def _require_redeem_deadline(self):
        has_date = bool((self.valid_until or "").strip())
        has_days = self.redeem_days is not None
        if not has_date and not has_days:
            raise ValueError(
                "Informe valid_until (YYYY-MM-DD) ou redeem_days (dias para resgate). Cupons perpétuos não são permitidos."
            )
        return self


class BetaCouponUpdatePayload(BaseModel):
    description: Optional[str] = Field(None, max_length=250)
    plan: Optional[str] = Field(None, pattern="^(posto_unico|rede|corporativo)$")
    max_stations: Optional[int] = Field(None, ge=1, le=500)
    max_uses: Optional[int] = Field(None, ge=1, le=10000)
    valid_until: Optional[str] = None
    complimentary_days: Optional[int] = Field(None, ge=1, le=730)
    active: Optional[bool] = None


class LegalAcceptPayload(BaseModel):
    accepted: bool = True
    terms_version: Optional[str] = None


class ForgotPasswordPayload(BaseModel):
    identifier: str = Field(..., min_length=3, max_length=160)


class ResetPasswordPayload(BaseModel):
    token: str = Field(..., min_length=16, max_length=256)
    new_password: str = Field(..., min_length=MIN_PASSWORD_LENGTH, max_length=128)


class SuperadminSettingsPayload(BaseModel):
    default_trial_days: Optional[int] = Field(None, ge=1, le=365)
    public_signup_enabled: Optional[bool] = None
    active_terms_version: Optional[str] = Field(None, min_length=2, max_length=40)
    default_max_stations_trial: Optional[int] = Field(None, ge=1, le=100)
    support_email: Optional[str] = Field(None, max_length=160)
    signup_org_limit: Optional[int] = Field(None, ge=0, le=1_000_000)


class WaitlistLeadPayload(BaseModel):
    name: str = Field(..., min_length=2, max_length=120)
    station_name: str = Field(..., min_length=2, max_length=120)
    email: str = Field(..., min_length=5, max_length=160)
    whatsapp: str = Field("", max_length=40)
    source: str = Field("signup_limit", max_length=60)
    turnstile_token: str = Field("", max_length=4096)


class WaitlistLeadUpdatePayload(BaseModel):
    status: Optional[str] = Field(None, pattern="^(pending|contacted|invited|archived)$")
    notes: Optional[str] = Field(None, max_length=1000)


class SupportRequestCreatePayload(BaseModel):
    category: str = Field("duvida", pattern="^(setup|escala|cobranca|bug|duvida)$")
    subject: str = Field(..., min_length=3, max_length=160)
    message: str = Field(..., min_length=5, max_length=4000)
    requester_phone: str = Field("", max_length=40)
    station_id: Optional[int] = None
    context_view: str = Field("", max_length=60)


class SuperadminSupportRequestCreatePayload(BaseModel):
    requester_name: str = Field(..., min_length=2, max_length=120)
    requester_email: str = Field("", max_length=160)
    requester_phone: str = Field("", max_length=40)
    organization_id: Optional[int] = None
    station_id: Optional[int] = None
    category: str = Field("duvida", pattern="^(setup|escala|cobranca|bug|duvida)$")
    subject: str = Field(..., min_length=3, max_length=160)
    message: str = Field(..., min_length=3, max_length=4000)
    context_view: str = Field("externo", max_length=60)
    status: str = Field("open", pattern="^(open|in_progress|resolved)$")
    priority: str = Field("normal", pattern="^(normal|high)$")
    admin_notes: str = Field("", max_length=2000)


class SuperadminSupportRequestUpdatePayload(BaseModel):
    status: Optional[str] = Field(None, pattern="^(open|in_progress|resolved)$")
    priority: Optional[str] = Field(None, pattern="^(normal|high)$")
    admin_notes: Optional[str] = Field(None, max_length=2000)


class BetaFeedbackCreatePayload(BaseModel):
    rating: int = Field(..., ge=1, le=5)
    would_subscribe: str = Field("talvez", pattern="^(sim|talvez|nao)$")
    best_part: str = Field("", max_length=2000)
    improvement_or_blocker: str = Field("", max_length=2000)
    trigger_context: str = Field("manual", pattern="^(first_publish|trial_ending|trial_expired|manual|email_link)$")
    station_id: Optional[int] = None


class SuperadminBetaFeedbackUpdatePayload(BaseModel):
    admin_notes: str = Field("", max_length=2000)


class PromoCampaignCreatePayload(BaseModel):
    code: str = Field(..., min_length=2, max_length=40)
    description: str = Field("", max_length=250)
    extra_trial_days: int = Field(0, ge=0, le=365)
    grant_plan: str = Field("", max_length=40)
    grant_max_stations: Optional[int] = Field(None, ge=1, le=500)
    discount_percent: int = Field(0, ge=0, le=100)
    max_uses: Optional[int] = Field(None, ge=1, le=1000000)
    valid_until: Optional[str] = None
    active: bool = True


class PromoCampaignUpdatePayload(BaseModel):
    description: Optional[str] = Field(None, max_length=250)
    extra_trial_days: Optional[int] = Field(None, ge=0, le=365)
    grant_plan: Optional[str] = Field(None, max_length=40)
    grant_max_stations: Optional[int] = Field(None, ge=1, le=500)
    discount_percent: Optional[int] = Field(None, ge=0, le=100)
    max_uses: Optional[int] = Field(None, ge=1, le=1000000)
    valid_until: Optional[str] = None
    active: Optional[bool] = None


class SuperadminOrgUpdatePayload(BaseModel):
    name: Optional[str] = Field(None, min_length=2, max_length=120)
    plan: Optional[str] = Field(None, min_length=2, max_length=40)
    status: Optional[str] = Field(None, pattern="^(trial|active|past_due|suspended)$")
    max_stations: Optional[int] = Field(None, ge=1, le=10000)
    trial_ends_at: Optional[str] = None
    extend_trial_days: Optional[int] = Field(None, ge=1, le=365)
    billing_customer_id: Optional[str] = Field(None, max_length=120)


class SuspendOrgPayload(BaseModel):
    reason: str = Field(..., min_length=3, max_length=400)


class ReactivateOrgPayload(BaseModel):
    status: Optional[str] = Field(None, pattern="^(trial|active)$")
    extend_trial_days: Optional[int] = Field(None, ge=1, le=365)


class SuperadminResetBillingPayload(BaseModel):
    reset_complimentary: bool = True
    renew_trial: Optional[bool] = None


class SuperadminDeleteOrgPayload(BaseModel):
    confirm_name: str = Field("", max_length=200)


class UserStationsUpdatePayload(BaseModel):
    station_ids: list[int] = []


class ShiftPayload(BaseModel):
    name: str
    start_hhmm: str
    end_hhmm: str
    break_minutes: int = Field(60, ge=0, le=240)
    min_staff: int = Field(2, ge=0, le=50)
    desired_staff: Optional[int] = Field(None, ge=0, le=50)
    min_staff_by_weekday: dict[str, int] = Field(default_factory=dict)
    desired_staff_by_weekday: dict[str, int] = Field(default_factory=dict)
    regime: str = Field("5x2", pattern="^(5x2|12x36)$")
    intrajornada_mode: str = Field("granted", pattern="^(granted|indemnified)$")
    role_tag: str = Field("", max_length=60)

    @model_validator(mode="after")
    def _validate_staffing_bounds(self):
        self.role_tag = normalize_role_label(self.role_tag)
        self.min_staff_by_weekday = normalize_weekday_staff_map(
            self.min_staff_by_weekday, f"mínimo por dia do turno '{self.name}'"
        )
        self.desired_staff_by_weekday = normalize_weekday_staff_map(
            self.desired_staff_by_weekday, f"desejado por dia do turno '{self.name}'"
        )
        if self.desired_staff is not None and self.desired_staff < self.min_staff:
            raise ValueError(
                f"Turno '{self.name}': desejado ({self.desired_staff}) não pode ser menor que o mínimo ({self.min_staff})."
            )
        for wd_key, des_val in self.desired_staff_by_weekday.items():
            eff_min = self.min_staff_by_weekday.get(wd_key, self.min_staff)
            if des_val < eff_min:
                raise ValueError(
                    f"Turno '{self.name}' ({WEEKDAY_LABELS_PT[wd_key]}): desejado ({des_val}) não pode ser menor que o mínimo ({eff_min})."
                )
        has_active_day = False
        for wd_key in ("seg", "ter", "qua", "qui", "sex", "sab", "dom"):
            eff_min = self.min_staff_by_weekday.get(wd_key, self.min_staff)
            if wd_key in self.desired_staff_by_weekday:
                eff_des = max(eff_min, self.desired_staff_by_weekday[wd_key])
            elif wd_key in self.min_staff_by_weekday and eff_min == 0:
                eff_des = 0
            elif self.desired_staff is not None:
                eff_des = max(eff_min, self.desired_staff)
            else:
                eff_des = eff_min
            if eff_des >= 1:
                has_active_day = True
                break
        if not has_active_day:
            raise ValueError(
                f"Turno '{self.name}' deve exigir no mínimo 1 frentista em ao menos um dia da semana."
            )
        return self


class EmployeePayload(BaseModel):
    id: str
    name: str
    gender: str = Field(..., pattern="^[MFmf]$")
    fixed_shift: Optional[str] = None
    work_regime: str = Field("5x2", pattern="^(5x2|12x36)$")
    prev_sundays_streak: int = Field(0, ge=0, le=2)
    prev_consecutive_days: int = Field(0, ge=0, le=6)
    prev_last_shift_end_offset_min: Optional[int] = Field(None, ge=-4320, le=1440)
    prev_iso_week_days_worked: int = Field(0, ge=0, le=6)
    prev_iso_week_units_worked: int = Field(0, ge=0, le=50000)
    absences: list[AbsencePayload] = []
    registration_code: str = Field("", max_length=40)
    cpf: str = Field("", max_length=20)
    primary_role: str = Field("", max_length=60)
    allowed_roles: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _normalize_roles(self):
        self.primary_role = normalize_role_label(self.primary_role)
        self.allowed_roles = normalize_allowed_roles(self.allowed_roles)
        return self


class StationIntegrationsPayload(BaseModel):
    billing_status: str = Field("trial", pattern="^(trial|active|past_due|suspended)$")
    webhook_url: str = Field("", max_length=500)
    emails: list[str] = []
    auto_send: bool = False
    rotate_api_token: bool = False
    rotate_webhook_secret: bool = False


class StationConfigPayload(BaseModel):
    shifts: list[ShiftPayload]
    employees: list[EmployeePayload]


class StationCreatePayload(StationPayload):
    shifts: Optional[list[ShiftPayload]] = None


class ManualDayAssignmentsPayload(BaseModel):
    date: str
    assignments: dict[str, str]


class ManualScheduleUpdatePayload(BaseModel):
    days: list[ManualDayAssignmentsPayload]


class StationAbsenceCreatePayload(BaseModel):
    employee_id: str
    start: date
    end: date
    type: str = Field("ferias", pattern="^(ferias|atestado|folga)$")
    note: str = ""
    apply_to_schedules: bool = False


class StationAbsenceDeletePayload(BaseModel):
    employee_id: str
    start: date
    end: date
    type: str = Field(..., pattern="^(ferias|atestado|folga)$")


class GenerateRequest(BaseModel):
    start_date: date
    num_days: int = Field(35, ge=30, le=90)
    holidays: list[Union[HolidayPayload, date]] = []
    closed_dates: Optional[list[date]] = None
    shifts: list[ShiftPayload]
    employees: list[EmployeePayload]
    ignore_fixed_shift: bool = False
    prevent_24h_window_overtime: bool = True
    allow_30min_break_cct: bool = False
    allow_8h24_transition: bool = True
    allow_8h_revezamento_cct: bool = False
    compensate_holidays_in_scale: bool = False
    prefer_lunch_backup: bool = True
    regime_12x36_legal_basis: str = Field("acordo_individual", pattern="^(acordo_individual|cct|act)$")
    max_12x36_shift_minutes: int = Field(DEFAULT_MAX_12X36_SHIFT_MIN, ge=MIN_MAX_12X36_SHIFT_MIN, le=DEFAULT_MAX_12X36_SHIFT_MIN)
    pay_holidays_100_in_12x36_cct: bool = False
    apply_reduced_hour_on_prorogation: bool = True
    save_to_history: bool = True
    carryover_source: Optional[str] = Field(None, pattern="^(internal_schedule|external_manual|none)$")
    carryover_source_schedule_id: Optional[int] = None
    carryover_source_status: Optional[str] = None
    carryover_source_end_date: Optional[str] = None


def _build_app_url(request: Request) -> str:
    base_url = (os.environ.get("APP_BASE_URL") or str(request.base_url)).rstrip("/")
    if base_url.endswith("/app"):
        return base_url
    return f"{base_url}/app"


def _build_verify_email_url(request: Request, raw_token: str) -> str:
    base_url = (os.environ.get("APP_BASE_URL") or str(request.base_url)).rstrip("/")
    if base_url.endswith("/app"):
        base_url = base_url[:-4]
    return f"{base_url}/api/verify-email?token={urllib.parse.quote(raw_token, safe='')}"


@app.get("/")
def landing_page():
    return FileResponse("static/landing.html")


@app.get("/app")
@app.get("/app/", include_in_schema=False)
def spa_app():
    return FileResponse("static/index.html")


@app.get("/reset-password")
def reset_password_redirect(token: Optional[str] = None):
    raw_token = (token or "").strip()
    if raw_token:
        encoded = urllib.parse.quote(raw_token, safe="")
        return RedirectResponse(url=f"/app#reset-token={encoded}", status_code=302)
    return RedirectResponse(url="/app#reset", status_code=302)


@app.get("/health")
@app.head("/health", include_in_schema=False)
def health_check(request: Request):
    try:
        db_ok = bool(check_db_connection())
    except Exception:
        db_ok = False
    status_code = 200 if db_ok else 503
    if request.method == "HEAD":
        return Response(status_code=status_code, media_type="application/json")
    payload = (
        {"status": "ok", "database": "ok"}
        if db_ok
        else {"status": "error", "database": "unavailable"}
    )
    return JSONResponse(content=payload, status_code=status_code)


def _normalize_email(raw: str, required: bool = False) -> str:
    em = (raw or "").strip().lower()
    if not em:
        if required:
            raise HTTPException(status_code=400, detail="Informe um e-mail válido.")
        return ""
    if not _EMAIL_RE.match(em):
        raise HTTPException(status_code=400, detail=f"E-mail inválido: '{raw}'.")
    return em


def _normalize_whatsapp(raw: str) -> str:
    cleaned = re.sub(r"\s+", " ", (raw or "").strip())
    if not cleaned:
        return ""
    digits = re.sub(r"\D+", "", cleaned)
    if len(digits) < 8 or len(digits) > 15:
        raise HTTPException(
            status_code=400,
            detail="Informe um número de WhatsApp válido (com DDD) ou deixe o campo em branco.",
        )
    return cleaned[:40]


def _format_waitlist_lead(row) -> dict:
    d = dict(row)
    return {
        "id": int(d["id"]),
        "name": d.get("name") or "",
        "station_name": d.get("station_name") or "",
        "email": d.get("email") or "",
        "whatsapp": d.get("whatsapp") or "",
        "notes": d.get("notes") or "",
        "status": d.get("status") or "pending",
        "source": d.get("source") or "signup_limit",
        "created_at": d.get("created_at") or "",
        "updated_at": d.get("updated_at") or "",
    }


def _dispatch_waitlist_emails(
    *,
    support_email: str,
    name: str,
    station_name: str,
    lead_email: str,
    whatsapp: str,
    source: str,
    is_update: bool,
) -> dict:
    admin_res: dict = {"sent": False, "provider": "none", "error": None}
    lead_res: dict = {"sent": False, "provider": "none", "error": None}
    if support_email:
        try:
            admin_res = send_waitlist_admin_notification_email(
                to_email=support_email,
                name=name,
                station_name=station_name,
                lead_email=lead_email,
                whatsapp=whatsapp,
                source=source,
                is_update=is_update,
            )
        except Exception as exc:
            admin_res = {"sent": False, "provider": "error", "error": str(exc)}
    try:
        lead_res = send_waitlist_confirmation_email(
            to_email=lead_email,
            name=name,
            station_name=station_name,
            support_email=support_email or "suporte@escalalegal.com.br",
        )
    except Exception as exc:
        lead_res = {"sent": False, "provider": "error", "error": str(exc)}
    return {"admin": admin_res, "lead": lead_res}


def _format_support_request(row, *, include_admin_fields: bool = False) -> dict:
    d = dict(row)
    out = {
        "id": int(d["id"]),
        "organization_id": int(d["organization_id"]) if d.get("organization_id") is not None else None,
        "station_id": int(d["station_id"]) if d.get("station_id") is not None else None,
        "user_id": int(d["user_id"]) if d.get("user_id") is not None else None,
        "organization_name": d.get("organization_name") or "",
        "station_name": d.get("station_name") or "",
        "requester_name": d.get("requester_name") or "",
        "requester_email": d.get("requester_email") or "",
        "requester_phone": d.get("requester_phone") or "",
        "category": d.get("category") or "duvida",
        "subject": d.get("subject") or "",
        "message": d.get("message") or "",
        "context_view": d.get("context_view") or "",
        "status": d.get("status") or "open",
        "priority": d.get("priority") or "normal",
        "created_at": d.get("created_at") or "",
        "updated_at": d.get("updated_at") or "",
        "resolved_at": d.get("resolved_at"),
    }
    if include_admin_fields:
        out["admin_notes"] = d.get("admin_notes") or ""
    return out


def _dispatch_support_email(
    *,
    support_email: str,
    request_id: int,
    requester_name: str,
    requester_email: str,
    requester_phone: str,
    organization_name: str,
    station_name: str,
    category: str,
    subject_line: str,
    message: str,
    context_view: str,
) -> dict:
    if not support_email:
        return {"sent": False, "provider": "none", "error": "Sem destinatário de suporte."}
    try:
        return send_support_request_notification_email(
            to_email=support_email,
            request_id=request_id,
            requester_name=requester_name,
            requester_email=requester_email,
            requester_phone=requester_phone,
            organization_name=organization_name,
            station_name=station_name,
            category=category,
            subject_line=subject_line,
            message=message,
            context_view=context_view,
        )
    except Exception as exc:
        return {"sent": False, "provider": "error", "error": str(exc)}


def _format_beta_feedback(row, *, include_admin_fields: bool = False) -> dict:
    d = dict(row)
    out = {
        "id": int(d["id"]),
        "organization_id": int(d["organization_id"]) if d.get("organization_id") is not None else None,
        "station_id": int(d["station_id"]) if d.get("station_id") is not None else None,
        "user_id": int(d["user_id"]) if d.get("user_id") is not None else None,
        "organization_name": d.get("organization_name") or "",
        "station_name": d.get("station_name") or "",
        "respondent_name": d.get("respondent_name") or "",
        "respondent_email": d.get("respondent_email") or "",
        "rating": int(d["rating"]),
        "would_subscribe": d.get("would_subscribe") or "talvez",
        "best_part": d.get("best_part") or "",
        "improvement_or_blocker": d.get("improvement_or_blocker") or "",
        "trigger_context": d.get("trigger_context") or "manual",
        "created_at": d.get("created_at") or "",
    }
    if include_admin_fields:
        out["admin_notes"] = d.get("admin_notes") or ""
    return out


def _dispatch_beta_feedback_email(
    *,
    support_email: str,
    feedback_id: int,
    organization_name: str,
    station_name: str,
    respondent_name: str,
    respondent_email: str,
    rating: int,
    would_subscribe: str,
    best_part: str,
    improvement_or_blocker: str,
    trigger_context: str,
) -> dict:
    if not support_email:
        return {"sent": False, "provider": "none", "error": "Sem destinatário de suporte."}
    try:
        return send_beta_feedback_notification_email(
            to_email=support_email,
            feedback_id=feedback_id,
            organization_name=organization_name,
            station_name=station_name,
            respondent_name=respondent_name,
            respondent_email=respondent_email,
            rating=rating,
            would_subscribe=would_subscribe,
            best_part=best_part,
            improvement_or_blocker=improvement_or_blocker,
            trigger_context=trigger_context,
        )
    except Exception as exc:
        return {"sent": False, "provider": "error", "error": str(exc)}


def _is_campaign_expired(valid_until: Optional[str]) -> bool:
    if not valid_until:
        return False
    raw = str(valid_until).strip()
    if not raw:
        return False
    try:
        if len(raw) == 10:
            end_dt = datetime.fromisoformat(f"{raw}T23:59:59+00:00")
        else:
            end_dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
            if end_dt.tzinfo is None:
                end_dt = end_dt.replace(tzinfo=timezone.utc)
        return datetime.now(timezone.utc) > end_dt
    except Exception:
        return False


def _generate_beta_coupon_code(conn, prefix: str = "BETA") -> str:
    clean_prefix = re.sub(r"[^A-Z0-9]+", "", (prefix or "BETA").strip().upper())[:12] or "BETA"
    for _ in range(30):
        part1 = "".join(secrets.choice(_BETA_COUPON_ALPHABET) for _ in range(4))
        part2 = "".join(secrets.choice(_BETA_COUPON_ALPHABET) for _ in range(4))
        candidate = f"{clean_prefix}-{part1}-{part2}"
        exists = conn.execute("SELECT id FROM beta_coupons WHERE UPPER(code) = ?", (candidate,)).fetchone()
        if not exists:
            return candidate
    raise HTTPException(status_code=500, detail="Não foi possível gerar um código único de cupom beta.")


def _validate_beta_coupon(conn, raw_code: str) -> Optional[dict]:
    code = (raw_code or "").strip().upper()
    if not code:
        return None
    row = conn.execute("SELECT * FROM beta_coupons WHERE UPPER(code) = ?", (code,)).fetchone()
    if not row:
        return None
    if not bool(row["active"]):
        raise HTTPException(status_code=400, detail=f"Convite Beta '{code}' está inativo.")
    if not (row["valid_until"] or "").strip() or _is_campaign_expired(row["valid_until"]):
        raise HTTPException(status_code=400, detail=f"Convite Beta '{code}' está expirado para resgate.")
    if int(row["complimentary_days"] or 0) <= 0:
        raise HTTPException(status_code=400, detail=f"Convite Beta '{code}' possui duração inválida.")
    if row["max_uses"] is not None and int(row["used_count"] or 0) >= int(row["max_uses"]):
        raise HTTPException(status_code=400, detail=f"Convite Beta '{code}' já atingiu o limite máximo de usos.")
    return dict(row)


def _format_beta_coupon_row(r) -> dict:
    d = dict(r)
    d["active"] = bool(d.get("active"))
    d["max_stations"] = int(d.get("max_stations") or 1)
    d["max_uses"] = int(d.get("max_uses") or 1)
    d["used_count"] = int(d.get("used_count") or 0)
    d["complimentary_days"] = int(d.get("complimentary_days") or 0)
    d["expired"] = _is_campaign_expired(d.get("valid_until"))
    d["exhausted"] = d["used_count"] >= d["max_uses"]
    base_url = (os.environ.get("APP_BASE_URL") or "").strip().rstrip("/")
    invite_path = f"/app?convite={urllib.parse.quote(d['code'], safe='')}"
    d["invite_path"] = invite_path
    d["invite_url"] = f"{base_url}{invite_path}" if base_url else invite_path
    return d


def _validate_promo_campaign(conn, raw_code: str) -> dict:
    code = (raw_code or "").strip().upper()
    if not code:
        raise HTTPException(status_code=400, detail="Informe um código promocional.")
    row = conn.execute("SELECT * FROM promo_campaigns WHERE UPPER(code) = ?", (code,)).fetchone()
    if not row:
        raise HTTPException(status_code=400, detail=f"Cupom promocional '{code}' não encontrado.")
    if not bool(row["active"]):
        raise HTTPException(status_code=400, detail=f"Cupom promocional '{code}' está inativo.")
    if _is_campaign_expired(row["valid_until"]):
        raise HTTPException(status_code=400, detail=f"Cupom promocional '{code}' está expirado.")
    if row["max_uses"] is not None and int(row["uses_count"] or 0) >= int(row["max_uses"]):
        raise HTTPException(status_code=400, detail=f"Cupom promocional '{code}' atingiu o limite máximo de usos.")
    return dict(row)


def _hash_reset_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _set_session_cookie(request: Request, response: Response, user_id: int) -> None:
    token = _sign_token({"uid": user_id, "exp": time.time() + 86400 * 7})
    is_https = request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https"
    response.set_cookie(COOKIE_NAME, token, httponly=True, samesite="lax", secure=is_https, max_age=86400 * 7)


@app.post("/api/login")
def login(payload: LoginPayload, request: Request, response: Response):
    ip = _get_client_ip(request)
    uname = payload.username.strip()
    ip_key = f"ip:{ip}"
    user_key = f"u:{ip}:{uname}"
    _check_rate_limit(ip_key, MAX_IP_ATTEMPTS)
    _check_rate_limit(user_key, MAX_LOGIN_ATTEMPTS)

    with get_conn() as conn:
        user = conn.execute(
            "SELECT id, username, email, password_hash, role, organization_id, station_id, must_change_password, email_verified, last_login_at FROM users WHERE username = ?",
            (uname,),
        ).fetchone()
        if not user and "@" in uname:
            user = conn.execute(
                "SELECT id, username, email, password_hash, role, organization_id, station_id, must_change_password, email_verified, last_login_at FROM users WHERE LOWER(email) = ? AND email != ''",
                (uname.lower(),),
            ).fetchone()
        account_key = f"acct:{user['id']}" if user else f"acct:name:{uname.lower()}"
        _check_account_login_lock(account_key)
        if not user or not verify_password(payload.password, user["password_hash"]):
            _record_failure(ip_key)
            _record_failure(user_key)
            _record_failure(account_key, window=ACCOUNT_LOCK_WINDOW_SEC)
            raise HTTPException(status_code=401, detail="Usuário ou senha inválidos.")

        ctx = _build_user_context(conn, user)

    _assert_org_not_suspended(ctx)
    now_iso = datetime.now(timezone.utc).isoformat()
    with get_conn() as conn:
        conn.execute("UPDATE users SET last_login_at = ? WHERE id = ?", (now_iso, user["id"]))
    ctx["last_login_at"] = now_iso
    _login_failures.pop(user_key, None)
    _set_session_cookie(request, response, user["id"])
    return ctx


@app.post("/api/logout")
def logout(response: Response):
    response.delete_cookie(COOKIE_NAME)
    return {"ok": True}


@app.get("/api/me")
def me(user: dict = Depends(get_current_user)):
    return user


@app.post("/api/change-password")
def change_password(payload: ChangePasswordPayload, user: dict = Depends(get_current_user)):
    with get_conn() as conn:
        row = conn.execute("SELECT password_hash FROM users WHERE id = ?", (user["id"],)).fetchone()
        if not verify_password(payload.current_password, row["password_hash"]):
            raise HTTPException(status_code=400, detail="Senha atual incorreta.")
        conn.execute(
            "UPDATE users SET password_hash = ?, must_change_password = 0 WHERE id = ?",
            (hash_password(payload.new_password), user["id"]),
        )
    return {"ok": True}


@app.get("/api/public/signup-config")
def get_public_signup_config():
    with get_conn() as conn:
        settings = _get_parsed_app_settings(conn)
    public_enabled = bool(settings["public_signup_enabled"])
    limit_reached = bool(settings["signup_limit_reached"])
    turnstile_site_key = _get_turnstile_site_key()
    return {
        "public_signup_enabled": public_enabled,
        "public_signup_open": bool(public_enabled and not limit_reached),
        "signup_limit_reached": limit_reached,
        "signup_spots_limited": settings["signup_org_limit"] > 0,
        "beta_invite_allowed": public_enabled,
        "default_trial_days": settings["default_trial_days"],
        "default_max_stations_trial": settings["default_max_stations_trial"],
        "active_terms_version": settings["active_terms_version"],
        "support_email": settings["support_email"],
        "allowed_billing_types": list(get_allowed_billing_types()),
        "legal_terms": get_legal_terms_document(settings["active_terms_version"]),
        "turnstile_site_key": turnstile_site_key,
        "turnstile_enabled": bool(turnstile_site_key and _get_turnstile_secret_key()),
        "email_verification_required": _should_require_email_verification(),
    }


@app.post("/api/public/waitlist")
def public_join_waitlist(payload: WaitlistLeadPayload, request: Request):
    ip = _get_client_ip(request)
    _check_public_rate_limit(
        "waitlist",
        ip,
        MAX_WAITLIST_PER_IP,
        "Muitas solicitações para a fila de espera a partir deste IP. Aguarde alguns minutos.",
    )
    _verify_turnstile_token(payload.turnstile_token, ip)
    name = re.sub(r"\s+", " ", payload.name.strip())
    station_name = re.sub(r"\s+", " ", payload.station_name.strip())
    if len(name) < 2:
        raise HTTPException(status_code=400, detail="Informe seu nome completo (mínimo 2 caracteres).")
    if len(station_name) < 2:
        raise HTTPException(status_code=400, detail="Informe o nome do posto ou rede (mínimo 2 caracteres).")
    email = _normalize_email(payload.email, required=True)
    whatsapp = _normalize_whatsapp(payload.whatsapp)
    source = re.sub(r"\s+", "_", (payload.source or "signup_limit").strip())[:60] or "signup_limit"
    now_iso = datetime.now(timezone.utc).isoformat()

    with get_conn() as conn:
        settings = _get_parsed_app_settings(conn)
        support_email = settings["support_email"]
        existing = conn.execute(
            "SELECT * FROM waitlist_leads WHERE LOWER(email) = ? AND status = 'pending' ORDER BY id DESC LIMIT 1",
            (email,),
        ).fetchone()
        if existing:
            merged_whatsapp = whatsapp if whatsapp else (existing["whatsapp"] or "")
            merged_source = source or (existing["source"] or "signup_limit")
            conn.execute(
                """
                UPDATE waitlist_leads
                SET name = ?, station_name = ?, email = ?, whatsapp = ?, source = ?, updated_at = ?
                WHERE id = ?
                """,
                (name, station_name, email, merged_whatsapp, merged_source, now_iso, existing["id"]),
            )
            row = conn.execute("SELECT * FROM waitlist_leads WHERE id = ?", (existing["id"],)).fetchone()
            is_update = True
        else:
            cur = conn.execute(
                """
                INSERT INTO waitlist_leads (name, station_name, email, whatsapp, notes, status, source, created_at, updated_at)
                VALUES (?, ?, ?, ?, '', 'pending', ?, ?, ?)
                """,
                (name, station_name, email, whatsapp, source, now_iso, now_iso),
            )
            row = conn.execute("SELECT * FROM waitlist_leads WHERE id = ?", (cur.lastrowid,)).fetchone()
            is_update = False

    lead = _format_waitlist_lead(row)
    email_dispatch = _dispatch_waitlist_emails(
        support_email=support_email,
        name=lead["name"],
        station_name=lead["station_name"],
        lead_email=lead["email"],
        whatsapp=lead["whatsapp"],
        source=lead["source"],
        is_update=is_update,
    )
    message = (
        "Você já está na nossa fila de espera! Atualizamos seus dados e entraremos em contato assim que uma nova vaga abrir."
        if is_update
        else "Você está na nossa fila de espera! Recebemos seus dados e entraremos em contato assim que uma nova vaga abrir."
    )
    return {
        "ok": True,
        "updated": is_update,
        "lead": lead,
        "message": message,
        "support_email": support_email,
        "email_dispatch": email_dispatch,
    }


@app.get("/api/public/beta-coupon/{code}")
def preview_beta_coupon_code(code: str):
    with get_conn() as conn:
        coupon = _validate_beta_coupon(conn, code)
    if not coupon:
        raise HTTPException(status_code=404, detail=f"Convite Beta '{code.strip().upper()}' não encontrado.")
    return {
        "valid": True,
        "kind": "beta_coupon",
        "code": coupon["code"],
        "description": coupon.get("description") or "",
        "plan": coupon["plan"],
        "max_stations": int(coupon["max_stations"]),
        "complimentary_days": int(coupon["complimentary_days"]),
        "valid_until": coupon["valid_until"],
        "grant_plan": coupon["plan"],
        "grant_max_stations": int(coupon["max_stations"]),
        "extra_trial_days": 0,
        "total_trial_days": 0,
        "discount_percent": 100,
    }


@app.get("/api/public/promo/{code}")
def preview_promo_code(code: str):
    with get_conn() as conn:
        settings = _get_parsed_app_settings(conn)
        beta = _validate_beta_coupon(conn, code)
        if beta is not None:
            return {
                "valid": True,
                "kind": "beta_coupon",
                "code": beta["code"],
                "description": beta.get("description") or "",
                "plan": beta["plan"],
                "max_stations": int(beta["max_stations"]),
                "complimentary_days": int(beta["complimentary_days"]),
                "valid_until": beta["valid_until"],
                "extra_trial_days": 0,
                "total_trial_days": 0,
                "discount_percent": 100,
                "grant_plan": beta["plan"],
                "grant_max_stations": int(beta["max_stations"]),
            }
        camp = _validate_promo_campaign(conn, code)
    extra_days = int(camp.get("extra_trial_days") or 0)
    total_days = settings["default_trial_days"] + extra_days
    return {
        "valid": True,
        "kind": "promo_campaign",
        "code": camp["code"],
        "description": camp.get("description") or "",
        "extra_trial_days": extra_days,
        "total_trial_days": total_days,
        "discount_percent": int(camp.get("discount_percent") or 0),
        "grant_plan": camp.get("grant_plan") or "",
        "grant_max_stations": camp.get("grant_max_stations"),
    }


@app.post("/api/signup")
def public_signup(payload: SignupPayload, request: Request, response: Response):
    ip = _get_client_ip(request)
    _check_public_rate_limit(
        "signup",
        ip,
        MAX_SIGNUPS_PER_IP,
        "Muitas tentativas de cadastro a partir deste IP. Aguarde alguns minutos.",
    )
    _verify_turnstile_token(payload.turnstile_token, ip)
    if not payload.accepted_terms:
        raise HTTPException(
            status_code=400,
            detail="É obrigatório ler e aceitar o Marco Legal e os Termos de Uso para criar sua conta.",
        )

    org_name = payload.organization_name.strip()
    station_name = payload.station_name.strip()
    station_code = payload.station_code.strip()
    username = payload.username.strip()
    email = _normalize_email(payload.email, required=True)
    canon_email = canonicalize_email(email)
    promo_raw = (payload.invite_code or payload.promo_code or "").strip().upper()
    if len(username) < 3 or " " in username:
        raise HTTPException(status_code=400, detail="Informe um nome de usuário válido (mínimo 3 caracteres, sem espaços).")

    now_dt = datetime.now(timezone.utc)
    now_iso = now_dt.isoformat()
    user_agent = (request.headers.get("user-agent") or "")[:300]
    require_email_verify = _should_require_email_verification()
    initial_email_verified = 0 if require_email_verify else 1
    initial_verified_at = None if require_email_verify else now_iso
    verify_raw_token = ""

    with get_conn() as conn:
        settings = _get_parsed_app_settings(conn)
        if not settings["public_signup_enabled"]:
            raise HTTPException(
                status_code=403,
                detail="Cadastro público temporariamente desabilitado. Entre em contato com o suporte.",
            )

        active_terms = settings["active_terms_version"]
        if payload.terms_version and payload.terms_version.strip() != active_terms:
            raise HTTPException(
                status_code=409,
                detail=f"A versão dos Termos de Uso foi atualizada para {active_terms}. Recarregue e confirme o aceite vigente.",
            )

        promo_applied = None
        beta_coupon_applied = None
        extra_days = 0
        grant_plan = ""
        grant_max_stations = None
        if promo_raw:
            beta_coupon = _validate_beta_coupon(conn, promo_raw)
            if beta_coupon is not None:
                beta_coupon_applied = {
                    "id": beta_coupon["id"],
                    "code": beta_coupon["code"],
                    "description": beta_coupon.get("description") or "",
                    "plan": beta_coupon["plan"],
                    "max_stations": int(beta_coupon["max_stations"]),
                    "complimentary_days": int(beta_coupon["complimentary_days"]),
                    "valid_until": beta_coupon["valid_until"],
                }
            else:
                if settings["signup_limit_reached"]:
                    support_email = settings["support_email"]
                    raise HTTPException(
                        status_code=403,
                        detail=(
                            "As vagas do lote atual para cadastro público foram preenchidas e o código informado não corresponde a um convite beta válido. "
                            f"Para entrar na lista de espera ou solicitar um convite, entre em contato pelo e-mail {support_email}."
                        ),
                    )
                camp = _validate_promo_campaign(conn, promo_raw)
                extra_days = int(camp.get("extra_trial_days") or 0)
                grant_plan = (camp.get("grant_plan") or "").strip()
                grant_max_stations = camp.get("grant_max_stations")
                promo_applied = {
                    "id": camp["id"],
                    "code": camp["code"],
                    "description": camp.get("description") or "",
                    "extra_trial_days": extra_days,
                    "discount_percent": int(camp.get("discount_percent") or 0),
                    "grant_plan": grant_plan,
                    "grant_max_stations": grant_max_stations,
                }
        elif settings["signup_limit_reached"]:
            support_email = settings["support_email"]
            raise HTTPException(
                status_code=403,
                detail=(
                    "As vagas do lote atual para cadastro público foram preenchidas. "
                    f"Para entrar na lista de espera ou solicitar um convite, entre em contato pelo e-mail {support_email}."
                ),
            )

        dup_user = conn.execute(
            """
            SELECT id FROM users
            WHERE LOWER(username) = ?
               OR (email != '' AND LOWER(email) = ?)
               OR (canonical_email != '' AND canonical_email = ?)
            """,
            (username.lower(), email, canon_email),
        ).fetchone()
        if dup_user:
            raise HTTPException(status_code=400, detail="Nome de usuário ou e-mail já está em uso.")

        if beta_coupon_applied:
            comp_days = int(beta_coupon_applied["complimentary_days"])
            complimentary_until_iso = (now_dt + timedelta(days=comp_days)).isoformat()
            comp_reason = f"Convite Beta ({beta_coupon_applied['code']})"
            if beta_coupon_applied["description"]:
                comp_reason = f"{comp_reason} — {beta_coupon_applied['description']}"
            total_trial_days = 0
            trial_ends_at = None
            plan = beta_coupon_applied["plan"]
            org_status = "active"
            station_billing_status = "active"
            max_stations = int(beta_coupon_applied["max_stations"])
            cur_org = conn.execute(
                """
                INSERT INTO organizations (
                    name, plan, status, trial_ends_at, max_stations, promo_code, billing_customer_id,
                    complimentary_active, complimentary_until, complimentary_reason,
                    complimentary_granted_by, complimentary_granted_at, beta_coupon_code,
                    created_at, suspended_reason, suspended_at
                )
                VALUES (?, ?, ?, NULL, ?, ?, '', 1, ?, ?, ?, ?, ?, ?, '', NULL)
                """,
                (
                    org_name,
                    plan,
                    org_status,
                    max_stations,
                    beta_coupon_applied["code"],
                    complimentary_until_iso,
                    comp_reason,
                    f"coupon:{beta_coupon_applied['code']}",
                    now_iso,
                    beta_coupon_applied["code"],
                    now_iso,
                ),
            )
            org_id = cur_org.lastrowid
        else:
            complimentary_until_iso = None
            total_trial_days = settings["default_trial_days"] + extra_days
            trial_ends_at = (now_dt + timedelta(days=total_trial_days)).isoformat()
            plan = grant_plan or "trial"
            org_status = "trial"
            station_billing_status = "trial"
            max_stations = max(settings["default_max_stations_trial"], int(grant_max_stations or 0))
            cur_org = conn.execute(
                """
                INSERT INTO organizations (name, plan, status, trial_ends_at, max_stations, promo_code, billing_customer_id, created_at, suspended_reason, suspended_at)
                VALUES (?, ?, 'trial', ?, ?, ?, '', ?, '', NULL)
                """,
                (org_name, plan, trial_ends_at, max_stations, promo_applied["code"] if promo_applied else "", now_iso),
            )
            org_id = cur_org.lastrowid

        try:
            cur_st = conn.execute(
                """
                INSERT INTO stations (organization_id, name, code, holidays_json, default_start_date, default_num_days, billing_status, created_at)
                VALUES (?, ?, ?, '[]', '2026-12-21', 35, ?, ?)
                """,
                (org_id, station_name, station_code, station_billing_status, now_iso),
            )
        except DB_INTEGRITY_ERRORS:
            # Compatibilidade com bancos SQLite legados que ainda tenham UNIQUE global em stations.name
            fallback_name = f"{station_name} ({org_name})"
            cur_st = conn.execute(
                """
                INSERT INTO stations (organization_id, name, code, holidays_json, default_start_date, default_num_days, billing_status, created_at)
                VALUES (?, ?, ?, '[]', '2026-12-21', 35, ?, ?)
                """,
                (org_id, fallback_name, station_code, station_billing_status, now_iso),
            )
            station_name = fallback_name
        st_id = cur_st.lastrowid

        cur_u = conn.execute(
            """
            INSERT INTO users (
                username, email, canonical_email, password_hash, role, organization_id, station_id,
                must_change_password, email_verified, email_verified_at, created_at
            )
            VALUES (?, ?, ?, ?, 'admin', ?, NULL, 0, ?, ?, ?)
            """,
            (
                username,
                email,
                canon_email,
                hash_password(payload.password),
                org_id,
                initial_email_verified,
                initial_verified_at,
                now_iso,
            ),
        )
        user_id = cur_u.lastrowid
        if require_email_verify:
            verify_raw_token = _create_email_verification_token(conn, user_id)

        conn.execute(
            """
            INSERT INTO legal_acceptances (user_id, organization_id, terms_version, accepted_at, ip_address, user_agent)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (user_id, org_id, active_terms, now_iso, ip, user_agent),
        )

        if beta_coupon_applied:
            cur_upd = conn.execute(
                "UPDATE beta_coupons SET used_count = used_count + 1 WHERE id = ? AND used_count < max_uses",
                (beta_coupon_applied["id"],),
            )
            if cur_upd.rowcount == 0:
                raise HTTPException(
                    status_code=400,
                    detail=f"Convite Beta '{beta_coupon_applied['code']}' já atingiu o limite máximo de usos.",
                )
        elif promo_applied:
            conn.execute(
                "UPDATE promo_campaigns SET uses_count = uses_count + 1 WHERE id = ?",
                (promo_applied["id"],),
            )

        user_row = conn.execute(
            "SELECT id, username, email, role, organization_id, station_id, must_change_password, email_verified FROM users WHERE id = ?",
            (user_id,),
        ).fetchone()
        ctx = _build_user_context(conn, user_row)

    _set_session_cookie(request, response, user_id)
    verify_url = _build_verify_email_url(request, verify_raw_token) if verify_raw_token else ""
    email_result = send_welcome_email(
        to_email=email,
        username=username,
        org_name=org_name,
        trial_days=beta_coupon_applied["complimentary_days"] if beta_coupon_applied else total_trial_days,
        promo_code=beta_coupon_applied["code"] if beta_coupon_applied else (promo_applied["code"] if promo_applied else ""),
        verify_url=verify_url,
    )
    return {
        "ok": True,
        "user": ctx,
        "organization": ctx["organization"],
        "station": {"id": st_id, "name": station_name, "code": station_code, "billing_status": station_billing_status},
        "trial_days": total_trial_days,
        "complimentary_active": bool(beta_coupon_applied),
        "complimentary_until": complimentary_until_iso,
        "beta_coupon_applied": beta_coupon_applied,
        "promo_applied": promo_applied,
        "terms_version": active_terms,
        "email_verified": bool(ctx.get("email_verified")),
        "email_verification_required": bool(ctx.get("email_verification_required")),
        "email_dispatch": email_result,
    }


def _consume_email_verification_token(raw_token: str) -> dict[str, Any]:
    clean = (raw_token or "").strip()
    if len(clean) < 16:
        raise HTTPException(status_code=400, detail="Token de confirmação de e-mail inválido.")
    token_hash = _hash_reset_token(clean)
    now_dt = datetime.now(timezone.utc)
    now_iso = now_dt.isoformat()
    with get_conn() as conn:
        row = conn.execute(
            """
            SELECT t.id, t.user_id, t.expires_at, t.used_at, u.username, u.email, u.email_verified
            FROM email_verification_tokens t
            JOIN users u ON u.id = t.user_id
            WHERE t.token_hash = ?
            """,
            (token_hash,),
        ).fetchone()
        if not row:
            raise HTTPException(status_code=400, detail="Link de confirmação inválido ou não encontrado.")
        if row["used_at"]:
            if bool(row["email_verified"]):
                return {
                    "ok": True,
                    "already_verified": True,
                    "email_verified": True,
                    "username": row["username"],
                    "message": "Seu e-mail já foi confirmado anteriormente.",
                }
            raise HTTPException(status_code=400, detail="Este link de confirmação já foi utilizado. Solicite um novo link.")
        exp_dt = _parse_utc_deadline(row["expires_at"])
        if exp_dt is None or exp_dt < now_dt:
            raise HTTPException(status_code=400, detail="Link de confirmação expirado. Solicite um novo link no painel.")
        conn.execute(
            "UPDATE email_verification_tokens SET used_at = ? WHERE id = ?",
            (now_iso, row["id"]),
        )
        conn.execute(
            "UPDATE users SET email_verified = 1, email_verified_at = COALESCE(email_verified_at, ?) WHERE id = ?",
            (now_iso, row["user_id"]),
        )
    return {
        "ok": True,
        "already_verified": False,
        "email_verified": True,
        "username": row["username"],
        "message": "E-mail confirmado com sucesso! Você já pode gerar e publicar escalas.",
    }


@app.post("/api/verify-email")
def verify_email_post(payload: VerifyEmailPayload):
    return _consume_email_verification_token(payload.token)


@app.get("/api/verify-email")
def verify_email_get(token: str = Query(..., min_length=1), request: Request = None):
    accept = (request.headers.get("accept") or "").lower() if request else ""
    wants_json = "application/json" in accept and "text/html" not in accept
    try:
        res = _consume_email_verification_token(token)
        if wants_json:
            return res
        app_url = _build_app_url(request) if request else "/app"
        msg_html = html_lib.escape(res["message"])
        url_html = html_lib.escape(app_url, quote=True)
        return HTMLResponse(
            content=(
                "<!doctype html><html lang=\"pt-BR\"><head><meta charset=\"utf-8\">"
                "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
                "<title>E-mail confirmado — Escala Legal</title></head>"
                "<body style=\"font-family:Arial,sans-serif;background:#0f172a;color:#f8fafc;display:flex;"
                "align-items:center;justify-content:center;min-height:100vh;margin:0;padding:20px;\">"
                "<div style=\"max-width:460px;background:#1e293b;border-radius:14px;padding:28px;text-align:center;\">"
                "<h1 style=\"font-size:20px;margin:0 0 12px;\">Escala Legal</h1>"
                f"<p style=\"color:#cbd5e1;line-height:1.5;margin:0 0 22px;\">{msg_html}</p>"
                f"<a href=\"{url_html}\" style=\"display:inline-block;background:#f59e0b;color:#111827;"
                "font-weight:700;padding:10px 20px;border-radius:8px;text-decoration:none;\">Acessar o painel</a>"
                "</div></body></html>"
            ),
            status_code=200,
        )
    except HTTPException as exc:
        if wants_json:
            raise
        app_url = _build_app_url(request) if request else "/app"
        err_html = html_lib.escape(str(exc.detail))
        url_html = html_lib.escape(app_url, quote=True)
        return HTMLResponse(
            content=(
                "<!doctype html><html lang=\"pt-BR\"><head><meta charset=\"utf-8\">"
                "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
                "<title>Erro na confirmação — Escala Legal</title></head>"
                "<body style=\"font-family:Arial,sans-serif;background:#0f172a;color:#f8fafc;display:flex;"
                "align-items:center;justify-content:center;min-height:100vh;margin:0;padding:20px;\">"
                "<div style=\"max-width:460px;background:#1e293b;border-radius:14px;padding:28px;text-align:center;\">"
                "<h1 style=\"font-size:20px;margin:0 0 12px;\">Confirmação de E-mail</h1>"
                f"<p style=\"color:#fca5a5;line-height:1.5;margin:0 0 22px;\">{err_html}</p>"
                f"<a href=\"{url_html}\" style=\"display:inline-block;background:#334155;color:#f8fafc;"
                "font-weight:600;padding:10px 20px;border-radius:8px;text-decoration:none;\">Voltar ao Escala Legal</a>"
                "</div></body></html>"
            ),
            status_code=exc.status_code,
        )


@app.post("/api/auth/resend-verification")
def resend_email_verification(request: Request, user: dict = Depends(get_current_user)):
    if user.get("email_verified", True):
        return {
            "ok": True,
            "already_verified": True,
            "email_verified": True,
            "message": "Seu e-mail já está confirmado.",
        }
    email = (user.get("email") or "").strip()
    if not email:
        raise HTTPException(status_code=400, detail="Sua conta não possui um e-mail cadastrado.")
    ip = _get_client_ip(request)
    _check_public_rate_limit(
        "verify_resend",
        f"{ip}:{user['id']}",
        MAX_VERIFY_RESENDS_PER_IP,
        "Muitas solicitações de reenvio de confirmação. Aguarde alguns minutos.",
    )
    with get_conn() as conn:
        raw_token = _create_email_verification_token(conn, user["id"])
    verify_url = _build_verify_email_url(request, raw_token)
    org_name = (user.get("organization") or {}).get("name") or "sua organização"
    dispatch = send_email_verification_email(
        to_email=email,
        username=user["username"],
        org_name=org_name,
        verify_url=verify_url,
    )
    return {
        "ok": True,
        "already_verified": False,
        "email_verified": False,
        "message": "Enviamos um novo link de confirmação para o seu e-mail.",
        "email_dispatch": dispatch,
    }


@app.get("/api/legal/terms")
def get_legal_terms():
    with get_conn() as conn:
        settings = _get_parsed_app_settings(conn)
    return get_legal_terms_document(settings["active_terms_version"])


@app.get("/api/legal/status")
def get_legal_status(user: dict = Depends(get_current_user)):
    return {
        "active_terms_version": user["active_terms_version"],
        "accepted_terms_version": user["accepted_terms_version"],
        "accepted_terms_at": user["accepted_terms_at"],
        "legal_acceptance_required": user["legal_acceptance_required"],
    }


@app.post("/api/legal/accept")
def accept_legal_terms(payload: LegalAcceptPayload, request: Request, user: dict = Depends(get_current_user)):
    if not payload.accepted:
        raise HTTPException(
            status_code=400,
            detail="É obrigatório confirmar o aceite integral dos Termos de Uso e Marco Legal.",
        )
    ip = _get_client_ip(request)
    user_agent = (request.headers.get("user-agent") or "")[:300]
    now_iso = datetime.now(timezone.utc).isoformat()

    with get_conn() as conn:
        settings = _get_parsed_app_settings(conn)
        active_ver = settings["active_terms_version"]
        if payload.terms_version and payload.terms_version.strip() != active_ver:
            raise HTTPException(
                status_code=409,
                detail=f"A versão vigente dos termos é {active_ver}. Recarregue o documento antes de aceitar.",
            )
        conn.execute(
            """
            INSERT INTO legal_acceptances (user_id, organization_id, terms_version, accepted_at, ip_address, user_agent)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (user["id"], user["organization_id"], active_ver, now_iso, ip, user_agent),
        )
    return {
        "ok": True,
        "terms_version": active_ver,
        "accepted_at": now_iso,
        "ip_address": ip,
    }


@app.post("/api/auth/forgot-password")
def forgot_password(payload: ForgotPasswordPayload, request: Request):
    ip = _get_client_ip(request)
    _check_public_rate_limit(
        "forgot_pw",
        ip,
        MAX_PASSWORD_RESETS_PER_IP,
        "Muitas solicitações de recuperação de senha. Aguarde alguns minutos.",
    )
    ident = payload.identifier.strip()
    generic_msg = (
        "Se existir uma conta correspondente com e-mail cadastrado, enviaremos as instruções de recuperação de senha."
    )
    with get_conn() as conn:
        user = conn.execute(
            "SELECT id, username, email, organization_id FROM users WHERE LOWER(email) = ? AND email != ''",
            (ident.lower(),),
        ).fetchone()
        if not user:
            user = conn.execute(
                "SELECT id, username, email, organization_id FROM users WHERE username = ?",
                (ident,),
            ).fetchone()
        if not user or not (user["email"] or "").strip():
            return {"ok": True, "message": generic_msg}

        now_dt = datetime.now(timezone.utc)
        now_iso = now_dt.isoformat()
        expires_iso = (now_dt + timedelta(minutes=PASSWORD_RESET_TTL_MINUTES)).isoformat()
        raw_token = secrets.token_urlsafe(32)
        token_hash = _hash_reset_token(raw_token)

        conn.execute(
            "UPDATE password_reset_tokens SET used_at = ? WHERE user_id = ? AND used_at IS NULL",
            (now_iso, user["id"]),
        )
        conn.execute(
            """
            INSERT INTO password_reset_tokens (user_id, token_hash, expires_at, used_at, created_at, request_ip)
            VALUES (?, ?, ?, NULL, ?, ?)
            """,
            (user["id"], token_hash, expires_iso, now_iso, ip),
        )

    reset_url = f"{_build_app_url(request)}#reset-token={raw_token}"
    send_password_reset_email(
        to_email=user["email"],
        username=user["username"],
        reset_url=reset_url,
        token=raw_token,
        expires_minutes=PASSWORD_RESET_TTL_MINUTES,
    )
    return {"ok": True, "message": generic_msg}


@app.post("/api/auth/reset-password")
def reset_password(payload: ResetPasswordPayload):
    token_hash = _hash_reset_token(payload.token.strip())
    now_dt = datetime.now(timezone.utc)
    now_iso = now_dt.isoformat()

    with get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM password_reset_tokens WHERE token_hash = ?",
            (token_hash,),
        ).fetchone()
        if not row or row["used_at"] is not None:
            raise HTTPException(
                status_code=400,
                detail="Token de recuperação inválido ou já utilizado. Solicite um novo link.",
            )
        try:
            exp_dt = datetime.fromisoformat(str(row["expires_at"]).replace("Z", "+00:00"))
            if exp_dt.tzinfo is None:
                exp_dt = exp_dt.replace(tzinfo=timezone.utc)
        except Exception:
            exp_dt = now_dt - timedelta(seconds=1)
        if now_dt > exp_dt:
            raise HTTPException(
                status_code=400,
                detail="Token de recuperação expirado. Solicite um novo link.",
            )

        conn.execute(
            "UPDATE users SET password_hash = ?, must_change_password = 0 WHERE id = ?",
            (hash_password(payload.new_password), row["user_id"]),
        )
        conn.execute(
            "UPDATE password_reset_tokens SET used_at = ? WHERE user_id = ? AND used_at IS NULL",
            (now_iso, row["user_id"]),
        )
    return {"ok": True, "message": "Senha redefinida com sucesso. Faça login com sua nova senha."}


def _is_valid_cpf_digits(digits: str) -> bool:
    if len(digits) != 11 or not digits.isdigit():
        return False
    if digits == digits[0] * 11:
        return False
    nums = [int(ch) for ch in digits]
    s1 = sum(nums[i] * (10 - i) for i in range(9))
    d1 = (s1 * 10) % 11
    if d1 == 10:
        d1 = 0
    if nums[9] != d1:
        return False
    s2 = sum(nums[i] * (11 - i) for i in range(10))
    d2 = (s2 * 10) % 11
    if d2 == 10:
        d2 = 0
    return nums[10] == d2


def _normalize_cpf(raw: str) -> str:
    cleaned = re.sub(r"\D+", "", (raw or "").strip())
    if not cleaned:
        return ""
    if not _is_valid_cpf_digits(cleaned):
        raise HTTPException(
            status_code=400,
            detail=f"CPF inválido ('{raw}'): informe um CPF válido de 11 dígitos (com dígitos verificadores corretos) ou deixe em branco.",
        )
    return cleaned


def _format_cpf_masked(cpf_digits: str) -> str:
    if len(cpf_digits) != 11:
        return ""
    return f"•••.{cpf_digits[3:6]}.{cpf_digits[6:9]}-••"


def _resolve_integration_key(station_id: int, emp_id: str, cpf: str, reg_code: str) -> tuple[str, str]:
    """Retorna (integration_key, key_source) priorizando CPF (eSocial), depois Matrícula, depois ID local."""
    if cpf:
        return f"cpf:{cpf}", "cpf"
    if reg_code:
        return f"mat:{reg_code}", "registration_code"
    return f"local:{station_id}:{emp_id}", "local_id"


def _compute_integration_readiness(station_id: int, emp_summary: list[dict]) -> dict:
    active = [e for e in emp_summary if e.get("active", True)]
    total = len(active)
    with_cpf = sum(1 for e in active if e.get("cpf"))
    with_reg = sum(1 for e in active if e.get("registration_code"))
    with_external = sum(1 for e in active if e.get("cpf") or e.get("registration_code"))
    missing = [
        {"id": e["id"], "name": e["name"]}
        for e in active
        if not e.get("cpf") and not e.get("registration_code")
    ]
    return {
        "ready": total > 0 and len(missing) == 0,
        "cpf_complete": total > 0 and with_cpf == total,
        "total_active_employees": total,
        "with_cpf": with_cpf,
        "with_registration_code": with_reg,
        "with_external_id": with_external,
        "missing_external_id_count": len(missing),
        "missing_external_id": missing,
    }


def _mask_secret(secret: str) -> str:
    if not secret:
        return ""
    if len(secret) <= 8:
        return "••••"
    return f"{secret[:4]}••••{secret[-4:]}"


def _is_forbidden_ip_address(ip_str: str) -> bool:
    try:
        addr = ipaddress.ip_address(ip_str)
    except ValueError:
        return True
    return (
        addr.is_private
        or addr.is_loopback
        or addr.is_link_local
        or addr.is_multicast
        or addr.is_reserved
        or addr.is_unspecified
    )


def _validate_webhook_url(raw_url: str) -> str:
    url = (raw_url or "").strip()
    if not url:
        return ""
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in ("https", "http"):
        raise HTTPException(status_code=400, detail="URL de webhook deve começar com https:// (ou http://).")
    host = (parsed.hostname or "").strip().lower()
    if not host or host in ("localhost", "localhost.localdomain") or host.endswith(".local"):
        raise HTTPException(status_code=400, detail="URL de webhook não pode apontar para endereços locais/internos.")
    try:
        ipaddress.ip_address(host)
        is_ip_literal = True
    except ValueError:
        is_ip_literal = False
    if is_ip_literal and _is_forbidden_ip_address(host):
        raise HTTPException(status_code=400, detail="URL de webhook não pode apontar para IP privado ou loopback.")
    return url


def _dispatch_webhook(url: str, secret: str, event: str, payload: dict) -> dict:
    """Envia payload JSON assinado com HMAC-SHA256 para o webhook do posto (protegido contra SSRF)."""
    try:
        parsed = urllib.parse.urlparse(url)
        host = parsed.hostname or ""
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        if not infos:
            return {"sent": False, "http_status": None, "error": "DNS não resolvido para o destino."}
        for info in infos:
            ip_str = info[4][0]
            if _is_forbidden_ip_address(ip_str):
                return {"sent": False, "http_status": None, "error": "Destino bloqueado (IP interno/privado)."}
    except Exception as exc:
        return {"sent": False, "http_status": None, "error": f"Falha ao resolver destino: {exc}"}

    body_bytes = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    headers = {
        "Content-Type": "application/json; charset=utf-8",
        "User-Agent": "EscalaLegal-Webhook/1.0",
        "X-EscalaLegal-Event": event,
    }
    if secret:
        sig = hmac.new(secret.encode("utf-8"), body_bytes, hashlib.sha256).hexdigest()
        headers["X-EscalaLegal-Signature"] = f"sha256={sig}"

    req = urllib.request.Request(url, data=body_bytes, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return {"sent": True, "http_status": int(resp.status), "error": None}
    except urllib.error.HTTPError as exc:
        return {"sent": False, "http_status": int(exc.code), "error": f"HTTP {exc.code}"}
    except Exception as exc:
        return {"sent": False, "http_status": None, "error": str(exc)}


def _enrich_employee_integration_fields(station_id: int, items: list[dict]) -> list[dict]:
    enriched = []
    for item in items:
        cpf_digits = str(item.get("cpf") or "")
        reg_code = str(item.get("registration_code") or "")
        ikey, isrc = _resolve_integration_key(station_id, str(item.get("id") or ""), cpf_digits, reg_code)
        enriched.append({
            **item,
            "cpf_masked": _format_cpf_masked(cpf_digits),
            "integration_key": ikey,
            "integration_key_source": isrc,
        })
    return enriched


def _attach_schedule_metadata(audited: dict, row, station_id: int) -> dict:
    computed_hash = compute_schedule_legal_hash(station_id, audited)
    sched_status = (row["status"] if row is not None and "status" in row.keys() and row["status"] else "draft")
    stored_hash = (row["legal_hash"] if row is not None and "legal_hash" in row.keys() and row["legal_hash"] else "")
    published_at = row["published_at"] if row is not None and "published_at" in row.keys() else None
    published_by = row["published_by"] if row is not None and "published_by" in row.keys() else None
    integrity_valid = (
        verify_schedule_legal_hash(station_id, audited, stored_hash)
        if sched_status == "published"
        else None
    )
    emp_summary = _enrich_employee_integration_fields(station_id, audited.get("employee_summary", []))
    payroll_by_comp = []
    for comp in audited.get("payroll_by_competence", []):
        payroll_by_comp.append({
            **comp,
            "employees": _enrich_employee_integration_fields(station_id, comp.get("employees", [])),
        })
    return {
        **audited,
        "employee_summary": emp_summary,
        "payroll_by_competence": payroll_by_comp,
        "integration_readiness": _compute_integration_readiness(station_id, emp_summary),
        "schedule_id": row["id"] if row is not None else None,
        "schedule_status": sched_status,
        "published_at": published_at,
        "published_by": published_by,
        "legal_hash": stored_hash,
        "computed_legal_hash": computed_hash,
        "integrity_valid": integrity_valid,
        "version": _row_get(row, "version", 1) or 1,
        "effective_from": _row_get(row, "effective_from"),
        "retification_reason": _row_get(row, "retification_reason", "") or "",
    }


def _row_get(row, key: str, default=None):
    if row is None or key not in row.keys():
        return default
    return row[key]


@app.get("/api/stations")
def list_stations(user: dict = Depends(get_operational_user)):
    org_id = user["organization_id"]
    query = """
        SELECT s.id, s.organization_id, s.name, s.code, s.unit_type, s.parent_station_id, s.created_at,
               s.billing_status,
               s.integration_auto_send,
               CASE WHEN s.integration_webhook_url != '' THEN 1 ELSE 0 END AS has_webhook,
               CASE WHEN s.integration_api_token != '' THEN 1 ELSE 0 END AS has_api_token,
               (SELECT COUNT(*) FROM employees e WHERE e.station_id = s.id) AS emp_count,
               (SELECT COUNT(*) FROM schedules sc WHERE sc.station_id = s.id) AS schedule_count
        FROM stations s
        WHERE s.organization_id = ?
    """
    with get_conn() as conn:
        org_row = conn.execute("SELECT * FROM organizations WHERE id = ?", (org_id,)).fetchone()
        org_row = _sync_expired_complimentary_if_needed(conn, org_row)
        allowed_ids = user.get("station_ids") or []
        if user["role"] in ("admin", "superadmin"):
            rows = conn.execute(query + " ORDER BY s.id", (org_id,)).fetchall()
        elif not allowed_ids:
            rows = []
        else:
            placeholders = ",".join("?" for _ in allowed_ids)
            rows = conn.execute(
                query + f" AND s.id IN ({placeholders}) ORDER BY s.id",
                [org_id, *allowed_ids],
            ).fetchall()
    out = []
    for r in rows:
        item = dict(r)
        item["unit_type"] = item.get("unit_type") or "posto_pista"
        item["billing_status"] = _resolve_station_effective_billing_status(item.get("billing_status"), org_row)
        out.append(item)
    return out


def _insert_station_shifts(conn, station_id: int, shifts: list[ShiftPayload]) -> None:
    if not shifts:
        return
    conn.executemany(
        "INSERT INTO shifts (station_id, name, start_hhmm, end_hhmm, break_minutes, min_staff, desired_staff, min_staff_by_weekday_json, desired_staff_by_weekday_json, regime, intrajornada_mode, role_tag) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [
            (
                station_id,
                s.name,
                s.start_hhmm,
                s.end_hhmm,
                s.break_minutes,
                s.min_staff,
                s.desired_staff,
                json.dumps(s.min_staff_by_weekday),
                json.dumps(s.desired_staff_by_weekday),
                s.regime,
                s.intrajornada_mode,
                normalize_role_label(s.role_tag),
            )
            for s in shifts
        ],
    )


@app.post("/api/stations")
def create_station(payload: StationCreatePayload, user: dict = Depends(require_admin)):
    org_id = user["organization_id"]
    name_clean = payload.name.strip()
    code_clean = payload.code.strip()
    unit_type = payload.unit_type or "posto_pista"
    if unit_type not in STATION_VALID_UNIT_TYPES:
        raise HTTPException(status_code=400, detail="Tipo de unidade inválido.")
    with get_conn() as conn:
        _assert_org_not_billing_expired(conn, user)
        if payload.shifts:
            _assert_station_plan_limits(conn, user, shift_count=len(payload.shifts), employee_count=0)
        org = conn.execute("SELECT * FROM organizations WHERE id = ?", (org_id,)).fetchone()
        org = _sync_expired_complimentary_if_needed(conn, org)
        max_stations = int(org["max_stations"]) if org else 1
        pending_plan = (org["billing_pending_plan"] or "").strip() if org else ""
        if pending_plan and pending_plan in BILLING_PLANS:
            max_stations = min(max_stations, int(BILLING_PLANS[pending_plan]["max_stations"]))
        current_count = conn.execute(
            "SELECT COUNT(*) AS c FROM stations WHERE organization_id = ?",
            (org_id,),
        ).fetchone()["c"]
        if not _is_superadmin(user) and current_count >= max_stations:
            raise HTTPException(
                status_code=402,
                detail=(
                    f"Limite do plano atingido: sua organização permite até {max_stations} posto(s). "
                    "Faça upgrade de plano ou solicite ampliação do limite."
                ),
            )
        parent_id = _validate_parent_station_id(conn, org_id, payload.parent_station_id, station_id=None)
        dup = conn.execute(
            "SELECT id FROM stations WHERE organization_id = ? AND LOWER(name) = ?",
            (org_id, name_clean.lower()),
        ).fetchone()
        if dup:
            raise HTTPException(status_code=400, detail="Já existe um posto com esse nome nesta organização.")
        org_comp = _evaluate_org_complimentary(org)
        initial_billing = (
            "active"
            if (org_comp["effective"] or (org is not None and _has_confirmed_asaas_subscription(dict(org))))
            else "trial"
        )
        try:
            cur = conn.execute(
                "INSERT INTO stations (organization_id, name, code, unit_type, parent_station_id, holidays_json, default_start_date, default_num_days, billing_status, created_at) VALUES (?, ?, ?, ?, ?, '[]', '2026-12-21', 35, ?, ?)",
                (org_id, name_clean, code_clean, unit_type, parent_id, initial_billing, datetime.now(timezone.utc).isoformat()),
            )
            st_id = cur.lastrowid
            if payload.shifts:
                _insert_station_shifts(conn, st_id, payload.shifts)
        except DB_INTEGRITY_ERRORS:
            raise HTTPException(status_code=400, detail="Já existe um posto com esse nome.")
    return {
        "id": st_id,
        "organization_id": org_id,
        "name": name_clean,
        "code": code_clean,
        "unit_type": unit_type,
        "parent_station_id": parent_id,
        "billing_status": initial_billing,
    }


@app.put("/api/stations/{station_id}")
def update_station(station_id: int, payload: StationPayload, user: dict = Depends(require_admin)):
    check_station_access(user, station_id, write=True)
    org_id = user["organization_id"]
    name_clean = payload.name.strip()
    code_clean = payload.code.strip()
    with get_conn() as conn:
        existing = conn.execute(
            "SELECT unit_type, parent_station_id FROM stations WHERE id = ? AND organization_id = ?",
            (station_id, org_id),
        ).fetchone()
        if not existing:
            raise HTTPException(status_code=404, detail="Posto não encontrado.")
        new_unit_type = (
            payload.unit_type
            if ("unit_type" in payload.model_fields_set and payload.unit_type is not None)
            else (existing["unit_type"] or "posto_pista")
        )
        if new_unit_type not in STATION_VALID_UNIT_TYPES:
            raise HTTPException(status_code=400, detail="Tipo de unidade inválido.")
        if "parent_station_id" in payload.model_fields_set:
            new_parent_id = _validate_parent_station_id(conn, org_id, payload.parent_station_id, station_id=station_id)
        else:
            new_parent_id = existing["parent_station_id"]
        dup = conn.execute(
            "SELECT id FROM stations WHERE organization_id = ? AND LOWER(name) = ? AND id != ?",
            (org_id, name_clean.lower(), station_id),
        ).fetchone()
        if dup:
            raise HTTPException(status_code=400, detail="Já existe outro posto com esse nome.")
        try:
            conn.execute(
                "UPDATE stations SET name = ?, code = ?, unit_type = ?, parent_station_id = ? WHERE id = ? AND organization_id = ?",
                (name_clean, code_clean, new_unit_type, new_parent_id, station_id, org_id),
            )
        except DB_INTEGRITY_ERRORS:
            raise HTTPException(status_code=400, detail="Já existe outro posto com esse nome.")
    return {"ok": True, "unit_type": new_unit_type, "parent_station_id": new_parent_id}


@app.delete("/api/stations/{station_id}")
def delete_station(station_id: int, user: dict = Depends(require_admin)):
    check_station_access(user, station_id, write=True)
    org_id = user["organization_id"]
    with get_conn() as conn:
        count = conn.execute(
            "SELECT COUNT(*) AS c FROM stations WHERE organization_id = ?",
            (org_id,),
        ).fetchone()["c"]
        if count <= 1:
            raise HTTPException(status_code=400, detail="Não é possível excluir o único posto cadastrado.")
        conn.execute(
            "UPDATE stations SET parent_station_id = NULL WHERE parent_station_id = ? AND organization_id = ?",
            (station_id, org_id),
        )
        conn.execute("DELETE FROM stations WHERE id = ? AND organization_id = ?", (station_id, org_id))
    return {"ok": True}


def _load_station_domain_models(conn, station_id: int) -> tuple[list[ShiftConfig], list[EmployeeConfig]]:
    shift_rows = conn.execute(
        "SELECT name, start_hhmm, end_hhmm, break_minutes, min_staff, desired_staff, min_staff_by_weekday_json, desired_staff_by_weekday_json, regime, intrajornada_mode, role_tag FROM shifts WHERE station_id = ? ORDER BY id",
        (station_id,),
    ).fetchall()
    emp_rows = conn.execute(
        "SELECT ext_id AS id, name, gender, fixed_shift, work_regime, prev_sundays_streak, prev_consecutive_days, prev_last_shift_end_offset_min, absences_json, registration_code, cpf, primary_role, allowed_roles_json FROM employees WHERE station_id = ? ORDER BY id",
        (station_id,),
    ).fetchall()

    domain_shifts: list[ShiftConfig] = []
    for s in shift_rows:
        try:
            domain_shifts.append(ShiftConfig(**_parse_shift_row(s)))
        except Exception:
            pass

    domain_emps: list[EmployeeConfig] = []
    for e in emp_rows:
        ed = dict(e)
        ed["absences"] = json.loads(ed.pop("absences_json", "[]") or "[]")
        ed["registration_code"] = ed.get("registration_code") or ""
        ed["cpf"] = ed.get("cpf") or ""
        ed["work_regime"] = ed.get("work_regime") or "5x2"
        primary_role, allowed_roles = _parse_employee_roles(
            ed.pop("primary_role", ""), ed.pop("allowed_roles_json", "[]")
        )
        ed["primary_role"] = primary_role
        ed["allowed_roles"] = allowed_roles
        try:
            domain_emps.append(EmployeeConfig(**ed))
        except Exception:
            pass
    return domain_shifts, domain_emps


@app.get("/api/stations/{station_id}/config")
def get_station_config(station_id: int, user: dict = Depends(get_current_user)):
    check_station_access(user, station_id, write=False)
    with get_conn() as conn:
        org_row = conn.execute("SELECT * FROM organizations WHERE id = ?", (user["organization_id"],)).fetchone()
        org_row = _sync_expired_complimentary_if_needed(conn, org_row)
        st_row = conn.execute(
            "SELECT unit_type, parent_station_id, holidays_json, default_start_date, default_num_days, billing_status, integration_auto_send FROM stations WHERE id = ?",
            (station_id,),
        ).fetchone()
        if not st_row:
            raise HTTPException(status_code=404, detail="Posto não encontrado.")
        holidays = _normalize_holidays_from_db(st_row["holidays_json"])

        shifts = conn.execute(
            "SELECT name, start_hhmm, end_hhmm, break_minutes, min_staff, desired_staff, min_staff_by_weekday_json, desired_staff_by_weekday_json, regime, intrajornada_mode, role_tag FROM shifts WHERE station_id = ? ORDER BY id",
            (station_id,),
        ).fetchall()
        emps = conn.execute(
            "SELECT ext_id AS id, name, gender, fixed_shift, work_regime, prev_sundays_streak, prev_consecutive_days, prev_last_shift_end_offset_min, absences_json, registration_code, cpf, primary_role, allowed_roles_json FROM employees WHERE station_id = ? ORDER BY id",
            (station_id,),
        ).fetchall()
        history = conn.execute(
            "SELECT id, start_date, num_days, status, published_at, published_by, legal_hash, created_by, created_at FROM schedules WHERE station_id = ? ORDER BY id DESC LIMIT 20",
            (station_id,),
        ).fetchall()

        latest_schedule_roster = None
        if history:
            latest_row = conn.execute(
                "SELECT id, start_date, num_days, result_json FROM schedules WHERE id = ?",
                (history[0]["id"],),
            ).fetchone()
            if latest_row:
                domain_shifts, domain_emps = _load_station_domain_models(conn, station_id)
                audited = audit_schedule_consistency(
                    json.loads(latest_row["result_json"]), domain_shifts, domain_emps
                )
                end_iso = (
                    date.fromisoformat(latest_row["start_date"]) + timedelta(days=latest_row["num_days"] - 1)
                ).isoformat()
                latest_schedule_roster = {
                    "schedule_id": latest_row["id"],
                    "start_date": latest_row["start_date"],
                    "end_date": end_iso,
                    "employees": [
                        {
                            "id": e["id"],
                            "name": e["name"],
                            "days_worked": e.get("days_worked", 0),
                            "active": e.get("active", True),
                        }
                        for e in audited.get("employee_summary", [])
                    ],
                    "consistency": {
                        "status": audited["consistency"]["status"],
                        "error_count": audited["consistency"]["error_count"],
                        "warning_count": audited["consistency"]["warning_count"],
                    },
                }

    employees_out = []
    for e in emps:
        ed = dict(e)
        ed["absences"] = json.loads(ed.pop("absences_json", "[]") or "[]")
        primary_role, allowed_roles = _parse_employee_roles(
            ed.pop("primary_role", ""), ed.pop("allowed_roles_json", "[]")
        )
        ed["primary_role"] = primary_role
        ed["allowed_roles"] = allowed_roles
        employees_out.append(ed)

    return {
        "unit_type": st_row["unit_type"] or "posto_pista",
        "parent_station_id": st_row["parent_station_id"],
        "holidays": holidays,
        "default_start_date": st_row["default_start_date"],
        "default_num_days": st_row["default_num_days"],
        "billing_status": _resolve_station_effective_billing_status(st_row["billing_status"], org_row),
        "integration_auto_send": bool(st_row["integration_auto_send"]),
        "shifts": [_parse_shift_row(s) for s in shifts],
        "employees": employees_out,
        "history": [dict(h) for h in history],
        "latest_schedule_roster": latest_schedule_roster,
    }


@app.get("/api/stations/{station_id}/carryover")
def get_station_carryover(station_id: int, start_date: date, user: dict = Depends(get_current_user)):
    check_station_access(user, station_id, write=False)
    return compute_carryover_for_station(station_id, start_date)


@app.put("/api/stations/{station_id}/holidays")
def save_station_holidays(station_id: int, payload: StationHolidaysPayload, user: dict = Depends(get_current_user)):
    check_station_access(user, station_id, write=True)
    normalized = _normalize_holidays_payload(payload.holidays, payload.closed_dates)
    with get_conn() as conn:
        if payload.default_start_date is not None and payload.default_num_days is not None:
            conn.execute(
                "UPDATE stations SET holidays_json = ?, default_start_date = ?, default_num_days = ? WHERE id = ?",
                (json.dumps(normalized), payload.default_start_date.isoformat(), payload.default_num_days, station_id),
            )
        else:
            conn.execute(
                "UPDATE stations SET holidays_json = ? WHERE id = ?",
                (json.dumps(normalized), station_id),
            )
    return {"ok": True}


@app.put("/api/stations/{station_id}/config")
def save_station_config(station_id: int, payload: StationConfigPayload, user: dict = Depends(get_current_user)):
    check_station_access(user, station_id, write=True)
    with get_conn() as conn:
        _assert_org_not_billing_expired(conn, user)
        _assert_station_plan_limits(
            conn,
            user,
            shift_count=len(payload.shifts),
            employee_count=len(payload.employees),
        )
        _assert_station_distinct_employees_30d(conn, user, station_id, payload.employees)
    normalized_emps = []
    seen_cpfs: dict[str, str] = {}
    seen_regs: dict[str, str] = {}
    for e in payload.employees:
        cpf_norm = _normalize_cpf(e.cpf)
        reg_code = (e.registration_code or "").strip()
        if cpf_norm:
            if cpf_norm in seen_cpfs:
                raise HTTPException(
                    status_code=400,
                    detail=f"CPF duplicado neste posto: '{e.name}' e '{seen_cpfs[cpf_norm]}' possuem o mesmo CPF ({_format_cpf_masked(cpf_norm)}).",
                )
            seen_cpfs[cpf_norm] = e.name
        if reg_code:
            reg_key = reg_code.lower()
            if reg_key in seen_regs:
                raise HTTPException(
                    status_code=400,
                    detail=f"Matrícula duplicada neste posto: '{e.name}' e '{seen_regs[reg_key]}' possuem a matrícula '{reg_code}'.",
                )
            seen_regs[reg_key] = e.name
        normalized_emps.append(
            (
                station_id,
                e.id,
                e.name,
                e.gender.upper(),
                e.fixed_shift,
                e.work_regime,
                e.prev_sundays_streak,
                e.prev_consecutive_days,
                e.prev_last_shift_end_offset_min,
                json.dumps([
                    {"start": a.start.isoformat(), "end": a.end.isoformat(), "type": a.type, "note": a.note}
                    for a in e.absences
                ]),
                reg_code,
                cpf_norm,
                normalize_role_label(e.primary_role),
                json.dumps(normalize_allowed_roles(e.allowed_roles), ensure_ascii=False),
            )
        )
    with get_conn() as conn:
        conn.execute("DELETE FROM shifts WHERE station_id = ?", (station_id,))
        conn.execute("DELETE FROM employees WHERE station_id = ?", (station_id,))
        _insert_station_shifts(conn, station_id, payload.shifts)
        if normalized_emps:
            conn.executemany(
                "INSERT INTO employees (station_id, ext_id, name, gender, fixed_shift, work_regime, prev_sundays_streak, prev_consecutive_days, prev_last_shift_end_offset_min, absences_json, registration_code, cpf, primary_role, allowed_roles_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                normalized_emps,
            )
    return {"ok": True}


@app.post("/api/stations/{station_id}/absences")
def create_station_absence(
    station_id: int,
    payload: StationAbsenceCreatePayload,
    user: dict = Depends(get_current_user),
):
    check_station_access(user, station_id, write=True)
    if payload.end < payload.start:
        raise HTTPException(status_code=400, detail="A data final deve ser maior ou igual à data inicial.")

    start_iso = payload.start.isoformat()
    end_iso = payload.end.isoformat()
    duration_days = (payload.end - payload.start).days + 1
    new_entry = {
        "start": start_iso,
        "end": end_iso,
        "type": payload.type,
        "note": payload.note.strip(),
    }
    clt_warnings: list[str] = []
    updated_schedules = []
    skipped_published_schedules = []

    if payload.type == "ferias" and duration_days < 5:
        raise HTTPException(
            status_code=400,
            detail="Pela CLT (Art. 134 §1º), nenhuma parcela de férias pode ter menos de 5 dias corridos.",
        )

    with get_conn() as conn:
        _assert_org_not_billing_expired(conn, user)
        if payload.type == "ferias":
            st_row = conn.execute(
                "SELECT holidays_json FROM stations WHERE id = ?", (station_id,)
            ).fetchone()
            if st_row:
                for hol in _normalize_holidays_from_db(st_row["holidays_json"]):
                    try:
                        h_dt = date.fromisoformat(hol["date"])
                    except Exception:
                        continue
                    diff = (h_dt - payload.start).days
                    if 0 <= diff <= 2:
                        h_name = hol.get("name") or "Feriado cadastrado"
                        raise HTTPException(
                            status_code=400,
                            detail=f"Pela CLT (Art. 134 §3º), é vedado iniciar férias no período de 2 dias que antecede feriado ({h_name} em {h_dt.strftime('%d/%m/%Y')}). Escolha uma data anterior ou posterior.",
                        )

        emp_row = conn.execute(
            "SELECT id, ext_id, name, work_regime, absences_json FROM employees WHERE station_id = ? AND ext_id = ?",
            (station_id, payload.employee_id),
        ).fetchone()
        if not emp_row:
            raise HTTPException(status_code=404, detail="Frentista não encontrado neste posto.")

        if payload.type == "ferias" and (emp_row["work_regime"] or "5x2") == "12x36":
            clt_warnings.append(
                "CLT Art. 134 §3º (12x36): confirme que o início das férias não cai nos 2 dias que antecedem o descanso de 36h do frentista."
            )

        abs_list = json.loads(emp_row["absences_json"] or "[]")
        if payload.type == "ferias":
            for a in abs_list:
                if a.get("type") != "ferias":
                    continue
                a_s = a.get("start") or ""
                a_e = a.get("end") or a_s
                if a_s and a_s <= end_iso and a_e >= start_iso and not (a_s == start_iso and a_e == end_iso):
                    raise HTTPException(
                        status_code=400,
                        detail=f"Este frentista já possui férias programadas sobrepostas ({a_s} a {a_e}).",
                    )

        exists = any(
            a.get("start") == start_iso and (a.get("end") or a.get("start")) == end_iso and a.get("type") == payload.type
            for a in abs_list
        )
        if not exists:
            abs_list.append(new_entry)
            abs_list.sort(key=lambda a: (a.get("start") or "", a.get("end") or ""))
            conn.execute(
                "UPDATE employees SET absences_json = ? WHERE id = ?",
                (json.dumps(abs_list), emp_row["id"]),
            )

        if payload.type == "ferias":
            same_year = [
                a for a in abs_list
                if a.get("type") == "ferias" and str(a.get("start") or "").startswith(str(payload.start.year))
            ]
            durs = []
            for a in same_year:
                try:
                    durs.append((date.fromisoformat(a.get("end") or a["start"]) - date.fromisoformat(a["start"])).days + 1)
                except Exception:
                    pass
            if len(same_year) > 3:
                clt_warnings.append("CLT Art. 134 §1º: férias podem ser parceladas em no máximo 3 períodos por ciclo aquisitivo.")
            if sum(durs) > 30:
                clt_warnings.append(f"Total de férias programadas em {payload.start.year} ({sum(durs)} dias) excede 30 dias corridos (Art. 130 CLT).")
            if len(same_year) >= 2 and not any(d >= 14 for d in durs):
                clt_warnings.append("CLT Art. 134 §1º: ao parcelar férias, pelo menos uma das parcelas deve ter no mínimo 14 dias corridos.")

        if payload.apply_to_schedules:
            abs_label = ABSENCE_LABELS.get(payload.type, "ATESTADO")
            domain_shifts, domain_emps = _load_station_domain_models(conn, station_id)
            sched_rows = conn.execute(
                "SELECT id, start_date, num_days, status, result_json FROM schedules WHERE station_id = ? ORDER BY id DESC LIMIT 20",
                (station_id,),
            ).fetchall()
            now_iso = datetime.now(timezone.utc).isoformat()
            for sc in sched_rows:
                sc_start = sc["start_date"]
                sc_end = (date.fromisoformat(sc_start) + timedelta(days=sc["num_days"] - 1)).isoformat()
                if sc_end < start_iso or sc_start > end_iso:
                    continue
                if (sc["status"] or "draft") == "published":
                    skipped_published_schedules.append({
                        "schedule_id": sc["id"],
                        "start_date": sc_start,
                        "end_date": sc_end,
                    })
                    continue
                res_data = json.loads(sc["result_json"])
                summary_ids = {e.get("id") for e in res_data.get("employee_summary", [])}
                override_days = []
                days_updated = 0
                affected_dates: set[str] = set()
                for d in res_data.get("days", []):
                    assign = dict(d.get("assignments", {}))
                    d_iso = d["date"]
                    if start_iso <= d_iso <= end_iso and (
                        payload.employee_id in assign or payload.employee_id in summary_ids
                    ):
                        if assign.get(payload.employee_id) != abs_label:
                            assign[payload.employee_id] = abs_label
                            days_updated += 1
                        affected_dates.add(d_iso)
                    override_days.append({"date": d_iso, "assignments": assign})

                if not affected_dates:
                    continue

                audited = audit_schedule_consistency(
                    res_data, domain_shifts, domain_emps, override_days=override_days
                )
                audited["manual_edited"] = True
                audited["manual_edited_by"] = user["username"]
                audited["manual_edited_at"] = now_iso
                to_persist = {k: v for k, v in audited.items() if k != "consistency"}
                conn.execute(
                    "UPDATE schedules SET result_json = ? WHERE id = ?",
                    (json.dumps(to_persist), sc["id"]),
                )
                uncovered_days = sorted({
                    iss["date_br"]
                    for iss in audited["consistency"]["issues"]
                    if iss.get("code") == "MIN_STAFF" and iss.get("date") in affected_dates
                })
                updated_schedules.append({
                    "schedule_id": sc["id"],
                    "start_date": sc_start,
                    "end_date": sc_end,
                    "days_updated": days_updated,
                    "error_count": audited["consistency"]["error_count"],
                    "warning_count": audited["consistency"]["warning_count"],
                    "uncovered_days": uncovered_days,
                })

    return {
        "ok": True,
        "employee_id": payload.employee_id,
        "employee_absences": abs_list,
        "absence": new_entry,
        "clt_warnings": clt_warnings,
        "updated_schedules": updated_schedules,
        "skipped_published_schedules": skipped_published_schedules,
    }


@app.delete("/api/stations/{station_id}/absences")
def delete_station_absence(
    station_id: int,
    payload: StationAbsenceDeletePayload,
    user: dict = Depends(get_current_user),
):
    check_station_access(user, station_id, write=True)
    start_iso = payload.start.isoformat()
    end_iso = payload.end.isoformat()
    with get_conn() as conn:
        _assert_org_not_billing_expired(conn, user)
        emp_row = conn.execute(
            "SELECT id, absences_json FROM employees WHERE station_id = ? AND ext_id = ?",
            (station_id, payload.employee_id),
        ).fetchone()
        if not emp_row:
            raise HTTPException(status_code=404, detail="Frentista não encontrado neste posto.")
        abs_list = json.loads(emp_row["absences_json"] or "[]")
        new_list = []
        removed = False
        for a in abs_list:
            if (
                not removed
                and a.get("start") == start_iso
                and (a.get("end") or a.get("start")) == end_iso
                and a.get("type") == payload.type
            ):
                removed = True
                continue
            new_list.append(a)
        if removed:
            conn.execute(
                "UPDATE employees SET absences_json = ? WHERE id = ?",
                (json.dumps(new_list), emp_row["id"]),
            )
    return {"ok": True, "removed": removed, "employee_id": payload.employee_id, "employee_absences": new_list}


@app.post("/api/stations/{station_id}/generate")
def generate_for_station(station_id: int, req: GenerateRequest, user: dict = Depends(_solver_rate_limited_user)):
    check_station_access(user, station_id, write=True)
    _assert_email_verified(user)
    with get_conn() as conn:
        _assert_org_not_billing_expired(conn, user)
        _assert_station_within_org_max_stations(conn, user, station_id)
        _assert_station_plan_limits(
            conn,
            user,
            shift_count=len(req.shifts),
            employee_count=len(req.employees),
        )
        _assert_station_distinct_employees_30d(conn, user, station_id, req.employees)
        _assert_trial_generate_limits(conn, user, station_id, req)
    if not req.shifts or not req.employees:
        raise HTTPException(status_code=400, detail="Cadastre ao menos 1 turno e 1 funcionário.")
    save_station_config(station_id, StationConfigPayload(shifts=req.shifts, employees=req.employees), user)
    normalized_hols = _normalize_holidays_payload(req.holidays, req.closed_dates)
    with get_conn() as conn:
        conn.execute(
            "UPDATE stations SET holidays_json = ?, default_start_date = ?, default_num_days = ? WHERE id = ?",
            (json.dumps(normalized_hols), req.start_date.isoformat(), req.num_days, station_id),
        )

    explicit_hol_isos = {
        (item.isoformat() if isinstance(item, date) else item.date.isoformat())
        for item in req.holidays
    }
    hol_dates = [date.fromisoformat(h["date"]) for h in normalized_hols if h["date"] in explicit_hol_isos]
    hol_names = {date.fromisoformat(h["date"]): h["name"] for h in normalized_hols}
    closed_dt_list = [date.fromisoformat(h["date"]) for h in normalized_hols if h.get("closed")]

    try:
        shifts = [ShiftConfig(**s.model_dump()) for s in req.shifts]
        employees = [
            EmployeeConfig(
                id=e.id,
                name=e.name,
                gender=e.gender,
                fixed_shift=e.fixed_shift,
                work_regime=e.work_regime,
                prev_sundays_streak=e.prev_sundays_streak,
                prev_consecutive_days=e.prev_consecutive_days,
                prev_last_shift_end_offset_min=e.prev_last_shift_end_offset_min,
                prev_iso_week_days_worked=e.prev_iso_week_days_worked,
                prev_iso_week_units_worked=e.prev_iso_week_units_worked,
                absences=[
                    {"start": a.start.isoformat(), "end": a.end.isoformat(), "type": a.type, "note": a.note}
                    for a in e.absences
                ],
                registration_code=(e.registration_code or "").strip(),
                cpf=_normalize_cpf(e.cpf),
                primary_role=e.primary_role,
                allowed_roles=list(e.allowed_roles),
            )
            for e in req.employees
        ]
        result = generate_schedule(
            employees=employees,
            shifts=shifts,
            start_date=req.start_date,
            num_days=req.num_days,
            holidays=hol_dates,
            holiday_names=hol_names,
            closed_dates=closed_dt_list,
            ignore_fixed_shift=req.ignore_fixed_shift,
            prevent_24h_window_overtime=req.prevent_24h_window_overtime,
            allow_30min_break_cct=req.allow_30min_break_cct,
            allow_8h24_transition=req.allow_8h24_transition,
            allow_8h_revezamento_cct=req.allow_8h_revezamento_cct,
            compensate_holidays_in_scale=req.compensate_holidays_in_scale,
            prefer_lunch_backup=req.prefer_lunch_backup,
            regime_12x36_legal_basis=req.regime_12x36_legal_basis,
            max_12x36_shift_minutes=req.max_12x36_shift_minutes,
            pay_holidays_100_in_12x36_cct=req.pay_holidays_100_in_12x36_cct,
            apply_reduced_hour_on_prorogation=req.apply_reduced_hour_on_prorogation,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    has_any_carryover = any(
        (
            e.prev_sundays_streak > 0
            or e.prev_consecutive_days > 0
            or e.prev_last_shift_end_offset_min is not None
            or e.prev_iso_week_days_worked > 0
            or e.prev_iso_week_units_worked > 0
        )
        for e in employees
    )
    resolved_co_source = req.carryover_source or ("external_manual" if has_any_carryover else "none")
    result["carryover_snapshot"] = build_carryover_snapshot(
        employees,
        source=resolved_co_source,
        source_schedule_id=req.carryover_source_schedule_id,
        source_status=req.carryover_source_status,
        source_end_date=req.carryover_source_end_date,
    )

    saved_row = None
    with get_conn() as conn:
        _record_station_employee_usage(conn, station_id, req.employees)
        if req.save_to_history:
            cur = conn.execute(
                "INSERT INTO schedules (station_id, start_date, num_days, holidays_json, result_json, status, created_by, created_at) VALUES (?, ?, ?, ?, ?, 'draft', ?, ?)",
                (
                    station_id,
                    req.start_date.isoformat(),
                    req.num_days,
                    json.dumps(normalized_hols),
                    json.dumps(result),
                    user["username"],
                    datetime.now(timezone.utc).isoformat(),
                ),
            )
            saved_row = conn.execute("SELECT * FROM schedules WHERE id = ?", (cur.lastrowid,)).fetchone()
    audited = audit_schedule_consistency(result, shifts, employees)
    return _attach_schedule_metadata(audited, saved_row, station_id)


def _resolve_audited_schedule(row, domain_shifts: list[ShiftConfig], domain_emps: list[EmployeeConfig]) -> dict:
    """Para escalas publicadas/congeladas com snapshot, preserva a auditoria sob a lei da época (tempus regit actum)."""
    raw_data = json.loads(row["result_json"])
    if (row["status"] or "draft") == "published" and isinstance(raw_data.get("published_snapshot"), dict):
        snap = dict(raw_data["published_snapshot"])
        snap_ver = (snap.get("legal_report") or {}).get("ruleset_version") or snap.get("legal_ruleset_version") or LEGAL_RULESET_VERSION
        snap["legal_ruleset_version"] = snap_ver
        snap["current_engine_ruleset_version"] = LEGAL_RULESET_VERSION
        snap["ruleset_superseded"] = snap_ver != LEGAL_RULESET_VERSION
        return snap
    audited = audit_schedule_consistency(raw_data, domain_shifts, domain_emps)
    audited["current_engine_ruleset_version"] = LEGAL_RULESET_VERSION
    audited["ruleset_superseded"] = False
    return audited


@app.get("/api/schedules/{schedule_id}")
def get_saved_schedule(schedule_id: int, user: dict = Depends(get_current_user)):
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM schedules WHERE id = ?", (schedule_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Escala não encontrada.")
        check_station_access(user, row["station_id"], write=False)
        domain_shifts, domain_emps = _load_station_domain_models(conn, row["station_id"])
    audited = _resolve_audited_schedule(row, domain_shifts, domain_emps)
    return _attach_schedule_metadata(audited, row, row["station_id"])


@app.post("/api/schedules/{schedule_id}/validate")
def validate_manual_schedule(
    schedule_id: int,
    payload: ManualScheduleUpdatePayload,
    user: dict = Depends(get_current_user),
):
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM schedules WHERE id = ?", (schedule_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Escala não encontrada.")
        check_station_access(user, row["station_id"], write=True)
        domain_shifts, domain_emps = _load_station_domain_models(conn, row["station_id"])
    override_days = [d.model_dump() for d in payload.days]
    audited = audit_schedule_consistency(
        json.loads(row["result_json"]), domain_shifts, domain_emps, override_days=override_days
    )
    return _attach_schedule_metadata(audited, row, row["station_id"])


@app.put("/api/schedules/{schedule_id}")
def update_saved_schedule(
    schedule_id: int,
    payload: ManualScheduleUpdatePayload,
    user: dict = Depends(get_current_user),
):
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM schedules WHERE id = ?", (schedule_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Escala não encontrada.")
        check_station_access(user, row["station_id"], write=True)
        _assert_org_not_billing_expired(conn, user)
        if (row["status"] or "draft") == "published":
            raise HTTPException(
                status_code=409,
                detail="Escala publicada e congelada com assinatura SHA-256. Reabra para rascunho antes de editar.",
            )
        domain_shifts, domain_emps = _load_station_domain_models(conn, row["station_id"])
        _assert_station_distinct_employees_30d(conn, user, row["station_id"], domain_emps)
        override_days = [d.model_dump() for d in payload.days]
        audited = audit_schedule_consistency(
            json.loads(row["result_json"]), domain_shifts, domain_emps, override_days=override_days
        )
        audited["manual_edited"] = True
        audited["manual_edited_by"] = user["username"]
        audited["manual_edited_at"] = datetime.now(timezone.utc).isoformat()
        to_persist = {k: v for k, v in audited.items() if k != "consistency"}
        conn.execute(
            "UPDATE schedules SET result_json = ? WHERE id = ?",
            (json.dumps(to_persist), schedule_id),
        )
        _record_station_employee_usage(conn, row["station_id"], domain_emps)
        refreshed = conn.execute("SELECT * FROM schedules WHERE id = ?", (schedule_id,)).fetchone()
    return _attach_schedule_metadata(audited, refreshed, row["station_id"])


@app.delete("/api/schedules/{schedule_id}")
def delete_saved_schedule(schedule_id: int, user: dict = Depends(get_current_user)):
    with get_conn() as conn:
        row = conn.execute("SELECT id, station_id, created_at, result_json FROM schedules WHERE id = ?", (schedule_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Escala não encontrada.")
        check_station_access(user, row["station_id"], write=True)
        _assert_org_not_billing_expired(conn, user)
        _snapshot_schedule_employee_usage(conn, row)
        conn.execute("DELETE FROM schedules WHERE id = ?", (schedule_id,))
    return {"ok": True}


def _build_export_json_payload(
    row,
    st_row,
    domain_shifts: list[ShiftConfig],
    domain_emps: list[EmployeeConfig],
    competence: Optional[str] = None,
) -> dict:
    audited_raw = _resolve_audited_schedule(row, domain_shifts, domain_emps)
    audited = _attach_schedule_metadata(audited_raw, row, row["station_id"])

    daily_days = audited.get("days", [])
    payroll_summary = audited.get("employee_summary", [])
    if competence:
        comp_clean = competence.strip()
        comp_match = next(
            (c for c in audited.get("payroll_by_competence", []) if c["competence"] == comp_clean),
            None,
        )
        if not comp_match:
            raise HTTPException(
                status_code=404,
                detail=f"Competência '{comp_clean}' não encontrada nesta escala. Disponíveis: {', '.join(audited.get('competences', []))}.",
            )
        payroll_summary = comp_match["employees"]
        daily_days = [d for d in daily_days if str(d.get("date", "")).startswith(comp_clean)]

    return {
        "schema_version": "1.2",
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "competence_filter": competence.strip() if competence else None,
        "competences": audited.get("competences", []),
        "station": {
            "id": st_row["id"],
            "name": st_row["name"],
            "code": st_row["code"],
            "billing_status": st_row["billing_status"] if "billing_status" in st_row.keys() else "trial",
        } if st_row else {"id": row["station_id"]},
        "schedule": {
            "id": row["id"],
            "status": audited["schedule_status"],
            "published_at": audited["published_at"],
            "published_by": audited["published_by"],
            "legal_hash": audited["legal_hash"],
            "computed_legal_hash": audited["computed_legal_hash"],
            "integrity_valid": audited["integrity_valid"],
            "start_date": row["start_date"],
            "end_date": audited["days"][-1]["date"] if audited.get("days") else row["start_date"],
            "num_days": row["num_days"],
            "created_by": row["created_by"],
            "created_at": row["created_at"],
            "legal_weekly_cap_hours": audited.get("legal_weekly_cap"),
            "has_12x36": bool(audited.get("has_12x36", False)),
            "regime_12x36_legal_basis": audited.get("regime_12x36_legal_basis", ""),
            "max_12x36_shift_minutes": int(audited.get("max_12x36_shift_minutes") or DEFAULT_MAX_12X36_SHIFT_MIN),
            "pay_holidays_100_in_12x36_cct": bool(audited.get("pay_holidays_100_in_12x36_cct", False)),
            "apply_reduced_hour_on_prorogation": bool(audited.get("apply_reduced_hour_on_prorogation", True)),
        },
        "integration_readiness": audited["integration_readiness"],
        "shifts": [
            {
                "name": s.name,
                "start_hhmm": s.start_hhmm,
                "end_hhmm": s.end_hhmm,
                "break_minutes": s.break_minutes,
                "min_staff": s.min_staff,
                "desired_staff": s.desired_staff,
                "min_staff_by_weekday": dict(s.min_staff_by_weekday),
                "desired_staff_by_weekday": dict(s.desired_staff_by_weekday),
                "regime": s.regime,
                "intrajornada_mode": s.intrajornada_mode,
                "role_tag": s.role_tag,
            }
            for s in domain_shifts
        ],
        "coverage_summary": audited.get("coverage_summary"),
        "payroll_audit_summary": payroll_summary,
        "payroll_by_competence": audited.get("payroll_by_competence", []),
        "legal_report": audited.get("legal_report"),
        "consistency": audited.get("consistency"),
        "daily_assignments": [
            {
                "date": d["date"],
                "weekday": d.get("weekday"),
                "is_sunday": d.get("is_sunday", False),
                "is_holiday": d.get("is_holiday", False),
                "is_closed": bool(d.get("is_closed", False)),
                "holiday_name": d.get("holiday_name", ""),
                "assignments": d.get("assignments", {}),
                "shift_counts": d.get("shift_counts", {}),
                "shift_coverage": d.get("shift_coverage", {}),
            }
            for d in daily_days
        ],
    }


def _freeze_payload(audited: dict) -> dict:
    to_persist = {k: v for k, v in audited.items() if k != "consistency"}
    to_persist["published_snapshot"] = {
        **audited,
        "legal_ruleset_version": (audited.get("legal_report") or {}).get("ruleset_version") or LEGAL_RULESET_VERSION,
    }
    return to_persist


def _schedule_end_iso(row) -> str:
    return (date.fromisoformat(row["start_date"]) + timedelta(days=row["num_days"] - 1)).isoformat()


def _archive_schedule_version(conn, row, archived_by: str, archived_reason: str):
    conn.execute(
        """
        INSERT INTO schedule_versions (schedule_id, version, status, result_json, legal_hash, published_at, published_by,
                                       effective_from, reason, archived_reason, archived_by, archived_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            row["id"],
            _row_get(row, "version", 1) or 1,
            row["status"] or "draft",
            row["result_json"],
            row["legal_hash"] or "",
            row["published_at"],
            row["published_by"],
            _row_get(row, "effective_from"),
            _row_get(row, "retification_reason", "") or "",
            archived_reason,
            archived_by,
            datetime.now(timezone.utc).isoformat(),
        ),
    )


def _last_published_version_row(conn, schedule_id: int):
    return conn.execute(
        "SELECT * FROM schedule_versions WHERE schedule_id = ? AND status = 'published' ORDER BY version DESC, id DESC LIMIT 1",
        (schedule_id,),
    ).fetchone()


def _days_from_result_json(raw_json: str) -> list[dict]:
    data = json.loads(raw_json or "{}")
    return [{"date": d["date"], "assignments": dict(d.get("assignments") or {})} for d in data.get("days") or []]


def _format_change_lines(changes: list[dict], limit: int = 8) -> str:
    dias_pt = ["Seg", "Ter", "Qua", "Qui", "Sex", "Sáb", "Dom"]
    lines = []
    for c in changes[:limit]:
        wd = dias_pt[date.fromisoformat(c["date"]).weekday()]
        lines.append(f"{c['date_br'][:5]} ({wd}): {c['before']} → {c['after']}")
    if len(changes) > limit:
        lines.append(f"… e mais {len(changes) - limit} alteração(ões).")
    return "\n".join(lines)


def _is_urgent_change(iso: str) -> bool:
    now_local = datetime.combine(_today_local(), datetime.now(LOCAL_TZ).time())
    return datetime.combine(date.fromisoformat(iso), datetime.min.time()) < now_local + timedelta(hours=MIN_NOTICE_HOURS)


def _mark_urgency(affected: list[dict]) -> list[dict]:
    out = []
    for a in affected:
        changes = [{**c, "urgent": _is_urgent_change(c["date"])} for c in a["changes"]]
        out.append({**a, "changes": changes, "urgent": any(c["urgent"] for c in changes)})
    return out


def _insert_crew_notification(conn, station_id: int, ext_id: str, kind: str, title: str, message: str,
                              schedule_id: Optional[int] = None, version: Optional[int] = None,
                              payload: Optional[dict] = None, urgent: bool = False):
    conn.execute(
        """
        INSERT INTO crew_notifications (station_id, employee_ext_id, schedule_id, schedule_version, kind, title, message,
                                        payload_json, urgent, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (station_id, ext_id, schedule_id, version, kind, title, message, json.dumps(payload or {}),
         1 if urgent else 0, datetime.now(timezone.utc).isoformat()),
    )


def _notify_schedule_changes(conn, row, affected: list[dict], reason: str, effective_from: Optional[str]) -> list[dict]:
    notified = []
    version = _row_get(row, "version", 1) or 1
    for a in affected:
        if not a.get("active"):
            continue
        eff_br = date.fromisoformat(effective_from).strftime("%d/%m") if effective_from else ""
        title = f"Sua escala mudou{(' a partir de ' + eff_br) if eff_br else ''}"
        message = _format_change_lines(a["changes"])
        if reason:
            message += f"\nMotivo: {reason}"
        _insert_crew_notification(
            conn, row["station_id"], a["employee_id"], "schedule_changed", title, message,
            schedule_id=row["id"], version=version,
            payload={"changes": a["changes"], "effective_from": effective_from},
            urgent=a.get("urgent", False),
        )
        notified.append({"employee_id": a["employee_id"], "employee_name": a["employee_name"], "urgent": a.get("urgent", False)})
    return notified


def _notify_on_publish(conn, row, domain_emps: list[EmployeeConfig]) -> list[dict]:
    """1ª publicação avisa toda a equipe; republicação avisa só quem teve a escala alterada."""
    prev = _last_published_version_row(conn, row["id"])
    names = {e.id: e.name for e in domain_emps}
    if prev is not None:
        from_iso = max(_today_local().isoformat(), row["start_date"])
        diff = diff_schedules(_days_from_result_json(prev["result_json"]), _days_from_result_json(row["result_json"]), names, from_iso)
        return _notify_schedule_changes(conn, row, _mark_urgency(diff["affected_employees"]), row["retification_reason"] or "", _row_get(row, "effective_from"))
    days = _days_from_result_json(row["result_json"])
    in_schedule = {eid for d in days for eid in d["assignments"].keys()}
    start_br = date.fromisoformat(row["start_date"]).strftime("%d/%m")
    end_br = date.fromisoformat(_schedule_end_iso(row)).strftime("%d/%m/%Y")
    notified = []
    for emp in domain_emps:
        if emp.id not in in_schedule:
            continue
        _insert_crew_notification(
            conn, row["station_id"], emp.id, "schedule_published",
            f"Escala publicada: {start_br} a {end_br}",
            "Sua escala oficial foi publicada. Confira seus turnos e folgas e confirme a ciência.",
            schedule_id=row["id"], version=_row_get(row, "version", 1) or 1,
        )
        notified.append({"employee_id": emp.id, "employee_name": emp.name, "urgent": False})
    return notified


def _dispatch_publication_integrations(st_row, refreshed, domain_shifts, domain_emps, event: str) -> dict:
    if not (st_row and (st_row["billing_status"] or "trial") == "active" and bool(st_row["integration_auto_send"])):
        return {"eligible": False, "reason": "Posto não pagante ou envio automático desativado."}
    emails = json.loads(st_row["integration_emails_json"] or "[]")
    webhook_url = (st_row["integration_webhook_url"] or "").strip()
    webhook_result = None
    if webhook_url:
        export_payload = _build_export_json_payload(refreshed, st_row, domain_shifts, domain_emps)
        webhook_result = _dispatch_webhook(webhook_url, st_row["integration_webhook_secret"] or "", event, export_payload)
    email_result = None
    if emails:
        email_result = send_schedule_published_email(
            to_emails=emails,
            station_name=st_row["name"],
            start_date=refreshed["start_date"],
            end_date=_schedule_end_iso(refreshed),
            legal_hash=refreshed["legal_hash"] or "",
            event=event,
        )
    return {
        "eligible": True,
        "billing_status": "active",
        "webhook_configured": bool(webhook_url),
        "webhook_result": webhook_result,
        "auto_email_targets": emails,
        "email_result": email_result,
    }


def _load_station_integration_row(conn, station_id: int):
    row = conn.execute(
        "SELECT id, organization_id, name, code, billing_status, integration_webhook_url, integration_webhook_secret, integration_emails_json, integration_auto_send FROM stations WHERE id = ?",
        (station_id,),
    ).fetchone()
    if not row:
        return None
    item = dict(row)
    org_row = conn.execute("SELECT * FROM organizations WHERE id = ?", (item["organization_id"],)).fetchone()
    org_row = _sync_expired_complimentary_if_needed(conn, org_row)
    item["billing_status"] = _resolve_station_effective_billing_status(item.get("billing_status"), org_row)
    return item


@app.post("/api/schedules/{schedule_id}/publish")
def publish_schedule(schedule_id: int, user: dict = Depends(get_current_user)):
    _assert_email_verified(user)
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM schedules WHERE id = ?", (schedule_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Escala não encontrada.")
        check_station_access(user, row["station_id"], write=True)
        _assert_org_not_billing_expired(conn, user)
        st_row = _load_station_integration_row(conn, row["station_id"])
        domain_shifts, domain_emps = _load_station_domain_models(conn, row["station_id"])
        audited = audit_schedule_consistency(json.loads(row["result_json"]), domain_shifts, domain_emps)
        if audited["consistency"]["error_count"] > 0:
            raise HTTPException(
                status_code=400,
                detail=f"Não é possível publicar/congelar uma escala com {audited['consistency']['error_count']} erro(s) trabalhista(s) ou operacional(is). Corrija antes de publicar.",
            )
        legal_hash = compute_schedule_legal_hash(row["station_id"], audited)
        now_iso = datetime.now(timezone.utc).isoformat()
        conn.execute(
            "UPDATE schedules SET result_json = ?, status = 'published', published_at = ?, published_by = ?, legal_hash = ? WHERE id = ?",
            (json.dumps(_freeze_payload(audited)), now_iso, user["username"], legal_hash, schedule_id),
        )
        refreshed = conn.execute("SELECT * FROM schedules WHERE id = ?", (schedule_id,)).fetchone()
        team_notified = _notify_on_publish(conn, refreshed, domain_emps)

    enriched = _attach_schedule_metadata(audited, refreshed, row["station_id"])
    return {
        **enriched,
        "integration_dispatch": _dispatch_publication_integrations(st_row, refreshed, domain_shifts, domain_emps, "schedule.published"),
        "team_notified": team_notified,
    }


@app.post("/api/schedules/{schedule_id}/reopen")
def reopen_schedule(schedule_id: int, user: dict = Depends(get_current_user)):
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM schedules WHERE id = ?", (schedule_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Escala não encontrada.")
        check_station_access(user, row["station_id"], write=True)
        _assert_org_not_billing_expired(conn, user)
        if (row["status"] or "draft") != "published":
            raise HTTPException(status_code=400, detail="A escala já está em rascunho.")
        # A versão publicada (com hash) vai para o histórico: reabrir nunca apaga o que a equipe recebeu.
        _archive_schedule_version(conn, row, user["username"], "Reaberta para rascunho")
        raw_res = json.loads(row["result_json"])
        raw_res.pop("published_snapshot", None)
        conn.execute(
            "UPDATE schedules SET result_json = ?, status = 'draft', published_at = NULL, published_by = NULL, legal_hash = '', version = version + 1 WHERE id = ?",
            (json.dumps(raw_res), schedule_id),
        )
        refreshed = conn.execute("SELECT * FROM schedules WHERE id = ?", (schedule_id,)).fetchone()
        domain_shifts, domain_emps = _load_station_domain_models(conn, row["station_id"])
    audited = audit_schedule_consistency(json.loads(refreshed["result_json"]), domain_shifts, domain_emps)
    return _attach_schedule_metadata(audited, refreshed, row["station_id"])


# ---------------------------------------------------------------------------
# Reparo de escala em andamento, assistente de cobertura e retificação versionada
# ---------------------------------------------------------------------------

class CoverageCandidatesPayload(BaseModel):
    days: list[ManualDayAssignmentsPayload] = []
    date: str
    shift: str


class RepairPlanPayload(BaseModel):
    days: list[ManualDayAssignmentsPayload] = []
    cutoff_date: Optional[date] = None
    mode: str = "auto"


class RetifyPayload(BaseModel):
    days: list[ManualDayAssignmentsPayload]
    cutoff_date: Optional[date] = None
    reason: str = Field("", max_length=300)
    source: str = Field("manual", max_length=40)


def _load_schedule_for_write(conn, schedule_id: int, user: dict):
    row = conn.execute("SELECT * FROM schedules WHERE id = ?", (schedule_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Escala não encontrada.")
    check_station_access(user, row["station_id"], write=True)
    _assert_org_not_billing_expired(conn, user)
    return row


def _merge_draft_days(base_days: list[dict], overrides: list[ManualDayAssignmentsPayload]) -> list[dict]:
    by_date = {o.date: o.assignments for o in overrides}
    merged = []
    for d in base_days:
        assign = dict(d["assignments"])
        for eid, val in (by_date.get(d["date"]) or {}).items():
            assign[eid] = str(val).strip() if val is not None else "FOLGA"
        merged.append({"date": d["date"], "assignments": assign})
    return merged


def _resolve_cutoff(row, requested: Optional[date], published: bool) -> date:
    start = date.fromisoformat(row["start_date"])
    end = date.fromisoformat(_schedule_end_iso(row))
    today = _today_local()
    floor = max(start, today) if published or today > start else start
    cutoff = requested or floor
    if cutoff < floor and published:
        raise HTTPException(
            status_code=400,
            detail=f"Dias anteriores a {floor.strftime('%d/%m/%Y')} já aconteceram e não podem ser redistribuídos. Escolha uma data de corte a partir de hoje.",
        )
    if cutoff > end:
        raise HTTPException(status_code=400, detail="A data de corte está após o fim da escala.")
    return max(cutoff, start)


def _registered_absence_labels(domain_emps: list[EmployeeConfig]) -> dict[tuple[str, str], str]:
    out: dict[tuple[str, str], str] = {}
    for emp in domain_emps:
        for ab in emp.absences or []:
            try:
                cur = date.fromisoformat(ab["start"])
                end = date.fromisoformat(ab.get("end") or ab["start"])
            except Exception:
                continue
            label = ABSENCE_LABELS.get(str(ab.get("type", "folga")).lower(), ABSENCE_LABELS["folga"])
            while cur <= end:
                out[(emp.id, cur.isoformat())] = label
                cur += timedelta(days=1)
    return out


def _assert_past_locked(base_days: list[dict], new_days: list[dict], cutoff: date, domain_emps: list[EmployeeConfig]):
    """Antes do corte só entra fato documentado (ausência registrada, ex.: atestado retroativo)."""
    abs_labels = _registered_absence_labels(domain_emps)
    new_by_date = {d["date"]: d["assignments"] for d in new_days}
    cut_iso = cutoff.isoformat()
    for d in base_days:
        if d["date"] >= cut_iso:
            continue
        new_assign = new_by_date.get(d["date"], d["assignments"])
        for eid in set(d["assignments"]) | set(new_assign):
            before = str(d["assignments"].get(eid, "FOLGA") or "FOLGA")
            after = str(new_assign.get(eid, "FOLGA") or "FOLGA")
            if before == after or abs_labels.get((eid, d["date"])) == after:
                continue
            raise HTTPException(
                status_code=409,
                detail=(
                    f"O dia {date.fromisoformat(d['date']).strftime('%d/%m/%Y')} é anterior ao corte e não pode ser alterado "
                    f"({before} → {after}). Para registrar um fato passado (ex.: atestado retroativo), lance a ausência em Férias & Atestados."
                ),
            )


def _summarize_audit(audited: dict) -> dict:
    cons = audited["consistency"]
    return {
        "error_count": cons["error_count"],
        "warning_count": cons["warning_count"],
        "issues": cons["issues"][:40],
    }


@app.post("/api/schedules/{schedule_id}/coverage-candidates")
def schedule_coverage_candidates(schedule_id: int, payload: CoverageCandidatesPayload, user: dict = Depends(get_current_user)):
    with get_conn() as conn:
        row = _load_schedule_for_write(conn, schedule_id, user)
        domain_shifts, domain_emps = _load_station_domain_models(conn, row["station_id"])
    schedule_data = json.loads(row["result_json"])
    base_days = _days_from_result_json(row["result_json"])
    draft = _merge_draft_days(base_days, payload.days)
    try:
        return coverage_candidates(schedule_data, draft, domain_shifts, domain_emps, payload.date, payload.shift)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/schedules/{schedule_id}/repair/plan")
def plan_schedule_repair_endpoint(schedule_id: int, payload: RepairPlanPayload, user: dict = Depends(_solver_rate_limited_user)):
    if payload.mode != "auto" and payload.mode not in REPAIR_MODES:
        raise HTTPException(status_code=400, detail="Modo de reparo inválido.")
    with get_conn() as conn:
        row = _load_schedule_for_write(conn, schedule_id, user)
        domain_shifts, domain_emps = _load_station_domain_models(conn, row["station_id"])
        _assert_station_distinct_employees_30d(conn, user, row["station_id"], domain_emps)
        _record_station_employee_usage(conn, row["station_id"], domain_emps)
    published = (row["status"] or "draft") == "published"
    schedule_data = json.loads(row["result_json"])
    repair_emps = apply_carryover_snapshot_to_employees(domain_emps, schedule_data)
    base_days = _days_from_result_json(row["result_json"])
    draft = _merge_draft_days(base_days, payload.days)
    cutoff = _resolve_cutoff(row, payload.cutoff_date, published)
    _assert_past_locked(base_days, draft, cutoff, repair_emps)

    cut_iso = cutoff.isoformat()
    schedule_data["effective_from"] = cut_iso
    base_by_date = {d["date"]: d["assignments"] for d in base_days}
    pinned: dict[tuple[str, str], str] = {}
    for d in draft:
        if d["date"] < cut_iso:
            continue
        for eid, val in d["assignments"].items():
            if str(base_by_date.get(d["date"], {}).get(eid, "FOLGA") or "FOLGA") != val:
                pinned[(eid, d["date"])] = val

    closed_dates_in_sched = {
        d["date"] for d in (schedule_data.get("days") or []) if d.get("is_closed")
    }
    modes = list(REPAIR_LADDER) if payload.mode == "auto" else [payload.mode]
    attempts = []
    chosen = None
    chosen_audit = None
    for mode in modes:
        try:
            plan = plan_schedule_repair(
                draft, domain_shifts, repair_emps, cutoff, mode=mode, pinned=pinned, baseline_days=base_days,
                closed_dates=closed_dates_in_sched,
                allow_8h_revezamento_cct=bool(schedule_data.get("allow_8h_revezamento_cct")),
                max_12x36_shift_minutes=int(schedule_data.get("max_12x36_shift_minutes") or DEFAULT_MAX_12X36_SHIFT_MIN),
                apply_reduced_hour_on_prorogation=bool(schedule_data.get("apply_reduced_hour_on_prorogation", True)),
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        if not plan["feasible"]:
            attempts.append({"mode": mode, "label": REPAIR_MODE_LABELS[mode], "feasible": False, "timed_out": plan["timed_out"]})
            continue
        audited = audit_schedule_consistency(schedule_data, domain_shifts, repair_emps, override_days=plan["days"])
        attempts.append({
            "mode": mode,
            "label": REPAIR_MODE_LABELS[mode],
            "feasible": True,
            "error_count": audited["consistency"]["error_count"],
        })
        chosen, chosen_audit = plan, audited
        break

    if chosen is None:
        return {
            "feasible": False,
            "cutoff_date": cut_iso,
            "attempts": attempts,
            "message": (
                "O cálculo excedeu o tempo limite sem encontrar plano. Tente uma data de corte mais próxima ou repita."
                if any(a.get("timed_out") for a in attempts)
                else "Nenhum plano respeita a CLT com a equipe atual a partir desta data. Remova células fixadas, "
                "revise ausências ou cadastre reforço (folguista/temporário) e tente de novo."
            ),
        }

    names = {e.id: e.name for e in domain_emps}
    diff_future = diff_schedules(base_days, chosen["days"], names, cut_iso)
    past_facts = diff_schedules(
        [d for d in base_days if d["date"] < cut_iso],
        [d for d in chosen["days"] if d["date"] < cut_iso],
        names,
    )
    affected = _mark_urgency(diff_future["affected_employees"])
    return {
        "feasible": True,
        "mode": chosen["mode"],
        "mode_label": chosen["mode_label"],
        "cutoff_date": cut_iso,
        "is_published": published,
        "attempts": attempts,
        "pinned_count": len(pinned),
        "days": chosen["days"],
        "coverage_shortfall": chosen["coverage_shortfall"],
        "fixed_shift_deviations": chosen["fixed_shift_deviations"],
        "audit": _summarize_audit(chosen_audit),
        "total_changes": diff_future["total_changes"],
        "affected_employees": affected,
        "urgent_count": sum(1 for a in affected if a["urgent"] and a["active"]),
        "past_fact_changes": past_facts["affected_employees"],
        "min_notice_hours": MIN_NOTICE_HOURS,
    }


@app.post("/api/schedules/{schedule_id}/retify")
def retify_schedule(schedule_id: int, payload: RetifyPayload, user: dict = Depends(_solver_rate_limited_user)):
    """Aplica alterações numa escala em andamento.

    Publicada: arquiva a versão vigente (hash intacto), grava v+1 com vigência a partir do corte e motivo,
    republica se não houver erro e avisa só quem teve a escala alterada. Se houver erro, v+1 fica em
    rascunho e a equipe continua vendo a última versão publicada.
    """
    _assert_email_verified(user)
    reason = payload.reason.strip()
    with get_conn() as conn:
        row = _load_schedule_for_write(conn, schedule_id, user)
        published = (row["status"] or "draft") == "published"
        if published and len(reason) < 5:
            raise HTTPException(status_code=400, detail="Informe o motivo da retificação (mínimo 5 caracteres). Ele fica no histórico e no aviso à equipe.")
        domain_shifts, domain_emps = _load_station_domain_models(conn, row["station_id"])
        _assert_station_distinct_employees_30d(conn, user, row["station_id"], domain_emps)
        st_row = _load_station_integration_row(conn, row["station_id"])
        schedule_data = json.loads(row["result_json"])
        base_days = _days_from_result_json(row["result_json"])
        new_days = _merge_draft_days(base_days, payload.days)
        cutoff = _resolve_cutoff(row, payload.cutoff_date, published)
        _assert_past_locked(base_days, new_days, cutoff, domain_emps)
        schedule_data["effective_from"] = cutoff.isoformat()

        audited = audit_schedule_consistency(schedule_data, domain_shifts, domain_emps, override_days=new_days)
        names = {e.id: e.name for e in domain_emps}
        diff = diff_schedules(base_days, new_days, names)
        if diff["total_changes"] == 0:
            raise HTTPException(status_code=400, detail="Nenhuma alteração em relação à versão atual.")
        affected = _mark_urgency(diff["affected_employees"])
        now_iso = datetime.now(timezone.utc).isoformat()
        audited["manual_edited"] = True
        audited["manual_edited_by"] = user["username"]
        audited["manual_edited_at"] = now_iso
        audited["effective_from"] = cutoff.isoformat()
        audited["retification_source"] = payload.source

        republished = False
        team_notified: list[dict] = []
        if published:
            _archive_schedule_version(conn, row, user["username"], f"Retificada: {reason}")
            if audited["consistency"]["error_count"] == 0:
                legal_hash = compute_schedule_legal_hash(row["station_id"], audited)
                conn.execute(
                    """
                    UPDATE schedules SET result_json = ?, status = 'published', published_at = ?, published_by = ?, legal_hash = ?,
                           version = version + 1, effective_from = ?, retification_reason = ? WHERE id = ?
                    """,
                    (json.dumps(_freeze_payload(audited)), now_iso, user["username"], legal_hash, cutoff.isoformat(), reason, schedule_id),
                )
                republished = True
            else:
                to_persist = {k: v for k, v in audited.items() if k != "consistency"}
                conn.execute(
                    """
                    UPDATE schedules SET result_json = ?, status = 'draft', published_at = NULL, published_by = NULL, legal_hash = '',
                           version = version + 1, effective_from = ?, retification_reason = ? WHERE id = ?
                    """,
                    (json.dumps(to_persist), cutoff.isoformat(), reason, schedule_id),
                )
        else:
            to_persist = {k: v for k, v in audited.items() if k != "consistency"}
            conn.execute(
                "UPDATE schedules SET result_json = ?, effective_from = ?, retification_reason = ? WHERE id = ?",
                (json.dumps(to_persist), cutoff.isoformat(), reason, schedule_id),
            )
        refreshed = conn.execute("SELECT * FROM schedules WHERE id = ?", (schedule_id,)).fetchone()
        _record_station_employee_usage(conn, row["station_id"], domain_emps)
        if republished:
            team_notified = _notify_schedule_changes(conn, refreshed, affected, reason, cutoff.isoformat())

    enriched = _attach_schedule_metadata(audited, refreshed, row["station_id"])
    integration_dispatch = (
        _dispatch_publication_integrations(st_row, refreshed, domain_shifts, domain_emps, "schedule.retified")
        if republished else {"eligible": False, "reason": "Sem republicação."}
    )
    return {
        **enriched,
        "retification": {
            "was_published": published,
            "republished": republished,
            "kept_as_draft": published and not republished,
            "cutoff_date": cutoff.isoformat(),
            "reason": reason,
            "total_changes": diff["total_changes"],
            "affected_employees": affected,
            "team_notified": team_notified,
        },
        "integration_dispatch": integration_dispatch,
    }


@app.get("/api/schedules/{schedule_id}/versions")
def list_schedule_versions(schedule_id: int, user: dict = Depends(get_current_user)):
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM schedules WHERE id = ?", (schedule_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Escala não encontrada.")
        check_station_access(user, row["station_id"], write=False)
        archived = conn.execute(
            "SELECT id, version, status, legal_hash, published_at, published_by, effective_from, reason, archived_reason, archived_by, archived_at FROM schedule_versions WHERE schedule_id = ? ORDER BY version DESC, id DESC",
            (schedule_id,),
        ).fetchall()
        acks = conn.execute(
            """
            SELECT schedule_version, COUNT(*) AS total,
                   SUM(CASE WHEN acknowledged_at IS NOT NULL THEN 1 ELSE 0 END) AS acked
            FROM crew_notifications WHERE schedule_id = ? GROUP BY schedule_version
            """,
            (schedule_id,),
        ).fetchall()
        pending = conn.execute(
            "SELECT employee_ext_id, title, created_at, urgent FROM crew_notifications WHERE schedule_id = ? AND acknowledged_at IS NULL AND schedule_version = ? ORDER BY created_at",
            (schedule_id, _row_get(row, "version", 1) or 1),
        ).fetchall()
        _, domain_emps = _load_station_domain_models(conn, row["station_id"])
    names = {e.id: e.name for e in domain_emps}
    ack_by_version = {r["schedule_version"]: {"total": r["total"], "acked": r["acked"] or 0} for r in acks}
    current = {
        "version": _row_get(row, "version", 1) or 1,
        "status": row["status"] or "draft",
        "legal_hash": row["legal_hash"] or "",
        "published_at": row["published_at"],
        "published_by": row["published_by"],
        "effective_from": _row_get(row, "effective_from"),
        "reason": _row_get(row, "retification_reason", "") or "",
        "current": True,
    }
    versions = [current] + [{**dict(a), "current": False} for a in archived]
    for v in versions:
        v["team_ack"] = ack_by_version.get(v["version"], {"total": 0, "acked": 0})
    return {
        "schedule_id": schedule_id,
        "versions": versions,
        "pending_acknowledgements": [
            {"employee_id": p["employee_ext_id"], "employee_name": names.get(p["employee_ext_id"], p["employee_ext_id"]),
             "title": p["title"], "created_at": p["created_at"], "urgent": bool(p["urgent"])}
            for p in pending
        ],
    }


# ---------------------------------------------------------------------------
# App do frentista: link pessoal (sem senha), escala própria, avisos com ciência e solicitações
# ---------------------------------------------------------------------------

CREW_REQUEST_TYPES = {
    "folga": "Folga",
    "ferias": "Férias",
    "troca_turno": "Troca de turno",
    "atestado": "Atestado médico",
    "outro": "Outro assunto",
}


class CrewRequestPayload(BaseModel):
    type: str = Field(..., pattern="^(folga|ferias|troca_turno|atestado|outro)$")
    start: date
    end: Optional[date] = None
    desired_shift: str = Field("", max_length=60)
    note: str = Field("", max_length=500)


class CrewRequestDecisionPayload(BaseModel):
    decision: str = Field(..., pattern="^(approve|reject)$")
    response_note: str = Field("", max_length=500)


def _hash_crew_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def get_current_crew(request: Request) -> dict:
    token = (request.headers.get("X-Crew-Token") or "").strip()
    if len(token) < 20:
        raise HTTPException(status_code=401, detail="Link de acesso inválido. Peça um novo link ao seu gerente.")
    with get_conn() as conn:
        acc = conn.execute(
            "SELECT id, station_id, employee_ext_id FROM crew_access WHERE token_hash = ? AND revoked_at IS NULL",
            (_hash_crew_token(token),),
        ).fetchone()
        if not acc:
            raise HTTPException(status_code=401, detail="Link de acesso expirado ou revogado. Peça um novo link ao seu gerente.")
        org = conn.execute(
            """
            SELECT o.status, o.suspended_reason
            FROM stations s
            INNER JOIN organizations o ON o.id = s.organization_id
            WHERE s.id = ?
            """,
            (acc["station_id"],),
        ).fetchone()
        if org and org["status"] == "suspended":
            raise HTTPException(
                status_code=403,
                detail="Acesso temporariamente suspenso para esta organização. Contate o gerente do posto.",
            )
        emp = conn.execute(
            "SELECT ext_id, name, gender, fixed_shift, work_regime, cpf, primary_role, allowed_roles_json FROM employees WHERE station_id = ? AND ext_id = ?",
            (acc["station_id"], acc["employee_ext_id"]),
        ).fetchone()
        if not emp:
            raise HTTPException(status_code=401, detail="Cadastro não encontrado neste posto.")
        conn.execute("UPDATE crew_access SET last_seen_at = ? WHERE id = ?", (datetime.now(timezone.utc).isoformat(), acc["id"]))
    primary_role, allowed_roles = _parse_employee_roles(emp["primary_role"], emp["allowed_roles_json"])
    return {
        "station_id": acc["station_id"],
        "employee_id": emp["ext_id"],
        "name": emp["name"],
        "fixed_shift": emp["fixed_shift"] or "",
        "work_regime": emp["work_regime"] or "5x2",
        "cpf": emp["cpf"] or "",
        "primary_role": primary_role,
        "allowed_roles": allowed_roles,
    }


@app.get("/equipe")
def crew_app_page():
    return FileResponse("static/crew.html")


@app.get("/api/stations/{station_id}/crew")
def list_station_crew_access(station_id: int, user: dict = Depends(get_current_user)):
    check_station_access(user, station_id, write=True)
    with get_conn() as conn:
        emps = conn.execute("SELECT ext_id, name FROM employees WHERE station_id = ? ORDER BY id", (station_id,)).fetchall()
        access = {
            r["employee_ext_id"]: r
            for r in conn.execute(
                "SELECT employee_ext_id, created_at, last_seen_at FROM crew_access WHERE station_id = ? AND revoked_at IS NULL",
                (station_id,),
            ).fetchall()
        }
        pend_acks = {
            r["employee_ext_id"]: r["c"]
            for r in conn.execute(
                "SELECT employee_ext_id, COUNT(*) AS c FROM crew_notifications WHERE station_id = ? AND acknowledged_at IS NULL GROUP BY employee_ext_id",
                (station_id,),
            ).fetchall()
        }
        pend_reqs = conn.execute(
            "SELECT COUNT(*) AS c FROM crew_requests WHERE station_id = ? AND status = 'pending'", (station_id,)
        ).fetchone()["c"]
    return {
        "pending_requests": pend_reqs,
        "employees": [
            {
                "employee_id": e["ext_id"],
                "name": e["name"],
                "has_link": e["ext_id"] in access,
                "link_created_at": access[e["ext_id"]]["created_at"] if e["ext_id"] in access else None,
                "last_seen_at": access[e["ext_id"]]["last_seen_at"] if e["ext_id"] in access else None,
                "pending_acknowledgements": pend_acks.get(e["ext_id"], 0),
            }
            for e in emps
        ],
    }


@app.post("/api/stations/{station_id}/crew/{employee_id}/link")
def create_crew_link(station_id: int, employee_id: str, user: dict = Depends(get_current_user)):
    check_station_access(user, station_id, write=True)
    with get_conn() as conn:
        _assert_org_not_billing_expired(conn, user)
        emp = conn.execute(
            "SELECT ext_id, name FROM employees WHERE station_id = ? AND ext_id = ?", (station_id, employee_id)
        ).fetchone()
        if not emp:
            raise HTTPException(status_code=404, detail="Frentista não encontrado. Salve o cadastro da equipe antes de gerar o link.")
        now_iso = datetime.now(timezone.utc).isoformat()
        conn.execute(
            "UPDATE crew_access SET revoked_at = ? WHERE station_id = ? AND employee_ext_id = ? AND revoked_at IS NULL",
            (now_iso, station_id, employee_id),
        )
        token = secrets.token_urlsafe(32)
        conn.execute(
            "INSERT INTO crew_access (station_id, employee_ext_id, token_hash, created_by, created_at) VALUES (?, ?, ?, ?, ?)",
            (station_id, employee_id, _hash_crew_token(token), user["username"], now_iso),
        )
    # Token vai no fragmento (#) para não aparecer em logs de servidor/proxy nem em cabeçalho Referer.
    return {"employee_id": employee_id, "employee_name": emp["name"], "token": token, "path": f"/equipe#t={token}"}


@app.delete("/api/stations/{station_id}/crew/{employee_id}/link")
def revoke_crew_link(station_id: int, employee_id: str, user: dict = Depends(get_current_user)):
    check_station_access(user, station_id, write=True)
    with get_conn() as conn:
        cur = conn.execute(
            "UPDATE crew_access SET revoked_at = ? WHERE station_id = ? AND employee_ext_id = ? AND revoked_at IS NULL",
            (datetime.now(timezone.utc).isoformat(), station_id, employee_id),
        )
    return {"ok": True, "revoked": cur.rowcount}


def _crew_visible_schedules(conn, station_id: int, employee_id: str) -> list[dict]:
    """Só versões publicadas são oficiais; se a vigente virou rascunho, a equipe segue vendo a última publicada."""
    shift_rows = conn.execute(
        "SELECT name, start_hhmm, end_hhmm FROM shifts WHERE station_id = ?", (station_id,)
    ).fetchall()
    shift_times = {s["name"]: (s["start_hhmm"], s["end_hhmm"]) for s in shift_rows}
    floor_iso = (_today_local() - timedelta(days=7)).isoformat()
    rows = conn.execute(
        "SELECT * FROM schedules WHERE station_id = ? ORDER BY start_date DESC, id DESC LIMIT 12", (station_id,)
    ).fetchall()
    out = []
    for row in rows:
        if _schedule_end_iso(row) < floor_iso:
            continue
        if (row["status"] or "draft") == "published":
            src = {"result_json": row["result_json"], "version": _row_get(row, "version", 1), "published_at": row["published_at"],
                   "effective_from": _row_get(row, "effective_from"), "reason": _row_get(row, "retification_reason", "") or ""}
        else:
            prev = _last_published_version_row(conn, row["id"])
            if prev is None:
                continue
            src = {"result_json": prev["result_json"], "version": prev["version"], "published_at": prev["published_at"],
                   "effective_from": prev["effective_from"], "reason": prev["reason"] or ""}
        data = json.loads(src["result_json"])
        my_days = []
        for d in data.get("days") or []:
            val = str((d.get("assignments") or {}).get(employee_id, "") or "")
            if not val:
                continue
            start_hhmm, end_hhmm = shift_times.get(val, ("", ""))
            my_days.append({
                "date": d["date"],
                "date_br": d.get("date_br") or date.fromisoformat(d["date"]).strftime("%d/%m/%Y"),
                "weekday": d.get("weekday", ""),
                "is_sunday": bool(d.get("is_sunday")),
                "is_holiday": bool(d.get("is_holiday")),
                "is_closed": bool(d.get("is_closed")),
                "holiday_name": d.get("holiday_name", ""),
                "value": val,
                "is_work": val not in NON_WORK_LABELS,
                "start_hhmm": start_hhmm,
                "end_hhmm": end_hhmm,
            })
        if not my_days:
            continue
        out.append({
            "schedule_id": row["id"],
            "version": src["version"] or 1,
            "start_date": row["start_date"],
            "end_date": _schedule_end_iso(row),
            "published_at": src["published_at"],
            "effective_from": src["effective_from"],
            "retification_reason": src["reason"],
            "days": my_days,
        })
    out.sort(key=lambda s: s["start_date"])
    return out[-3:]


@app.get("/api/crew/me")
def crew_me(crew: dict = Depends(get_current_crew)):
    with get_conn() as conn:
        st = conn.execute("SELECT id, name, unit_type FROM stations WHERE id = ?", (crew["station_id"],)).fetchone()
        schedules = _crew_visible_schedules(conn, crew["station_id"], crew["employee_id"])
        unread = conn.execute(
            "SELECT COUNT(*) AS c FROM crew_notifications WHERE station_id = ? AND employee_ext_id = ? AND acknowledged_at IS NULL",
            (crew["station_id"], crew["employee_id"]),
        ).fetchone()["c"]
        shifts = [
            {**dict(s), "role_tag": normalize_role_label(s["role_tag"] or "")}
            for s in conn.execute(
                "SELECT name, start_hhmm, end_hhmm, regime, intrajornada_mode, role_tag FROM shifts WHERE station_id = ? ORDER BY id", (crew["station_id"],)
            ).fetchall()
        ]
    return {
        "station": (
            {"id": st["id"], "name": st["name"], "unit_type": st["unit_type"] or "posto_pista"}
            if st
            else {"id": crew["station_id"], "name": "", "unit_type": "posto_pista"}
        ),
        "employee": {
            "id": crew["employee_id"],
            "name": crew["name"],
            "fixed_shift": crew["fixed_shift"],
            "work_regime": crew.get("work_regime", "5x2"),
            "cpf_masked": _format_cpf_masked(crew["cpf"]),
            "primary_role": crew.get("primary_role", ""),
            "allowed_roles": list(crew.get("allowed_roles") or []),
        },
        "today": _today_local().isoformat(),
        "shifts": shifts,
        "schedules": schedules,
        "pending_acknowledgements": unread,
        "request_types": CREW_REQUEST_TYPES,
    }


@app.get("/api/crew/notifications")
def crew_notifications(crew: dict = Depends(get_current_crew)):
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT id, kind, title, message, payload_json, urgent, created_at, read_at, acknowledged_at FROM crew_notifications WHERE station_id = ? AND employee_ext_id = ? ORDER BY id DESC LIMIT 50",
            (crew["station_id"], crew["employee_id"]),
        ).fetchall()
        conn.execute(
            "UPDATE crew_notifications SET read_at = ? WHERE station_id = ? AND employee_ext_id = ? AND read_at IS NULL",
            (datetime.now(timezone.utc).isoformat(), crew["station_id"], crew["employee_id"]),
        )
    return [
        {**{k: r[k] for k in r.keys() if k != "payload_json"}, "urgent": bool(r["urgent"]), "payload": json.loads(r["payload_json"] or "{}")}
        for r in rows
    ]


@app.post("/api/crew/notifications/{notification_id}/ack")
def crew_ack_notification(notification_id: int, crew: dict = Depends(get_current_crew)):
    with get_conn() as conn:
        row = conn.execute(
            "SELECT id, acknowledged_at FROM crew_notifications WHERE id = ? AND station_id = ? AND employee_ext_id = ?",
            (notification_id, crew["station_id"], crew["employee_id"]),
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Aviso não encontrado.")
        ack_at = row["acknowledged_at"] or datetime.now(timezone.utc).isoformat()
        conn.execute("UPDATE crew_notifications SET acknowledged_at = ? WHERE id = ?", (ack_at, notification_id))
    return {"ok": True, "acknowledged_at": ack_at}


def _crew_request_dict(r) -> dict:
    d = dict(r)
    d["type_label"] = CREW_REQUEST_TYPES.get(d["type"], d["type"])
    return d


@app.get("/api/crew/requests")
def crew_list_requests(crew: dict = Depends(get_current_crew)):
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM crew_requests WHERE station_id = ? AND employee_ext_id = ? ORDER BY id DESC LIMIT 50",
            (crew["station_id"], crew["employee_id"]),
        ).fetchall()
    return [_crew_request_dict(r) for r in rows]


@app.post("/api/crew/requests")
def crew_create_request(payload: CrewRequestPayload, crew: dict = Depends(get_current_crew)):
    end = payload.end or payload.start
    today = _today_local()
    if end < payload.start:
        raise HTTPException(status_code=400, detail="A data final deve ser igual ou posterior à inicial.")
    if (end - payload.start).days > 30:
        raise HTTPException(status_code=400, detail="O período máximo de uma solicitação é de 31 dias.")
    if payload.type == "atestado":
        if payload.start < today - timedelta(days=30):
            raise HTTPException(status_code=400, detail="Atestados com mais de 30 dias devem ser entregues diretamente ao gerente.")
    elif payload.start < today:
        raise HTTPException(status_code=400, detail="Solicitações de folga, férias ou troca precisam ser para hoje ou datas futuras.")
    if payload.type == "ferias" and (end - payload.start).days + 1 < 5:
        raise HTTPException(status_code=400, detail="Pela CLT (Art. 134 §1º), nenhuma parcela de férias pode ter menos de 5 dias corridos.")
    desired = payload.desired_shift.strip()
    with get_conn() as conn:
        if payload.type == "troca_turno":
            shift_rows = conn.execute(
                "SELECT name, regime, role_tag FROM shifts WHERE station_id = ?", (crew["station_id"],)
            ).fetchall()
            shift_meta = {
                r["name"]: {"regime": (r["regime"] or "5x2"), "role_tag": normalize_role_label(r["role_tag"] or "")}
                for r in shift_rows
            }
            if desired not in shift_meta:
                raise HTTPException(status_code=400, detail="Escolha o turno desejado para a troca.")
            emp_regime = crew.get("work_regime", "5x2")
            if shift_meta[desired]["regime"] != emp_regime:
                raise HTTPException(
                    status_code=400,
                    detail=f"Troca não permitida entre regimes diferentes: seu contrato é {emp_regime} e o turno '{desired}' é {shift_meta[desired]['regime']}.",
                )
            req_role = shift_meta[desired]["role_tag"]
            if req_role and not is_role_eligible_for_tag(
                crew.get("primary_role", ""), crew.get("allowed_roles") or [], req_role
            ):
                raise HTTPException(
                    status_code=400,
                    detail=f"Troca não permitida entre cargos incompatíveis: o turno '{desired}' exige o cargo '{req_role}'.",
                )
        dup = conn.execute(
            "SELECT id FROM crew_requests WHERE station_id = ? AND employee_ext_id = ? AND type = ? AND start_date = ? AND end_date = ? AND status = 'pending'",
            (crew["station_id"], crew["employee_id"], payload.type, payload.start.isoformat(), end.isoformat()),
        ).fetchone()
        if dup:
            raise HTTPException(status_code=409, detail="Você já tem uma solicitação igual aguardando resposta.")
        cur = conn.execute(
            """
            INSERT INTO crew_requests (station_id, employee_ext_id, employee_name, type, start_date, end_date, desired_shift, note, status, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?)
            """,
            (crew["station_id"], crew["employee_id"], crew["name"], payload.type, payload.start.isoformat(), end.isoformat(),
             desired, payload.note.strip(), datetime.now(timezone.utc).isoformat()),
        )
        row = conn.execute("SELECT * FROM crew_requests WHERE id = ?", (cur.lastrowid,)).fetchone()
    return _crew_request_dict(row)


@app.post("/api/crew/requests/{request_id}/cancel")
def crew_cancel_request(request_id: int, crew: dict = Depends(get_current_crew)):
    with get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM crew_requests WHERE id = ? AND station_id = ? AND employee_ext_id = ?",
            (request_id, crew["station_id"], crew["employee_id"]),
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Solicitação não encontrada.")
        if row["status"] != "pending":
            raise HTTPException(status_code=400, detail="Só é possível cancelar solicitações ainda não respondidas.")
        conn.execute("UPDATE crew_requests SET status = 'cancelled', decided_at = ? WHERE id = ?", (datetime.now(timezone.utc).isoformat(), request_id))
    return {"ok": True}


@app.get("/api/stations/{station_id}/crew-requests")
def list_station_crew_requests(station_id: int, status: Optional[str] = None, user: dict = Depends(get_current_user)):
    check_station_access(user, station_id, write=False)
    query = "SELECT * FROM crew_requests WHERE station_id = ?"
    params: list = [station_id]
    if status:
        query += " AND status = ?"
        params.append(status)
    query += " ORDER BY CASE status WHEN 'pending' THEN 0 ELSE 1 END, id DESC LIMIT 200"
    with get_conn() as conn:
        rows = conn.execute(query, params).fetchall()
    return [_crew_request_dict(r) for r in rows]


@app.post("/api/crew-requests/{request_id}/decision")
def decide_crew_request(request_id: int, payload: CrewRequestDecisionPayload, user: dict = Depends(get_current_user)):
    with get_conn() as conn:
        req = conn.execute("SELECT * FROM crew_requests WHERE id = ?", (request_id,)).fetchone()
        if not req:
            raise HTTPException(status_code=404, detail="Solicitação não encontrada.")
        check_station_access(user, req["station_id"], write=True)
        _assert_org_not_billing_expired(conn, user)
        if req["status"] != "pending":
            raise HTTPException(status_code=400, detail="Esta solicitação já foi respondida ou cancelada.")

    absence_result = None
    if payload.decision == "approve" and req["type"] in ("folga", "ferias", "atestado"):
        absence_result = create_station_absence(
            req["station_id"],
            StationAbsenceCreatePayload(
                employee_id=req["employee_ext_id"],
                start=date.fromisoformat(req["start_date"]),
                end=date.fromisoformat(req["end_date"]),
                type=req["type"],
                note=f"Solicitação #{req['id']} via app da equipe" + (f" — {req['note']}" if req["note"] else ""),
                apply_to_schedules=True,
            ),
            user,
        )

    now_iso = datetime.now(timezone.utc).isoformat()
    status = "approved" if payload.decision == "approve" else "rejected"
    response_note = payload.response_note.strip()
    with get_conn() as conn:
        conn.execute(
            "UPDATE crew_requests SET status = ?, response_note = ?, decided_by = ?, decided_at = ? WHERE id = ?",
            (status, response_note, user["username"], now_iso, request_id),
        )
        start_br = date.fromisoformat(req["start_date"]).strftime("%d/%m")
        end_br = date.fromisoformat(req["end_date"]).strftime("%d/%m")
        period = start_br if start_br == end_br else f"{start_br} a {end_br}"
        type_label = CREW_REQUEST_TYPES.get(req["type"], req["type"])
        verdict = "aprovada" if status == "approved" else "recusada"
        msg = f"Sua solicitação de {type_label.lower()} ({period}) foi {verdict}."
        if response_note:
            msg += f"\nGerente: {response_note}"
        if status == "approved" and absence_result and absence_result.get("skipped_published_schedules"):
            msg += "\nA escala publicada será retificada e você receberá um novo aviso com as mudanças."
        _insert_crew_notification(
            conn, req["station_id"], req["employee_ext_id"], "request_decision",
            f"Solicitação {verdict}", msg, payload={"request_id": request_id, "status": status},
        )
        updated = conn.execute("SELECT * FROM crew_requests WHERE id = ?", (request_id,)).fetchone()

    return {
        "request": _crew_request_dict(updated),
        "absence_result": absence_result,
        "needs_retification": (absence_result or {}).get("skipped_published_schedules", []),
        "updated_draft_schedules": (absence_result or {}).get("updated_schedules", []),
    }


@app.get("/api/schedules/{schedule_id}/export.json")
def export_schedule_integration_json(
    schedule_id: int,
    competence: Optional[str] = None,
    user: dict = Depends(get_current_user),
):
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM schedules WHERE id = ?", (schedule_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Escala não encontrada.")
        check_station_access(user, row["station_id"], write=False)
        _assert_org_not_billing_expired(conn, user)
        _assert_not_trial_export(conn, user)
        st_row = conn.execute(
            "SELECT id, name, code, billing_status FROM stations WHERE id = ?",
            (row["station_id"],),
        ).fetchone()
        domain_shifts, domain_emps = _load_station_domain_models(conn, row["station_id"])
    return _build_export_json_payload(row, st_row, domain_shifts, domain_emps, competence=competence)


@app.get("/api/schedules/{schedule_id}/export-payroll.csv")
def export_schedule_payroll_csv(
    schedule_id: int,
    competence: Optional[str] = None,
    user: dict = Depends(get_current_user),
):
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM schedules WHERE id = ?", (schedule_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Escala não encontrada.")
        check_station_access(user, row["station_id"], write=False)
        _assert_org_not_billing_expired(conn, user)
        _assert_not_trial_export(conn, user)
        st_row = conn.execute(
            "SELECT id, name, code, billing_status FROM stations WHERE id = ?",
            (row["station_id"],),
        ).fetchone()
        domain_shifts, domain_emps = _load_station_domain_models(conn, row["station_id"])
    payload = _build_export_json_payload(row, st_row, domain_shifts, domain_emps, competence=competence)
    comp_label = competence.strip() if competence else f"{payload['schedule']['start_date']}_a_{payload['schedule']['end_date']}"
    station_name = payload["station"].get("name", f"Posto {row['station_id']}")
    sched_status = payload["schedule"]["status"]
    legal_hash = payload["schedule"]["legal_hash"] or payload["schedule"]["computed_legal_hash"]

    buf = io.StringIO()
    writer = csv.writer(buf, delimiter=";")
    writer.writerow([
        "posto",
        "competencia",
        "chave_integracao",
        "matricula",
        "cpf",
        "nome",
        "genero",
        "turno_padrao",
        "dias_trabalhados",
        "folgas_dsr",
        "ferias_dias",
        "atestado_dias",
        "folga_solic_dias",
        "domingos_trab",
        "feriados_100",
        "horas_noturnas_52m30s",
        "max_horas_semana",
        "trocas_turno",
        "conforme_clt",
        "status_escala",
        "hash_laudo_sha256",
        "regime_jornada",
        "feriados_12x36_compensados",
        "horas_prorrogacao_pos_05h",
        "horas_fictas_noturnas",
        "intrajornada_indenizada_h",
    ])
    for emp in payload["payroll_audit_summary"]:
        conforme = emp.get("conforme_clt")
        if conforme is None:
            conforme = (payload["consistency"]["error_count"] == 0)
        hol_100 = emp.get("holidays_worked_100")
        if hol_100 is None:
            hol_100 = emp.get("holidays_worked", 0)
        writer.writerow([
            station_name,
            comp_label,
            emp.get("integration_key", ""),
            emp.get("registration_code", ""),
            emp.get("cpf", ""),
            emp.get("name", ""),
            emp.get("gender", ""),
            emp.get("fixed_shift", ""),
            emp.get("days_worked", 0),
            emp.get("days_off", 0),
            emp.get("vacation_days", 0),
            emp.get("medical_leave_days", 0),
            emp.get("requested_off_days", 0),
            emp.get("sundays_worked", 0),
            hol_100,
            f"{float(emp.get('night_hours', 0.0)):.2f}",
            f"{float(emp.get('max_weekly_hours', 0.0)):.2f}",
            emp.get("shift_switches", 0),
            "SIM" if conforme else "NAO",
            "PUBLICADA" if sched_status == "published" else "RASCUNHO",
            legal_hash,
            emp.get("work_regime", "5x2"),
            emp.get("holidays_worked_compensated", 0),
            f"{float(emp.get('night_prorogation_hours', 0.0)):.2f}",
            f"{float(emp.get('night_ficta_extra_hours', 0.0)):.2f}",
            f"{float(emp.get('indemnified_break_hours', 0.0)):.2f}",
        ])

    csv_bytes = ("\ufeff" + buf.getvalue()).encode("utf-8")
    safe_comp = re.sub(r"[^0-9A-Za-z_-]+", "-", comp_label)
    return Response(
        content=csv_bytes,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="folha-escala-{schedule_id}-{safe_comp}.csv"'},
    )


@app.get("/api/schedules/{schedule_id}/export-rep.csv")
def export_schedule_rep_csv(
    schedule_id: int,
    competence: Optional[str] = None,
    user: dict = Depends(get_current_user),
):
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM schedules WHERE id = ?", (schedule_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Escala não encontrada.")
        check_station_access(user, row["station_id"], write=False)
        _assert_org_not_billing_expired(conn, user)
        _assert_not_trial_export(conn, user)
        st_row = conn.execute(
            "SELECT id, name, code, billing_status FROM stations WHERE id = ?",
            (row["station_id"],),
        ).fetchone()
        domain_shifts, domain_emps = _load_station_domain_models(conn, row["station_id"])
    payload = _build_export_json_payload(row, st_row, domain_shifts, domain_emps, competence=competence)
    comp_label = competence.strip() if competence else f"{payload['schedule']['start_date']}_a_{payload['schedule']['end_date']}"
    shift_by_name = {s["name"]: s for s in payload["shifts"]}
    sched_status = "PUBLICADA" if payload["schedule"]["status"] == "published" else "RASCUNHO"

    buf = io.StringIO()
    writer = csv.writer(buf, delimiter=";")
    pay_hol_100_12x36 = bool(payload["schedule"].get("pay_holidays_100_in_12x36_cct", False))
    writer.writerow([
        "data",
        "dia_semana",
        "chave_integracao",
        "matricula",
        "cpf",
        "nome",
        "tipo_dia",
        "turno",
        "entrada",
        "saida",
        "intervalo_min",
        "eh_feriado",
        "feriado_nome",
        "status_escala",
        "regime_jornada",
        "intrajornada_modo",
        "feriado_compensado_12x36",
    ])
    for day in payload["daily_assignments"]:
        assigns = day.get("assignments", {})
        for emp in payload["payroll_audit_summary"]:
            val = assigns.get(emp["id"], "FOLGA")
            emp_regime = emp.get("work_regime", "5x2")
            if val == CLOSED_DAY_LABEL or (day.get("is_closed") and val == "FOLGA"):
                day_type = "POSTO_FECHADO"
                shift_info = None
            elif val == "FOLGA":
                day_type = "DSR_FOLGA"
                shift_info = None
            elif val in ABSENCE_LABELS.values():
                day_type = val
                shift_info = None
            else:
                day_type = "TRABALHO"
                shift_info = shift_by_name.get(val)
            is_comp_hol_12 = (
                day_type == "TRABALHO"
                and bool(day.get("is_holiday"))
                and emp_regime == "12x36"
                and not pay_hol_100_12x36
            )
            writer.writerow([
                day["date"],
                day.get("weekday", ""),
                emp.get("integration_key", ""),
                emp.get("registration_code", ""),
                emp.get("cpf", ""),
                emp.get("name", ""),
                day_type,
                val if shift_info else "",
                shift_info["start_hhmm"] if shift_info else "",
                shift_info["end_hhmm"] if shift_info else "",
                shift_info["break_minutes"] if shift_info else 0,
                "SIM" if day.get("is_holiday") else "NAO",
                day.get("holiday_name", ""),
                sched_status,
                emp_regime,
                shift_info.get("intrajornada_mode", "granted") if shift_info else "",
                "SIM" if is_comp_hol_12 else "NAO",
            ])

    csv_bytes = ("\ufeff" + buf.getvalue()).encode("utf-8")
    safe_comp = re.sub(r"[^0-9A-Za-z_-]+", "-", comp_label)
    return Response(
        content=csv_bytes,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="ponto-rep-escala-{schedule_id}-{safe_comp}.csv"'},
    )


@app.get("/api/stations/{station_id}/integrations")
def get_station_integrations(station_id: int, user: dict = Depends(require_admin)):
    check_station_access(user, station_id, write=False)
    with get_conn() as conn:
        org_row = conn.execute("SELECT * FROM organizations WHERE id = ?", (user["organization_id"],)).fetchone()
        org_row = _sync_expired_complimentary_if_needed(conn, org_row)
        st_row = conn.execute(
            """
            SELECT id, name, code, billing_status, integration_webhook_url,
                   integration_webhook_secret, integration_api_token,
                   integration_emails_json, integration_auto_send
            FROM stations WHERE id = ? AND organization_id = ?
            """,
            (station_id, user["organization_id"]),
        ).fetchone()
        if not st_row:
            raise HTTPException(status_code=404, detail="Posto não encontrado.")
        _, domain_emps = _load_station_domain_models(conn, station_id)
    comp = _evaluate_org_complimentary(org_row)
    billing_status = _resolve_station_effective_billing_status(st_row["billing_status"], org_row)
    emp_summary_stub = [
        {"id": e.id, "name": e.name, "cpf": e.cpf, "registration_code": e.registration_code, "active": True}
        for e in domain_emps
    ]
    return {
        "station_id": st_row["id"],
        "station_name": st_row["name"],
        "billing_status": billing_status,
        "is_paid": billing_status == "active",
        "complimentary_active": comp["effective"],
        "complimentary_until": comp["until"],
        "webhook_url": st_row["integration_webhook_url"] or "",
        "has_webhook_secret": bool(st_row["integration_webhook_secret"]),
        "webhook_secret_preview": _mask_secret(st_row["integration_webhook_secret"] or ""),
        "has_api_token": bool(st_row["integration_api_token"]),
        "api_token_preview": _mask_secret(st_row["integration_api_token"] or ""),
        "emails": json.loads(st_row["integration_emails_json"] or "[]"),
        "auto_send": bool(st_row["integration_auto_send"]) and billing_status == "active",
        "pull_endpoint": f"/api/integrations/stations/{station_id}/latest-export.json",
        "integration_readiness": _compute_integration_readiness(station_id, emp_summary_stub),
    }


@app.put("/api/stations/{station_id}/integrations")
def update_station_integrations(
    station_id: int,
    payload: StationIntegrationsPayload,
    user: dict = Depends(require_admin),
):
    check_station_access(user, station_id, write=True)
    webhook_url = _validate_webhook_url(payload.webhook_url)
    cleaned_emails: list[str] = []
    for raw_em in payload.emails:
        em = raw_em.strip().lower()
        if not em:
            continue
        if not _EMAIL_RE.match(em):
            raise HTTPException(status_code=400, detail=f"E-mail inválido para integração: '{raw_em}'.")
        if em not in cleaned_emails:
            cleaned_emails.append(em)

    with get_conn() as conn:
        org_row = conn.execute("SELECT * FROM organizations WHERE id = ?", (user["organization_id"],)).fetchone()
        org_row = _sync_expired_complimentary_if_needed(conn, org_row)
        comp = _evaluate_org_complimentary(org_row)
        org_status = (org_row["status"] if org_row else "trial") or "trial"
        effective_requested_status = "active" if comp["effective"] else payload.billing_status

        if user["role"] != "superadmin" and effective_requested_status == "active" and not comp["effective"] and org_status != "active":
            raise HTTPException(
                status_code=402,
                detail="Ativação de integrações pagas requer assinatura ativa da organização.",
            )

        if payload.auto_send and effective_requested_status != "active":
            raise HTTPException(
                status_code=402,
                detail="Envio automático de webhooks, e-mails e interfaces está disponível apenas para postos pagantes ativos (status 'active').",
            )
        if (payload.rotate_api_token or payload.rotate_webhook_secret) and effective_requested_status != "active":
            raise HTTPException(
                status_code=402,
                detail="Geração de API Token e segredo HMAC de integração requer posto pagante ativo (status 'active').",
            )

        st_row = conn.execute(
            "SELECT id, integration_webhook_secret, integration_api_token FROM stations WHERE id = ? AND organization_id = ?",
            (station_id, user["organization_id"]),
        ).fetchone()
        if not st_row:
            raise HTTPException(status_code=404, detail="Posto não encontrado.")

        api_token = st_row["integration_api_token"] or ""
        plain_api_token = None
        if effective_requested_status == "active" and (payload.rotate_api_token or not api_token):
            api_token = "el_" + secrets.token_urlsafe(30)
            plain_api_token = api_token

        webhook_secret = st_row["integration_webhook_secret"] or ""
        plain_webhook_secret = None
        if effective_requested_status == "active" and (
            payload.rotate_webhook_secret or (webhook_url and not webhook_secret)
        ):
            webhook_secret = "whsec_" + secrets.token_hex(24)
            plain_webhook_secret = webhook_secret

        effective_auto_send = 1 if (payload.auto_send and effective_requested_status == "active") else 0
        conn.execute(
            """
            UPDATE stations
            SET billing_status = ?,
                integration_webhook_url = ?,
                integration_webhook_secret = ?,
                integration_api_token = ?,
                integration_emails_json = ?,
                integration_auto_send = ?
            WHERE id = ? AND organization_id = ?
            """,
            (
                effective_requested_status,
                webhook_url,
                webhook_secret,
                api_token,
                json.dumps(cleaned_emails),
                effective_auto_send,
                station_id,
                user["organization_id"],
            ),
        )

    resp = get_station_integrations(station_id, user)
    if plain_api_token:
        resp["plain_api_token"] = plain_api_token
    if plain_webhook_secret:
        resp["plain_webhook_secret"] = plain_webhook_secret
    return resp


@app.post("/api/stations/{station_id}/integrations/test-webhook")
def test_station_webhook(station_id: int, user: dict = Depends(require_admin)):
    check_station_access(user, station_id, write=True)
    with get_conn() as conn:
        org_row = conn.execute("SELECT * FROM organizations WHERE id = ?", (user["organization_id"],)).fetchone()
        org_row = _sync_expired_complimentary_if_needed(conn, org_row)
        st_row = conn.execute(
            "SELECT id, name, code, billing_status, integration_webhook_url, integration_webhook_secret FROM stations WHERE id = ? AND organization_id = ?",
            (station_id, user["organization_id"]),
        ).fetchone()
        if not st_row:
            raise HTTPException(status_code=404, detail="Posto não encontrado.")
    eff_billing = _resolve_station_effective_billing_status(st_row["billing_status"], org_row)
    if eff_billing != "active":
        raise HTTPException(
            status_code=402,
            detail="Disparo de webhook está bloqueado: recurso exclusivo para postos pagantes ativos.",
        )
    webhook_url = (st_row["integration_webhook_url"] or "").strip()
    if not webhook_url:
        raise HTTPException(status_code=400, detail="Configure e salve uma URL de webhook antes de testar.")
    test_payload = {
        "schema_version": "1.1",
        "event": "integration.test",
        "sent_at": datetime.now(timezone.utc).isoformat(),
        "station": {"id": st_row["id"], "name": st_row["name"], "code": st_row["code"]},
        "message": "Teste de conectividade assinado HMAC-SHA256 do Escala Legal.",
    }
    delivery = _dispatch_webhook(
        webhook_url,
        st_row["integration_webhook_secret"] or "",
        "integration.test",
        test_payload,
    )
    return {"ok": delivery["sent"], "delivery": delivery}


@app.get("/api/integrations/stations/{station_id}/latest-export.json")
def external_pull_latest_export(
    station_id: int,
    request: Request,
    competence: Optional[str] = None,
    published_only: bool = False,
):
    auth_header = request.headers.get("authorization") or ""
    if not auth_header.lower().startswith("bearer "):
        raise HTTPException(status_code=401, detail="Informe o header Authorization: Bearer <API_TOKEN>.")
    provided_token = auth_header[7:].strip()
    if not provided_token:
        raise HTTPException(status_code=401, detail="API Token ausente.")

    with get_conn() as conn:
        st_row = conn.execute(
            """
            SELECT s.id, s.organization_id, s.name, s.code, s.billing_status, s.integration_api_token
            FROM stations s
            WHERE s.id = ?
            """,
            (station_id,),
        ).fetchone()
        if not st_row:
            raise HTTPException(status_code=404, detail="Posto não encontrado.")
        expected_token = st_row["integration_api_token"] or ""
        if not expected_token or not hmac.compare_digest(provided_token, expected_token):
            raise HTTPException(status_code=401, detail="API Token inválido para este posto.")
        org_row = conn.execute("SELECT * FROM organizations WHERE id = ?", (st_row["organization_id"],)).fetchone()
        org_row = _sync_expired_complimentary_if_needed(conn, org_row)
        if org_row and org_row["status"] == "suspended":
            raise HTTPException(
                status_code=403,
                detail=f"Integração API bloqueada: organização suspensa ({org_row['suspended_reason'] or 'contate o suporte'}).",
            )
        eff_billing = _resolve_station_effective_billing_status(st_row["billing_status"], org_row)
        if eff_billing != "active":
            raise HTTPException(
                status_code=402,
                detail="Integração API bloqueada: posto não está com assinatura pagante ativa.",
            )
        row = conn.execute(
            "SELECT * FROM schedules WHERE station_id = ? AND status = 'published' ORDER BY id DESC LIMIT 1",
            (station_id,),
        ).fetchone()
        if not row and not published_only:
            row = conn.execute(
                "SELECT * FROM schedules WHERE station_id = ? ORDER BY id DESC LIMIT 1",
                (station_id,),
            ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Nenhuma escala encontrada para este posto.")
        domain_shifts, domain_emps = _load_station_domain_models(conn, station_id)

    st_export = dict(st_row)
    st_export["billing_status"] = eff_billing
    return _build_export_json_payload(row, st_export, domain_shifts, domain_emps, competence=competence)


@app.get("/api/users")
def list_users(user: dict = Depends(require_admin)):
    org_id = user["organization_id"]
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT u.id, u.username, u.email, u.role, u.station_id, u.organization_id FROM users u WHERE u.organization_id = ? ORDER BY u.id",
            (org_id,),
        ).fetchall()
        st_rows = conn.execute("SELECT id, name FROM stations WHERE organization_id = ? ORDER BY id", (org_id,)).fetchall()
        st_name_by_id = {int(s["id"]): s["name"] for s in st_rows}
        out = []
        for r in rows:
            sids = _get_user_station_ids(conn, r["id"], r["station_id"], r["role"], org_id)
            snames = [st_name_by_id[sid] for sid in sids if sid in st_name_by_id]
            out.append({
                "id": r["id"],
                "username": r["username"],
                "email": r["email"] or "",
                "role": r["role"],
                "organization_id": r["organization_id"],
                "station_id": sids[0] if sids else None,
                "station_ids": sids,
                "station_names": snames,
                "station_name": ", ".join(snames) if snames else None,
            })
    return out


@app.post("/api/users")
def create_user(payload: UserCreatePayload, user: dict = Depends(require_admin)):
    org_id = user["organization_id"]
    email_norm = _normalize_email(payload.email, required=False)
    canon_email = canonicalize_email(email_norm) if email_norm else ""
    uname = payload.username.strip()
    now_iso = datetime.now(timezone.utc).isoformat()
    with get_conn() as conn:
        if email_norm:
            dup_em = conn.execute(
                "SELECT id FROM users WHERE (LOWER(email) = ? AND email != '') OR (canonical_email = ? AND canonical_email != '')",
                (email_norm, canon_email),
            ).fetchone()
            if dup_em:
                raise HTTPException(status_code=400, detail="Este e-mail já está em uso por outro usuário.")
        resolved_ids = _resolve_requested_station_ids(conn, payload.role, payload.station_id, payload.station_ids, org_id)
        primary_sid = resolved_ids[0] if resolved_ids else None
        try:
            cur = conn.execute(
                """
                INSERT INTO users (
                    username, email, canonical_email, password_hash, role, organization_id, station_id,
                    must_change_password, email_verified, email_verified_at, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, 0, 1, ?, ?)
                """,
                (
                    uname,
                    email_norm,
                    canon_email,
                    hash_password(payload.password),
                    payload.role,
                    org_id,
                    primary_sid,
                    now_iso,
                    now_iso,
                ),
            )
            new_uid = cur.lastrowid
            if resolved_ids:
                conn.executemany(
                    "INSERT OR IGNORE INTO user_stations (user_id, station_id) VALUES (?, ?)",
                    [(new_uid, sid) for sid in resolved_ids],
                )
        except DB_INTEGRITY_ERRORS:
            raise HTTPException(status_code=400, detail="Nome de usuário já existe.")
    return {"ok": True, "id": new_uid, "station_ids": resolved_ids}


@app.put("/api/users/{user_id}/stations")
def update_user_stations(user_id: int, payload: UserStationsUpdatePayload, user: dict = Depends(require_admin)):
    org_id = user["organization_id"]
    with get_conn() as conn:
        row = conn.execute(
            "SELECT id, role, organization_id FROM users WHERE id = ?",
            (user_id,),
        ).fetchone()
        if not row or row["organization_id"] != org_id:
            raise HTTPException(status_code=404, detail="Usuário não encontrado nesta organização.")
        if row["role"] in ("admin", "superadmin"):
            raise HTTPException(status_code=400, detail="Administradores já possuem acesso total a todos os postos da organização.")
        resolved_ids = _resolve_requested_station_ids(conn, row["role"], None, payload.station_ids, org_id)
        primary_sid = resolved_ids[0] if resolved_ids else None
        conn.execute("UPDATE users SET station_id = ? WHERE id = ?", (primary_sid, user_id))
        conn.execute("DELETE FROM user_stations WHERE user_id = ?", (user_id,))
        if resolved_ids:
            conn.executemany(
                "INSERT OR IGNORE INTO user_stations (user_id, station_id) VALUES (?, ?)",
                [(user_id, sid) for sid in resolved_ids],
            )
    return {"ok": True, "station_ids": resolved_ids}


@app.post("/api/users/{user_id}/reset-password")
def admin_reset_password(user_id: int, payload: AdminResetPasswordPayload, user: dict = Depends(require_admin)):
    org_id = user["organization_id"]
    with get_conn() as conn:
        row = conn.execute(
            "SELECT id, role, organization_id FROM users WHERE id = ?",
            (user_id,),
        ).fetchone()
        if not row or row["organization_id"] != org_id:
            raise HTTPException(status_code=404, detail="Usuário não encontrado nesta organização.")
        if row["role"] == "superadmin" and user["role"] != "superadmin":
            raise HTTPException(status_code=403, detail="Sem permissão para alterar senha de superadmin.")
        conn.execute(
            "UPDATE users SET password_hash = ?, must_change_password = 0 WHERE id = ?",
            (hash_password(payload.new_password), user_id),
        )
    return {"ok": True}


@app.delete("/api/users/{user_id}")
def delete_user(user_id: int, user: dict = Depends(require_admin)):
    if user_id == user["id"]:
        raise HTTPException(status_code=400, detail="Você não pode excluir o próprio usuário.")
    org_id = user["organization_id"]
    with get_conn() as conn:
        row = conn.execute(
            "SELECT id, role, organization_id FROM users WHERE id = ?",
            (user_id,),
        ).fetchone()
        if not row or row["organization_id"] != org_id:
            raise HTTPException(status_code=404, detail="Usuário não encontrado nesta organização.")
        if row["role"] == "superadmin" and user["role"] != "superadmin":
            raise HTTPException(status_code=403, detail="Sem permissão para excluir um superadmin.")
        conn.execute("DELETE FROM users WHERE id = ? AND organization_id = ?", (user_id, org_id))
    return {"ok": True}


# ---------------------------------------------------------------------------
# Painel Global do Superadmin: parâmetros globais, campanhas e controle de contas
# ---------------------------------------------------------------------------

@app.get("/api/superadmin/settings")
def superadmin_get_settings(user: dict = Depends(require_superadmin)):
    with get_conn() as conn:
        return _get_parsed_app_settings(conn)


@app.put("/api/superadmin/settings")
def superadmin_update_settings(payload: SuperadminSettingsPayload, user: dict = Depends(require_superadmin)):
    with get_conn() as conn:
        if payload.default_trial_days is not None:
            _set_app_setting(conn, "default_trial_days", str(payload.default_trial_days), user["username"])
        if payload.public_signup_enabled is not None:
            _set_app_setting(conn, "public_signup_enabled", "true" if payload.public_signup_enabled else "false", user["username"])
        if payload.active_terms_version is not None:
            ver = payload.active_terms_version.strip()
            if len(ver) < 2:
                raise HTTPException(status_code=400, detail="Versão de termos inválida.")
            _set_app_setting(conn, "active_terms_version", ver, user["username"])
        if payload.default_max_stations_trial is not None:
            _set_app_setting(conn, "default_max_stations_trial", str(payload.default_max_stations_trial), user["username"])
        if payload.support_email is not None:
            em = _normalize_email(payload.support_email, required=True)
            _set_app_setting(conn, "support_email", em, user["username"])
        if payload.signup_org_limit is not None:
            _set_app_setting(conn, "signup_org_limit", str(payload.signup_org_limit), user["username"])
        return _get_parsed_app_settings(conn)


def _format_campaign_row(r) -> dict:
    d = dict(r)
    d["active"] = bool(d.get("active"))
    d["expired"] = _is_campaign_expired(d.get("valid_until"))
    d["exhausted"] = d["max_uses"] is not None and int(d.get("uses_count") or 0) >= int(d["max_uses"])
    return d


@app.get("/api/superadmin/campaigns")
def superadmin_list_campaigns(user: dict = Depends(require_superadmin)):
    with get_conn() as conn:
        rows = conn.execute("SELECT * FROM promo_campaigns ORDER BY id DESC").fetchall()
    return [_format_campaign_row(r) for r in rows]


@app.post("/api/superadmin/campaigns")
def superadmin_create_campaign(payload: PromoCampaignCreatePayload, user: dict = Depends(require_superadmin)):
    code = re.sub(r"\s+", "", payload.code.strip().upper())
    if len(code) < 2:
        raise HTTPException(status_code=400, detail="Informe um código promocional válido (mínimo 2 caracteres).")
    valid_until = (payload.valid_until or "").strip() or None
    if valid_until:
        try:
            date.fromisoformat(valid_until[:10])
        except Exception:
            raise HTTPException(status_code=400, detail="Data de validade inválida. Use o formato YYYY-MM-DD.")
    now_iso = datetime.now(timezone.utc).isoformat()
    with get_conn() as conn:
        dup = conn.execute("SELECT id FROM promo_campaigns WHERE UPPER(code) = ?", (code,)).fetchone()
        if dup:
            raise HTTPException(status_code=400, detail=f"Já existe uma campanha com o código '{code}'.")
        cur = conn.execute(
            """
            INSERT INTO promo_campaigns (code, description, extra_trial_days, grant_plan, grant_max_stations,
                                         discount_percent, max_uses, uses_count, valid_until, active, created_by, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?, ?)
            """,
            (
                code,
                payload.description.strip(),
                payload.extra_trial_days,
                payload.grant_plan.strip(),
                payload.grant_max_stations,
                payload.discount_percent,
                payload.max_uses,
                valid_until,
                1 if payload.active else 0,
                user["username"],
                now_iso,
            ),
        )
        row = conn.execute("SELECT * FROM promo_campaigns WHERE id = ?", (cur.lastrowid,)).fetchone()
    return _format_campaign_row(row)


@app.put("/api/superadmin/campaigns/{campaign_id}")
def superadmin_update_campaign(
    campaign_id: int,
    payload: PromoCampaignUpdatePayload,
    user: dict = Depends(require_superadmin),
):
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM promo_campaigns WHERE id = ?", (campaign_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Campanha promocional não encontrada.")
        desc = payload.description.strip() if payload.description is not None else row["description"]
        extra_days = payload.extra_trial_days if payload.extra_trial_days is not None else row["extra_trial_days"]
        grant_plan = payload.grant_plan.strip() if payload.grant_plan is not None else row["grant_plan"]
        grant_max = payload.grant_max_stations if payload.grant_max_stations is not None else row["grant_max_stations"]
        discount = payload.discount_percent if payload.discount_percent is not None else row["discount_percent"]
        max_uses = payload.max_uses if payload.max_uses is not None else row["max_uses"]
        active = (1 if payload.active else 0) if payload.active is not None else row["active"]
        if payload.valid_until is not None:
            vu = payload.valid_until.strip() or None
            if vu:
                try:
                    date.fromisoformat(vu[:10])
                except Exception:
                    raise HTTPException(status_code=400, detail="Data de validade inválida. Use YYYY-MM-DD.")
            valid_until = vu
        else:
            valid_until = row["valid_until"]

        conn.execute(
            """
            UPDATE promo_campaigns
            SET description = ?, extra_trial_days = ?, grant_plan = ?, grant_max_stations = ?,
                discount_percent = ?, max_uses = ?, valid_until = ?, active = ?
            WHERE id = ?
            """,
            (desc, extra_days, grant_plan, grant_max, discount, max_uses, valid_until, active, campaign_id),
        )
        updated = conn.execute("SELECT * FROM promo_campaigns WHERE id = ?", (campaign_id,)).fetchone()
    return _format_campaign_row(updated)


@app.delete("/api/superadmin/campaigns/{campaign_id}")
def superadmin_delete_campaign(campaign_id: int, user: dict = Depends(require_superadmin)):
    with get_conn() as conn:
        cur = conn.execute("DELETE FROM promo_campaigns WHERE id = ?", (campaign_id,))
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="Campanha promocional não encontrada.")
    return {"ok": True}


@app.get("/api/superadmin/waitlist")
def superadmin_list_waitlist(
    status: Optional[str] = None,
    user: dict = Depends(require_superadmin),
):
    status_filter = (status or "").strip().lower()
    if status_filter and status_filter not in WAITLIST_VALID_STATUSES:
        raise HTTPException(
            status_code=400,
            detail=f"Status inválido. Use um dos valores: {', '.join(WAITLIST_VALID_STATUSES)}.",
        )
    with get_conn() as conn:
        if status_filter:
            rows = conn.execute(
                "SELECT * FROM waitlist_leads WHERE status = ? ORDER BY created_at DESC, id DESC",
                (status_filter,),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM waitlist_leads ORDER BY created_at DESC, id DESC"
            ).fetchall()
        count_rows = conn.execute(
            "SELECT status, COUNT(*) AS c FROM waitlist_leads GROUP BY status"
        ).fetchall()
    counts_by_status = {st: 0 for st in WAITLIST_VALID_STATUSES}
    for r in count_rows:
        st = r["status"]
        if st in counts_by_status:
            counts_by_status[st] = int(r["c"] or 0)
    total_count = sum(counts_by_status.values())
    return {
        "leads": [_format_waitlist_lead(r) for r in rows],
        "pending_count": counts_by_status["pending"],
        "total_count": total_count,
        "counts_by_status": counts_by_status,
    }


@app.put("/api/superadmin/waitlist/{lead_id}")
def superadmin_update_waitlist_lead(
    lead_id: int,
    payload: WaitlistLeadUpdatePayload,
    user: dict = Depends(require_superadmin),
):
    now_iso = datetime.now(timezone.utc).isoformat()
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM waitlist_leads WHERE id = ?", (lead_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Lead da fila de espera não encontrado.")
        new_status = payload.status if payload.status is not None else row["status"]
        new_notes = payload.notes.strip() if payload.notes is not None else (row["notes"] or "")
        conn.execute(
            "UPDATE waitlist_leads SET status = ?, notes = ?, updated_at = ? WHERE id = ?",
            (new_status, new_notes, now_iso, lead_id),
        )
        updated = conn.execute("SELECT * FROM waitlist_leads WHERE id = ?", (lead_id,)).fetchone()
    return _format_waitlist_lead(updated)


@app.delete("/api/superadmin/waitlist/{lead_id}")
def superadmin_delete_waitlist_lead(lead_id: int, user: dict = Depends(require_superadmin)):
    with get_conn() as conn:
        cur = conn.execute("DELETE FROM waitlist_leads WHERE id = ?", (lead_id,))
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="Lead da fila de espera não encontrado.")
    return {"ok": True}


# ---------------------------------------------------------------------------
# Suporte In-App (Clientes + Superadmin) e Painel de Lançamento
# ---------------------------------------------------------------------------

_SUPPORT_SELECT_SQL = """
    SELECT sr.*,
           COALESCE(o.name, '') AS organization_name,
           COALESCE(s.name, '') AS station_name
    FROM support_requests sr
    LEFT JOIN organizations o ON o.id = sr.organization_id
    LEFT JOIN stations s ON s.id = sr.station_id
"""


@app.post("/api/support/requests", status_code=201)
def create_client_support_request(
    payload: SupportRequestCreatePayload,
    request: Request,
    user: dict = Depends(get_current_user),
):
    ip = _get_client_ip(request)
    _check_public_rate_limit(
        "support",
        f"{user['id']}:{ip}",
        MAX_SUPPORT_PER_IP,
        "Muitos chamados enviados em pouco tempo. Aguarde alguns minutos ou escreva para o e-mail de suporte.",
    )
    subject = re.sub(r"\s+", " ", payload.subject.strip())
    message = payload.message.strip()
    if len(subject) < 3:
        raise HTTPException(status_code=400, detail="Informe um assunto com pelo menos 3 caracteres.")
    if len(message) < 5:
        raise HTTPException(status_code=400, detail="Descreva sua dúvida ou problema com pelo menos 5 caracteres.")
    phone = _normalize_whatsapp(payload.requester_phone)
    context_view = re.sub(r"[^a-zA-Z0-9_\-/]", "", (payload.context_view or "").strip())[:60]
    org_id = user.get("organization_id")
    now_iso = datetime.now(timezone.utc).isoformat()

    with get_conn() as conn:
        station_id = payload.station_id
        station_name = ""
        if station_id is not None:
            st = conn.execute(
                "SELECT id, name, organization_id FROM stations WHERE id = ?",
                (station_id,),
            ).fetchone()
            if not st:
                raise HTTPException(status_code=404, detail="Posto não encontrado.")
            if st["organization_id"] != org_id:
                raise HTTPException(status_code=403, detail="Sem permissão para este posto.")
            if user["role"] not in ("admin", "superadmin"):
                allowed_ids = user.get("station_ids") or []
                if station_id not in allowed_ids:
                    raise HTTPException(status_code=403, detail="Sem permissão para este posto.")
            station_name = st["name"] or ""

        org_row = (
            conn.execute("SELECT name FROM organizations WHERE id = ?", (org_id,)).fetchone()
            if org_id is not None
            else None
        )
        org_name = org_row["name"] if org_row else ""
        settings = _get_parsed_app_settings(conn)
        support_email = settings["support_email"]

        cur = conn.execute(
            """
            INSERT INTO support_requests (
                organization_id, station_id, user_id, requester_name, requester_email,
                requester_phone, category, subject, message, context_view,
                status, priority, admin_notes, created_at, updated_at, resolved_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'open', 'normal', '', ?, ?, NULL)
            """,
            (
                org_id,
                station_id,
                user["id"],
                user["username"],
                user.get("email") or "",
                phone,
                payload.category,
                subject,
                message,
                context_view,
                now_iso,
                now_iso,
            ),
        )
        row = conn.execute(f"{_SUPPORT_SELECT_SQL} WHERE sr.id = ?", (cur.lastrowid,)).fetchone()

    mail_res = _dispatch_support_email(
        support_email=support_email,
        request_id=int(row["id"]),
        requester_name=row["requester_name"],
        requester_email=row["requester_email"],
        requester_phone=row["requester_phone"],
        organization_name=org_name,
        station_name=station_name,
        category=row["category"],
        subject_line=row["subject"],
        message=row["message"],
        context_view=row["context_view"],
    )
    return {
        "ok": True,
        "request": _format_support_request(row, include_admin_fields=False),
        "support_email": support_email,
        "email_dispatched": bool(mail_res.get("sent")),
    }


@app.get("/api/support/requests/mine")
def list_my_support_requests(user: dict = Depends(get_current_user)):
    org_id = user.get("organization_id")
    with get_conn() as conn:
        settings = _get_parsed_app_settings(conn)
        if org_id is None:
            rows = []
        else:
            rows = conn.execute(
                f"{_SUPPORT_SELECT_SQL} WHERE sr.organization_id = ? ORDER BY sr.created_at DESC, sr.id DESC LIMIT 50",
                (org_id,),
            ).fetchall()
    return {
        "requests": [_format_support_request(r, include_admin_fields=False) for r in rows],
        "support_email": settings["support_email"],
    }


@app.get("/api/superadmin/support-requests")
def superadmin_list_support_requests(
    status: Optional[str] = None,
    category: Optional[str] = None,
    q: Optional[str] = None,
    organization_id: Optional[int] = None,
    user: dict = Depends(require_superadmin),
):
    status_filter = (status or "").strip().lower()
    if status_filter and status_filter not in SUPPORT_VALID_STATUSES:
        raise HTTPException(
            status_code=400,
            detail=f"Status inválido. Use: {', '.join(SUPPORT_VALID_STATUSES)}.",
        )
    category_filter = (category or "").strip().lower()
    if category_filter and category_filter not in SUPPORT_VALID_CATEGORIES:
        raise HTTPException(
            status_code=400,
            detail=f"Categoria inválida. Use: {', '.join(SUPPORT_VALID_CATEGORIES)}.",
        )
    q_filter = (q or "").strip().lower()
    now_dt = datetime.now(timezone.utc)
    iso_7d = (now_dt - timedelta(days=7)).isoformat()
    iso_30d = (now_dt - timedelta(days=30)).isoformat()

    query = f"{_SUPPORT_SELECT_SQL} WHERE 1=1"
    params: list = []
    if status_filter:
        query += " AND sr.status = ?"
        params.append(status_filter)
    if category_filter:
        query += " AND sr.category = ?"
        params.append(category_filter)
    if organization_id is not None:
        query += " AND sr.organization_id = ?"
        params.append(organization_id)
    query += " ORDER BY sr.created_at DESC, sr.id DESC LIMIT 300"

    with get_conn() as conn:
        rows = conn.execute(query, params).fetchall()
        cnt_row = conn.execute(
            """
            SELECT COUNT(*) AS total,
                   SUM(CASE WHEN status = 'open' THEN 1 ELSE 0 END) AS open_c,
                   SUM(CASE WHEN status = 'in_progress' THEN 1 ELSE 0 END) AS in_progress_c,
                   SUM(CASE WHEN status = 'resolved' THEN 1 ELSE 0 END) AS resolved_c,
                   SUM(CASE WHEN created_at >= ? THEN 1 ELSE 0 END) AS last_7d,
                   SUM(CASE WHEN created_at >= ? THEN 1 ELSE 0 END) AS last_30d
            FROM support_requests
            """,
            (iso_7d, iso_30d),
        ).fetchone()

    items = [_format_support_request(r, include_admin_fields=True) for r in rows]
    if q_filter:
        items = [
            it
            for it in items
            if q_filter
            in " ".join(
                [
                    it["requester_name"],
                    it["requester_email"],
                    it["requester_phone"],
                    it["organization_name"],
                    it["station_name"],
                    it["subject"],
                    it["message"],
                    it["admin_notes"],
                    it["category"],
                ]
            ).lower()
        ]

    counts = {
        "total": int((cnt_row["total"] if cnt_row else 0) or 0),
        "open": int((cnt_row["open_c"] if cnt_row else 0) or 0),
        "in_progress": int((cnt_row["in_progress_c"] if cnt_row else 0) or 0),
        "resolved": int((cnt_row["resolved_c"] if cnt_row else 0) or 0),
        "last_7d": int((cnt_row["last_7d"] if cnt_row else 0) or 0),
        "last_30d": int((cnt_row["last_30d"] if cnt_row else 0) or 0),
    }
    return {"requests": items, "counts": counts}


@app.post("/api/superadmin/support-requests", status_code=201)
def superadmin_create_support_request(
    payload: SuperadminSupportRequestCreatePayload,
    user: dict = Depends(require_superadmin),
):
    req_name = re.sub(r"\s+", " ", payload.requester_name.strip())
    if len(req_name) < 2:
        raise HTTPException(status_code=400, detail="Informe o nome do solicitante (mínimo 2 caracteres).")
    subject = re.sub(r"\s+", " ", payload.subject.strip())
    message = payload.message.strip()
    if len(subject) < 3:
        raise HTTPException(status_code=400, detail="Informe um assunto com pelo menos 3 caracteres.")
    if len(message) < 3:
        raise HTTPException(status_code=400, detail="Informe a descrição do atendimento.")
    req_email = _normalize_email(payload.requester_email, required=False)
    req_phone = _normalize_whatsapp(payload.requester_phone)
    context_view = re.sub(r"[^a-zA-Z0-9_\-/]", "", (payload.context_view or "externo").strip())[:60] or "externo"
    now_iso = datetime.now(timezone.utc).isoformat()
    resolved_at = now_iso if payload.status == "resolved" else None

    with get_conn() as conn:
        org_id = payload.organization_id
        station_id = payload.station_id
        if org_id is not None:
            org_row = conn.execute("SELECT id FROM organizations WHERE id = ?", (org_id,)).fetchone()
            if not org_row:
                raise HTTPException(status_code=404, detail="Organização não encontrada.")
        if station_id is not None:
            st_row = conn.execute("SELECT id, organization_id FROM stations WHERE id = ?", (station_id,)).fetchone()
            if not st_row:
                raise HTTPException(status_code=404, detail="Posto não encontrado.")
            if org_id is not None and int(st_row["organization_id"]) != int(org_id):
                raise HTTPException(status_code=400, detail="O posto informado não pertence à organização selecionada.")
            if org_id is None:
                org_id = int(st_row["organization_id"])

        cur = conn.execute(
            """
            INSERT INTO support_requests (
                organization_id, station_id, user_id, requester_name, requester_email,
                requester_phone, category, subject, message, context_view,
                status, priority, admin_notes, created_at, updated_at, resolved_at
            )
            VALUES (?, ?, NULL, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                org_id,
                station_id,
                req_name,
                req_email,
                req_phone,
                payload.category,
                subject,
                message,
                context_view,
                payload.status,
                payload.priority,
                payload.admin_notes.strip(),
                now_iso,
                now_iso,
                resolved_at,
            ),
        )
        row = conn.execute(f"{_SUPPORT_SELECT_SQL} WHERE sr.id = ?", (cur.lastrowid,)).fetchone()
    return _format_support_request(row, include_admin_fields=True)


@app.put("/api/superadmin/support-requests/{request_id}")
def superadmin_update_support_request(
    request_id: int,
    payload: SuperadminSupportRequestUpdatePayload,
    user: dict = Depends(require_superadmin),
):
    now_iso = datetime.now(timezone.utc).isoformat()
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM support_requests WHERE id = ?", (request_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Chamado de suporte não encontrado.")
        new_status = payload.status if payload.status is not None else row["status"]
        new_priority = payload.priority if payload.priority is not None else row["priority"]
        new_notes = payload.admin_notes.strip() if payload.admin_notes is not None else (row["admin_notes"] or "")
        if new_status == "resolved":
            new_resolved_at = row["resolved_at"] or now_iso
        else:
            new_resolved_at = None
        conn.execute(
            """
            UPDATE support_requests
            SET status = ?, priority = ?, admin_notes = ?, updated_at = ?, resolved_at = ?
            WHERE id = ?
            """,
            (new_status, new_priority, new_notes, now_iso, new_resolved_at, request_id),
        )
        updated = conn.execute(f"{_SUPPORT_SELECT_SQL} WHERE sr.id = ?", (request_id,)).fetchone()
    return _format_support_request(updated, include_admin_fields=True)


@app.delete("/api/superadmin/support-requests/{request_id}")
def superadmin_delete_support_request(request_id: int, user: dict = Depends(require_superadmin)):
    with get_conn() as conn:
        cur = conn.execute("DELETE FROM support_requests WHERE id = ?", (request_id,))
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="Chamado de suporte não encontrado.")
    return {"ok": True}


# ---------------------------------------------------------------------------
# Feedback do Beta (Clientes + Superadmin + Convite por E-mail)
# ---------------------------------------------------------------------------

_BETA_FEEDBACK_SELECT_SQL = """
    SELECT bf.*,
           COALESCE(o.name, '') AS organization_name,
           COALESCE(s.name, '') AS station_name
    FROM beta_feedback bf
    LEFT JOIN organizations o ON o.id = bf.organization_id
    LEFT JOIN stations s ON s.id = bf.station_id
"""


@app.post("/api/beta-feedback", status_code=201)
def create_beta_feedback(
    payload: BetaFeedbackCreatePayload,
    request: Request,
    user: dict = Depends(get_current_user),
):
    ip = _get_client_ip(request)
    _check_public_rate_limit(
        "beta_feedback",
        f"{user['id']}:{ip}",
        MAX_FEEDBACK_PER_IP,
        "Muitas avaliações enviadas em pouco tempo. Aguarde alguns minutos antes de tentar novamente.",
    )
    best_part = payload.best_part.strip()
    improvement_or_blocker = payload.improvement_or_blocker.strip()
    org_id = user.get("organization_id")
    now_iso = datetime.now(timezone.utc).isoformat()

    with get_conn() as conn:
        station_id = payload.station_id
        station_name = ""
        if station_id is not None:
            st = conn.execute(
                "SELECT id, name, organization_id FROM stations WHERE id = ?",
                (station_id,),
            ).fetchone()
            if not st:
                raise HTTPException(status_code=404, detail="Posto não encontrado.")
            if st["organization_id"] != org_id:
                raise HTTPException(status_code=403, detail="Sem permissão para este posto.")
            if user["role"] not in ("admin", "superadmin"):
                allowed_ids = user.get("station_ids") or []
                if station_id not in allowed_ids:
                    raise HTTPException(status_code=403, detail="Sem permissão para este posto.")
            station_name = st["name"] or ""

        org_row = (
            conn.execute("SELECT name FROM organizations WHERE id = ?", (org_id,)).fetchone()
            if org_id is not None
            else None
        )
        org_name = org_row["name"] if org_row else ""
        settings = _get_parsed_app_settings(conn)
        support_email = settings["support_email"]

        cur = conn.execute(
            """
            INSERT INTO beta_feedback (
                organization_id, station_id, user_id, respondent_name, respondent_email,
                rating, would_subscribe, best_part, improvement_or_blocker,
                trigger_context, admin_notes, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '', ?)
            """,
            (
                org_id,
                station_id,
                user["id"],
                user["username"],
                user.get("email") or "",
                int(payload.rating),
                payload.would_subscribe,
                best_part,
                improvement_or_blocker,
                payload.trigger_context,
                now_iso,
            ),
        )
        row = conn.execute(f"{_BETA_FEEDBACK_SELECT_SQL} WHERE bf.id = ?", (cur.lastrowid,)).fetchone()

    mail_res = _dispatch_beta_feedback_email(
        support_email=support_email,
        feedback_id=int(row["id"]),
        organization_name=org_name,
        station_name=station_name,
        respondent_name=row["respondent_name"],
        respondent_email=row["respondent_email"],
        rating=int(row["rating"]),
        would_subscribe=row["would_subscribe"],
        best_part=row["best_part"],
        improvement_or_blocker=row["improvement_or_blocker"],
        trigger_context=row["trigger_context"],
    )
    return {
        "ok": True,
        "feedback": _format_beta_feedback(row, include_admin_fields=False),
        "email_dispatched": bool(mail_res.get("sent")),
    }


@app.get("/api/beta-feedback/mine")
def list_my_beta_feedback(user: dict = Depends(get_current_user)):
    org_id = user.get("organization_id")
    with get_conn() as conn:
        if org_id is None:
            rows = []
        else:
            rows = conn.execute(
                f"{_BETA_FEEDBACK_SELECT_SQL} WHERE bf.organization_id = ? ORDER BY bf.created_at DESC, bf.id DESC LIMIT 50",
                (org_id,),
            ).fetchall()
    return {
        "submitted": len(rows) > 0,
        "count": len(rows),
        "feedbacks": [_format_beta_feedback(r, include_admin_fields=False) for r in rows],
    }


@app.get("/api/superadmin/beta-feedback")
def superadmin_list_beta_feedback(
    would_subscribe: Optional[str] = None,
    q: Optional[str] = None,
    organization_id: Optional[int] = None,
    user: dict = Depends(require_superadmin),
):
    intent_filter = (would_subscribe or "").strip().lower()
    if intent_filter and intent_filter not in BETA_FEEDBACK_VALID_INTENTS:
        raise HTTPException(
            status_code=400,
            detail=f"Filtro would_subscribe inválido. Use: {', '.join(BETA_FEEDBACK_VALID_INTENTS)}.",
        )
    q_filter = (q or "").strip().lower()

    query = f"{_BETA_FEEDBACK_SELECT_SQL} WHERE 1=1"
    params: list = []
    if intent_filter:
        query += " AND bf.would_subscribe = ?"
        params.append(intent_filter)
    if organization_id is not None:
        query += " AND bf.organization_id = ?"
        params.append(organization_id)
    query += " ORDER BY bf.created_at DESC, bf.id DESC LIMIT 300"

    with get_conn() as conn:
        rows = conn.execute(query, params).fetchall()
        cnt_row = conn.execute(
            """
            SELECT COUNT(*) AS total,
                   AVG(rating) AS avg_r,
                   SUM(CASE WHEN would_subscribe = 'sim' THEN 1 ELSE 0 END) AS sim_c,
                   SUM(CASE WHEN would_subscribe = 'talvez' THEN 1 ELSE 0 END) AS talvez_c,
                   SUM(CASE WHEN would_subscribe = 'nao' THEN 1 ELSE 0 END) AS nao_c
            FROM beta_feedback
            """
        ).fetchone()
        resp_row = conn.execute(
            """
            SELECT COUNT(DISTINCT bf.organization_id) AS c
            FROM beta_feedback bf
            INNER JOIN organizations o ON o.id = bf.organization_id
            WHERE NOT EXISTS (
                SELECT 1 FROM users u
                WHERE u.organization_id = o.id AND u.role = 'superadmin'
            )
            """
        ).fetchone()
        customer_orgs_total = _count_customer_organizations(conn)

    items = [_format_beta_feedback(r, include_admin_fields=True) for r in rows]
    if q_filter:
        items = [
            it
            for it in items
            if q_filter
            in " ".join(
                [
                    it["organization_name"],
                    it["station_name"],
                    it["respondent_name"],
                    it["respondent_email"],
                    it["best_part"],
                    it["improvement_or_blocker"],
                    it["admin_notes"],
                    it["trigger_context"],
                    it["would_subscribe"],
                ]
            ).lower()
        ]

    total = int((cnt_row["total"] if cnt_row else 0) or 0)
    avg_rating = round(float(cnt_row["avg_r"]), 2) if cnt_row and cnt_row["avg_r"] is not None else None
    orgs_responded = int((resp_row["c"] if resp_row else 0) or 0)
    orgs_pending = max(0, customer_orgs_total - orgs_responded)

    counts = {
        "total": total,
        "avg_rating": avg_rating,
        "sim": int((cnt_row["sim_c"] if cnt_row else 0) or 0),
        "talvez": int((cnt_row["talvez_c"] if cnt_row else 0) or 0),
        "nao": int((cnt_row["nao_c"] if cnt_row else 0) or 0),
        "orgs_responded": orgs_responded,
        "orgs_pending": orgs_pending,
    }
    return {"feedbacks": items, "counts": counts}


@app.put("/api/superadmin/beta-feedback/{feedback_id}")
def superadmin_update_beta_feedback(
    feedback_id: int,
    payload: SuperadminBetaFeedbackUpdatePayload,
    user: dict = Depends(require_superadmin),
):
    with get_conn() as conn:
        row = conn.execute("SELECT id FROM beta_feedback WHERE id = ?", (feedback_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Feedback do beta não encontrado.")
        conn.execute(
            "UPDATE beta_feedback SET admin_notes = ? WHERE id = ?",
            (payload.admin_notes.strip(), feedback_id),
        )
        updated = conn.execute(f"{_BETA_FEEDBACK_SELECT_SQL} WHERE bf.id = ?", (feedback_id,)).fetchone()
    return _format_beta_feedback(updated, include_admin_fields=True)


@app.delete("/api/superadmin/beta-feedback/{feedback_id}")
def superadmin_delete_beta_feedback(feedback_id: int, user: dict = Depends(require_superadmin)):
    with get_conn() as conn:
        cur = conn.execute("DELETE FROM beta_feedback WHERE id = ?", (feedback_id,))
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="Feedback do beta não encontrado.")
    return {"ok": True}


@app.post("/api/superadmin/organizations/{org_id}/send-feedback-email")
def superadmin_send_feedback_email(
    org_id: int,
    request: Request,
    user: dict = Depends(require_superadmin),
):
    with get_conn() as conn:
        org_row = conn.execute("SELECT * FROM organizations WHERE id = ?", (org_id,)).fetchone()
        if not org_row:
            raise HTTPException(status_code=404, detail="Organização não encontrada.")
        admin_rows = conn.execute(
            """
            SELECT username, email
            FROM users
            WHERE organization_id = ? AND role = 'admin' AND email != ''
            ORDER BY id ASC
            """,
            (org_id,),
        ).fetchall()
        if not admin_rows:
            admin_rows = conn.execute(
                """
                SELECT username, email
                FROM users
                WHERE organization_id = ? AND email != ''
                ORDER BY id ASC
                """,
                (org_id,),
            ).fetchall()
        recipients = []
        seen_emails: set[str] = set()
        first_name = ""
        for ar in admin_rows:
            em = (ar["email"] or "").strip().lower()
            if em and em not in seen_emails:
                seen_emails.add(em)
                recipients.append(em)
                if not first_name:
                    first_name = (ar["username"] or "").strip()
        if not recipients:
            raise HTTPException(
                status_code=400,
                detail="Esta organização não possui administrador com e-mail cadastrado.",
            )
        settings = _get_parsed_app_settings(conn)
        support_email = settings["support_email"]
        org_name = org_row["name"]

    base_url = (os.environ.get("APP_BASE_URL") or str(request.base_url)).strip().rstrip("/")
    feedback_url = f"{base_url}#feedback" if base_url.endswith("/app") else f"{base_url}/app#feedback"
    try:
        mail_res = send_beta_feedback_invitation_email(
            recipients,
            organization_name=org_name,
            recipient_name=first_name if len(recipients) == 1 else "",
            feedback_url=feedback_url,
            support_email=support_email,
        )
    except Exception:
        mail_res = {"sent": False, "provider": "error", "error": "Falha ao enviar e-mail."}

    if not mail_res.get("sent"):
        raise HTTPException(
            status_code=502,
            detail="Não foi possível enviar o e-mail de pedido de feedback no momento. Tente novamente em instantes.",
        )

    now_iso = datetime.now(timezone.utc).isoformat()
    with get_conn() as conn:
        conn.execute(
            "UPDATE organizations SET feedback_email_sent_at = ? WHERE id = ?",
            (now_iso, org_id),
        )
    return {
        "ok": True,
        "organization_id": org_id,
        "recipients": recipients,
        "sent_count": len(recipients),
        "feedback_url": feedback_url,
        "feedback_email_sent_at": now_iso,
        "email_dispatched": True,
    }


@app.get("/api/superadmin/launch-overview")
def superadmin_launch_overview(user: dict = Depends(require_superadmin)):
    now_dt = datetime.now(timezone.utc)
    iso_7d = (now_dt - timedelta(days=7)).isoformat()
    platform_org_id = int(user["organization_id"]) if user.get("organization_id") is not None else -1

    with get_conn() as conn:
        settings = _get_parsed_app_settings(conn)
        expiring_candidates = conn.execute(
            "SELECT * FROM organizations WHERE complimentary_active = 1 AND complimentary_until IS NOT NULL"
        ).fetchall()
        for cand in expiring_candidates:
            _sync_expired_complimentary_if_needed(conn, cand)

        org_rows = conn.execute(
            """
            SELECT o.*
            FROM organizations o
            WHERE o.id != ?
              AND NOT EXISTS (
                  SELECT 1 FROM users u
                  WHERE u.organization_id = o.id AND u.role = 'superadmin'
              )
            ORDER BY o.id ASC
            """,
            (platform_org_id,),
        ).fetchall()

        stations_by_org = {
            int(r["organization_id"]): int(r["c"] or 0)
            for r in conn.execute(
                "SELECT organization_id, COUNT(*) AS c FROM stations WHERE organization_id IS NOT NULL GROUP BY organization_id"
            ).fetchall()
        }
        shifts_by_org = {
            int(r["organization_id"]): int(r["c"] or 0)
            for r in conn.execute(
                """
                SELECT s.organization_id, COUNT(*) AS c
                FROM shifts sh
                INNER JOIN stations s ON s.id = sh.station_id
                WHERE s.organization_id IS NOT NULL
                GROUP BY s.organization_id
                """
            ).fetchall()
        }
        employees_by_org = {
            int(r["organization_id"]): int(r["c"] or 0)
            for r in conn.execute(
                """
                SELECT s.organization_id, COUNT(*) AS c
                FROM employees e
                INNER JOIN stations s ON s.id = e.station_id
                WHERE s.organization_id IS NOT NULL
                GROUP BY s.organization_id
                """
            ).fetchall()
        }
        schedules_by_org: dict[int, dict] = {}
        for r in conn.execute(
            """
            SELECT s.organization_id,
                   SUM(CASE WHEN sc.status = 'draft' THEN 1 ELSE 0 END) AS draft_c,
                   SUM(CASE WHEN sc.status = 'published' THEN 1 ELSE 0 END) AS pub_c,
                   MAX(COALESCE(sc.published_at, sc.created_at)) AS last_schedule_at
            FROM schedules sc
            INNER JOIN stations s ON s.id = sc.station_id
            WHERE s.organization_id IS NOT NULL
            GROUP BY s.organization_id
            """
        ).fetchall():
            schedules_by_org[int(r["organization_id"])] = {
                "draft": int(r["draft_c"] or 0),
                "published": int(r["pub_c"] or 0),
                "last_schedule_at": r["last_schedule_at"],
            }

        crew_links_by_org = {
            int(r["organization_id"]): int(r["c"] or 0)
            for r in conn.execute(
                """
                SELECT s.organization_id, COUNT(*) AS c
                FROM crew_access ca
                INNER JOIN stations s ON s.id = ca.station_id
                WHERE ca.revoked_at IS NULL AND s.organization_id IS NOT NULL
                GROUP BY s.organization_id
                """
            ).fetchall()
        }
        crew_notif_by_org = {
            int(r["organization_id"]): (int(r["total_c"] or 0), int(r["ack_c"] or 0))
            for r in conn.execute(
                """
                SELECT s.organization_id,
                       COUNT(*) AS total_c,
                       SUM(CASE WHEN cn.acknowledged_at IS NOT NULL THEN 1 ELSE 0 END) AS ack_c
                FROM crew_notifications cn
                INNER JOIN stations s ON s.id = cn.station_id
                WHERE s.organization_id IS NOT NULL
                GROUP BY s.organization_id
                """
            ).fetchall()
        }

        admin_by_org: dict[int, dict] = {}
        first_user_by_org: dict[int, dict] = {}
        last_login_by_org: dict[int, Optional[str]] = {}
        for ur in conn.execute(
            "SELECT organization_id, username, email, role, last_login_at FROM users WHERE organization_id IS NOT NULL ORDER BY id ASC"
        ).fetchall():
            oid = int(ur["organization_id"])
            if oid not in first_user_by_org:
                first_user_by_org[oid] = {"username": ur["username"], "email": ur["email"] or ""}
            if ur["role"] == "admin" and oid not in admin_by_org:
                admin_by_org[oid] = {"username": ur["username"], "email": ur["email"] or ""}
            ll = ur["last_login_at"]
            if ll and (oid not in last_login_by_org or (last_login_by_org[oid] or "") < ll):
                last_login_by_org[oid] = ll

        open_support_by_org = {
            int(r["organization_id"]): int(r["c"] or 0)
            for r in conn.execute(
                """
                SELECT organization_id, COUNT(*) AS c
                FROM support_requests
                WHERE organization_id IS NOT NULL AND status IN ('open', 'in_progress')
                GROUP BY organization_id
                """
            ).fetchall()
        }

        wl_row = conn.execute("SELECT COUNT(*) AS c FROM waitlist_leads WHERE status = 'pending'").fetchone()
        waitlist_pending = int((wl_row["c"] if wl_row else 0) or 0)

        sup_row = conn.execute(
            """
            SELECT SUM(CASE WHEN status IN ('open', 'in_progress') THEN 1 ELSE 0 END) AS open_c,
                   SUM(CASE WHEN status = 'resolved' THEN 1 ELSE 0 END) AS resolved_c,
                   SUM(CASE WHEN created_at >= ? THEN 1 ELSE 0 END) AS total_7d
            FROM support_requests
            """,
            (iso_7d,),
        ).fetchone()
        support_open = int((sup_row["open_c"] if sup_row else 0) or 0)
        support_resolved = int((sup_row["resolved_c"] if sup_row else 0) or 0)
        support_total_7d = int((sup_row["total_7d"] if sup_row else 0) or 0)

        feedback_by_org: dict[int, int] = {}
        bf_ratings_customers: list[int] = []
        for bfr in conn.execute(
            """
            SELECT bf.organization_id, bf.rating
            FROM beta_feedback bf
            WHERE bf.organization_id IS NOT NULL
              AND bf.organization_id != ?
              AND NOT EXISTS (
                  SELECT 1 FROM users u
                  WHERE u.organization_id = bf.organization_id AND u.role = 'superadmin'
              )
            ORDER BY bf.created_at DESC, bf.id DESC
            """,
            (platform_org_id,),
        ).fetchall():
            bf_oid = int(bfr["organization_id"])
            bf_rating = int(bfr["rating"])
            bf_ratings_customers.append(bf_rating)
            if bf_oid not in feedback_by_org:
                feedback_by_org[bf_oid] = bf_rating
        beta_feedback_count = len(bf_ratings_customers)
        beta_feedback_avg_rating = (
            round(sum(bf_ratings_customers) / len(bf_ratings_customers), 2)
            if bf_ratings_customers
            else None
        )

    setup_funnel = {
        "sem_turnos": 0,
        "sem_frentistas": 0,
        "sem_escala": 0,
        "so_rascunho": 0,
        "escala_publicada": 0,
        "equipe_conectada": 0,
    }

    clients_in_setup = 0
    clients_activated = 0
    clients_paying_asaas = 0
    clients_checkout_pending = 0
    clients_complimentary = 0
    clients_complimentary_expiring_soon = 0
    clients_trial = 0
    clients_trial_expired = 0
    clients_past_due = 0
    clients_suspended = 0
    crew_active_links_total = 0
    crew_notif_total = 0
    crew_notif_ack = 0

    clients: list[dict] = []
    for r in org_rows:
        oid = int(r["id"])
        org_summary = _format_org_summary(r)
        billing_mode = org_summary["billing_mode"]
        status_val = org_summary["status"]
        payment_pending = _is_payment_pending(org_summary)

        stations_count = stations_by_org.get(oid, 0)
        shifts_count = shifts_by_org.get(oid, 0)
        employees_count = employees_by_org.get(oid, 0)
        sched_info = schedules_by_org.get(oid, {"draft": 0, "published": 0, "last_schedule_at": None})
        draft_count = sched_info["draft"]
        published_count = sched_info["published"]
        last_schedule_at = sched_info["last_schedule_at"]
        crew_links = crew_links_by_org.get(oid, 0)
        crew_active_links_total += crew_links

        n_tot, n_ack = crew_notif_by_org.get(oid, (0, 0))
        crew_notif_total += n_tot
        crew_notif_ack += n_ack

        if published_count > 0 and crew_links > 0:
            setup_stage = "equipe_conectada"
        elif published_count > 0:
            setup_stage = "escala_publicada"
        elif draft_count > 0:
            setup_stage = "so_rascunho"
        elif shifts_count > 0 and employees_count > 0:
            setup_stage = "sem_escala"
        elif shifts_count > 0:
            setup_stage = "sem_frentistas"
        else:
            setup_stage = "sem_turnos"
        setup_funnel[setup_stage] += 1

        if published_count > 0:
            clients_activated += 1
        else:
            clients_in_setup += 1

        if billing_mode == "asaas_active":
            clients_paying_asaas += 1
        if payment_pending and status_val != "suspended":
            clients_checkout_pending += 1
        if billing_mode == "complimentary":
            clients_complimentary += 1
            if org_summary.get("complimentary_expiring_soon"):
                clients_complimentary_expiring_soon += 1
        if billing_mode == "trial":
            clients_trial += 1
            if org_summary.get("trial_expired"):
                clients_trial_expired += 1
        if status_val == "past_due":
            clients_past_due += 1
        if status_val == "suspended":
            clients_suspended += 1

        if status_val == "suspended":
            billing_bucket = "suspended"
        elif status_val == "past_due":
            billing_bucket = "past_due"
        elif billing_mode == "asaas_active":
            billing_bucket = "paying_asaas"
        elif payment_pending:
            billing_bucket = "checkout_pending"
        elif billing_mode == "complimentary":
            billing_bucket = "complimentary"
        elif billing_mode == "complimentary_expired":
            billing_bucket = "complimentary_expired"
        elif billing_mode == "trial" and org_summary.get("trial_expired"):
            billing_bucket = "trial_expired"
        elif billing_mode == "trial":
            billing_bucket = "trial"
        else:
            billing_bucket = "active_manual"

        created_at = org_summary.get("created_at") or ""
        days_since_signup = 0
        if created_at:
            created_dt = _parse_utc_deadline(created_at)
            if created_dt is not None:
                days_since_signup = max(0, int((now_dt - created_dt).total_seconds() // 86400))

        open_support_count = open_support_by_org.get(oid, 0)
        attention_reasons: list[str] = []
        if open_support_count > 0:
            attention_reasons.append(f"{open_support_count} chamado(s) aberto(s)")
        if published_count == 0 and days_since_signup >= 2 and status_val != "suspended":
            attention_reasons.append(f"Parado no setup há {days_since_signup}d")
        if billing_mode == "complimentary" and org_summary.get("complimentary_expiring_soon"):
            attention_reasons.append(f"Cortesia vence em {org_summary.get('complimentary_days_remaining') or 0}d")
        if billing_mode == "complimentary_expired":
            attention_reasons.append("Cortesia expirada")
        if billing_mode == "trial" and org_summary.get("trial_expired"):
            attention_reasons.append("Trial expirado")
        if payment_pending and status_val != "suspended":
            attention_reasons.append("Pagamento pendente")
        if status_val == "past_due":
            attention_reasons.append("Assinatura inadimplente")

        contact = admin_by_org.get(oid) or first_user_by_org.get(oid) or {"username": "", "email": ""}
        clients.append(
            {
                "id": oid,
                "name": org_summary["name"],
                "plan": org_summary["plan"],
                "status": status_val,
                "created_at": created_at,
                "days_since_signup": days_since_signup,
                "admin_name": contact["username"],
                "admin_email": contact["email"],
                "last_login_at": last_login_by_org.get(oid),
                "billing_bucket": billing_bucket,
                "billing_label": org_summary["billing_label"],
                "stations_count": stations_count,
                "shifts_count": shifts_count,
                "employees_count": employees_count,
                "draft_schedules_count": draft_count,
                "published_schedules_count": published_count,
                "crew_active_links_count": crew_links,
                "last_schedule_at": last_schedule_at,
                "setup_stage": setup_stage,
                "open_support_count": open_support_count,
                "has_beta_feedback": oid in feedback_by_org,
                "beta_feedback_rating": feedback_by_org.get(oid),
                "feedback_email_sent_at": org_summary.get("feedback_email_sent_at"),
                "needs_attention": len(attention_reasons) > 0,
                "attention_reasons": attention_reasons,
            }
        )

    clients.sort(
        key=lambda c: (1 if c["needs_attention"] else 0, c["open_support_count"], c["created_at"] or ""),
        reverse=True,
    )

    crew_ack_rate_pct = round((crew_notif_ack / crew_notif_total) * 100.0, 1) if crew_notif_total > 0 else None
    summary = {
        "clients_total": len(clients),
        "signup_org_limit": int(settings["signup_org_limit"]),
        "signup_spots_remaining": settings["signup_org_remaining"],
        "clients_in_setup": clients_in_setup,
        "clients_activated": clients_activated,
        "clients_paying_asaas": clients_paying_asaas,
        "clients_checkout_pending": clients_checkout_pending,
        "clients_complimentary": clients_complimentary,
        "clients_complimentary_expiring_soon": clients_complimentary_expiring_soon,
        "clients_trial": clients_trial,
        "clients_trial_expired": clients_trial_expired,
        "clients_past_due": clients_past_due,
        "clients_suspended": clients_suspended,
        "waitlist_pending": waitlist_pending,
        "support_open": support_open,
        "support_total_7d": support_total_7d,
        "support_resolved": support_resolved,
        "beta_feedback_count": beta_feedback_count,
        "beta_feedback_avg_rating": beta_feedback_avg_rating,
        "crew_active_links": crew_active_links_total,
        "crew_ack_rate_pct": crew_ack_rate_pct,
    }
    return {
        "summary": summary,
        "setup_funnel": setup_funnel,
        "clients": clients,
    }


@app.get("/api/superadmin/organizations")
def superadmin_list_organizations(user: dict = Depends(require_superadmin)):
    with get_conn() as conn:
        settings = _get_parsed_app_settings(conn)
        active_ver = settings["active_terms_version"]
        expiring_candidates = conn.execute(
            "SELECT * FROM organizations WHERE complimentary_active = 1 AND complimentary_until IS NOT NULL"
        ).fetchall()
        for cand in expiring_candidates:
            _sync_expired_complimentary_if_needed(conn, cand)
        rows = conn.execute(
            """
            SELECT o.*,
                   (SELECT COUNT(*) FROM stations s WHERE s.organization_id = o.id) AS station_count,
                   (SELECT COUNT(*) FROM users u WHERE u.organization_id = o.id) AS user_count,
                   (SELECT COUNT(DISTINCT la.user_id) FROM legal_acceptances la WHERE la.organization_id = o.id AND la.terms_version = ?) AS legal_accepted_count
            FROM organizations o
            ORDER BY o.id ASC
            """,
            (active_ver,),
        ).fetchall()
        admins_rows = conn.execute(
            "SELECT organization_id, username, email, role FROM users WHERE role IN ('superadmin', 'admin') ORDER BY id ASC"
        ).fetchall()
    admins_by_org: dict[int, list[dict]] = {}
    for ar in admins_rows:
        oid = ar["organization_id"]
        if oid is not None:
            admins_by_org.setdefault(int(oid), []).append({
                "username": ar["username"],
                "email": ar["email"] or "",
                "role": ar["role"],
            })
    out = []
    for r in rows:
        org_summary = _format_org_summary(r)
        org_summary["station_count"] = int(r["station_count"] or 0)
        org_summary["user_count"] = int(r["user_count"] or 0)
        org_summary["legal_accepted_count"] = int(r["legal_accepted_count"] or 0)
        org_summary["admins"] = admins_by_org.get(int(r["id"]), [])
        org_summary["is_platform_org"] = (
            int(r["id"]) == int(user["organization_id"])
            or any(a.get("role") == "superadmin" for a in org_summary["admins"])
        )
        out.append(org_summary)
    return out


@app.put("/api/superadmin/organizations/{org_id}")
def superadmin_update_organization(
    org_id: int,
    payload: SuperadminOrgUpdatePayload,
    user: dict = Depends(require_superadmin),
):
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM organizations WHERE id = ?", (org_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Organização não encontrada.")
        if payload.status == "suspended" and org_id == user["organization_id"]:
            raise HTTPException(status_code=400, detail="Não é permitido suspender a organização principal do superadmin.")

        name = payload.name.strip() if payload.name is not None else row["name"]
        plan = payload.plan.strip() if payload.plan is not None else row["plan"]
        status = payload.status if payload.status is not None else row["status"]
        max_stations = payload.max_stations if payload.max_stations is not None else row["max_stations"]
        billing_customer_id = (
            payload.billing_customer_id.strip()
            if payload.billing_customer_id is not None
            else (row["billing_customer_id"] or "")
        )
        trial_ends_at = row["trial_ends_at"]
        if payload.trial_ends_at is not None:
            raw_t = payload.trial_ends_at.strip()
            if not raw_t:
                trial_ends_at = None
            elif len(raw_t) == 10:
                date.fromisoformat(raw_t)
                trial_ends_at = f"{raw_t}T23:59:59+00:00"
            else:
                datetime.fromisoformat(raw_t.replace("Z", "+00:00"))
                trial_ends_at = raw_t
        if payload.extend_trial_days:
            now_dt = datetime.now(timezone.utc)
            base_dt = now_dt
            if trial_ends_at:
                try:
                    cur_dt = datetime.fromisoformat(str(trial_ends_at).replace("Z", "+00:00"))
                    if cur_dt.tzinfo is None:
                        cur_dt = cur_dt.replace(tzinfo=timezone.utc)
                    if cur_dt > now_dt:
                        base_dt = cur_dt
                except Exception:
                    pass
            trial_ends_at = (base_dt + timedelta(days=payload.extend_trial_days)).isoformat()

        suspended_reason = row["suspended_reason"] or ""
        suspended_at = row["suspended_at"]
        if status != "suspended":
            suspended_reason = ""
            suspended_at = None

        conn.execute(
            """
            UPDATE organizations
            SET name = ?, plan = ?, status = ?, max_stations = ?, trial_ends_at = ?,
                billing_customer_id = ?, suspended_reason = ?, suspended_at = ?
            WHERE id = ?
            """,
            (name, plan, status, max_stations, trial_ends_at, billing_customer_id, suspended_reason, suspended_at, org_id),
        )
        updated = conn.execute("SELECT * FROM organizations WHERE id = ?", (org_id,)).fetchone()
    return _format_org_summary(updated)


@app.post("/api/superadmin/organizations/{org_id}/suspend")
def superadmin_suspend_organization(
    org_id: int,
    payload: SuspendOrgPayload,
    user: dict = Depends(require_superadmin),
):
    if org_id == user["organization_id"]:
        raise HTTPException(status_code=400, detail="Não é permitido suspender a organização principal do superadmin.")
    reason = payload.reason.strip()
    now_iso = datetime.now(timezone.utc).isoformat()
    with get_conn() as conn:
        row = conn.execute("SELECT id FROM organizations WHERE id = ?", (org_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Organização não encontrada.")
        conn.execute(
            "UPDATE organizations SET status = 'suspended', suspended_reason = ?, suspended_at = ? WHERE id = ?",
            (reason, now_iso, org_id),
        )
        updated = conn.execute("SELECT * FROM organizations WHERE id = ?", (org_id,)).fetchone()
    return _format_org_summary(updated)


@app.post("/api/superadmin/organizations/{org_id}/reactivate")
def superadmin_reactivate_organization(
    org_id: int,
    payload: Optional[ReactivateOrgPayload] = None,
    user: dict = Depends(require_superadmin),
):
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM organizations WHERE id = ?", (org_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Organização não encontrada.")
        target_status = (payload.status if payload and payload.status else None) or (
            "trial" if (row["plan"] or "trial") == "trial" else "active"
        )
        trial_ends_at = row["trial_ends_at"]
        if payload and payload.extend_trial_days:
            now_dt = datetime.now(timezone.utc)
            base_dt = now_dt
            if trial_ends_at:
                try:
                    cur_dt = datetime.fromisoformat(str(trial_ends_at).replace("Z", "+00:00"))
                    if cur_dt.tzinfo is None:
                        cur_dt = cur_dt.replace(tzinfo=timezone.utc)
                    if cur_dt > now_dt:
                        base_dt = cur_dt
                except Exception:
                    pass
            trial_ends_at = (base_dt + timedelta(days=payload.extend_trial_days)).isoformat()
        conn.execute(
            "UPDATE organizations SET status = ?, trial_ends_at = ?, suspended_reason = '', suspended_at = NULL WHERE id = ?",
            (target_status, trial_ends_at, org_id),
        )
        updated = conn.execute("SELECT * FROM organizations WHERE id = ?", (org_id,)).fetchone()
    return _format_org_summary(updated)


@app.post("/api/superadmin/organizations/{org_id}/reset-billing")
def superadmin_reset_organization_billing(
    org_id: int,
    payload: Optional[SuperadminResetBillingPayload] = None,
    user: dict = Depends(require_superadmin),
):
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM organizations WHERE id = ?", (org_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Organização não encontrada.")
        if org_id == user["organization_id"] or _is_platform_org(conn, org_id):
            raise HTTPException(
                status_code=400,
                detail="A conta técnica da plataforma não possui cobrança para resetar.",
            )
        old_sub_id = (row["billing_subscription_id"] or "").strip()

    asaas_canceled = False
    asaas_note = "Nenhuma assinatura externa vinculada; estado local limpo."
    if old_sub_id:
        try:
            client = _get_asaas_client()
            client.cancel_subscription(old_sub_id)
            asaas_canceled = True
            asaas_note = "Assinatura anterior cancelada no gateway de pagamento."
        except AsaasConfigError:
            asaas_note = "Gateway de pagamento não configurado; apenas o estado local foi limpo."
        except AsaasAPIError as exc:
            if exc.status_code == 404:
                asaas_note = "Assinatura anterior não encontrada no gateway (já removida ou inexistente); estado local limpo."
            else:
                asaas_note = f"Não foi possível cancelar a assinatura externa (HTTP {exc.status_code}); estado local limpo."
                _billing_logger.warning("Best-effort cancel during reset-billing failed for org %s: %s", org_id, exc)
        except Exception as exc:
            asaas_note = "Falha de comunicação ao cancelar assinatura externa; estado local limpo."
            _billing_logger.warning("Unexpected error during reset-billing cancel for org %s: %s", org_id, exc)

    now_dt = datetime.now(timezone.utc)
    reset_comp = True if payload is None else bool(payload.reset_complimentary)
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM organizations WHERE id = ?", (org_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Organização não encontrada.")
        app_settings = _get_parsed_app_settings(conn)
        default_trial_max = int(app_settings["default_max_stations_trial"])
        default_trial_days = int(app_settings["default_trial_days"])

        cur_trial_dt = _parse_utc_deadline(row["trial_ends_at"])
        should_renew_trial = (
            bool(payload.renew_trial)
            if (payload is not None and payload.renew_trial is not None)
            else (cur_trial_dt is None or cur_trial_dt <= now_dt)
        )
        next_trial_ends_at = (
            (now_dt + timedelta(days=default_trial_days)).isoformat()
            if should_renew_trial
            else row["trial_ends_at"]
        )

        if reset_comp:
            conn.execute(
                """
                UPDATE organizations
                SET plan = 'trial',
                    status = 'trial',
                    max_stations = ?,
                    trial_ends_at = ?,
                    suspended_reason = '',
                    suspended_at = NULL,
                    billing_customer_id = '',
                    billing_subscription_id = '',
                    billing_provider = '',
                    billing_cycle = '',
                    billing_payment_method = '',
                    billing_invoice_url = '',
                    billing_pending_plan = '',
                    billing_last_event = '',
                    billing_last_event_at = NULL,
                    first_paid_at = NULL,
                    complimentary_active = 0,
                    complimentary_until = NULL,
                    complimentary_reason = '',
                    complimentary_granted_by = '',
                    complimentary_granted_at = NULL
                WHERE id = ?
                """,
                (default_trial_max, next_trial_ends_at, org_id),
            )
        else:
            conn.execute(
                """
                UPDATE organizations
                SET plan = 'trial',
                    status = 'trial',
                    max_stations = ?,
                    trial_ends_at = ?,
                    suspended_reason = '',
                    suspended_at = NULL,
                    billing_customer_id = '',
                    billing_subscription_id = '',
                    billing_provider = '',
                    billing_cycle = '',
                    billing_payment_method = '',
                    billing_invoice_url = '',
                    billing_pending_plan = '',
                    billing_last_event = '',
                    billing_last_event_at = NULL,
                    first_paid_at = NULL
                WHERE id = ?
                """,
                (default_trial_max, next_trial_ends_at, org_id),
            )
        conn.execute(
            "UPDATE stations SET billing_status = 'trial' WHERE organization_id = ?",
            (org_id,),
        )
        updated = conn.execute("SELECT * FROM organizations WHERE id = ?", (org_id,)).fetchone()

    return {
        "ok": True,
        "asaas_canceled": asaas_canceled,
        "asaas_note": asaas_note,
        "previous_subscription_id": old_sub_id,
        "trial_renewed": should_renew_trial,
        "complimentary_reset": reset_comp,
        "organization": _format_org_summary(updated),
    }


@app.post("/api/superadmin/organizations/{org_id}/delete")
def superadmin_delete_organization(
    org_id: int,
    payload: SuperadminDeleteOrgPayload,
    user: dict = Depends(require_superadmin),
):
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM organizations WHERE id = ?", (org_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Organização não encontrada.")
        if org_id == user["organization_id"] or _is_platform_org(conn, org_id):
            raise HTTPException(
                status_code=400,
                detail="Não é permitido excluir a conta técnica da plataforma ou uma organização vinculada a superadmin.",
            )
        expected_name = (row["name"] or "").strip()
        provided_name = (payload.confirm_name or "").strip()
        if not provided_name or provided_name.casefold() != expected_name.casefold():
            raise HTTPException(
                status_code=400,
                detail="Nome de confirmação incorreto. Digite exatamente o nome da organização para confirmar a exclusão.",
            )
        org_name = row["name"]
        old_sub_id = (row["billing_subscription_id"] or "").strip()

    subscription_cancel_status = "not_applicable"
    subscription_canceled = False
    subscription_cancel_note = "Nenhuma assinatura externa vinculada."
    if old_sub_id:
        try:
            client = _get_asaas_client()
            client.cancel_subscription(old_sub_id)
            subscription_canceled = True
            subscription_cancel_status = "canceled"
            subscription_cancel_note = "Assinatura externa cancelada no provedor de pagamento."
        except AsaasConfigError:
            subscription_cancel_status = "provider_not_configured"
            subscription_cancel_note = "Provedor de pagamento não configurado; exclusão prosseguiu localmente."
        except AsaasAPIError as exc:
            if exc.status_code == 404:
                subscription_cancel_status = "already_absent"
                subscription_cancel_note = (
                    "Assinatura anterior não encontrada no provedor de pagamento (já removida ou inexistente); "
                    "exclusão prosseguiu localmente."
                )
            else:
                subscription_cancel_status = "failed"
                subscription_cancel_note = (
                    f"Não foi possível cancelar a assinatura externa (HTTP {exc.status_code}); "
                    "exclusão prosseguiu localmente."
                )
                _billing_logger.warning("Best-effort cancel during org delete failed for org %s: %s", org_id, exc)
        except Exception as exc:
            subscription_cancel_status = "failed"
            subscription_cancel_note = "Falha de comunicação ao cancelar assinatura externa; exclusão prosseguiu localmente."
            _billing_logger.warning("Unexpected error during org delete cancel for org %s: %s", org_id, exc)

    with get_conn() as conn:
        row_now = conn.execute("SELECT id, name FROM organizations WHERE id = ?", (org_id,)).fetchone()
        if not row_now:
            raise HTTPException(status_code=404, detail="Organização não encontrada.")
        if org_id == user["organization_id"] or _is_platform_org(conn, org_id):
            raise HTTPException(
                status_code=400,
                detail="Não é permitido excluir a conta técnica da plataforma ou uma organização vinculada a superadmin.",
            )
        deleted_counts = delete_organization_cascade(conn, org_id)

    return {
        "deleted": True,
        "org_id": org_id,
        "org_name": org_name,
        "deleted_counts": deleted_counts,
        "subscription_cancel_status": subscription_cancel_status,
        "subscription_canceled": subscription_canceled,
        "subscription_cancel_note": subscription_cancel_note,
        "previous_subscription_id": old_sub_id,
    }


@app.get("/api/superadmin/legal-acceptances")
def superadmin_list_legal_acceptances(
    organization_id: Optional[int] = None,
    terms_version: Optional[str] = None,
    user: dict = Depends(require_superadmin),
):
    query = """
        SELECT la.id, la.user_id, la.organization_id, la.terms_version, la.accepted_at, la.ip_address, la.user_agent,
               u.username, u.email, o.name AS organization_name
        FROM legal_acceptances la
        INNER JOIN users u ON u.id = la.user_id
        INNER JOIN organizations o ON o.id = la.organization_id
        WHERE 1=1
    """
    params: list = []
    if organization_id is not None:
        query += " AND la.organization_id = ?"
        params.append(organization_id)
    if terms_version:
        query += " AND la.terms_version = ?"
        params.append(terms_version.strip())
    query += " ORDER BY la.id DESC LIMIT 200"
    with get_conn() as conn:
        rows = conn.execute(query, params).fetchall()
    return [dict(r) for r in rows]


# ---------------------------------------------------------------------------
# Cobrança Recorrente (Asaas v3), Cortesia Beta e Cupons de Convite Beta
# ---------------------------------------------------------------------------

_billing_logger = logging.getLogger("escala.billing")


def _get_asaas_client() -> AsaasClient:
    return AsaasClient()


def _fetch_pix_qr_best_effort(
    client: AsaasClient,
    payments: list[dict[str, Any]],
    *,
    fallback_value: Optional[float] = None,
    fallback_due_date: Optional[str] = None,
) -> Optional[dict[str, Any]]:
    payment = find_pending_pix_payment(payments)
    if not payment:
        return None
    payment_id = str(payment.get("id") or "").strip()
    if not payment_id:
        return None
    try:
        qr = client.get_payment_pix_qrcode(payment_id)
    except Exception as exc:
        _billing_logger.warning("Pix QR Code fetch failed for payment %s (best-effort): %s", payment_id, exc)
        return None
    if not isinstance(qr, dict):
        return None
    encoded_image = sanitize_base64_image(qr.get("encoded_image") or qr.get("encodedImage") or "")
    payload_str = str(qr.get("payload") or "").strip()
    if not encoded_image and not payload_str:
        return None
    expiration_date = str(qr.get("expiration_date") or qr.get("expirationDate") or "").strip() or None
    value: Optional[float] = fallback_value
    raw_value = payment.get("value")
    if raw_value is not None:
        try:
            value = round(float(raw_value), 2)
        except (TypeError, ValueError):
            value = fallback_value
    due_date = str(payment.get("dueDate") or payment.get("due_date") or fallback_due_date or "").strip() or None
    return {
        "payment_id": payment_id,
        "encoded_image": encoded_image,
        "payload": payload_str,
        "expiration_date": expiration_date,
        "value": value,
        "due_date": due_date,
    }


@app.get("/api/billing/status")
def get_billing_status(user: dict = Depends(get_operational_user)):
    org_id = user["organization_id"]
    with get_conn() as conn:
        org_row = conn.execute("SELECT * FROM organizations WHERE id = ?", (org_id,)).fetchone()
        if not org_row:
            raise HTTPException(status_code=404, detail="Organização não encontrada.")
        org_row = _sync_expired_complimentary_if_needed(conn, org_row)
        st_rows = conn.execute(
            "SELECT id, name, code, billing_status, integration_auto_send FROM stations WHERE organization_id = ? ORDER BY id ASC",
            (org_id,),
        ).fetchall()
        is_exempt_org = _is_superadmin(user) or _is_platform_org(conn, org_id)
        beta_feedback_submitted = _has_org_submitted_beta_feedback(conn, org_id)

    org_summary = _format_org_summary(org_row)
    comp = _evaluate_org_complimentary(org_row)
    provider_info = get_asaas_provider_info()
    stations_out = [
        {
            "id": s["id"],
            "name": s["name"],
            "code": s["code"] or "",
            "billing_status": _resolve_station_effective_billing_status(s["billing_status"], org_row),
            "integration_auto_send": bool(s["integration_auto_send"]),
        }
        for s in st_rows
    ]
    is_superadmin = _is_superadmin(user)
    can_manage = user["role"] in ("admin", "superadmin")
    billing_mode = org_summary["billing_mode"]
    show_subscribe_cta = (not is_superadmin) and billing_mode in ("trial", "past_due", "complimentary_expired")
    show_migrate_cta = (not is_superadmin) and billing_mode == "complimentary"
    payment_pending = _is_payment_pending(org_summary)
    current_billing_type = (org_summary.get("billing_payment_method") or "").strip().upper() or None
    pending_billing_type = current_billing_type if payment_pending else None
    allowed_billing_types = list(get_allowed_billing_types())
    billing_expired_lock = _compute_billing_expired_lock(org_summary, is_exempt=is_exempt_org)
    plan_limits = {
        **get_plan_limits(org_summary.get("plan")),
        "max_stations": int(org_summary.get("max_stations") or 1),
    }

    return {
        "organization": org_summary,
        "billing_mode": billing_mode,
        "billing_label": org_summary["billing_label"],
        "billing_expired_lock": billing_expired_lock,
        "plan_limits": plan_limits,
        "trial_days_remaining": org_summary["trial_days_remaining"],
        "complimentary_days_remaining": org_summary["complimentary_days_remaining"],
        "beta_feedback_submitted": beta_feedback_submitted,
        "payment_pending": payment_pending,
        "pending_billing_type": pending_billing_type,
        "billing_type": current_billing_type,
        "allowed_billing_types": allowed_billing_types,
        "can_manage_billing": can_manage,
        "is_superadmin": is_superadmin,
        "station_limit_exempt": is_superadmin,
        "show_subscribe_cta": show_subscribe_cta,
        "show_migrate_from_complimentary_cta": show_migrate_cta,
        "complimentary": {
            "active": comp["effective"],
            "effective": comp["effective"],
            "expired": comp["expired"],
            "until": comp["until"],
            "days_remaining": comp["days_remaining"],
            "expiring_soon": comp["expiring_soon"],
            "reason": comp["reason"],
            "granted_by": comp["granted_by"],
            "granted_at": comp["granted_at"],
            "coupon_code": comp["beta_coupon_code"],
        },
        "asaas": {
            "configured": provider_info["configured"],
            "webhook_configured": provider_info["webhook_configured"],
            "env": provider_info["env"],
            "emit_nfse": provider_info["emit_nfse"],
            "customer_id": org_summary["billing_customer_id"],
            "subscription_id": org_summary["billing_subscription_id"],
            "cycle": org_summary["billing_cycle"],
            "payment_method": org_summary["billing_payment_method"],
            "invoice_url": org_summary["billing_invoice_url"],
            "pending_plan": org_summary["billing_pending_plan"],
            "last_event": org_summary["billing_last_event"],
            "last_event_at": org_summary["billing_last_event_at"],
        },
        "plans": list_billing_plans(),
        "station_count": len(stations_out),
        "stations": stations_out,
    }


@app.get("/api/billing/pix-qrcode")
def get_billing_pix_qrcode(user: dict = Depends(get_operational_user)):
    if user["role"] not in ("admin", "gerente", "superadmin"):
        raise HTTPException(
            status_code=403,
            detail="Acesso restrito ao administrador ou gerente da organização.",
        )
    if _is_superadmin(user):
        return {"pix_qr": None, "billing_type": None}

    org_id = user["organization_id"]
    with get_conn() as conn:
        org_row = conn.execute("SELECT * FROM organizations WHERE id = ?", (org_id,)).fetchone()
        if not org_row:
            raise HTTPException(status_code=404, detail="Organização não encontrada.")
        if _is_platform_org(conn, org_id):
            return {"pix_qr": None, "billing_type": None}
        org_row = _sync_expired_complimentary_if_needed(conn, org_row)

    org_summary = _format_org_summary(org_row)
    payment_pending = _is_payment_pending(org_summary)
    sub_id = (org_summary.get("billing_subscription_id") or "").strip()
    billing_type = (org_summary.get("billing_payment_method") or "").strip().upper() or None
    if not payment_pending or not sub_id:
        return {"pix_qr": None, "billing_type": None}

    if billing_type in ("BOLETO", "CREDIT_CARD"):
        return {"pix_qr": None, "billing_type": billing_type}

    plan_id = (org_summary.get("billing_pending_plan") or org_summary.get("plan") or "").strip()
    cycle = (org_summary.get("billing_cycle") or "monthly").strip().lower()
    fallback_value: Optional[float] = None
    plan_name = ""
    if plan_id in BILLING_PLANS:
        try:
            spec = get_plan_charge_spec(plan_id, cycle)
            fallback_value = spec["value"]
            plan_name = spec["plan_name"]
        except ValueError:
            pass

    client = _get_asaas_client()
    try:
        payments = client.list_subscription_payments(sub_id, limit=5)
    except (AsaasConfigError, AsaasAPIError) as exc:
        _billing_logger.warning("Pix QR Code payments lookup failed for org %s: %s", org_id, exc)
        return {
            "pix_qr": None,
            "billing_type": billing_type,
            "plan": plan_id,
            "plan_name": plan_name,
            "cycle": cycle,
            "invoice_url": org_summary.get("billing_invoice_url") or "",
        }

    pending_payment = find_pending_pix_payment(payments)
    resolved_billing_type = (
        str((pending_payment or {}).get("billingType") or (pending_payment or {}).get("billing_type") or billing_type or "")
        .strip()
        .upper()
        or None
    )
    pix_qr = _fetch_pix_qr_best_effort(
        client,
        payments,
        fallback_value=fallback_value,
    )
    return {
        "pix_qr": pix_qr,
        "billing_type": resolved_billing_type,
        "plan": plan_id,
        "plan_name": plan_name,
        "cycle": cycle,
        "invoice_url": org_summary.get("billing_invoice_url") or "",
    }


@app.post("/api/billing/asaas/subscribe")
@app.post("/api/billing/subscribe")
def billing_asaas_subscribe(payload: AsaasSubscribePayload, user: dict = Depends(require_admin)):
    org_id = user["organization_id"]
    allowed_billing_types = get_allowed_billing_types()
    requested_billing_type = (payload.billing_type or "PIX").strip().upper()
    if requested_billing_type not in allowed_billing_types:
        if allowed_billing_types == ("PIX",):
            detail = (
                "No momento, a assinatura está disponível apenas via Pix. "
                "Novas formas de pagamento serão liberadas em breve."
            )
        else:
            allowed_labels = ", ".join(BILLING_TYPE_LABELS.get(bt, bt) for bt in allowed_billing_types)
            detail = f"Forma de pagamento indisponível no momento. Métodos habilitados: {allowed_labels}."
        raise HTTPException(status_code=400, detail=detail)

    try:
        spec = get_plan_charge_spec(payload.plan, payload.cycle)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    cpf_cnpj_digits = clean_cpf_cnpj(payload.cpf_cnpj)
    if len(cpf_cnpj_digits) not in (11, 14):
        raise HTTPException(
            status_code=400,
            detail="Informe um CPF (11 dígitos) ou CNPJ (14 dígitos) válido para emitir a cobrança.",
        )

    payer_email = _normalize_email(payload.payer_email, required=False) or (user.get("email") or "").strip().lower()
    if not payer_email:
        raise HTTPException(status_code=400, detail="Informe um e-mail de cobrança válido para gerar a assinatura.")

    with get_conn() as conn:
        org_row = conn.execute("SELECT * FROM organizations WHERE id = ?", (org_id,)).fetchone()
        if not org_row:
            raise HTTPException(status_code=404, detail="Organização não encontrada.")
        org_row = _sync_expired_complimentary_if_needed(conn, org_row)
        station_count = int(
            conn.execute("SELECT COUNT(*) AS c FROM stations WHERE organization_id = ?", (org_id,)).fetchone()["c"]
        )
        if station_count > spec["max_stations"]:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"Sua organização possui {station_count} posto(s) cadastrado(s), acima do limite do plano "
                    f"{spec['plan_name']} ({spec['max_stations']} posto(s)). Escolha um plano compatível ou remova "
                    "os postos excedentes antes de contratar."
                ),
            )
        existing_customer_id = (org_row["billing_customer_id"] or "").strip()
        existing_subscription_id = (org_row["billing_subscription_id"] or "").strip()
        payer_name = payload.payer_name.strip() or org_row["name"]

    client = _get_asaas_client()
    pix_qr: Optional[dict[str, Any]] = None
    try:
        customer = client.get_or_create_customer(
            name=payer_name,
            email=payer_email,
            cpf_cnpj=cpf_cnpj_digits,
            phone=payload.phone,
            external_reference=build_external_reference(org_id),
            existing_customer_id=existing_customer_id,
        )
        customer_id = str(customer.get("id") or "").strip()
        if not customer_id:
            raise AsaasAPIError("O provedor de pagamento não retornou o identificador do cliente.", status_code=502)

        with get_conn() as conn:
            other_org = conn.execute(
                "SELECT id FROM organizations WHERE billing_customer_id = ? AND id != ?",
                (customer_id, org_id),
            ).fetchone()
        if other_org:
            if hasattr(client, "create_customer"):
                recreated = client.create_customer(
                    name=payer_name,
                    email=payer_email,
                    cpf_cnpj=cpf_cnpj_digits,
                    phone=payload.phone,
                    external_reference=build_external_reference(org_id),
                )
                customer_id = str(recreated.get("id") or "").strip()
                if not customer_id:
                    raise AsaasAPIError("O provedor de pagamento não retornou o identificador do cliente.", status_code=502)
                with get_conn() as conn:
                    still_other = conn.execute(
                        "SELECT id FROM organizations WHERE billing_customer_id = ? AND id != ?",
                        (customer_id, org_id),
                    ).fetchone()
                if still_other:
                    raise AsaasAPIError("Conflito ao vincular cliente de cobrança à organização.", status_code=409)
            else:
                raise AsaasAPIError("Conflito ao vincular cliente de cobrança à organização.", status_code=409)

        if existing_subscription_id:
            try:
                client.cancel_subscription(existing_subscription_id)
            except AsaasAPIError as exc:
                if exc.status_code != 404:
                    raise

        next_due = _today_local().isoformat()
        ext_ref = build_external_reference(org_id, spec["plan_id"], spec["cycle"])
        try:
            sub = client.create_subscription(
                customer_id=customer_id,
                billing_type=payload.billing_type,
                value=spec["value"],
                cycle=spec["asaas_cycle"],
                next_due_date=next_due,
                description=spec["description"],
                external_reference=ext_ref,
            )
        except AsaasAPIError as exc:
            if existing_customer_id and is_invalid_customer_error(exc):
                _billing_logger.warning(
                    "Subscription creation rejected stale customer %s for org %s (%s); recreating customer and retrying once.",
                    customer_id,
                    org_id,
                    exc,
                )
                recreated = client.get_or_create_customer(
                    name=payer_name,
                    email=payer_email,
                    cpf_cnpj=cpf_cnpj_digits,
                    phone=payload.phone,
                    external_reference=build_external_reference(org_id),
                    existing_customer_id="",
                )
                new_customer_id = str(recreated.get("id") or "").strip()
                if (not new_customer_id or new_customer_id == existing_customer_id) and hasattr(client, "create_customer"):
                    recreated = client.create_customer(
                        name=payer_name,
                        email=payer_email,
                        cpf_cnpj=cpf_cnpj_digits,
                        phone=payload.phone,
                        external_reference=build_external_reference(org_id),
                    )
                    new_customer_id = str(recreated.get("id") or "").strip()
                if not new_customer_id:
                    raise AsaasAPIError("O provedor de pagamento não retornou o identificador do cliente.", status_code=502)
                customer_id = new_customer_id
                with get_conn() as conn:
                    conn.execute(
                        "UPDATE organizations SET billing_customer_id = ? WHERE id = ?",
                        (customer_id, org_id),
                    )
                sub = client.create_subscription(
                    customer_id=customer_id,
                    billing_type=payload.billing_type,
                    value=spec["value"],
                    cycle=spec["asaas_cycle"],
                    next_due_date=next_due,
                    description=spec["description"],
                    external_reference=ext_ref,
                )
            else:
                raise
        sub_id = str(sub.get("id") or "").strip()
        if not sub_id:
            raise AsaasAPIError("O provedor de pagamento não retornou o identificador da assinatura.", status_code=502)

        payments = client.list_subscription_payments(sub_id, limit=5)
        invoice_url, bank_slip_url = extract_payment_link(sub, payments)
        if payload.billing_type == "PIX":
            pix_qr = _fetch_pix_qr_best_effort(
                client,
                payments,
                fallback_value=spec["value"],
                fallback_due_date=next_due,
            )
    except AsaasConfigError as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    except AsaasAPIError as exc:
        http_code = 400 if 400 <= exc.status_code < 500 else 502
        raise HTTPException(status_code=http_code, detail=str(exc))

    now_iso = datetime.now(timezone.utc).isoformat()
    with get_conn() as conn:
        conn.execute(
            """
            UPDATE organizations
            SET billing_customer_id = ?,
                billing_subscription_id = ?,
                billing_provider = 'asaas',
                billing_cycle = ?,
                billing_payment_method = ?,
                billing_invoice_url = ?,
                billing_pending_plan = ?,
                billing_last_event = 'SUBSCRIPTION_CREATED',
                billing_last_event_at = ?
            WHERE id = ?
            """,
            (
                customer_id,
                sub_id,
                spec["cycle"],
                payload.billing_type,
                invoice_url,
                spec["plan_id"],
                now_iso,
                org_id,
            ),
        )
        updated_org = conn.execute("SELECT * FROM organizations WHERE id = ?", (org_id,)).fetchone()

    return {
        "ok": True,
        "provider": "asaas",
        "env": client.env,
        "emit_nfse": client.emit_nfse,
        "customer_id": customer_id,
        "subscription_id": sub_id,
        "plan": spec["plan_id"],
        "plan_name": spec["plan_name"],
        "cycle": spec["cycle"],
        "billing_type": payload.billing_type,
        "value": spec["value"],
        "next_due_date": next_due,
        "invoice_url": invoice_url,
        "bank_slip_url": bank_slip_url,
        "pix_qr": pix_qr,
        "status": str(sub.get("status") or "PENDING"),
        "organization": _format_org_summary(updated_org),
    }


@app.post("/api/billing/asaas/cancel")
def billing_asaas_cancel(user: dict = Depends(require_admin)):
    org_id = user["organization_id"]
    with get_conn() as conn:
        org_row = conn.execute("SELECT * FROM organizations WHERE id = ?", (org_id,)).fetchone()
        if not org_row:
            raise HTTPException(status_code=404, detail="Organização não encontrada.")
        org_row = _sync_expired_complimentary_if_needed(conn, org_row)
        sub_id = (org_row["billing_subscription_id"] or "").strip()
        if not sub_id:
            raise HTTPException(status_code=400, detail="Não há assinatura recorrente ativa vinculada a esta organização.")

    client = _get_asaas_client()
    try:
        client.cancel_subscription(sub_id)
    except AsaasConfigError as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    except AsaasAPIError as exc:
        if exc.status_code != 404:
            http_code = 400 if 400 <= exc.status_code < 500 else 502
            raise HTTPException(status_code=http_code, detail=str(exc))

    now_iso = datetime.now(timezone.utc).isoformat()
    with get_conn() as conn:
        org_row = conn.execute("SELECT * FROM organizations WHERE id = ?", (org_id,)).fetchone()
        comp = _evaluate_org_complimentary(org_row)
        default_trial_max = int(_get_parsed_app_settings(conn)["default_max_stations_trial"])
        had_paid_subscription = _has_confirmed_asaas_subscription(dict(org_row)) or (org_row["status"] == "past_due")
        has_trial_deadline = _parse_utc_deadline(org_row["trial_ends_at"]) is not None
        if comp["effective"]:
            conn.execute(
                """
                UPDATE organizations
                SET billing_subscription_id = '', billing_invoice_url = '', billing_pending_plan = '',
                    billing_last_event = 'SUBSCRIPTION_CANCELED', billing_last_event_at = ?
                WHERE id = ?
                """,
                (now_iso, org_id),
            )
        elif not had_paid_subscription and has_trial_deadline:
            next_org_status = "suspended" if org_row["status"] == "suspended" else "trial"
            conn.execute(
                """
                UPDATE organizations
                SET status = ?,
                    max_stations = ?,
                    billing_subscription_id = '',
                    billing_invoice_url = '',
                    billing_pending_plan = '',
                    billing_last_event = 'SUBSCRIPTION_CANCELED',
                    billing_last_event_at = ?
                WHERE id = ?
                """,
                (next_org_status, default_trial_max, now_iso, org_id),
            )
            conn.execute(
                "UPDATE stations SET billing_status = 'trial' WHERE organization_id = ?",
                (org_id,),
            )
        else:
            next_org_status = "suspended" if org_row["status"] == "suspended" else "past_due"
            conn.execute(
                """
                UPDATE organizations
                SET status = ?,
                    max_stations = ?,
                    billing_subscription_id = '',
                    billing_invoice_url = '',
                    billing_pending_plan = '',
                    billing_last_event = 'SUBSCRIPTION_CANCELED',
                    billing_last_event_at = ?
                WHERE id = ?
                """,
                (next_org_status, default_trial_max, now_iso, org_id),
            )
            conn.execute(
                "UPDATE stations SET billing_status = 'suspended' WHERE organization_id = ?",
                (org_id,),
            )
        updated = conn.execute("SELECT * FROM organizations WHERE id = ?", (org_id,)).fetchone()

    return {"ok": True, "canceled_subscription_id": sub_id, "organization": _format_org_summary(updated)}


@app.post("/api/billing/asaas/webhook")
async def billing_asaas_webhook(request: Request):
    provided_token = request.headers.get("asaas-access-token")
    ok, fail_status, fail_detail = verify_asaas_webhook_token(provided_token)
    if not ok:
        raise HTTPException(status_code=fail_status, detail=fail_detail)

    try:
        payload = await request.json()
    except Exception:
        raise HTTPException(status_code=400, detail="Payload JSON inválido no webhook de pagamento.")
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail="Payload JSON inválido no webhook de pagamento.")

    event = str(payload.get("event") or "").strip().upper()
    if not event:
        raise HTTPException(status_code=400, detail="Campo 'event' ausente no webhook de pagamento.")

    event_id_raw = str(payload.get("id") or "").strip()
    payment = payload.get("payment") if isinstance(payload.get("payment"), dict) else {}
    subscription = payload.get("subscription") if isinstance(payload.get("subscription"), dict) else {}
    payment_id = str(payment.get("id") or "").strip()
    sub_id = str(payment.get("subscription") or subscription.get("id") or "").strip()
    cust_id = str(payment.get("customer") or subscription.get("customer") or "").strip()
    ext_ref = str(payment.get("externalReference") or subscription.get("externalReference") or "").strip()
    date_updated = str(
        payload.get("dateCreated")
        or payment.get("dateUpdated")
        or payment.get("confirmedDate")
        or payment.get("paymentDate")
        or payment.get("dateCreated")
        or subscription.get("dateUpdated")
        or subscription.get("dateCreated")
        or ""
    ).strip()
    invoice_url = str(payment.get("invoiceUrl") or payment.get("bankSlipUrl") or subscription.get("invoiceUrl") or "").strip()
    parsed_ref = parse_external_reference(ext_ref)

    event_key = ""
    if event_id_raw:
        event_key = f"id:{event_id_raw}"
    elif payment_id or date_updated:
        event_key = f"det:{event}|{payment_id}|{sub_id}|{date_updated}"

    now_iso = datetime.now(timezone.utc).isoformat()
    with get_conn() as conn:
        if event_key:
            cur_evt = conn.execute(
                """
                INSERT OR IGNORE INTO billing_webhook_events (
                    event_id, event_type, payment_id, subscription_id, organization_id, received_at
                )
                VALUES (?, ?, ?, ?, NULL, ?)
                """,
                (event_key, event, payment_id, sub_id, now_iso),
            )
            if cur_evt.rowcount == 0:
                return {
                    "ok": True,
                    "matched": True,
                    "duplicate": True,
                    "ignored": True,
                    "reason": "duplicate_event",
                    "event": event,
                    "event_id": event_key,
                }

        org_row = None
        if sub_id:
            org_row = conn.execute(
                "SELECT * FROM organizations WHERE billing_subscription_id = ?",
                (sub_id,),
            ).fetchone()
        if org_row is None and cust_id:
            org_row = conn.execute(
                "SELECT * FROM organizations WHERE billing_customer_id = ?",
                (cust_id,),
            ).fetchone()
        if org_row is None and parsed_ref["org_id"] is not None:
            org_row = conn.execute(
                "SELECT * FROM organizations WHERE id = ?",
                (parsed_ref["org_id"],),
            ).fetchone()

        if org_row is None:
            return {"ok": True, "matched": False, "event": event}

        org_id = int(org_row["id"])
        if parsed_ref["org_id"] is not None and int(parsed_ref["org_id"]) != org_id:
            return {
                "ok": True,
                "matched": False,
                "ignored": True,
                "reason": "org_mismatch",
                "event": event,
            }

        if event_key:
            conn.execute(
                "UPDATE billing_webhook_events SET organization_id = ? WHERE event_id = ?",
                (org_id, event_key),
            )

        current_sub_id = (org_row["billing_subscription_id"] or "").strip()
        if sub_id and current_sub_id and sub_id != current_sub_id:
            return {
                "ok": True,
                "matched": True,
                "ignored": True,
                "reason": "stale_subscription",
                "organization_id": org_id,
                "event": event,
            }

        target_station_status = ASAAS_EVENT_TO_BILLING_STATUS.get(event)
        if not target_station_status:
            conn.execute(
                "UPDATE organizations SET billing_last_event = ?, billing_last_event_at = ? WHERE id = ?",
                (event, now_iso, org_id),
            )
            return {
                "ok": True,
                "matched": True,
                "ignored": True,
                "organization_id": org_id,
                "event": event,
            }

        # Avalia cortesia considerando validade (expira se já venceu)
        org_row = _sync_expired_complimentary_if_needed(conn, org_row)
        comp = _evaluate_org_complimentary(org_row)

        if target_station_status == "active":
            # Confirmação de pagamento consolida a organização como assinante paga regular no Asaas
            # e encerra qualquer cortesia beta (ativa ou expirada) para que a régua futura funcione normalmente.
            was_complimentary = bool(comp["effective"] or comp["expired"] or comp["raw_active"])
            raw_plan_candidates = (
                parsed_ref["plan"],
                (org_row["billing_pending_plan"] or "").strip(),
                org_row["plan"],
            )
            resolved_plan = next(
                (p for p in raw_plan_candidates if p and p in BILLING_PLANS),
                "posto_unico",
            )
            resolved_cycle = parsed_ref["cycle"] or (org_row["billing_cycle"] or "monthly")
            plan_spec = BILLING_PLANS[resolved_plan]
            new_max_stations = int(plan_spec["max_stations"])
            next_org_status = "suspended" if org_row["status"] == "suspended" else "active"
            next_cust_id = cust_id or (org_row["billing_customer_id"] or "")
            next_sub_id = sub_id or (org_row["billing_subscription_id"] or "")
            next_invoice = invoice_url or (org_row["billing_invoice_url"] or "")
            conn.execute(
                """
                UPDATE organizations
                SET plan = ?,
                    status = ?,
                    max_stations = ?,
                    billing_customer_id = ?,
                    billing_subscription_id = ?,
                    billing_provider = 'asaas',
                    billing_cycle = ?,
                    billing_invoice_url = ?,
                    billing_pending_plan = '',
                    billing_last_event = ?,
                    billing_last_event_at = ?,
                    first_paid_at = COALESCE(first_paid_at, ?),
                    complimentary_active = 0,
                    complimentary_until = NULL
                WHERE id = ?
                """,
                (
                    resolved_plan,
                    next_org_status,
                    new_max_stations,
                    next_cust_id,
                    next_sub_id,
                    resolved_cycle,
                    next_invoice,
                    event,
                    now_iso,
                    now_iso,
                    org_id,
                ),
            )
            conn.execute(
                "UPDATE stations SET billing_status = 'active' WHERE organization_id = ?",
                (org_id,),
            )
            return {
                "ok": True,
                "matched": True,
                "organization_id": org_id,
                "event": event,
                "billing_status": "active",
                "plan": resolved_plan,
                "max_stations": new_max_stations,
                "complimentary_ended": was_complimentary,
            }

        # Eventos de rebaixamento (PAYMENT_OVERDUE -> past_due; SUBSCRIPTION_DELETED / PAYMENT_REFUNDED -> suspended):
        # Proteção: webhooks do Asaas NÃO podem rebaixar enquanto a Cortesia Beta estiver ativa dentro da validade.
        if comp["effective"]:
            conn.execute(
                "UPDATE organizations SET billing_last_event = ?, billing_last_event_at = ? WHERE id = ?",
                (event, now_iso, org_id),
            )
            return {
                "ok": True,
                "matched": True,
                "ignored": True,
                "reason": "complimentary_active_protected",
                "organization_id": org_id,
                "event": event,
                "billing_status": "active",
            }

        next_org_status = "suspended" if org_row["status"] == "suspended" else "past_due"
        next_sub_id = "" if event == "SUBSCRIPTION_DELETED" else (sub_id or (org_row["billing_subscription_id"] or ""))
        next_invoice = invoice_url or (org_row["billing_invoice_url"] or "")
        if event in ("SUBSCRIPTION_DELETED", "PAYMENT_REFUNDED"):
            next_max_stations = int(_get_parsed_app_settings(conn)["default_max_stations_trial"])
        else:
            next_max_stations = int(org_row["max_stations"] or 1)
        conn.execute(
            """
            UPDATE organizations
            SET status = ?,
                max_stations = ?,
                billing_subscription_id = ?,
                billing_invoice_url = ?,
                billing_last_event = ?,
                billing_last_event_at = ?
            WHERE id = ?
            """,
            (next_org_status, next_max_stations, next_sub_id, next_invoice, event, now_iso, org_id),
        )
        conn.execute(
            "UPDATE stations SET billing_status = ? WHERE organization_id = ?",
            (target_station_status, org_id),
        )
        return {
            "ok": True,
            "matched": True,
            "organization_id": org_id,
            "event": event,
            "billing_status": target_station_status,
        }


@app.post("/api/superadmin/organizations/{org_id}/complimentary")
def superadmin_set_organization_complimentary(
    org_id: int,
    payload: SuperadminComplimentaryPayload,
    user: dict = Depends(require_superadmin),
):
    now_dt = datetime.now(timezone.utc)
    now_iso = now_dt.isoformat()
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM organizations WHERE id = ?", (org_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Organização não encontrada.")

        if payload.active:
            comp_until = None
            if payload.complimentary_until and payload.complimentary_until.strip():
                comp_until = _normalize_deadline_iso(
                    payload.complimentary_until, field_label="Validade da cortesia"
                )
            elif payload.complimentary_days is not None:
                comp_until = (now_dt + timedelta(days=payload.complimentary_days)).isoformat()

            plan = payload.plan or (row["plan"] if (row["plan"] or "trial") != "trial" else "posto_unico")
            max_stations = (
                payload.max_stations
                if payload.max_stations is not None
                else max(int(row["max_stations"] or 1), _PLAN_DEFAULT_MAX_STATIONS.get(plan, 1))
            )
            reason = payload.reason.strip() or (row["complimentary_reason"] or "Cortesia Beta concedida pelo Superadmin")
            conn.execute(
                """
                UPDATE organizations
                SET plan = ?,
                    status = 'active',
                    max_stations = ?,
                    complimentary_active = 1,
                    complimentary_until = ?,
                    complimentary_reason = ?,
                    complimentary_granted_by = ?,
                    complimentary_granted_at = ?,
                    suspended_reason = '',
                    suspended_at = NULL
                WHERE id = ?
                """,
                (plan, max_stations, comp_until, reason, user["username"], now_iso, org_id),
            )
            conn.execute(
                "UPDATE stations SET billing_status = 'active' WHERE organization_id = ?",
                (org_id,),
            )
        else:
            has_paid_asaas = _has_confirmed_asaas_subscription(dict(row))
            if has_paid_asaas:
                conn.execute(
                    """
                    UPDATE organizations
                    SET complimentary_active = 0,
                        complimentary_until = NULL,
                        complimentary_reason = ''
                    WHERE id = ?
                    """,
                    (org_id,),
                )
            else:
                next_status = "suspended" if row["status"] == "suspended" else "trial"
                conn.execute(
                    """
                    UPDATE organizations
                    SET status = ?,
                        complimentary_active = 0,
                        complimentary_until = NULL,
                        complimentary_reason = ''
                    WHERE id = ?
                    """,
                    (next_status, org_id),
                )
                conn.execute(
                    "UPDATE stations SET billing_status = 'trial' WHERE organization_id = ?",
                    (org_id,),
                )

        updated = conn.execute("SELECT * FROM organizations WHERE id = ?", (org_id,)).fetchone()
    return _format_org_summary(updated)


@app.get("/api/superadmin/beta-coupons")
def superadmin_list_beta_coupons(user: dict = Depends(require_superadmin)):
    with get_conn() as conn:
        rows = conn.execute("SELECT * FROM beta_coupons ORDER BY id DESC").fetchall()
    return [_format_beta_coupon_row(r) for r in rows]


@app.post("/api/superadmin/beta-coupons")
def superadmin_create_beta_coupon(
    payload: BetaCouponCreatePayload,
    user: dict = Depends(require_superadmin),
):
    now_dt = datetime.now(timezone.utc)
    now_iso = now_dt.isoformat()

    if payload.valid_until and payload.valid_until.strip():
        valid_until_raw = payload.valid_until.strip()
        if len(valid_until_raw) == 10:
            try:
                parsed_date = date.fromisoformat(valid_until_raw)
            except Exception:
                raise HTTPException(status_code=400, detail="Data de validade inválida. Use o formato YYYY-MM-DD.")
            if parsed_date < now_dt.date():
                raise HTTPException(status_code=400, detail="A data limite de resgate deve ser hoje ou uma data futura.")
            valid_until = valid_until_raw
        else:
            valid_dt = _parse_utc_deadline(valid_until_raw)
            if valid_dt is None:
                raise HTTPException(status_code=400, detail="Data de validade inválida. Use o formato YYYY-MM-DD.")
            if valid_dt <= now_dt:
                raise HTTPException(status_code=400, detail="A data limite de resgate deve ser futura.")
            valid_until = valid_dt.isoformat()
    else:
        valid_until = (now_dt + timedelta(days=int(payload.redeem_days or 15))).date().isoformat()

    max_stations = (
        payload.max_stations
        if payload.max_stations is not None
        else _PLAN_DEFAULT_MAX_STATIONS.get(payload.plan, 1)
    )

    with get_conn() as conn:
        if payload.code and payload.code.strip():
            code = re.sub(r"\s+", "", payload.code.strip().upper())
            if len(code) < 4:
                raise HTTPException(status_code=400, detail="Informe um código com pelo menos 4 caracteres.")
            dup = conn.execute("SELECT id FROM beta_coupons WHERE UPPER(code) = ?", (code,)).fetchone()
            if dup:
                raise HTTPException(status_code=400, detail=f"Já existe um cupom beta com o código '{code}'.")
        else:
            code = _generate_beta_coupon_code(conn, prefix=payload.prefix)

        cur = conn.execute(
            """
            INSERT INTO beta_coupons (
                code, description, plan, max_stations, max_uses, used_count,
                valid_until, complimentary_days, active, created_by, created_at
            )
            VALUES (?, ?, ?, ?, ?, 0, ?, ?, ?, ?, ?)
            """,
            (
                code,
                payload.description.strip(),
                payload.plan,
                max_stations,
                payload.max_uses,
                valid_until,
                payload.complimentary_days,
                1 if payload.active else 0,
                user["username"],
                now_iso,
            ),
        )
        row = conn.execute("SELECT * FROM beta_coupons WHERE id = ?", (cur.lastrowid,)).fetchone()
    return _format_beta_coupon_row(row)


@app.put("/api/superadmin/beta-coupons/{coupon_id}")
def superadmin_update_beta_coupon(
    coupon_id: int,
    payload: BetaCouponUpdatePayload,
    user: dict = Depends(require_superadmin),
):
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM beta_coupons WHERE id = ?", (coupon_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Cupom beta não encontrado.")

        desc = payload.description.strip() if payload.description is not None else row["description"]
        plan = payload.plan if payload.plan is not None else row["plan"]
        max_stations = payload.max_stations if payload.max_stations is not None else row["max_stations"]
        max_uses = payload.max_uses if payload.max_uses is not None else row["max_uses"]
        complimentary_days = (
            payload.complimentary_days if payload.complimentary_days is not None else row["complimentary_days"]
        )
        active = (1 if payload.active else 0) if payload.active is not None else row["active"]

        if payload.valid_until is not None:
            vu = payload.valid_until.strip()
            if not vu:
                raise HTTPException(
                    status_code=400,
                    detail="A validade para resgate é obrigatória; cupons perpétuos não são permitidos.",
                )
            if len(vu) == 10:
                try:
                    date.fromisoformat(vu)
                except Exception:
                    raise HTTPException(status_code=400, detail="Data de validade inválida. Use YYYY-MM-DD.")
            elif _parse_utc_deadline(vu) is None:
                raise HTTPException(status_code=400, detail="Data de validade inválida. Use YYYY-MM-DD.")
            valid_until = vu
        else:
            valid_until = row["valid_until"]

        conn.execute(
            """
            UPDATE beta_coupons
            SET description = ?, plan = ?, max_stations = ?, max_uses = ?,
                valid_until = ?, complimentary_days = ?, active = ?
            WHERE id = ?
            """,
            (desc, plan, max_stations, max_uses, valid_until, complimentary_days, active, coupon_id),
        )
        updated = conn.execute("SELECT * FROM beta_coupons WHERE id = ?", (coupon_id,)).fetchone()
    return _format_beta_coupon_row(updated)


@app.delete("/api/superadmin/beta-coupons/{coupon_id}")
def superadmin_delete_beta_coupon(coupon_id: int, user: dict = Depends(require_superadmin)):
    with get_conn() as conn:
        cur = conn.execute("DELETE FROM beta_coupons WHERE id = ?", (coupon_id,))
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="Cupom beta não encontrado.")
    return {"ok": True}