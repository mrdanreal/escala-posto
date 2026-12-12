import hashlib
import hmac
import json
import os
import secrets
import sqlite3
from datetime import datetime, timezone
from typing import Optional

DATA_DIR = os.environ.get("DATA_DIR", ".")
os.makedirs(DATA_DIR, exist_ok=True)
DB_PATH = os.path.join(DATA_DIR, "escala.db")
SECRET_FILE = os.path.join(DATA_DIR, ".secret_key")


def get_app_secret() -> bytes:
    env = os.environ.get("APP_SECRET")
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


def get_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def _normalize_legacy_holidays_json(raw_json: Optional[str]) -> str:
    if raw_json is None:
        return "[]"
    try:
        raw = json.loads(raw_json)
        if not isinstance(raw, list):
            return "[]"
        by_date: dict[str, str] = {}
        for item in raw:
            if isinstance(item, str) and len(item) == 10:
                by_date[item] = by_date.get(item, "")
            elif isinstance(item, dict) and isinstance(item.get("date"), str):
                by_date[item["date"]] = str(item.get("name", "")).strip()
        return json.dumps([{"date": d, "name": by_date[d]} for d in sorted(by_date.keys())])
    except Exception:
        return "[]"


def init_db():
    with get_conn() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS stations (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL UNIQUE,
                code TEXT DEFAULT '',
                holidays_json TEXT NOT NULL DEFAULT '[]',
                default_start_date TEXT NOT NULL DEFAULT '2026-12-21',
                default_num_days INTEGER NOT NULL DEFAULT 35,
                billing_status TEXT NOT NULL DEFAULT 'trial',
                integration_webhook_url TEXT NOT NULL DEFAULT '',
                integration_webhook_secret TEXT NOT NULL DEFAULT '',
                integration_api_token TEXT NOT NULL DEFAULT '',
                integration_emails_json TEXT NOT NULL DEFAULT '[]',
                integration_auto_send INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT NOT NULL UNIQUE,
                password_hash TEXT NOT NULL,
                role TEXT NOT NULL CHECK(role IN ('admin', 'gerente', 'usuario')),
                station_id INTEGER REFERENCES stations(id) ON DELETE SET NULL,
                must_change_password INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS shifts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                station_id INTEGER NOT NULL REFERENCES stations(id) ON DELETE CASCADE,
                name TEXT NOT NULL,
                start_hhmm TEXT NOT NULL,
                end_hhmm TEXT NOT NULL,
                break_minutes INTEGER NOT NULL DEFAULT 60,
                min_staff INTEGER NOT NULL DEFAULT 2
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
                cpf TEXT NOT NULL DEFAULT ''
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
            CREATE INDEX IF NOT EXISTS idx_crew_notifications_emp ON crew_notifications(station_id, employee_ext_id);
            CREATE INDEX IF NOT EXISTS idx_crew_requests_station ON crew_requests(station_id, status);
            """
        )

        # Migrações seguras para bancos existentes
        # Migra vínculo legado users.station_id -> user_stations (N:N) sem perder dados
        conn.execute(
            """
            INSERT OR IGNORE INTO user_stations (user_id, station_id)
            SELECT u.id, u.station_id
            FROM users u
            INNER JOIN stations s ON s.id = u.station_id
            WHERE u.station_id IS NOT NULL AND u.role != 'admin'
            """
        )
        st_cols = [r["name"] for r in conn.execute("PRAGMA table_info(stations)").fetchall()]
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

        usr_cols = [r["name"] for r in conn.execute("PRAGMA table_info(users)").fetchall()]
        if "must_change_password" not in usr_cols:
            conn.execute("ALTER TABLE users ADD COLUMN must_change_password INTEGER NOT NULL DEFAULT 0")

        emp_cols = [r["name"] for r in conn.execute("PRAGMA table_info(employees)").fetchall()]
        if "absences_json" not in emp_cols:
            conn.execute("ALTER TABLE employees ADD COLUMN absences_json TEXT NOT NULL DEFAULT '[]'")
        if "registration_code" not in emp_cols:
            conn.execute("ALTER TABLE employees ADD COLUMN registration_code TEXT NOT NULL DEFAULT ''")
        if "cpf" not in emp_cols:
            conn.execute("ALTER TABLE employees ADD COLUMN cpf TEXT NOT NULL DEFAULT ''")

        sched_cols = [r["name"] for r in conn.execute("PRAGMA table_info(schedules)").fetchall()]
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

        for st in conn.execute("SELECT id, holidays_json FROM stations").fetchall():
            norm = _normalize_legacy_holidays_json(st["holidays_json"])
            if norm != st["holidays_json"]:
                conn.execute("UPDATE stations SET holidays_json = ? WHERE id = ?", (norm, st["id"]))

        now = datetime.now(timezone.utc).isoformat()
        row = conn.execute("SELECT COUNT(*) AS c FROM stations").fetchone()
        if row["c"] == 0:
            initial_holidays = json.dumps([
                {"date": "2026-12-25", "name": "Natal"},
                {"date": "2027-01-01", "name": "Confraternização Universal"},
            ])
            cur = conn.execute(
                "INSERT INTO stations (name, code, holidays_json, default_start_date, default_num_days, created_at) VALUES (?, ?, ?, '2026-12-21', 35, ?)",
                ("Posto 1 - Principal", "P01", initial_holidays, now),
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
            initial_pw = env_pw or "admin123"
            must_change = 1 if initial_pw == "admin123" else 0
            conn.execute(
                "INSERT INTO users (username, password_hash, role, station_id, must_change_password, created_at) VALUES (?, ?, 'admin', NULL, ?, ?)",
                ("admin", hash_password(initial_pw), must_change, now),
            )
        elif env_pw and env_pw != "admin123":
            admin_row = conn.execute(
                "SELECT id, password_hash, must_change_password FROM users WHERE username = 'admin' AND role = 'admin'"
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