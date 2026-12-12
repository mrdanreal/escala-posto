import base64
import hashlib
import hmac
import ipaddress
import json
import time
from datetime import date, datetime, timedelta, timezone
from typing import Optional, Union

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from database import get_app_secret, get_conn, hash_password, init_db, verify_password
from solver import ABSENCE_LABELS, EmployeeConfig, ShiftConfig, audit_schedule_consistency, generate_schedule

init_db()
app = FastAPI(title="Escala Legal 5x2 - Multi-Posto")
app.mount("/static", StaticFiles(directory="static"), name="static")

COOKIE_NAME = "escala_session"
NON_WORK_LABELS = {"FOLGA", "", *ABSENCE_LABELS.values()}

_login_failures: dict[str, list[float]] = {}
MAX_LOGIN_ATTEMPTS = 5
MAX_IP_ATTEMPTS = 15
LOGIN_WINDOW_SEC = 300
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


def _is_trusted_proxy_ip(host: str) -> bool:
    try:
        addr = ipaddress.ip_address(host)
    except ValueError:
        return False
    return any(addr in net for net in _TRUSTED_PROXY_NETWORKS)


def _get_client_ip(request: Request) -> str:
    direct_ip = request.client.host if request.client else "unknown"
    xff = request.headers.get("x-forwarded-for")
    if xff and _is_trusted_proxy_ip(direct_ip):
        hops = [part.strip() for part in xff.split(",") if part.strip()]
        for hop in reversed(hops):
            if not _is_trusted_proxy_ip(hop):
                return hop
        if hops:
            return hops[0]
    return direct_ip


@app.middleware("http")
async def security_headers_middleware(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    if request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
    elif request.url.path == "/" or request.url.path.startswith("/static/"):
        response.headers["Cache-Control"] = "no-cache"
    return response


def _check_rate_limit(key: str, limit: int):
    now = time.time()
    recent = [t for t in _login_failures.get(key, []) if now - t < LOGIN_WINDOW_SEC]
    _login_failures[key] = recent
    if len(recent) >= limit:
        raise HTTPException(
            status_code=429,
            detail="Muitas tentativas de login. Aguarde alguns minutos antes de tentar novamente.",
        )


def _record_failure(key: str):
    now = time.time()
    recent = [t for t in _login_failures.get(key, []) if now - t < LOGIN_WINDOW_SEC]
    recent.append(now)
    _login_failures[key] = recent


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


def _get_user_station_ids(conn, user_id: int, legacy_station_id: Optional[int], role: str) -> list[int]:
    if role == "admin":
        return []
    rows = conn.execute(
        "SELECT station_id FROM user_stations WHERE user_id = ? ORDER BY station_id",
        (user_id,),
    ).fetchall()
    ids = [int(r["station_id"]) for r in rows]
    if not ids and legacy_station_id is not None:
        return [int(legacy_station_id)]
    return ids


def _resolve_requested_station_ids(conn, role: str, station_id: Optional[int], station_ids: Optional[list[int]]) -> list[int]:
    if role == "admin":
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
            for r in conn.execute(f"SELECT id FROM stations WHERE id IN ({placeholders})", dedup).fetchall()
        }
        missing = [sid for sid in dedup if sid not in existing]
        if missing:
            raise HTTPException(status_code=400, detail=f"Posto(s) não encontrado(s): {missing}.")
    return dedup


def get_current_user(request: Request) -> dict:
    token = request.cookies.get(COOKIE_NAME)
    if not token:
        raise HTTPException(status_code=401, detail="Não autenticado.")
    data = _verify_token(token)
    if not data:
        raise HTTPException(status_code=401, detail="Sessão expirada.")
    with get_conn() as conn:
        user = conn.execute(
            "SELECT id, username, role, station_id, must_change_password FROM users WHERE id = ?",
            (data["uid"],),
        ).fetchone()
        if not user:
            raise HTTPException(status_code=401, detail="Usuário não encontrado.")
        u_dict = dict(user)
        u_dict["must_change_password"] = bool(u_dict["must_change_password"])
        u_dict["station_ids"] = _get_user_station_ids(conn, u_dict["id"], u_dict["station_id"], u_dict["role"])
    return u_dict


def require_admin(user: dict = Depends(get_current_user)) -> dict:
    if user["role"] != "admin":
        raise HTTPException(status_code=403, detail="Acesso restrito ao administrador.")
    return user


def check_station_access(user: dict, station_id: int, write: bool = False):
    if user["role"] == "admin":
        return
    allowed_ids = user.get("station_ids")
    if allowed_ids is None:
        allowed_ids = [user["station_id"]] if user.get("station_id") is not None else []
    if allowed_ids and station_id not in allowed_ids:
        raise HTTPException(status_code=403, detail="Sem permissão para este posto.")
    if write and user["role"] == "usuario":
        raise HTTPException(status_code=403, detail="Usuário comum possui acesso apenas de leitura.")


class HolidayPayload(BaseModel):
    date: date
    name: str = ""


class AbsencePayload(BaseModel):
    start: date
    end: date
    type: str = Field("ferias", pattern="^(ferias|atestado|folga)$")
    note: str = ""


def _normalize_holidays_payload(items: list[Union[HolidayPayload, date]]) -> list[dict]:
    by_date: dict[str, str] = {}
    for item in items:
        if isinstance(item, date):
            by_date[item.isoformat()] = by_date.get(item.isoformat(), "")
        else:
            by_date[item.date.isoformat()] = item.name.strip()
    return [{"date": d, "name": by_date[d]} for d in sorted(by_date.keys())]


def _normalize_holidays_from_db(raw_json: Optional[str]) -> list[dict]:
    if not raw_json:
        return []
    raw = json.loads(raw_json)
    by_date: dict[str, str] = {}
    for item in raw:
        if isinstance(item, str):
            by_date[item] = by_date.get(item, "")
        elif isinstance(item, dict) and "date" in item:
            by_date[item["date"]] = str(item.get("name", "")).strip()
    return [{"date": d, "name": by_date[d]} for d in sorted(by_date.keys())]


def compute_carryover_for_station(station_id: int, target_start_date: date) -> dict:
    with get_conn() as conn:
        emps = conn.execute(
            "SELECT ext_id AS id, name FROM employees WHERE station_id = ?", (station_id,)
        ).fetchall()
        scheds = conn.execute(
            "SELECT id, start_date, num_days, result_json FROM schedules WHERE station_id = ? ORDER BY id DESC LIMIT 15",
            (station_id,),
        ).fetchall()

    prev_day_iso = (target_start_date - timedelta(days=1)).isoformat()
    target_iso = target_start_date.isoformat()

    chosen_sched = None
    days_before: list[dict] = []
    for sc in scheds:
        res = json.loads(sc["result_json"])
        db_days = [d for d in res.get("days", []) if d["date"] < target_iso]
        if db_days and db_days[-1]["date"] == prev_day_iso:
            chosen_sched = (sc, res)
            days_before = db_days
            break

    if not chosen_sched:
        return {"found": False, "carryover": {}}

    _, res = chosen_sched
    name_to_old_id = {s["name"]: s["id"] for s in res.get("employee_summary", [])}
    sundays_before = [d for d in days_before if d.get("is_sunday")]

    carryover = {}
    for emp in emps:
        emp_id = emp["id"]
        lookup_id = emp_id
        if days_before and lookup_id not in days_before[0].get("assignments", {}):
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

        carryover[emp_id] = {
            "prev_consecutive_days": consec,
            "prev_sundays_streak": streak,
        }

    return {
        "found": True,
        "source_schedule_id": chosen_sched[0]["id"],
        "source_end_date": prev_day_iso,
        "carryover": carryover,
    }


class LoginPayload(BaseModel):
    username: str
    password: str


class ChangePasswordPayload(BaseModel):
    current_password: str
    new_password: str = Field(..., min_length=6)


class AdminResetPasswordPayload(BaseModel):
    new_password: str = Field(..., min_length=6)


class StationPayload(BaseModel):
    name: str = Field(..., min_length=2)
    code: str = ""


class StationHolidaysPayload(BaseModel):
    holidays: list[Union[HolidayPayload, date]]
    default_start_date: Optional[date] = None
    default_num_days: Optional[int] = Field(None, ge=30, le=90)


class UserCreatePayload(BaseModel):
    username: str = Field(..., min_length=3)
    password: str = Field(..., min_length=6)
    role: str = Field(..., pattern="^(admin|gerente|usuario)$")
    station_id: Optional[int] = None
    station_ids: Optional[list[int]] = None


class UserStationsUpdatePayload(BaseModel):
    station_ids: list[int] = []


class ShiftPayload(BaseModel):
    name: str
    start_hhmm: str
    end_hhmm: str
    break_minutes: int = Field(60, ge=0, le=240)
    min_staff: int = Field(2, ge=1, le=50)


class EmployeePayload(BaseModel):
    id: str
    name: str
    gender: str = Field(..., pattern="^[MFmf]$")
    fixed_shift: Optional[str] = None
    prev_sundays_streak: int = Field(0, ge=0, le=2)
    prev_consecutive_days: int = Field(0, ge=0, le=6)
    absences: list[AbsencePayload] = []


class StationConfigPayload(BaseModel):
    shifts: list[ShiftPayload]
    employees: list[EmployeePayload]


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
    shifts: list[ShiftPayload]
    employees: list[EmployeePayload]
    ignore_fixed_shift: bool = False
    prevent_24h_window_overtime: bool = True
    allow_30min_break_cct: bool = False
    allow_8h24_transition: bool = True
    allow_8h_revezamento_cct: bool = False
    compensate_holidays_in_scale: bool = False
    prefer_lunch_backup: bool = True
    save_to_history: bool = True


@app.get("/")
def index():
    return FileResponse("static/index.html")


@app.post("/api/login")
def login(payload: LoginPayload, request: Request, response: Response):
    ip = _get_client_ip(request)
    uname = payload.username.strip()
    ip_key = f"ip:{ip}"
    user_key = f"u:{ip}:{uname}"
    _check_rate_limit(ip_key, MAX_IP_ATTEMPTS)
    _check_rate_limit(user_key, MAX_LOGIN_ATTEMPTS)

    with get_conn() as conn:
        user = conn.execute("SELECT * FROM users WHERE username = ?", (uname,)).fetchone()
    if not user or not verify_password(payload.password, user["password_hash"]):
        _record_failure(ip_key)
        _record_failure(user_key)
        raise HTTPException(status_code=401, detail="Usuário ou senha inválidos.")

    _login_failures.pop(user_key, None)
    with get_conn() as conn:
        station_ids = _get_user_station_ids(conn, user["id"], user["station_id"], user["role"])
    token = _sign_token({"uid": user["id"], "exp": time.time() + 86400 * 7})
    is_https = request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https"
    response.set_cookie(COOKIE_NAME, token, httponly=True, samesite="lax", secure=is_https, max_age=86400 * 7)
    return {
        "id": user["id"],
        "username": user["username"],
        "role": user["role"],
        "station_id": user["station_id"],
        "station_ids": station_ids,
        "must_change_password": bool(user["must_change_password"]),
    }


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


@app.get("/api/stations")
def list_stations(user: dict = Depends(get_current_user)):
    query = """
        SELECT s.id, s.name, s.code, s.created_at,
               (SELECT COUNT(*) FROM employees e WHERE e.station_id = s.id) AS emp_count,
               (SELECT COUNT(*) FROM schedules sc WHERE sc.station_id = s.id) AS schedule_count
        FROM stations s
    """
    with get_conn() as conn:
        allowed_ids = user.get("station_ids") or []
        if user["role"] == "admin" or not allowed_ids:
            rows = conn.execute(query + " ORDER BY s.id").fetchall()
        else:
            placeholders = ",".join("?" for _ in allowed_ids)
            rows = conn.execute(query + f" WHERE s.id IN ({placeholders}) ORDER BY s.id", allowed_ids).fetchall()
    return [dict(r) for r in rows]


@app.post("/api/stations")
def create_station(payload: StationPayload, user: dict = Depends(require_admin)):
    with get_conn() as conn:
        try:
            cur = conn.execute(
                "INSERT INTO stations (name, code, holidays_json, default_start_date, default_num_days, created_at) VALUES (?, ?, '[]', '2026-12-21', 35, ?)",
                (payload.name.strip(), payload.code.strip(), datetime.now(timezone.utc).isoformat()),
            )
            st_id = cur.lastrowid
            conn.executemany(
                "INSERT INTO shifts (station_id, name, start_hhmm, end_hhmm, break_minutes, min_staff) VALUES (?, ?, ?, ?, ?, ?)",
                [(st_id, "Manhã", "05:00", "13:00", 60, 2), (st_id, "Tarde", "13:00", "22:00", 60, 2)],
            )
        except Exception:
            raise HTTPException(status_code=400, detail="Já existe um posto com esse nome.")
    return {"id": st_id, "name": payload.name.strip(), "code": payload.code.strip()}


@app.put("/api/stations/{station_id}")
def update_station(station_id: int, payload: StationPayload, user: dict = Depends(require_admin)):
    with get_conn() as conn:
        row = conn.execute("SELECT id FROM stations WHERE id = ?", (station_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Posto não encontrado.")
        try:
            conn.execute(
                "UPDATE stations SET name = ?, code = ? WHERE id = ?",
                (payload.name.strip(), payload.code.strip(), station_id),
            )
        except Exception:
            raise HTTPException(status_code=400, detail="Já existe outro posto com esse nome.")
    return {"ok": True}


@app.delete("/api/stations/{station_id}")
def delete_station(station_id: int, user: dict = Depends(require_admin)):
    with get_conn() as conn:
        count = conn.execute("SELECT COUNT(*) AS c FROM stations").fetchone()["c"]
        if count <= 1:
            raise HTTPException(status_code=400, detail="Não é possível excluir o único posto cadastrado.")
        conn.execute("DELETE FROM stations WHERE id = ?", (station_id,))
    return {"ok": True}


def _load_station_domain_models(conn, station_id: int) -> tuple[list[ShiftConfig], list[EmployeeConfig]]:
    shift_rows = conn.execute(
        "SELECT name, start_hhmm, end_hhmm, break_minutes, min_staff FROM shifts WHERE station_id = ? ORDER BY id",
        (station_id,),
    ).fetchall()
    emp_rows = conn.execute(
        "SELECT ext_id AS id, name, gender, fixed_shift, prev_sundays_streak, prev_consecutive_days, absences_json FROM employees WHERE station_id = ? ORDER BY id",
        (station_id,),
    ).fetchall()

    domain_shifts: list[ShiftConfig] = []
    for s in shift_rows:
        try:
            domain_shifts.append(ShiftConfig(**dict(s)))
        except Exception:
            pass

    domain_emps: list[EmployeeConfig] = []
    for e in emp_rows:
        ed = dict(e)
        ed["absences"] = json.loads(ed.pop("absences_json", "[]") or "[]")
        try:
            domain_emps.append(EmployeeConfig(**ed))
        except Exception:
            pass
    return domain_shifts, domain_emps


@app.get("/api/stations/{station_id}/config")
def get_station_config(station_id: int, user: dict = Depends(get_current_user)):
    check_station_access(user, station_id, write=False)
    with get_conn() as conn:
        st_row = conn.execute(
            "SELECT holidays_json, default_start_date, default_num_days FROM stations WHERE id = ?",
            (station_id,),
        ).fetchone()
        if not st_row:
            raise HTTPException(status_code=404, detail="Posto não encontrado.")
        holidays = _normalize_holidays_from_db(st_row["holidays_json"])

        shifts = conn.execute(
            "SELECT name, start_hhmm, end_hhmm, break_minutes, min_staff FROM shifts WHERE station_id = ? ORDER BY id",
            (station_id,),
        ).fetchall()
        emps = conn.execute(
            "SELECT ext_id AS id, name, gender, fixed_shift, prev_sundays_streak, prev_consecutive_days, absences_json FROM employees WHERE station_id = ? ORDER BY id",
            (station_id,),
        ).fetchall()
        history = conn.execute(
            "SELECT id, start_date, num_days, created_by, created_at FROM schedules WHERE station_id = ? ORDER BY id DESC LIMIT 20",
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
        employees_out.append(ed)

    return {
        "holidays": holidays,
        "default_start_date": st_row["default_start_date"],
        "default_num_days": st_row["default_num_days"],
        "shifts": [dict(s) for s in shifts],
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
    normalized = _normalize_holidays_payload(payload.holidays)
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
        conn.execute("DELETE FROM shifts WHERE station_id = ?", (station_id,))
        conn.execute("DELETE FROM employees WHERE station_id = ?", (station_id,))
        conn.executemany(
            "INSERT INTO shifts (station_id, name, start_hhmm, end_hhmm, break_minutes, min_staff) VALUES (?, ?, ?, ?, ?, ?)",
            [(station_id, s.name, s.start_hhmm, s.end_hhmm, s.break_minutes, s.min_staff) for s in payload.shifts],
        )
        conn.executemany(
            "INSERT INTO employees (station_id, ext_id, name, gender, fixed_shift, prev_sundays_streak, prev_consecutive_days, absences_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (
                    station_id,
                    e.id,
                    e.name,
                    e.gender.upper(),
                    e.fixed_shift,
                    e.prev_sundays_streak,
                    e.prev_consecutive_days,
                    json.dumps([
                        {"start": a.start.isoformat(), "end": a.end.isoformat(), "type": a.type, "note": a.note}
                        for a in e.absences
                    ]),
                )
                for e in payload.employees
            ],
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

    if payload.type == "ferias" and duration_days < 5:
        raise HTTPException(
            status_code=400,
            detail="Pela CLT (Art. 134 §1º), nenhuma parcela de férias pode ter menos de 5 dias corridos.",
        )

    with get_conn() as conn:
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
            "SELECT id, ext_id, name, absences_json FROM employees WHERE station_id = ? AND ext_id = ?",
            (station_id, payload.employee_id),
        ).fetchone()
        if not emp_row:
            raise HTTPException(status_code=404, detail="Frentista não encontrado neste posto.")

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
                "SELECT id, start_date, num_days, result_json FROM schedules WHERE station_id = ? ORDER BY id DESC LIMIT 20",
                (station_id,),
            ).fetchall()
            now_iso = datetime.now(timezone.utc).isoformat()
            for sc in sched_rows:
                sc_start = sc["start_date"]
                sc_end = (date.fromisoformat(sc_start) + timedelta(days=sc["num_days"] - 1)).isoformat()
                if sc_end < start_iso or sc_start > end_iso:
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
def generate_for_station(station_id: int, req: GenerateRequest, user: dict = Depends(get_current_user)):
    check_station_access(user, station_id, write=True)
    save_station_config(station_id, StationConfigPayload(shifts=req.shifts, employees=req.employees), user)
    normalized_hols = _normalize_holidays_payload(req.holidays)
    with get_conn() as conn:
        conn.execute(
            "UPDATE stations SET holidays_json = ?, default_start_date = ?, default_num_days = ? WHERE id = ?",
            (json.dumps(normalized_hols), req.start_date.isoformat(), req.num_days, station_id),
        )

    hol_dates = [date.fromisoformat(h["date"]) for h in normalized_hols]
    hol_names = {date.fromisoformat(h["date"]): h["name"] for h in normalized_hols}

    try:
        shifts = [ShiftConfig(**s.model_dump()) for s in req.shifts]
        employees = [
            EmployeeConfig(
                id=e.id,
                name=e.name,
                gender=e.gender,
                fixed_shift=e.fixed_shift,
                prev_sundays_streak=e.prev_sundays_streak,
                prev_consecutive_days=e.prev_consecutive_days,
                absences=[
                    {"start": a.start.isoformat(), "end": a.end.isoformat(), "type": a.type, "note": a.note}
                    for a in e.absences
                ],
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
            ignore_fixed_shift=req.ignore_fixed_shift,
            prevent_24h_window_overtime=req.prevent_24h_window_overtime,
            allow_30min_break_cct=req.allow_30min_break_cct,
            allow_8h24_transition=req.allow_8h24_transition,
            allow_8h_revezamento_cct=req.allow_8h_revezamento_cct,
            compensate_holidays_in_scale=req.compensate_holidays_in_scale,
            prefer_lunch_backup=req.prefer_lunch_backup,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    if req.save_to_history:
        with get_conn() as conn:
            conn.execute(
                "INSERT INTO schedules (station_id, start_date, num_days, holidays_json, result_json, created_by, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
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
    return audit_schedule_consistency(result, shifts, employees)


@app.get("/api/schedules/{schedule_id}")
def get_saved_schedule(schedule_id: int, user: dict = Depends(get_current_user)):
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM schedules WHERE id = ?", (schedule_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Escala não encontrada.")
        check_station_access(user, row["station_id"], write=False)
        domain_shifts, domain_emps = _load_station_domain_models(conn, row["station_id"])
    return audit_schedule_consistency(json.loads(row["result_json"]), domain_shifts, domain_emps)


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
    return audit_schedule_consistency(
        json.loads(row["result_json"]), domain_shifts, domain_emps, override_days=override_days
    )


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
        domain_shifts, domain_emps = _load_station_domain_models(conn, row["station_id"])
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
    return audited


@app.delete("/api/schedules/{schedule_id}")
def delete_saved_schedule(schedule_id: int, user: dict = Depends(get_current_user)):
    with get_conn() as conn:
        row = conn.execute("SELECT id, station_id FROM schedules WHERE id = ?", (schedule_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Escala não encontrada.")
        check_station_access(user, row["station_id"], write=True)
        conn.execute("DELETE FROM schedules WHERE id = ?", (schedule_id,))
    return {"ok": True}


@app.get("/api/schedules/{schedule_id}/export.json")
def export_schedule_integration_json(schedule_id: int, user: dict = Depends(get_current_user)):
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM schedules WHERE id = ?", (schedule_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Escala não encontrada.")
        check_station_access(user, row["station_id"], write=False)
        st_row = conn.execute("SELECT id, name, code FROM stations WHERE id = ?", (row["station_id"],)).fetchone()
        domain_shifts, domain_emps = _load_station_domain_models(conn, row["station_id"])
    audited = audit_schedule_consistency(json.loads(row["result_json"]), domain_shifts, domain_emps)
    return {
        "schema_version": "1.0",
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "station": {"id": st_row["id"], "name": st_row["name"], "code": st_row["code"]} if st_row else {"id": row["station_id"]},
        "schedule": {
            "id": row["id"],
            "start_date": row["start_date"],
            "end_date": audited["days"][-1]["date"] if audited.get("days") else row["start_date"],
            "num_days": row["num_days"],
            "created_by": row["created_by"],
            "created_at": row["created_at"],
            "legal_weekly_cap_hours": audited.get("legal_weekly_cap"),
        },
        "shifts": [
            {
                "name": s.name,
                "start_hhmm": s.start_hhmm,
                "end_hhmm": s.end_hhmm,
                "break_minutes": s.break_minutes,
                "min_staff": s.min_staff,
            }
            for s in domain_shifts
        ],
        "payroll_audit_summary": audited.get("employee_summary", []),
        "legal_report": audited.get("legal_report"),
        "consistency": audited.get("consistency"),
        "daily_assignments": [
            {
                "date": d["date"],
                "weekday": d.get("weekday"),
                "is_sunday": d.get("is_sunday", False),
                "is_holiday": d.get("is_holiday", False),
                "holiday_name": d.get("holiday_name", ""),
                "assignments": d.get("assignments", {}),
                "shift_counts": d.get("shift_counts", {}),
            }
            for d in audited.get("days", [])
        ],
    }


@app.get("/api/users")
def list_users(user: dict = Depends(require_admin)):
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT u.id, u.username, u.role, u.station_id FROM users u ORDER BY u.id"
        ).fetchall()
        st_rows = conn.execute("SELECT id, name FROM stations ORDER BY id").fetchall()
        st_name_by_id = {int(s["id"]): s["name"] for s in st_rows}
        out = []
        for r in rows:
            sids = _get_user_station_ids(conn, r["id"], r["station_id"], r["role"])
            snames = [st_name_by_id[sid] for sid in sids if sid in st_name_by_id]
            out.append({
                "id": r["id"],
                "username": r["username"],
                "role": r["role"],
                "station_id": sids[0] if sids else None,
                "station_ids": sids,
                "station_names": snames,
                "station_name": ", ".join(snames) if snames else None,
            })
    return out


@app.post("/api/users")
def create_user(payload: UserCreatePayload, user: dict = Depends(require_admin)):
    with get_conn() as conn:
        resolved_ids = _resolve_requested_station_ids(conn, payload.role, payload.station_id, payload.station_ids)
        primary_sid = resolved_ids[0] if resolved_ids else None
        try:
            cur = conn.execute(
                "INSERT INTO users (username, password_hash, role, station_id, must_change_password, created_at) VALUES (?, ?, ?, ?, 0, ?)",
                (
                    payload.username.strip(),
                    hash_password(payload.password),
                    payload.role,
                    primary_sid,
                    datetime.now(timezone.utc).isoformat(),
                ),
            )
            new_uid = cur.lastrowid
            if resolved_ids:
                conn.executemany(
                    "INSERT OR IGNORE INTO user_stations (user_id, station_id) VALUES (?, ?)",
                    [(new_uid, sid) for sid in resolved_ids],
                )
        except Exception:
            raise HTTPException(status_code=400, detail="Nome de usuário já existe.")
    return {"ok": True, "station_ids": resolved_ids}


@app.put("/api/users/{user_id}/stations")
def update_user_stations(user_id: int, payload: UserStationsUpdatePayload, user: dict = Depends(require_admin)):
    with get_conn() as conn:
        row = conn.execute("SELECT id, role FROM users WHERE id = ?", (user_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Usuário não encontrado.")
        if row["role"] == "admin":
            raise HTTPException(status_code=400, detail="Administradores já possuem acesso total a todos os postos.")
        resolved_ids = _resolve_requested_station_ids(conn, row["role"], None, payload.station_ids)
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
    with get_conn() as conn:
        row = conn.execute("SELECT id FROM users WHERE id = ?", (user_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Usuário não encontrado.")
        conn.execute(
            "UPDATE users SET password_hash = ?, must_change_password = 0 WHERE id = ?",
            (hash_password(payload.new_password), user_id),
        )
    return {"ok": True}


@app.delete("/api/users/{user_id}")
def delete_user(user_id: int, user: dict = Depends(require_admin)):
    if user_id == user["id"]:
        raise HTTPException(status_code=400, detail="Você não pode excluir o próprio usuário.")
    with get_conn() as conn:
        conn.execute("DELETE FROM users WHERE id = ?", (user_id,))
    return {"ok": True}