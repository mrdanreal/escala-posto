import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
from datetime import datetime, timezone
from typing import Any, Iterable, Optional

from legal import DEFAULT_TERMS_VERSION

try:
    import psycopg2
    import psycopg2.extras
except ImportError:  # pragma: no cover
    psycopg2 = None

DATA_DIR = os.environ.get("DATA_DIR", ".")
os.makedirs(DATA_DIR, exist_ok=True)
DB_PATH = os.path.join(DATA_DIR, "escala.db")
SECRET_FILE = os.path.join(DATA_DIR, ".secret_key")
DATABASE_URL = (os.environ.get("DATABASE_URL") or "").strip()

DB_INTEGRITY_ERRORS: tuple[type[BaseException], ...] = (
    (sqlite3.IntegrityError, psycopg2.IntegrityError) if psycopg2 is not None else (sqlite3.IntegrityError,)
)

_PG_ID_TABLES = frozenset({
    "organizations",
    "stations",
    "users",
    "shifts",
    "employees",
    "schedules",
    "schedule_versions",
    "crew_access",
    "crew_notifications",
    "crew_requests",
    "promo_campaigns",
    "beta_coupons",
    "legal_acceptances",
    "password_reset_tokens",
    "waitlist_leads",
    "support_requests",
    "beta_feedback",
    "email_verification_tokens",
    "station_employee_usage",
    "billing_webhook_events",
})


def canonicalize_email(raw: Optional[str]) -> str:
    """Normaliza e-mail para deduplicação anti-trial infinito.

    - lowercase + strip
    - remove '+tag' do local-part em qualquer domínio
    - normaliza googlemail.com -> gmail.com e remove pontos do local-part no Gmail
    """
    em = (raw or "").strip().lower()
    if not em or "@" not in em:
        return ""
    local, domain = em.split("@", 1)
    if not local or not domain or "@" in domain:
        return ""
    local = local.split("+", 1)[0]
    if domain in ("gmail.com", "googlemail.com"):
        domain = "gmail.com"
        local = local.replace(".", "")
    if not local:
        return ""
    return f"{local}@{domain}"

STATION_VALID_UNIT_TYPES: tuple[str, ...] = ("posto_pista", "conveniencia", "comercio")
WAITLIST_VALID_STATUSES: tuple[str, ...] = ("pending", "contacted", "invited", "archived")
SUPPORT_VALID_CATEGORIES: tuple[str, ...] = ("setup", "escala", "cobranca", "bug", "duvida")
SUPPORT_VALID_STATUSES: tuple[str, ...] = ("open", "in_progress", "resolved")
SUPPORT_VALID_PRIORITIES: tuple[str, ...] = ("normal", "high")
BETA_FEEDBACK_VALID_INTENTS: tuple[str, ...] = ("sim", "talvez", "nao")
BETA_FEEDBACK_VALID_TRIGGERS: tuple[str, ...] = (
    "first_publish",
    "trial_ending",
    "trial_expired",
    "manual",
    "email_link",
)

DEFAULT_APP_SETTINGS: dict[str, str] = {
    "default_trial_days": "14",
    "public_signup_enabled": "true",
    "active_terms_version": DEFAULT_TERMS_VERSION,
    "default_max_stations_trial": "1",
    "support_email": "suporte@escalalegal.com.br",
}


def is_postgres_url(url: Optional[str] = None) -> bool:
    target = (DATABASE_URL if url is None else url).strip().lower()
    return target.startswith("postgres://") or target.startswith("postgresql://")


def get_db_backend() -> str:
    return "postgresql" if is_postgres_url() else "sqlite"


def _normalize_postgres_url(url: str) -> str:
    if url.startswith("postgres://"):
        return "postgresql://" + url[len("postgres://"):]
    return url


def _translate_placeholders(sql: str) -> str:
    """Converte placeholders '?' (SQLite) para '%s' (PostgreSQL) fora de literais entre aspas simples."""
    out: list[str] = []
    in_single = False
    i = 0
    n = len(sql)
    while i < n:
        ch = sql[i]
        if ch == "'":
            out.append(ch)
            if in_single and i + 1 < n and sql[i + 1] == "'":
                out.append("'")
                i += 2
                continue
            in_single = not in_single
        elif ch == "?" and not in_single:
            out.append("%s")
        elif ch == "%" and not in_single:
            out.append("%%")
        else:
            out.append(ch)
        i += 1
    return "".join(out)


def _translate_sql_for_postgres(sql: str) -> tuple[str, bool]:
    """Adapta SQL escrito no dialeto SQLite do projeto para PostgreSQL.

    Retorna (sql_adaptado, expects_returning_id).
    """
    translated = _translate_placeholders(sql)
    translated = re.sub(
        r"\bINTEGER\s+PRIMARY\s+KEY\s+AUTOINCREMENT\b",
        "SERIAL PRIMARY KEY",
        translated,
        flags=re.IGNORECASE,
    )

    is_insert_or_ignore = bool(re.match(r"^\s*INSERT\s+OR\s+IGNORE\s+INTO\b", translated, flags=re.IGNORECASE))
    if is_insert_or_ignore:
        translated = re.sub(
            r"^\s*INSERT\s+OR\s+IGNORE\s+INTO\b",
            "INSERT INTO",
            translated,
            count=1,
            flags=re.IGNORECASE,
        )
        stripped = translated.rstrip()
        has_semi = stripped.endswith(";")
        core = stripped[:-1] if has_semi else stripped
        if not re.search(r"\bON\s+CONFLICT\b", core, flags=re.IGNORECASE):
            core = f"{core} ON CONFLICT DO NOTHING"
        translated = f"{core};" if has_semi else core

    expects_returning_id = False
    m_ins = re.match(r"^\s*INSERT\s+INTO\s+([a-zA-Z_][a-zA-Z0-9_]*)\b", translated, flags=re.IGNORECASE)
    if (
        m_ins
        and not is_insert_or_ignore
        and m_ins.group(1).lower() in _PG_ID_TABLES
        and not re.search(r"\bRETURNING\b", translated, flags=re.IGNORECASE)
        and not re.search(r"\bON\s+CONFLICT\b", translated, flags=re.IGNORECASE)
    ):
        stripped = translated.rstrip()
        has_semi = stripped.endswith(";")
        core = stripped[:-1] if has_semi else stripped
        translated = f"{core} RETURNING id;" if has_semi else f"{core} RETURNING id"
        expects_returning_id = True

    return translated, expects_returning_id


def _split_sql_script(script: str) -> list[str]:
    """Divide um script SQL em comandos individuais ignorando ';' dentro de strings ou comentários."""
    stmts: list[str] = []
    buf: list[str] = []
    in_single = False
    in_line_comment = False
    i = 0
    n = len(script)
    while i < n:
        ch = script[i]
        nxt = script[i + 1] if i + 1 < n else ""
        if in_line_comment:
            if ch == "\n":
                in_line_comment = False
                buf.append(ch)
            i += 1
            continue
        if not in_single and ch == "-" and nxt == "-":
            in_line_comment = True
            i += 2
            continue
        if ch == "'":
            buf.append(ch)
            if in_single and nxt == "'":
                buf.append("'")
                i += 2
                continue
            in_single = not in_single
            i += 1
            continue
        if ch == ";" and not in_single:
            stmt = "".join(buf).strip()
            if stmt:
                stmts.append(stmt)
            buf = []
            i += 1
            continue
        buf.append(ch)
        i += 1
    tail = "".join(buf).strip()
    if tail:
        stmts.append(tail)
    return stmts


class _PostgresCursorWrapper:
    def __init__(self, raw_cur: Any, lastrowid: Optional[int] = None):
        self._cur = raw_cur
        self.lastrowid = lastrowid

    @property
    def rowcount(self) -> int:
        return self._cur.rowcount

    def fetchone(self):
        return self._cur.fetchone()

    def fetchall(self):
        return self._cur.fetchall()

    def close(self):
        self._cur.close()


class _PostgresConnectionWrapper:
    def __init__(self, raw_conn: Any):
        self._conn = raw_conn
        self.backend = "postgresql"

    def _new_cursor(self):
        if psycopg2 is not None and hasattr(psycopg2, "extras"):
            return self._conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
        return self._conn.cursor()

    def execute(self, sql: str, params: Optional[Iterable[Any]] = None) -> _PostgresCursorWrapper:
        adapted, returning_id = _translate_sql_for_postgres(sql)
        cur = self._new_cursor()
        if params is None:
            cur.execute(adapted)
        else:
            cur.execute(adapted, tuple(params))
        lastrowid = None
        if returning_id:
            row = cur.fetchone()
            if row is not None:
                lastrowid = row["id"] if isinstance(row, dict) or hasattr(row, "keys") else row[0]
        return _PostgresCursorWrapper(cur, lastrowid=lastrowid)

    def executemany(self, sql: str, seq_of_params: Iterable[Iterable[Any]]) -> _PostgresCursorWrapper:
        adapted, _ = _translate_sql_for_postgres(sql)
        adapted = re.sub(r"\s+RETURNING\s+id\s*;?\s*$", "", adapted, flags=re.IGNORECASE)
        cur = self._new_cursor()
        cur.executemany(adapted, [tuple(p) for p in seq_of_params])
        return _PostgresCursorWrapper(cur)

    def executescript(self, script: str) -> None:
        for stmt in _split_sql_script(script):
            self.execute(stmt)

    def commit(self) -> None:
        self._conn.commit()

    def rollback(self) -> None:
        self._conn.rollback()

    def close(self) -> None:
        self._conn.close()

    def __enter__(self) -> "_PostgresConnectionWrapper":
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        try:
            if exc_type is None:
                self._conn.commit()
            else:
                self._conn.rollback()
        finally:
            self._conn.close()


APP_SECRET_PLACEHOLDER = "troque-por-um-segredo-aleatorio-de-64-caracteres-hex"
MIN_APP_SECRET_LENGTH = 32
MIN_ADMIN_INITIAL_PASSWORD_LENGTH = 10
_WEAK_ADMIN_INITIAL_PASSWORDS = frozenset({"admin123", "troque-por-uma-senha-forte"})


class InsecureProductionConfigError(RuntimeError):
    pass


def is_production_database() -> bool:
    return bool((os.environ.get("DATABASE_URL") or DATABASE_URL or "").strip())


def validate_production_app_secret(raw_secret: Optional[str]) -> None:
    value = (raw_secret or "").strip()
    if not value:
        raise InsecureProductionConfigError(
            "APP_SECRET ausente: com DATABASE_URL definido (produção) o segredo de sessão é obrigatório. "
            "Gere com: python -c \"import secrets; print(secrets.token_hex(32))\""
        )
    if value == APP_SECRET_PLACEHOLDER:
        raise InsecureProductionConfigError(
            "APP_SECRET ainda é o placeholder do .env.example. Defina um segredo aleatório próprio."
        )
    if len(value) < MIN_APP_SECRET_LENGTH:
        raise InsecureProductionConfigError(
            f"APP_SECRET muito curto ({len(value)} caracteres): o mínimo em produção é {MIN_APP_SECRET_LENGTH}."
        )


def validate_production_admin_initial_password(raw_password: Optional[str]) -> None:
    value = (raw_password or "").strip()
    if not value:
        raise InsecureProductionConfigError(
            "ADMIN_INITIAL_PASSWORD ausente e não há superadmin no banco: defina uma senha forte "
            f"(mínimo {MIN_ADMIN_INITIAL_PASSWORD_LENGTH} caracteres) antes do primeiro boot em produção."
        )
    if value.lower() in _WEAK_ADMIN_INITIAL_PASSWORDS or len(value) < MIN_ADMIN_INITIAL_PASSWORD_LENGTH:
        raise InsecureProductionConfigError(
            "ADMIN_INITIAL_PASSWORD fraca: use ao menos "
            f"{MIN_ADMIN_INITIAL_PASSWORD_LENGTH} caracteres e nunca 'admin123' ou o placeholder do .env.example."
        )


def get_app_secret() -> bytes:
    env = os.environ.get("APP_SECRET")
    if is_production_database():
        validate_production_app_secret(env)
        return env.encode("utf-8")
    if env:
        return env.encode("utf-8")
    if os.path.exists(SECRET_FILE):
        with open(SECRET_FILE, "rb") as f:
            return f.read().strip()
    key = secrets.token_hex(32).encode("utf-8")
    with open(SECRET_FILE, "wb") as f:
        f.write(key)
    return key


def hash_password(password: str, salt: Optional[str] = None) -> str:
    salt = salt or secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 120_000)
    return f"{salt}${dk.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        salt, _ = stored.split("$", 1)
        return hmac.compare_digest(hash_password(password, salt), stored)
    except Exception:
        return False


def get_conn():
    if is_postgres_url():
        if psycopg2 is None:
            raise RuntimeError(
                "DATABASE_URL aponta para PostgreSQL, mas psycopg2 não está instalado. Instale psycopg2-binary."
            )
        raw = psycopg2.connect(_normalize_postgres_url(DATABASE_URL))
        return _PostgresConnectionWrapper(raw)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def check_db_connection() -> bool:
    """Executa uma consulta leve (SELECT 1) para validar conectividade com SQLite ou PostgreSQL."""
    conn = None
    try:
        with get_conn() as conn:
            cur = conn.execute("SELECT 1")
            try:
                row = cur.fetchone()
            finally:
                if hasattr(cur, "close"):
                    cur.close()
            return row is not None
    except Exception:
        return False
    finally:
        if conn is not None and hasattr(conn, "close"):
            try:
                conn.close()
            except Exception:
                pass


def get_table_columns(conn, table_name: str) -> set[str]:
    if getattr(conn, "backend", "sqlite") == "postgresql":
        rows = conn.execute(
            "SELECT column_name FROM information_schema.columns WHERE table_schema = 'public' AND table_name = ?",
            (table_name,),
        ).fetchall()
        return {r["column_name"] for r in rows}
    rows = conn.execute(f"PRAGMA table_info({table_name})").fetchall()
    return {r["name"] for r in rows}


def _normalize_legacy_holidays_json(raw_json: Optional[str]) -> str:
    if raw_json is None:
        return "[]"
    try:
        raw = json.loads(raw_json)
        if not isinstance(raw, list):
            return "[]"
        by_date: dict[str, dict[str, Any]] = {}
        for item in raw:
            if isinstance(item, str) and len(item) == 10:
                prev = by_date.get(item)
                by_date[item] = {
                    "name": prev["name"] if prev else "",
                    "closed": prev["closed"] if prev else False,
                }
            elif isinstance(item, dict) and isinstance(item.get("date"), str):
                by_date[item["date"]] = {
                    "name": str(item.get("name", "")).strip(),
                    "closed": bool(item.get("closed", False)),
                }
        return json.dumps([
            {"date": d, "name": by_date[d]["name"], "closed": bool(by_date[d]["closed"])}
            for d in sorted(by_date.keys())
        ])
    except Exception:
        return "[]"


def _migrate_sqlite_users_role_check_if_needed() -> None:
    """Expande CHECK(role IN (...)) legado do SQLite para incluir 'superadmin' preservando todos os dados."""
    if is_postgres_url() or not os.path.exists(DB_PATH):
        return
    raw = sqlite3.connect(DB_PATH)
    raw.row_factory = sqlite3.Row
    try:
        row = raw.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='users'").fetchone()
        if not row or not row["sql"]:
            return
        ddl = row["sql"]
        if "CHECK" not in ddl.upper() or "superadmin" in ddl:
            return
        cols = [r["name"] for r in raw.execute("PRAGMA table_info(users)").fetchall()]
        has_must_change = "must_change_password" in cols
        has_org = "organization_id" in cols
        has_email = "email" in cols

        raw.execute("PRAGMA foreign_keys = OFF")
        raw.execute("BEGIN")
        raw.execute(
            """
            CREATE TABLE users_migrated (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT NOT NULL UNIQUE,
                email TEXT NOT NULL DEFAULT '',
                password_hash TEXT NOT NULL,
                role TEXT NOT NULL CHECK(role IN ('superadmin', 'admin', 'gerente', 'usuario')),
                organization_id INTEGER REFERENCES organizations(id) ON DELETE CASCADE,
                station_id INTEGER REFERENCES stations(id) ON DELETE SET NULL,
                must_change_password INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL
            )
            """
        )
        select_email = "COALESCE(email, '')" if has_email else "''"
        select_org = "organization_id" if has_org else "NULL"
        select_must = "COALESCE(must_change_password, 0)" if has_must_change else "0"
        raw.execute(
            f"""
            INSERT INTO users_migrated (id, username, email, password_hash, role, organization_id, station_id, must_change_password, created_at)
            SELECT id, username, {select_email}, password_hash, role, {select_org}, station_id, {select_must}, created_at
            FROM users
            """
        )
        raw.execute("DROP TABLE users")
        raw.execute("ALTER TABLE users_migrated RENAME TO users")
        raw.execute("COMMIT")
        raw.execute("PRAGMA foreign_keys = ON")
    except Exception:
        try:
            raw.execute("ROLLBACK")
        except Exception:
            pass
        raise
    finally:
        raw.close()


def init_db():
    if is_production_database():
        validate_production_app_secret(os.environ.get("APP_SECRET"))
    _migrate_sqlite_users_role_check_if_needed()

    with get_conn() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS organizations (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                plan TEXT NOT NULL DEFAULT 'trial',
                status TEXT NOT NULL DEFAULT 'trial' CHECK(status IN ('trial', 'active', 'past_due', 'suspended')),
                trial_ends_at TEXT,
                max_stations INTEGER NOT NULL DEFAULT 1,
                promo_code TEXT NOT NULL DEFAULT '',
                billing_customer_id TEXT NOT NULL DEFAULT '',
                billing_subscription_id TEXT NOT NULL DEFAULT '',
                billing_provider TEXT NOT NULL DEFAULT '',
                billing_cycle TEXT NOT NULL DEFAULT 'monthly',
                billing_payment_method TEXT NOT NULL DEFAULT '',
                billing_invoice_url TEXT NOT NULL DEFAULT '',
                billing_pending_plan TEXT NOT NULL DEFAULT '',
                billing_last_event TEXT NOT NULL DEFAULT '',
                billing_last_event_at TEXT,
                first_paid_at TEXT,
                complimentary_active INTEGER NOT NULL DEFAULT 0,
                complimentary_until TEXT,
                complimentary_reason TEXT NOT NULL DEFAULT '',
                complimentary_granted_by TEXT NOT NULL DEFAULT '',
                complimentary_granted_at TEXT,
                beta_coupon_code TEXT NOT NULL DEFAULT '',
                feedback_email_sent_at TEXT,
                created_at TEXT NOT NULL,
                suspended_reason TEXT NOT NULL DEFAULT '',
                suspended_at TEXT
            );

            CREATE TABLE IF NOT EXISTS beta_coupons (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                code TEXT NOT NULL UNIQUE,
                description TEXT NOT NULL DEFAULT '',
                plan TEXT NOT NULL DEFAULT 'posto_unico',
                max_stations INTEGER NOT NULL DEFAULT 1,
                max_uses INTEGER NOT NULL DEFAULT 1,
                used_count INTEGER NOT NULL DEFAULT 0,
                valid_until TEXT NOT NULL,
                complimentary_days INTEGER NOT NULL,
                active INTEGER NOT NULL DEFAULT 1,
                created_by TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS app_settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                updated_by TEXT NOT NULL DEFAULT ''
            );

            CREATE TABLE IF NOT EXISTS promo_campaigns (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                code TEXT NOT NULL UNIQUE,
                description TEXT NOT NULL DEFAULT '',
                extra_trial_days INTEGER NOT NULL DEFAULT 0,
                grant_plan TEXT NOT NULL DEFAULT '',
                grant_max_stations INTEGER,
                discount_percent INTEGER NOT NULL DEFAULT 0,
                max_uses INTEGER,
                uses_count INTEGER NOT NULL DEFAULT 0,
                valid_until TEXT,
                active INTEGER NOT NULL DEFAULT 1,
                created_by TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS stations (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                organization_id INTEGER REFERENCES organizations(id) ON DELETE CASCADE,
                name TEXT NOT NULL,
                code TEXT DEFAULT '',
                unit_type TEXT NOT NULL DEFAULT 'posto_pista',
                parent_station_id INTEGER REFERENCES stations(id) ON DELETE SET NULL,
                holidays_json TEXT NOT NULL DEFAULT '[]',
                default_start_date TEXT NOT NULL DEFAULT '2026-12-21',
                default_num_days INTEGER NOT NULL DEFAULT 35,
                billing_status TEXT NOT NULL DEFAULT 'trial',
                integration_webhook_url TEXT NOT NULL DEFAULT '',
                integration_webhook_secret TEXT NOT NULL DEFAULT '',
                integration_api_token TEXT NOT NULL DEFAULT '',
                integration_emails_json TEXT NOT NULL DEFAULT '[]',
                integration_auto_send INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                UNIQUE(organization_id, name)
            );

            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT NOT NULL UNIQUE,
                email TEXT NOT NULL DEFAULT '',
                canonical_email TEXT NOT NULL DEFAULT '',
                password_hash TEXT NOT NULL,
                role TEXT NOT NULL CHECK(role IN ('superadmin', 'admin', 'gerente', 'usuario')),
                organization_id INTEGER REFERENCES organizations(id) ON DELETE CASCADE,
                station_id INTEGER REFERENCES stations(id) ON DELETE SET NULL,
                must_change_password INTEGER NOT NULL DEFAULT 0,
                email_verified INTEGER NOT NULL DEFAULT 1,
                email_verified_at TEXT,
                last_login_at TEXT,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS email_verification_tokens (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                token_hash TEXT NOT NULL UNIQUE,
                expires_at TEXT NOT NULL,
                used_at TEXT,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS legal_acceptances (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                organization_id INTEGER NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
                terms_version TEXT NOT NULL,
                accepted_at TEXT NOT NULL,
                ip_address TEXT NOT NULL DEFAULT '',
                user_agent TEXT NOT NULL DEFAULT ''
            );

            CREATE TABLE IF NOT EXISTS password_reset_tokens (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                token_hash TEXT NOT NULL UNIQUE,
                expires_at TEXT NOT NULL,
                used_at TEXT,
                created_at TEXT NOT NULL,
                request_ip TEXT NOT NULL DEFAULT ''
            );

            CREATE TABLE IF NOT EXISTS shifts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                station_id INTEGER NOT NULL REFERENCES stations(id) ON DELETE CASCADE,
                name TEXT NOT NULL,
                start_hhmm TEXT NOT NULL,
                end_hhmm TEXT NOT NULL,
                break_minutes INTEGER NOT NULL DEFAULT 60,
                min_staff INTEGER NOT NULL DEFAULT 2,
                desired_staff INTEGER,
                min_staff_by_weekday_json TEXT NOT NULL DEFAULT '{}',
                desired_staff_by_weekday_json TEXT NOT NULL DEFAULT '{}',
                regime TEXT NOT NULL DEFAULT '5x2',
                intrajornada_mode TEXT NOT NULL DEFAULT 'granted',
                role_tag TEXT NOT NULL DEFAULT ''
            );

            CREATE TABLE IF NOT EXISTS employees (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                station_id INTEGER NOT NULL REFERENCES stations(id) ON DELETE CASCADE,
                ext_id TEXT NOT NULL,
                name TEXT NOT NULL,
                gender TEXT NOT NULL CHECK(gender IN ('M', 'F')),
                fixed_shift TEXT,
                prev_sundays_streak INTEGER NOT NULL DEFAULT 0,
                prev_consecutive_days INTEGER NOT NULL DEFAULT 0,
                absences_json TEXT NOT NULL DEFAULT '[]',
                registration_code TEXT NOT NULL DEFAULT '',
                cpf TEXT NOT NULL DEFAULT '',
                work_regime TEXT NOT NULL DEFAULT '5x2',
                prev_last_shift_end_offset_min INTEGER,
                primary_role TEXT NOT NULL DEFAULT '',
                allowed_roles_json TEXT NOT NULL DEFAULT '[]'
            );

            CREATE TABLE IF NOT EXISTS schedules (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                station_id INTEGER NOT NULL REFERENCES stations(id) ON DELETE CASCADE,
                start_date TEXT NOT NULL,
                num_days INTEGER NOT NULL,
                holidays_json TEXT NOT NULL,
                result_json TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'draft',
                published_at TEXT,
                published_by TEXT,
                legal_hash TEXT NOT NULL DEFAULT '',
                version INTEGER NOT NULL DEFAULT 1,
                effective_from TEXT,
                retification_reason TEXT NOT NULL DEFAULT '',
                created_by TEXT NOT NULL,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS user_stations (
                user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                station_id INTEGER NOT NULL REFERENCES stations(id) ON DELETE CASCADE,
                PRIMARY KEY (user_id, station_id)
            );

            CREATE TABLE IF NOT EXISTS schedule_versions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                schedule_id INTEGER NOT NULL REFERENCES schedules(id) ON DELETE CASCADE,
                version INTEGER NOT NULL,
                status TEXT NOT NULL,
                result_json TEXT NOT NULL,
                legal_hash TEXT NOT NULL DEFAULT '',
                published_at TEXT,
                published_by TEXT,
                effective_from TEXT,
                reason TEXT NOT NULL DEFAULT '',
                archived_reason TEXT NOT NULL DEFAULT '',
                archived_by TEXT NOT NULL,
                archived_at TEXT NOT NULL
            );

            -- Acesso do frentista é ligado ao ext_id (estável), pois a tabela employees é regravada a cada salvamento.
            CREATE TABLE IF NOT EXISTS crew_access (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                station_id INTEGER NOT NULL REFERENCES stations(id) ON DELETE CASCADE,
                employee_ext_id TEXT NOT NULL,
                token_hash TEXT NOT NULL UNIQUE,
                created_by TEXT NOT NULL,
                created_at TEXT NOT NULL,
                last_seen_at TEXT,
                revoked_at TEXT
            );

            CREATE TABLE IF NOT EXISTS crew_notifications (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                station_id INTEGER NOT NULL REFERENCES stations(id) ON DELETE CASCADE,
                employee_ext_id TEXT NOT NULL,
                schedule_id INTEGER REFERENCES schedules(id) ON DELETE CASCADE,
                schedule_version INTEGER,
                kind TEXT NOT NULL,
                title TEXT NOT NULL,
                message TEXT NOT NULL,
                payload_json TEXT NOT NULL DEFAULT '{}',
                urgent INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                read_at TEXT,
                acknowledged_at TEXT
            );

            CREATE TABLE IF NOT EXISTS crew_requests (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                station_id INTEGER NOT NULL REFERENCES stations(id) ON DELETE CASCADE,
                employee_ext_id TEXT NOT NULL,
                employee_name TEXT NOT NULL,
                type TEXT NOT NULL,
                start_date TEXT NOT NULL,
                end_date TEXT NOT NULL,
                desired_shift TEXT NOT NULL DEFAULT '',
                note TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'pending',
                response_note TEXT NOT NULL DEFAULT '',
                decided_by TEXT,
                decided_at TEXT,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS waitlist_leads (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                station_name TEXT NOT NULL,
                email TEXT NOT NULL,
                whatsapp TEXT NOT NULL DEFAULT '',
                notes TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending', 'contacted', 'invited', 'archived')),
                source TEXT NOT NULL DEFAULT 'signup_limit',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS support_requests (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                organization_id INTEGER REFERENCES organizations(id) ON DELETE SET NULL,
                station_id INTEGER REFERENCES stations(id) ON DELETE SET NULL,
                user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
                requester_name TEXT NOT NULL,
                requester_email TEXT NOT NULL DEFAULT '',
                requester_phone TEXT NOT NULL DEFAULT '',
                category TEXT NOT NULL DEFAULT 'duvida' CHECK(category IN ('setup', 'escala', 'cobranca', 'bug', 'duvida')),
                subject TEXT NOT NULL,
                message TEXT NOT NULL,
                context_view TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'open' CHECK(status IN ('open', 'in_progress', 'resolved')),
                priority TEXT NOT NULL DEFAULT 'normal' CHECK(priority IN ('normal', 'high')),
                admin_notes TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                resolved_at TEXT
            );

            CREATE TABLE IF NOT EXISTS beta_feedback (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                organization_id INTEGER REFERENCES organizations(id) ON DELETE SET NULL,
                station_id INTEGER REFERENCES stations(id) ON DELETE SET NULL,
                user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
                respondent_name TEXT NOT NULL DEFAULT '',
                respondent_email TEXT NOT NULL DEFAULT '',
                rating INTEGER NOT NULL CHECK(rating BETWEEN 1 AND 5),
                would_subscribe TEXT NOT NULL DEFAULT 'talvez' CHECK(would_subscribe IN ('sim', 'talvez', 'nao')),
                best_part TEXT NOT NULL DEFAULT '',
                improvement_or_blocker TEXT NOT NULL DEFAULT '',
                trigger_context TEXT NOT NULL DEFAULT 'manual' CHECK(trigger_context IN ('first_publish', 'trial_ending', 'trial_expired', 'manual', 'email_link')),
                admin_notes TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS station_employee_usage (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                station_id INTEGER NOT NULL REFERENCES stations(id) ON DELETE CASCADE,
                identity_key TEXT NOT NULL,
                cpf_norm TEXT NOT NULL DEFAULT '',
                reg_norm TEXT NOT NULL DEFAULT '',
                name_norm TEXT NOT NULL DEFAULT '',
                first_seen_at TEXT NOT NULL,
                last_seen_at TEXT NOT NULL,
                UNIQUE(station_id, identity_key)
            );

            CREATE TABLE IF NOT EXISTS billing_webhook_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                event_id TEXT NOT NULL UNIQUE,
                event_type TEXT NOT NULL,
                organization_id INTEGER REFERENCES organizations(id) ON DELETE SET NULL,
                payment_id TEXT NOT NULL DEFAULT '',
                subscription_id TEXT NOT NULL DEFAULT '',
                received_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_crew_notifications_emp ON crew_notifications(station_id, employee_ext_id);
            CREATE INDEX IF NOT EXISTS idx_crew_requests_station ON crew_requests(station_id, status);
            CREATE INDEX IF NOT EXISTS idx_legal_acceptances_user ON legal_acceptances(user_id, terms_version);
            CREATE INDEX IF NOT EXISTS idx_legal_acceptances_org ON legal_acceptances(organization_id, terms_version);
            CREATE INDEX IF NOT EXISTS idx_password_reset_user ON password_reset_tokens(user_id);
            CREATE INDEX IF NOT EXISTS idx_email_verification_user ON email_verification_tokens(user_id);
            CREATE INDEX IF NOT EXISTS idx_waitlist_leads_email ON waitlist_leads(email);
            CREATE INDEX IF NOT EXISTS idx_waitlist_leads_status ON waitlist_leads(status);
            CREATE INDEX IF NOT EXISTS idx_support_requests_org ON support_requests(organization_id);
            CREATE INDEX IF NOT EXISTS idx_support_requests_status ON support_requests(status);
            CREATE INDEX IF NOT EXISTS idx_support_requests_created ON support_requests(created_at);
            CREATE INDEX IF NOT EXISTS idx_beta_feedback_org ON beta_feedback(organization_id);
            CREATE INDEX IF NOT EXISTS idx_beta_feedback_created ON beta_feedback(created_at);
            CREATE INDEX IF NOT EXISTS idx_station_emp_usage_station_seen ON station_employee_usage(station_id, last_seen_at);
            CREATE INDEX IF NOT EXISTS idx_billing_webhook_events_org ON billing_webhook_events(organization_id);
            CREATE INDEX IF NOT EXISTS idx_billing_webhook_events_received ON billing_webhook_events(received_at);
            """
        )

        # Migrações seguras de colunas para bancos existentes (SQLite e PostgreSQL)
        org_cols = get_table_columns(conn, "organizations")
        if "billing_subscription_id" not in org_cols:
            conn.execute("ALTER TABLE organizations ADD COLUMN billing_subscription_id TEXT NOT NULL DEFAULT ''")
        if "billing_provider" not in org_cols:
            conn.execute("ALTER TABLE organizations ADD COLUMN billing_provider TEXT NOT NULL DEFAULT ''")
        if "billing_cycle" not in org_cols:
            conn.execute("ALTER TABLE organizations ADD COLUMN billing_cycle TEXT NOT NULL DEFAULT 'monthly'")
        if "billing_payment_method" not in org_cols:
            conn.execute("ALTER TABLE organizations ADD COLUMN billing_payment_method TEXT NOT NULL DEFAULT ''")
        if "billing_invoice_url" not in org_cols:
            conn.execute("ALTER TABLE organizations ADD COLUMN billing_invoice_url TEXT NOT NULL DEFAULT ''")
        if "billing_pending_plan" not in org_cols:
            conn.execute("ALTER TABLE organizations ADD COLUMN billing_pending_plan TEXT NOT NULL DEFAULT ''")
        if "billing_last_event" not in org_cols:
            conn.execute("ALTER TABLE organizations ADD COLUMN billing_last_event TEXT NOT NULL DEFAULT ''")
        if "billing_last_event_at" not in org_cols:
            conn.execute("ALTER TABLE organizations ADD COLUMN billing_last_event_at TEXT")
        if "complimentary_active" not in org_cols:
            conn.execute("ALTER TABLE organizations ADD COLUMN complimentary_active INTEGER NOT NULL DEFAULT 0")
        if "complimentary_until" not in org_cols:
            conn.execute("ALTER TABLE organizations ADD COLUMN complimentary_until TEXT")
        if "complimentary_reason" not in org_cols:
            conn.execute("ALTER TABLE organizations ADD COLUMN complimentary_reason TEXT NOT NULL DEFAULT ''")
        if "complimentary_granted_by" not in org_cols:
            conn.execute("ALTER TABLE organizations ADD COLUMN complimentary_granted_by TEXT NOT NULL DEFAULT ''")
        if "complimentary_granted_at" not in org_cols:
            conn.execute("ALTER TABLE organizations ADD COLUMN complimentary_granted_at TEXT")
        if "beta_coupon_code" not in org_cols:
            conn.execute("ALTER TABLE organizations ADD COLUMN beta_coupon_code TEXT NOT NULL DEFAULT ''")
        if "feedback_email_sent_at" not in org_cols:
            conn.execute("ALTER TABLE organizations ADD COLUMN feedback_email_sent_at TEXT")
        if "first_paid_at" not in org_cols:
            conn.execute("ALTER TABLE organizations ADD COLUMN first_paid_at TEXT")

        conn.execute(
            """
            UPDATE organizations
            SET first_paid_at = COALESCE(billing_last_event_at, created_at)
            WHERE first_paid_at IS NULL
              AND billing_provider = 'asaas'
              AND status = 'active'
              AND UPPER(billing_last_event) IN ('PAYMENT_CONFIRMED', 'PAYMENT_RECEIVED')
            """
        )

        conn.execute("CREATE INDEX IF NOT EXISTS idx_organizations_billing_cust ON organizations(billing_customer_id)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_organizations_billing_sub ON organizations(billing_subscription_id)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_beta_coupons_code ON beta_coupons(code)")

        st_cols = get_table_columns(conn, "stations")
        if "organization_id" not in st_cols:
            conn.execute("ALTER TABLE stations ADD COLUMN organization_id INTEGER REFERENCES organizations(id) ON DELETE CASCADE")
        if "holidays_json" not in st_cols:
            conn.execute("ALTER TABLE stations ADD COLUMN holidays_json TEXT NOT NULL DEFAULT '[]'")
        if "default_start_date" not in st_cols:
            conn.execute("ALTER TABLE stations ADD COLUMN default_start_date TEXT NOT NULL DEFAULT '2026-12-21'")
        if "default_num_days" not in st_cols:
            conn.execute("ALTER TABLE stations ADD COLUMN default_num_days INTEGER NOT NULL DEFAULT 35")
        if "billing_status" not in st_cols:
            conn.execute("ALTER TABLE stations ADD COLUMN billing_status TEXT NOT NULL DEFAULT 'trial'")
        if "integration_webhook_url" not in st_cols:
            conn.execute("ALTER TABLE stations ADD COLUMN integration_webhook_url TEXT NOT NULL DEFAULT ''")
        if "integration_webhook_secret" not in st_cols:
            conn.execute("ALTER TABLE stations ADD COLUMN integration_webhook_secret TEXT NOT NULL DEFAULT ''")
        if "integration_api_token" not in st_cols:
            conn.execute("ALTER TABLE stations ADD COLUMN integration_api_token TEXT NOT NULL DEFAULT ''")
        if "integration_emails_json" not in st_cols:
            conn.execute("ALTER TABLE stations ADD COLUMN integration_emails_json TEXT NOT NULL DEFAULT '[]'")
        if "integration_auto_send" not in st_cols:
            conn.execute("ALTER TABLE stations ADD COLUMN integration_auto_send INTEGER NOT NULL DEFAULT 0")
        if "unit_type" not in st_cols:
            conn.execute("ALTER TABLE stations ADD COLUMN unit_type TEXT NOT NULL DEFAULT 'posto_pista'")
        if "parent_station_id" not in st_cols:
            conn.execute("ALTER TABLE stations ADD COLUMN parent_station_id INTEGER REFERENCES stations(id) ON DELETE SET NULL")

        usr_cols = get_table_columns(conn, "users")
        if "must_change_password" not in usr_cols:
            conn.execute("ALTER TABLE users ADD COLUMN must_change_password INTEGER NOT NULL DEFAULT 0")
        if "organization_id" not in usr_cols:
            conn.execute("ALTER TABLE users ADD COLUMN organization_id INTEGER REFERENCES organizations(id) ON DELETE CASCADE")
        if "email" not in usr_cols:
            conn.execute("ALTER TABLE users ADD COLUMN email TEXT NOT NULL DEFAULT ''")
        if "canonical_email" not in usr_cols:
            conn.execute("ALTER TABLE users ADD COLUMN canonical_email TEXT NOT NULL DEFAULT ''")
        if "email_verified" not in usr_cols:
            conn.execute("ALTER TABLE users ADD COLUMN email_verified INTEGER NOT NULL DEFAULT 1")
        if "email_verified_at" not in usr_cols:
            conn.execute("ALTER TABLE users ADD COLUMN email_verified_at TEXT")
        if "last_login_at" not in usr_cols:
            conn.execute("ALTER TABLE users ADD COLUMN last_login_at TEXT")

        for u_row_em in conn.execute(
            "SELECT id, email FROM users WHERE email != '' AND (canonical_email IS NULL OR canonical_email = '')"
        ).fetchall():
            canon_em = canonicalize_email(u_row_em["email"])
            if canon_em:
                conn.execute("UPDATE users SET canonical_email = ? WHERE id = ?", (canon_em, u_row_em["id"]))

        conn.execute("CREATE INDEX IF NOT EXISTS idx_stations_org ON stations(organization_id)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_stations_parent ON stations(parent_station_id)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_users_org ON users(organization_id)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_users_email ON users(email)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_users_canonical_email ON users(canonical_email)")

        shift_cols = get_table_columns(conn, "shifts")
        if "regime" not in shift_cols:
            conn.execute("ALTER TABLE shifts ADD COLUMN regime TEXT NOT NULL DEFAULT '5x2'")
        if "intrajornada_mode" not in shift_cols:
            conn.execute("ALTER TABLE shifts ADD COLUMN intrajornada_mode TEXT NOT NULL DEFAULT 'granted'")
        if "desired_staff" not in shift_cols:
            conn.execute("ALTER TABLE shifts ADD COLUMN desired_staff INTEGER")
        if "min_staff_by_weekday_json" not in shift_cols:
            conn.execute("ALTER TABLE shifts ADD COLUMN min_staff_by_weekday_json TEXT NOT NULL DEFAULT '{}'")
        if "desired_staff_by_weekday_json" not in shift_cols:
            conn.execute("ALTER TABLE shifts ADD COLUMN desired_staff_by_weekday_json TEXT NOT NULL DEFAULT '{}'")
        if "role_tag" not in shift_cols:
            conn.execute("ALTER TABLE shifts ADD COLUMN role_tag TEXT NOT NULL DEFAULT ''")

        emp_cols = get_table_columns(conn, "employees")
        if "absences_json" not in emp_cols:
            conn.execute("ALTER TABLE employees ADD COLUMN absences_json TEXT NOT NULL DEFAULT '[]'")
        if "registration_code" not in emp_cols:
            conn.execute("ALTER TABLE employees ADD COLUMN registration_code TEXT NOT NULL DEFAULT ''")
        if "cpf" not in emp_cols:
            conn.execute("ALTER TABLE employees ADD COLUMN cpf TEXT NOT NULL DEFAULT ''")
        if "work_regime" not in emp_cols:
            conn.execute("ALTER TABLE employees ADD COLUMN work_regime TEXT NOT NULL DEFAULT '5x2'")
        if "prev_last_shift_end_offset_min" not in emp_cols:
            conn.execute("ALTER TABLE employees ADD COLUMN prev_last_shift_end_offset_min INTEGER")
        if "primary_role" not in emp_cols:
            conn.execute("ALTER TABLE employees ADD COLUMN primary_role TEXT NOT NULL DEFAULT ''")
        if "allowed_roles_json" not in emp_cols:
            conn.execute("ALTER TABLE employees ADD COLUMN allowed_roles_json TEXT NOT NULL DEFAULT '[]'")

        sched_cols = get_table_columns(conn, "schedules")
        if "status" not in sched_cols:
            conn.execute("ALTER TABLE schedules ADD COLUMN status TEXT NOT NULL DEFAULT 'draft'")
        if "published_at" not in sched_cols:
            conn.execute("ALTER TABLE schedules ADD COLUMN published_at TEXT")
        if "published_by" not in sched_cols:
            conn.execute("ALTER TABLE schedules ADD COLUMN published_by TEXT")
        if "legal_hash" not in sched_cols:
            conn.execute("ALTER TABLE schedules ADD COLUMN legal_hash TEXT NOT NULL DEFAULT ''")
        if "version" not in sched_cols:
            conn.execute("ALTER TABLE schedules ADD COLUMN version INTEGER NOT NULL DEFAULT 1")
        if "effective_from" not in sched_cols:
            conn.execute("ALTER TABLE schedules ADD COLUMN effective_from TEXT")
        if "retification_reason" not in sched_cols:
            conn.execute("ALTER TABLE schedules ADD COLUMN retification_reason TEXT NOT NULL DEFAULT ''")

        # Migra vínculo legado users.station_id -> user_stations (N:N) sem perder dados
        conn.execute(
            """
            INSERT OR IGNORE INTO user_stations (user_id, station_id)
            SELECT u.id, u.station_id
            FROM users u
            INNER JOIN stations s ON s.id = u.station_id
            WHERE u.station_id IS NOT NULL AND u.role NOT IN ('admin', 'superadmin')
            """
        )

        now = datetime.now(timezone.utc).isoformat()

        # Parâmetros globais padrão
        for k, v in DEFAULT_APP_SETTINGS.items():
            conn.execute(
                "INSERT OR IGNORE INTO app_settings (key, value, updated_at, updated_by) VALUES (?, ?, ?, 'system')",
                (k, v, now),
            )

        # Organização padrão (seed e migração automática de dados legados)
        org_row = conn.execute("SELECT id FROM organizations ORDER BY id ASC LIMIT 1").fetchone()
        if org_row is None:
            cur_org = conn.execute(
                """
                INSERT INTO organizations (name, plan, status, trial_ends_at, max_stations, promo_code, billing_customer_id, created_at, suspended_reason, suspended_at)
                VALUES (?, 'corporativo', 'active', NULL, 999, '', '', ?, '', NULL)
                """,
                ("Organização Principal", now),
            )
            default_org_id = cur_org.lastrowid
        else:
            default_org_id = org_row["id"]

        conn.execute("UPDATE stations SET organization_id = ? WHERE organization_id IS NULL", (default_org_id,))
        conn.execute("UPDATE users SET organization_id = ? WHERE organization_id IS NULL", (default_org_id,))

        for st in conn.execute("SELECT id, holidays_json FROM stations").fetchall():
            norm = _normalize_legacy_holidays_json(st["holidays_json"])
            if norm != st["holidays_json"]:
                conn.execute("UPDATE stations SET holidays_json = ? WHERE id = ?", (norm, st["id"]))

        row = conn.execute("SELECT COUNT(*) AS c FROM stations").fetchone()
        if row["c"] == 0:
            initial_holidays = json.dumps([
                {"date": "2026-12-25", "name": "Natal", "closed": False},
                {"date": "2027-01-01", "name": "Confraternização Universal", "closed": False},
            ])
            cur = conn.execute(
                "INSERT INTO stations (organization_id, name, code, holidays_json, default_start_date, default_num_days, created_at) VALUES (?, ?, ?, ?, '2026-12-21', 35, ?)",
                (default_org_id, "Posto 1 - Principal", "P01", initial_holidays, now),
            )
            st_id = cur.lastrowid

            conn.executemany(
                "INSERT INTO shifts (station_id, name, start_hhmm, end_hhmm, break_minutes, min_staff) VALUES (?, ?, ?, ?, ?, ?)",
                [
                    (st_id, "Manhã", "05:00", "13:00", 60, 2),
                    (st_id, "Tarde", "13:00", "22:00", 60, 2),
                ],
            )
            default_emps = [
                (st_id, "E1", "Carlos", "M", "Manhã", 0, 0, "[]"),
                (st_id, "E2", "João", "M", "Manhã", 0, 0, "[]"),
                (st_id, "E3", "Ana", "F", "Manhã", 0, 0, "[]"),
                (st_id, "E4", "Mariana", "F", "Manhã", 0, 0, "[]"),
                (st_id, "E5", "Pedro", "M", "Tarde", 0, 0, "[]"),
                (st_id, "E6", "Lucas", "M", "Tarde", 0, 0, "[]"),
                (st_id, "E7", "Rafael", "M", "Tarde", 0, 0, "[]"),
                (st_id, "E8", "Juliana", "F", "Tarde", 0, 0, "[]"),
                (st_id, "E9", "Beatriz", "F", "Tarde", 0, 0, "[]"),
            ]
            conn.executemany(
                "INSERT INTO employees (station_id, ext_id, name, gender, fixed_shift, prev_sundays_streak, prev_consecutive_days, absences_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                default_emps,
            )

        env_pw = (os.environ.get("ADMIN_INITIAL_PASSWORD") or "").strip()
        u_row = conn.execute("SELECT COUNT(*) AS c FROM users").fetchone()
        if u_row["c"] == 0:
            if is_production_database():
                validate_production_admin_initial_password(env_pw)
            initial_pw = env_pw or "admin123"
            must_change = 1 if initial_pw == "admin123" else 0
            conn.execute(
                "INSERT INTO users (username, email, canonical_email, password_hash, role, organization_id, station_id, must_change_password, email_verified, email_verified_at, created_at) VALUES (?, ?, ?, ?, 'superadmin', ?, NULL, ?, 1, ?, ?)",
                ("admin", "admin@escalalegal.local", canonicalize_email("admin@escalalegal.local"), hash_password(initial_pw), default_org_id, must_change, now, now),
            )
        else:
            # Migração segura: promove o 'admin' legado da plataforma a 'superadmin' caso ainda não exista superadmin
            sa_row = conn.execute("SELECT COUNT(*) AS c FROM users WHERE role = 'superadmin'").fetchone()
            if sa_row["c"] == 0:
                legacy_admin = conn.execute(
                    "SELECT id FROM users WHERE username = 'admin' AND role = 'admin'"
                ).fetchone()
                if legacy_admin:
                    conn.execute("UPDATE users SET role = 'superadmin' WHERE id = ?", (legacy_admin["id"],))
            if env_pw and env_pw != "admin123":
                admin_row = conn.execute(
                    "SELECT id, password_hash, must_change_password FROM users WHERE username = 'admin' AND role IN ('admin', 'superadmin')"
                ).fetchone()
                if (
                    admin_row
                    and admin_row["must_change_password"] == 1
                    and verify_password("admin123", admin_row["password_hash"])
                ):
                    conn.execute(
                        "UPDATE users SET password_hash = ?, must_change_password = 0 WHERE id = ?",
                        (hash_password(env_pw), admin_row["id"]),
                    )


def delete_organization_cascade(conn, org_id: int) -> dict[str, int]:
    """Remove atomicamente uma organização e todos os registros dependentes na ordem de FK.

    Compatível com SQLite (incluindo PRAGMA foreign_keys = ON) e PostgreSQL
    (_translate_sql_for_postgres). Deve ser chamada dentro de uma transação ativa.
    """
    steps: list[tuple[str, str, tuple[Any, ...]]] = [
        (
            "schedule_versions",
            """
            DELETE FROM schedule_versions
            WHERE schedule_id IN (
                SELECT id FROM schedules
                WHERE station_id IN (SELECT id FROM stations WHERE organization_id = ?)
            )
            """,
            (org_id,),
        ),
        (
            "crew_notifications",
            """
            DELETE FROM crew_notifications
            WHERE station_id IN (SELECT id FROM stations WHERE organization_id = ?)
               OR schedule_id IN (
                   SELECT id FROM schedules
                   WHERE station_id IN (SELECT id FROM stations WHERE organization_id = ?)
               )
            """,
            (org_id, org_id),
        ),
        (
            "crew_requests",
            "DELETE FROM crew_requests WHERE station_id IN (SELECT id FROM stations WHERE organization_id = ?)",
            (org_id,),
        ),
        (
            "crew_access",
            "DELETE FROM crew_access WHERE station_id IN (SELECT id FROM stations WHERE organization_id = ?)",
            (org_id,),
        ),
        (
            "schedules",
            "DELETE FROM schedules WHERE station_id IN (SELECT id FROM stations WHERE organization_id = ?)",
            (org_id,),
        ),
        (
            "station_employee_usage",
            "DELETE FROM station_employee_usage WHERE station_id IN (SELECT id FROM stations WHERE organization_id = ?)",
            (org_id,),
        ),
        (
            "employees",
            "DELETE FROM employees WHERE station_id IN (SELECT id FROM stations WHERE organization_id = ?)",
            (org_id,),
        ),
        (
            "shifts",
            "DELETE FROM shifts WHERE station_id IN (SELECT id FROM stations WHERE organization_id = ?)",
            (org_id,),
        ),
        (
            "user_stations",
            """
            DELETE FROM user_stations
            WHERE user_id IN (SELECT id FROM users WHERE organization_id = ?)
               OR station_id IN (SELECT id FROM stations WHERE organization_id = ?)
            """,
            (org_id, org_id),
        ),
        (
            "email_verification_tokens",
            "DELETE FROM email_verification_tokens WHERE user_id IN (SELECT id FROM users WHERE organization_id = ?)",
            (org_id,),
        ),
        (
            "password_reset_tokens",
            "DELETE FROM password_reset_tokens WHERE user_id IN (SELECT id FROM users WHERE organization_id = ?)",
            (org_id,),
        ),
        (
            "legal_acceptances",
            """
            DELETE FROM legal_acceptances
            WHERE organization_id = ?
               OR user_id IN (SELECT id FROM users WHERE organization_id = ?)
            """,
            (org_id, org_id),
        ),
        (
            "support_requests",
            """
            DELETE FROM support_requests
            WHERE organization_id = ?
               OR station_id IN (SELECT id FROM stations WHERE organization_id = ?)
               OR user_id IN (SELECT id FROM users WHERE organization_id = ?)
            """,
            (org_id, org_id, org_id),
        ),
        (
            "beta_feedback",
            """
            DELETE FROM beta_feedback
            WHERE organization_id = ?
               OR station_id IN (SELECT id FROM stations WHERE organization_id = ?)
               OR user_id IN (SELECT id FROM users WHERE organization_id = ?)
            """,
            (org_id, org_id, org_id),
        ),
        (
            "billing_webhook_events",
            "DELETE FROM billing_webhook_events WHERE organization_id = ?",
            (org_id,),
        ),
        (
            "users",
            "DELETE FROM users WHERE organization_id = ?",
            (org_id,),
        ),
        (
            "stations",
            "DELETE FROM stations WHERE organization_id = ?",
            (org_id,),
        ),
        (
            "organizations",
            "DELETE FROM organizations WHERE id = ?",
            (org_id,),
        ),
    ]

    counts: dict[str, int] = {}
    for table_name, sql, params in steps:
        if table_name == "stations":
            conn.execute(
                """
                UPDATE stations
                SET parent_station_id = NULL
                WHERE organization_id = ?
                   OR parent_station_id IN (SELECT id FROM stations WHERE organization_id = ?)
                """,
                (org_id, org_id),
            )
        cur = conn.execute(sql, params)
        counts[table_name] = max(0, int(cur.rowcount or 0))
    return counts
