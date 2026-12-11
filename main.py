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
    return u_dict


def require_admin(user: dict = Depends(get_current_user)) -> dict:
    if user["role"] != "admin":
        raise HTTPException(status_code=403, detail="Acesso restrito ao administrador.")
    return user


def check_station_access(user: dict, station_id: int, write: bool = False):
    if user["role"] == "admin":
        return
    if user["station_id"] is not None and user["station_id"] != station_id:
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
    token = _sign_token({"uid": user["id"], "exp": time.time() + 86400 * 7})
    is_https = request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https"
    response.set_cookie(COOKIE_NAME, token, httponly=True, samesite="lax", secure=is_https, max_age=86400 * 7)
    return {
        "id": user["id"],
        "username": user["username"],
        "role": user["role"],
        "station_id": user["station_id"],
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
        if user["role"] == "admin" or user["station_id"] is None:
            rows = conn.execute(query + " ORDER BY s.id").fetchall()
        else:
            rows = conn.execute(query + " WHERE s.id = ? ORDER BY s.id", (user["station_id"],)).fetchall()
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


@app.get("/api/users")
def list_users(user: dict = Depends(require_admin)):
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT u.id, u.username, u.role, u.station_id, s.name AS station_name FROM users u LEFT JOIN stations s ON s.id = u.station_id ORDER BY u.id"
        ).fetchall()
    return [dict(r) for r in rows]


@app.post("/api/users")
def create_user(payload: UserCreatePayload, user: dict = Depends(require_admin)):
    with get_conn() as conn:
        try:
            conn.execute(
                "INSERT INTO users (username, password_hash, role, station_id, must_change_password, created_at) VALUES (?, ?, ?, ?, 0, ?)",
                (
                    payload.username.strip(),
                    hash_password(payload.password),
                    payload.role,
                    None if payload.role == "admin" else payload.station_id,
                    datetime.now(timezone.utc).isoformat(),
                ),
            )
        except Exception:
            raise HTTPException(status_code=400, detail="Nome de usuário já existe.")
    return {"ok": True}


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