from dataclasses import dataclass, field
from datetime import date, timedelta
import hashlib
import json
from typing import Iterable, Optional
from ortools.sat.python import cp_model

LEGAL_RULESET_VERSION = "CLT-EC141-2026.2"

VALID_REGIMES = ("5x2", "12x36")
VALID_INTRAJORNADA_MODES = ("granted", "indemnified")
VALID_12X36_LEGAL_BASES = ("acordo_individual", "cct", "act")
LEGAL_BASIS_12X36_LABELS = {
    "acordo_individual": "Acordo Individual Escrito (Art. 59-A CLT / ADI 5994 STF)",
    "cct": "Convenção Coletiva de Trabalho (CCT)",
    "act": "Acordo Coletivo de Trabalho (ACT)",
}
REST_12X36_MIN = 2160
DEFAULT_MAX_12X36_SHIFT_MIN = 720
MIN_MAX_12X36_SHIFT_MIN = 600

WEEKDAY_KEYS = ("seg", "ter", "qua", "qui", "sex", "sab", "dom")
WEEKDAY_LABELS_PT = {
    "seg": "Seg",
    "ter": "Ter",
    "qua": "Qua",
    "qui": "Qui",
    "sex": "Sex",
    "sab": "Sáb",
    "dom": "Dom",
}
_WEEKDAY_KEY_ALIASES = {
    "0": "seg", "seg": "seg", "mon": "seg", "segunda": "seg",
    "1": "ter", "ter": "ter", "tue": "ter", "terca": "ter", "terça": "ter",
    "2": "qua", "qua": "qua", "wed": "qua", "quarta": "qua",
    "3": "qui", "qui": "qui", "thu": "qui", "quinta": "qui",
    "4": "sex", "sex": "sex", "fri": "sex", "sexta": "sex",
    "5": "sab", "sab": "sab", "sáb": "sab", "sat": "sab", "sabado": "sab", "sábado": "sab",
    "6": "dom", "dom": "dom", "sun": "dom", "domingo": "dom",
}
WEIGHT_DESIRED_DEFICIT = 10
WEIGHT_DESIRED_ZERO_REINF = 2
WEIGHT_CONSECUTIVE_6_DAYS = 4


def normalize_weekday_staff_map(
    raw: Optional[dict],
    field_label: str = "capacidade por dia da semana",
) -> dict[str, int]:
    """Normaliza e valida mapa de capacidade por dia da semana (chaves canônicas seg..dom, valores 0..50)."""
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ValueError(f"{field_label} deve ser um objeto mapeando dias da semana (seg..dom) para inteiros.")
    parsed: dict[str, int] = {}
    for k, v in raw.items():
        if v is None or v == "":
            continue
        canon = _WEEKDAY_KEY_ALIASES.get(str(k).strip().lower())
        if not canon:
            raise ValueError(
                f"Dia da semana inválido em {field_label}: '{k}'. Use seg, ter, qua, qui, sex, sab ou dom."
            )
        if isinstance(v, bool):
            raise ValueError(f"Valor inválido em {field_label} ({WEEKDAY_LABELS_PT[canon]}): informe um inteiro de 0 a 50.")
        try:
            iv = int(v)
        except (TypeError, ValueError):
            raise ValueError(f"Valor inválido em {field_label} ({WEEKDAY_LABELS_PT[canon]}): informe um inteiro de 0 a 50.")
        if iv < 0 or iv > 50:
            raise ValueError(
                f"Valor fora do intervalo em {field_label} ({WEEKDAY_LABELS_PT[canon]}): {iv} (permitido: 0 a 50)."
            )
        parsed[canon] = iv
    return {wd: parsed[wd] for wd in WEEKDAY_KEYS if wd in parsed}


MAX_ROLE_LENGTH = 60
MAX_ALLOWED_ROLES = 20


def normalize_role_label(raw: Optional[str]) -> str:
    """Normaliza rótulo de cargo/função (trim + colapso de espaços internos, máx. 60 chars)."""
    if raw is None:
        return ""
    cleaned = " ".join(str(raw).split())
    if len(cleaned) > MAX_ROLE_LENGTH:
        cleaned = cleaned[:MAX_ROLE_LENGTH].strip()
    return cleaned


def canonical_role_key(raw: Optional[str]) -> str:
    """Chave canônica case-insensitive para comparação de cargos/funções."""
    return normalize_role_label(raw).casefold()


def normalize_allowed_roles(raw: Optional[Iterable[str]]) -> list[str]:
    """Normaliza lista de cargos adicionais permitidos (deduplicada case-insensitive)."""
    if raw is None:
        return []
    if isinstance(raw, str):
        raw_items: Iterable[str] = [part for part in raw.split(",")]
    else:
        raw_items = raw
    out: list[str] = []
    seen: set[str] = set()
    for item in raw_items:
        lbl = normalize_role_label(item)
        if not lbl:
            continue
        key = lbl.casefold()
        if key in seen:
            continue
        seen.add(key)
        out.append(lbl)
        if len(out) >= MAX_ALLOWED_ROLES:
            break
    return out


def is_role_eligible_for_tag(
    primary_role: Optional[str],
    allowed_roles: Optional[Iterable[str]],
    shift_role_tag: Optional[str],
) -> bool:
    """Regra canônica de elegibilidade por cargo/função.

    - Se ``shift_role_tag`` for vazio, qualquer colaborador é elegível (100% retrocompatível).
    - Se ``shift_role_tag`` for preenchido, exige correspondência case-insensitive/trim com
      ``primary_role`` ou com algum item de ``allowed_roles``.
    """
    req_key = canonical_role_key(shift_role_tag)
    if not req_key:
        return True
    p_key = canonical_role_key(primary_role)
    if p_key and p_key == req_key:
        return True
    for role in (allowed_roles or ()):
        if canonical_role_key(role) == req_key:
            return True
    return False


def is_employee_eligible_for_role(emp: "EmployeeConfig", shift_role_tag: Optional[str]) -> bool:
    return is_role_eligible_for_tag(emp.primary_role, emp.allowed_roles, shift_role_tag)


def is_employee_eligible_for_shift(emp: "EmployeeConfig", shift: "ShiftConfig") -> bool:
    return is_role_eligible_for_tag(emp.primary_role, emp.allowed_roles, shift.role_tag)


def _format_employee_roles(primary_role: Optional[str], allowed_roles: Optional[Iterable[str]]) -> str:
    roles: list[str] = []
    seen: set[str] = set()
    p = normalize_role_label(primary_role)
    if p:
        roles.append(p)
        seen.add(p.casefold())
    for r in normalize_allowed_roles(allowed_roles):
        if r.casefold() not in seen:
            roles.append(r)
            seen.add(r.casefold())
    if not roles:
        return "sem cargo definido"
    if len(roles) == 1:
        return f"cargo: {roles[0]}"
    return f"cargos: {', '.join(roles)}"


ABSENCE_LABELS = {
    "ferias": "FÉRIAS",
    "atestado": "ATESTADO",
    "folga": "FOLGA SOLIC.",
}

CLOSED_DAY_LABEL = "FECHADO"


def parse_hhmm(hhmm: str) -> int:
    h, m = map(int, hhmm.strip().split(":"))
    return h * 60 + m


def _break_window(start_min: int, end_min: int, break_minutes: int) -> tuple[int, int]:
    mid = (start_min + end_min) // 2
    b_start = mid - break_minutes // 2
    return b_start, b_start + break_minutes


def compute_shift_metrics(
    start_min: int,
    end_min: int,
    break_minutes: int,
    regime: str = "5x2",
    intrajornada_mode: str = "granted",
    apply_reduced_hour_on_prorogation: bool = True,
) -> dict:
    if end_min <= start_min:
        raise ValueError("Horário final do turno deve ser maior que o inicial (use >= 24:00 após meia-noite).")
    eff_break = 0 if (regime == "12x36" and intrajornada_mode == "indemnified") else break_minutes
    if eff_break < 0 or eff_break >= (end_min - start_min):
        raise ValueError("Intervalo intrajornada inválido.")

    span_min = end_min - start_min
    b_start, b_end = _break_window(start_min, end_min, eff_break)
    raw_worked_min = 0
    night_raw_min = 0
    night_prorogation_min = 0
    computed_units = 0

    qualifies_prorogation = (start_min <= 1320 and end_min > 1740) or (
        1320 <= start_min < 1740 and end_min > 1740 and (1740 - start_min) >= (end_min - 1740)
    )

    for m in range(start_min, end_min):
        if b_start <= m < b_end:
            continue
        raw_worked_min += 1
        m_day = m % 1440
        if m_day >= 1320 or m_day < 300:
            night_raw_min += 1
            computed_units += 8
        else:
            if qualifies_prorogation and m >= 1740:
                night_prorogation_min += 1
            computed_units += 7

    ficta_base_min = night_raw_min + (night_prorogation_min if apply_reduced_hour_on_prorogation else 0)
    night_ficta_extra_min = ficta_base_min / 7.0
    indemnified_break_min = (
        (break_minutes if break_minutes > 0 else 60)
        if (regime == "12x36" and intrajornada_mode == "indemnified")
        else 0
    )

    return {
        "span_min": span_min,
        "raw_min": raw_worked_min,
        "units": computed_units,
        "night_min": night_raw_min,
        "night_core_min": night_raw_min,
        "night_prorogation_min": night_prorogation_min,
        "night_ficta_extra_min": night_ficta_extra_min,
        "indemnified_break_min": indemnified_break_min,
        "computed_min": computed_units / 7.0,
        "computed_12x36_min": raw_worked_min + night_ficta_extra_min,
        "b_start": b_start,
        "b_end": b_end,
    }


def overlap_units_in_24h(s1_start: int, s2_start: int, s2_end: int, s2_b_start: int, s2_b_end: int) -> int:
    if s2_start >= s1_start:
        return 0
    window_end = s1_start + 1440
    units = 0
    for m in range(1440 + s2_start, min(1440 + s2_end, window_end)):
        if (1440 + s2_b_start) <= m < (1440 + s2_b_end):
            continue
        m_day = m % 1440
        units += 8 if (m_day >= 1320 or m_day < 300) else 7
    return units


def legal_weekly_hours_for_date(ref_date: date) -> float:
    if ref_date < date(2026, 12, 16):
        return 44.0
    if ref_date < date(2027, 12, 16):
        return 42.0
    return 40.0


@dataclass
class ShiftConfig:
    name: str
    start_hhmm: str
    end_hhmm: str
    break_minutes: int = 60
    min_staff: int = 2
    regime: str = "5x2"
    intrajornada_mode: str = "granted"
    desired_staff: Optional[int] = None
    min_staff_by_weekday: dict[str, int] = field(default_factory=dict)
    desired_staff_by_weekday: dict[str, int] = field(default_factory=dict)
    role_tag: str = ""

    def __post_init__(self) -> None:
        reg = (self.regime or "5x2").strip().lower()
        if reg not in VALID_REGIMES:
            raise ValueError(f"Regime inválido no turno '{self.name}': '{self.regime}'. Use '5x2' ou '12x36'.")
        self.regime = reg
        mode = (self.intrajornada_mode or "granted").strip().lower()
        if mode not in VALID_INTRAJORNADA_MODES:
            raise ValueError(f"Modo de intrajornada inválido no turno '{self.name}': '{self.intrajornada_mode}'.")
        self.intrajornada_mode = mode if self.regime == "12x36" else "granted"
        self.role_tag = normalize_role_label(self.role_tag)

        if isinstance(self.min_staff, bool):
            raise ValueError(f"Turno '{self.name}': mínimo deve ser um inteiro entre 0 e 50.")
        self.min_staff = int(self.min_staff)
        if self.min_staff < 0 or self.min_staff > 50:
            raise ValueError(f"Turno '{self.name}': mínimo deve ficar entre 0 e 50.")

        self.min_staff_by_weekday = normalize_weekday_staff_map(
            self.min_staff_by_weekday, f"mínimo por dia do turno '{self.name}'"
        )
        self.desired_staff_by_weekday = normalize_weekday_staff_map(
            self.desired_staff_by_weekday, f"desejado por dia do turno '{self.name}'"
        )
        if self.desired_staff is not None:
            if isinstance(self.desired_staff, bool):
                raise ValueError(f"Turno '{self.name}': desejado deve ser um inteiro entre 0 e 50.")
            self.desired_staff = int(self.desired_staff)
            if self.desired_staff < 0 or self.desired_staff > 50:
                raise ValueError(f"Turno '{self.name}': desejado deve ficar entre 0 e 50.")
            if self.desired_staff < self.min_staff:
                raise ValueError(
                    f"Turno '{self.name}': desejado ({self.desired_staff}) não pode ser menor que o mínimo ({self.min_staff})."
                )
        for wd_key, des_val in self.desired_staff_by_weekday.items():
            eff_min = self.min_staff_by_weekday.get(wd_key, self.min_staff)
            if des_val < eff_min:
                raise ValueError(
                    f"Turno '{self.name}' ({WEEKDAY_LABELS_PT[wd_key]}): desejado ({des_val}) não pode ser menor que o mínimo ({eff_min})."
                )
        if not any(self.desired_staff_for_weekday(wd) >= 1 for wd in range(7)):
            raise ValueError(
                f"Turno '{self.name}' deve exigir no mínimo 1 frentista em ao menos um dia da semana."
            )

    def min_staff_for_weekday(self, weekday: int) -> int:
        key = WEEKDAY_KEYS[weekday]
        if key in self.min_staff_by_weekday:
            return int(self.min_staff_by_weekday[key])
        return int(self.min_staff)

    def desired_staff_for_weekday(self, weekday: int) -> int:
        key = WEEKDAY_KEYS[weekday]
        min_req = self.min_staff_for_weekday(weekday)
        if key in self.desired_staff_by_weekday:
            return max(min_req, int(self.desired_staff_by_weekday[key]))
        if key in self.min_staff_by_weekday and min_req == 0:
            return 0
        if self.desired_staff is not None:
            return max(min_req, int(self.desired_staff))
        return min_req

    def is_inactive_on_weekday(self, weekday: int) -> bool:
        return self.min_staff_for_weekday(weekday) == 0 and self.desired_staff_for_weekday(weekday) == 0

    def has_desired_targets(self) -> bool:
        return any(self.desired_staff_for_weekday(wd) > self.min_staff_for_weekday(wd) for wd in range(7))

    def to_snapshot_dict(self) -> dict:
        return {
            "name": self.name,
            "start_hhmm": self.start_hhmm,
            "end_hhmm": self.end_hhmm,
            "break_minutes": self.break_minutes,
            "min_staff": self.min_staff,
            "desired_staff": self.desired_staff,
            "min_staff_by_weekday": dict(self.min_staff_by_weekday),
            "desired_staff_by_weekday": dict(self.desired_staff_by_weekday),
            "regime": self.regime,
            "intrajornada_mode": self.intrajornada_mode,
            "role_tag": self.role_tag,
        }

    @property
    def start_min(self) -> int:
        return parse_hhmm(self.start_hhmm)

    @property
    def end_min(self) -> int:
        return parse_hhmm(self.end_hhmm)


@dataclass
class EmployeeConfig:
    id: str
    name: str
    gender: str
    fixed_shift: Optional[str] = None
    prev_sundays_streak: int = 0
    prev_consecutive_days: int = 0
    absences: list[dict] = field(default_factory=list)  # [{"start": "YYYY-MM-DD", "end": "YYYY-MM-DD", "type": "ferias|atestado|folga", "note": ""}]
    registration_code: str = ""
    cpf: str = ""
    work_regime: str = "5x2"
    prev_last_shift_end_offset_min: Optional[int] = None
    prev_iso_week_days_worked: int = 0
    prev_iso_week_units_worked: int = 0
    primary_role: str = ""
    allowed_roles: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        reg = (self.work_regime or "5x2").strip().lower()
        if reg not in VALID_REGIMES:
            raise ValueError(f"Regime inválido para '{self.name}': '{self.work_regime}'. Use '5x2' ou '12x36'.")
        self.work_regime = reg
        self.primary_role = normalize_role_label(self.primary_role)
        self.allowed_roles = normalize_allowed_roles(self.allowed_roles)


def resolve_12x36_prev_end_offset(
    emp: EmployeeConfig,
    shifts: list[ShiftConfig],
    shift_by_name: dict[str, int],
) -> Optional[int]:
    """Resolve o minuto de término do último plantão 12x36 antes de start_date (t=0)."""
    if emp.prev_last_shift_end_offset_min is not None:
        return int(emp.prev_last_shift_end_offset_min)
    if emp.prev_consecutive_days >= 1:
        if emp.fixed_shift and emp.fixed_shift in shift_by_name:
            return -1440 + shifts[shift_by_name[emp.fixed_shift]].end_min
        end_mins_12 = [s.end_min for s in shifts if s.regime == "12x36"]
        if end_mins_12:
            return -1440 + max(end_mins_12)
        return 0
    return None


def resolve_5x2_prev_boundary(
    emp: EmployeeConfig,
    shifts: list[ShiftConfig],
    shift_by_name: dict[str, int],
) -> tuple[Optional[int], Optional[int], Optional[int]]:
    """Resolve (days_ago, prev_end_offset_min, prev_shift_idx) para fronteira 5x2 (11h / 24h / Súmula 110).

    Retorna (None, None, None) quando prev_last_shift_end_offset_min não foi informado.
    """
    if emp.prev_last_shift_end_offset_min is None:
        return None, None, None
    prev_end = int(emp.prev_last_shift_end_offset_min)
    if emp.prev_consecutive_days >= 1:
        days_ago = 1
    elif prev_end >= -2340:
        days_ago = 2
    else:
        days_ago = 3

    target_end_min = prev_end + 1440 * days_ago
    prev_shift_idx: Optional[int] = None
    if emp.fixed_shift and emp.fixed_shift in shift_by_name:
        cand = shift_by_name[emp.fixed_shift]
        if shifts[cand].regime == "5x2" and shifts[cand].end_min == target_end_min:
            prev_shift_idx = cand
    if prev_shift_idx is None:
        for idx, sh in enumerate(shifts):
            if sh.regime == "5x2" and sh.end_min == target_end_min:
                prev_shift_idx = idx
                break
    return days_ago, prev_end, prev_shift_idx


def build_carryover_snapshot(
    employees: list[EmployeeConfig],
    source: str = "none",
    source_schedule_id: Optional[int] = None,
    source_status: Optional[str] = None,
    source_end_date: Optional[str] = None,
) -> dict:
    """Constrói snapshot imutável dos parâmetros de fronteira usados ao gerar uma escala."""
    by_employee: dict[str, dict] = {}
    for emp in employees:
        by_employee[emp.id] = {
            "prev_sundays_streak": int(emp.prev_sundays_streak or 0),
            "prev_consecutive_days": int(emp.prev_consecutive_days or 0),
            "prev_last_shift_end_offset_min": (
                int(emp.prev_last_shift_end_offset_min)
                if emp.prev_last_shift_end_offset_min is not None
                else None
            ),
            "prev_iso_week_days_worked": int(emp.prev_iso_week_days_worked or 0),
            "prev_iso_week_units_worked": int(emp.prev_iso_week_units_worked or 0),
        }
    return {
        "source": source,
        "source_schedule_id": source_schedule_id,
        "source_status": source_status,
        "source_end_date": source_end_date,
        "by_employee": by_employee,
    }


def apply_carryover_snapshot_to_employees(
    employees: list[EmployeeConfig],
    schedule_data: dict,
) -> list[EmployeeConfig]:
    """Sobrepõe os campos prev_* a partir de schedule_data['carryover_snapshot'], se existir.

    Em escalas legadas (sem carryover_snapshot), preserva os EmployeeConfig recebidos (fallback retrocompatível).
    """
    snap = schedule_data.get("carryover_snapshot")
    if not isinstance(snap, dict) or not isinstance(snap.get("by_employee"), dict):
        return employees
    by_emp = snap["by_employee"]
    out: list[EmployeeConfig] = []
    for emp in employees:
        co = by_emp.get(emp.id) or {}
        out.append(
            EmployeeConfig(
                id=emp.id,
                name=emp.name,
                gender=emp.gender,
                fixed_shift=emp.fixed_shift,
                prev_sundays_streak=int(co.get("prev_sundays_streak") or 0),
                prev_consecutive_days=int(co.get("prev_consecutive_days") or 0),
                absences=list(emp.absences),
                registration_code=emp.registration_code,
                cpf=emp.cpf,
                work_regime=emp.work_regime,
                prev_last_shift_end_offset_min=(
                    int(co["prev_last_shift_end_offset_min"])
                    if co.get("prev_last_shift_end_offset_min") is not None
                    else None
                ),
                prev_iso_week_days_worked=int(co.get("prev_iso_week_days_worked") or 0),
                prev_iso_week_units_worked=int(co.get("prev_iso_week_units_worked") or 0),
                primary_role=emp.primary_role,
                allowed_roles=list(emp.allowed_roles),
            )
        )
    return out


def _expand_absences(employees: list[EmployeeConfig], dates: list[date]) -> dict[tuple[int, int], str]:
    date_to_idx = {dt: d for d, dt in enumerate(dates)}
    abs_map: dict[tuple[int, int], str] = {}
    for e_idx, emp in enumerate(employees):
        for ab in emp.absences:
            s_raw = ab.get("start")
            e_raw = ab.get("end") or s_raw
            a_type = str(ab.get("type", "folga")).lower()
            if a_type not in ABSENCE_LABELS:
                a_type = "folga"
            if not s_raw:
                continue
            s_dt = date.fromisoformat(s_raw) if isinstance(s_raw, str) else s_raw
            e_dt = date.fromisoformat(e_raw) if isinstance(e_raw, str) else e_raw
            if e_dt < s_dt:
                raise ValueError(f"Ausência de {emp.name} possui data final menor que a inicial.")
            cur = s_dt
            while cur <= e_dt:
                if cur in date_to_idx:
                    abs_map[e_idx, date_to_idx[cur]] = a_type
                cur += timedelta(days=1)
    return abs_map


def generate_schedule(
    employees: list[EmployeeConfig],
    shifts: list[ShiftConfig],
    start_date: date,
    num_days: int = 35,
    holidays: Optional[list[date]] = None,
    holiday_names: Optional[dict[date, str]] = None,
    closed_dates: Optional[list[date]] = None,
    ignore_fixed_shift: bool = False,
    prevent_24h_window_overtime: bool = True,
    allow_30min_break_cct: bool = False,
    allow_8h24_transition: bool = True,
    allow_8h_revezamento_cct: bool = False,
    compensate_holidays_in_scale: bool = False,
    prefer_lunch_backup: bool = True,
    regime_12x36_legal_basis: str = "",
    max_12x36_shift_minutes: int = DEFAULT_MAX_12X36_SHIFT_MIN,
    pay_holidays_100_in_12x36_cct: bool = False,
    apply_reduced_hour_on_prorogation: bool = True,
) -> dict:
    if num_days < 30:
        raise ValueError("A escala deve cobrir no mínimo 30 dias.")
    if not shifts or not employees:
        raise ValueError("Cadastre ao menos 1 turno e 1 funcionário.")
    if max_12x36_shift_minutes < MIN_MAX_12X36_SHIFT_MIN or max_12x36_shift_minutes > DEFAULT_MAX_12X36_SHIFT_MIN:
        raise ValueError(
            f"Duração máxima de turno 12x36 deve ficar entre {MIN_MAX_12X36_SHIFT_MIN} e {DEFAULT_MAX_12X36_SHIFT_MIN} minutos (máximo legal de 12h)."
        )

    shift_by_name: dict[str, int] = {}
    for idx, s in enumerate(shifts):
        s_name = s.name.strip()
        if not s_name:
            raise ValueError("Todos os turnos precisam ter nome preenchido.")
        if s_name in shift_by_name:
            raise ValueError(f"Existem turnos duplicados com o nome '{s_name}'. Use nomes únicos.")
        if not any(s.desired_staff_for_weekday(wd) >= 1 for wd in range(7)):
            raise ValueError(f"Turno '{s_name}' deve exigir no mínimo 1 frentista em ao menos um dia da semana.")
        shift_by_name[s_name] = idx

    for emp in employees:
        if not emp.name.strip():
            raise ValueError("Todos os frentistas precisam ter nome preenchido.")

    if not ignore_fixed_shift:
        for emp in employees:
            if emp.fixed_shift:
                if emp.fixed_shift not in shift_by_name:
                    raise ValueError(f"Turno fixo '{emp.fixed_shift}' de {emp.name} não existe.")
                fixed_sh = shifts[shift_by_name[emp.fixed_shift]]
                sh_reg = fixed_sh.regime
                if sh_reg != emp.work_regime:
                    raise ValueError(
                        f"Incompatibilidade de regime: {emp.name} está no regime '{emp.work_regime}', "
                        f"mas possui turno fixo '{emp.fixed_shift}' do regime '{sh_reg}'."
                    )
                if not is_employee_eligible_for_shift(emp, fixed_sh):
                    raise ValueError(
                        f"Incompatibilidade de cargo: {emp.name} não possui habilitação para o cargo "
                        f"'{fixed_sh.role_tag}' exigido pelo turno fixo '{emp.fixed_shift}'."
                    )

    has_12x36_shifts = any(s.regime == "12x36" for s in shifts)
    has_12x36_emps = any(e.work_regime == "12x36" for e in employees)
    has_12x36 = has_12x36_shifts or has_12x36_emps
    basis_clean = (regime_12x36_legal_basis or "").strip().lower()
    if has_12x36 and basis_clean not in VALID_12X36_LEGAL_BASES:
        raise ValueError(
            "Para gerar escala com regime 12x36, selecione o instrumento jurídico válido "
            "(Acordo Individual Escrito, CCT ou ACT — Art. 59-A CLT / ADI 5994 STF)."
        )

    shift_metrics = [
        compute_shift_metrics(
            s.start_min,
            s.end_min,
            s.break_minutes,
            regime=s.regime,
            intrajornada_mode=s.intrajornada_mode,
            apply_reduced_hour_on_prorogation=apply_reduced_hour_on_prorogation,
        )
        for s in shifts
    ]

    shifts_5x2_indices = [idx for idx, s in enumerate(shifts) if s.regime == "5x2"]
    shifts_12x36_indices = [idx for idx, s in enumerate(shifts) if s.regime == "12x36"]
    emps_5x2_indices = [idx for idx, e in enumerate(employees) if e.work_regime == "5x2"]
    emps_12x36_indices = [idx for idx, e in enumerate(employees) if e.work_regime == "12x36"]

    has_night_work_5x2 = any(shift_metrics[i]["night_min"] > 0 for i in shifts_5x2_indices)
    variable_5x2_indices = [
        e_idx for e_idx in emps_5x2_indices if ignore_fixed_shift or employees[e_idx].fixed_shift is None
    ]
    has_rotation_5x2 = len(variable_5x2_indices) > 0
    weekly_h = legal_weekly_hours_for_date(start_date)

    if weekly_h == 42.0 and allow_8h24_transition:
        max_daily_min = 504
    else:
        max_daily_min = 480

    min_break_over_6h = 30 if allow_30min_break_cct else 60
    for s, metrics in zip(shifts, shift_metrics):
        if s.regime == "12x36":
            if metrics["span_min"] > max_12x36_shift_minutes:
                raise ValueError(
                    f"Turno 12x36 '{s.name}' tem {metrics['span_min']/60:.2f}h de relógio, acima do limite "
                    f"configurado de {max_12x36_shift_minutes/60:.2f}h (máximo legal: 12h para preservar 36h ininterruptas)."
                )
            if s.intrajornada_mode == "granted":
                if metrics["raw_min"] > 360 and s.break_minutes < min_break_over_6h:
                    raise ValueError(
                        f"Turno 12x36 '{s.name}' com intervalo concedido exige no mínimo {min_break_over_6h} min "
                        "de intervalo (Art. 71 CLT) ou modo 'Indenizado' (Art. 59-A CLT)."
                    )
        else:
            if metrics["raw_min"] > 360 and s.break_minutes < min_break_over_6h:
                raise ValueError(f"Turno '{s.name}' exige no mínimo {min_break_over_6h} min de intervalo (Art. 71 CLT).")
            if 240 < metrics["raw_min"] <= 360 and s.break_minutes < 15:
                raise ValueError(f"Turno '{s.name}' (4h-6h) exige no mínimo 15 min de intervalo.")
            if metrics["computed_min"] > max_daily_min + 0.01:
                raise ValueError(
                    f"Turno '{s.name}' tem {metrics['computed_min']/60:.2f}h computadas, acima do teto diário "
                    f"de {max_daily_min/60:.2f}h (verifique redução noturna)."
                )

    holiday_set = set(holidays or [])
    closed_set = set(closed_dates or [])
    h_names = holiday_names or {}
    dates = [start_date + timedelta(days=d) for d in range(num_days)]
    closed_day_indices = {d for d, dt in enumerate(dates) if dt in closed_set}

    def _eff_min_staff(sh: ShiftConfig, d_idx: int) -> int:
        return 0 if d_idx in closed_day_indices else sh.min_staff_for_weekday(dates[d_idx].weekday())

    # Validação de capacidade mínima por cargo (role_tag) nos turnos que exigem função específica
    for s_obj in shifts:
        if not s_obj.role_tag:
            continue
        max_min_s = max((_eff_min_staff(s_obj, d) for d in range(num_days)), default=0)
        if max_min_s <= 0:
            continue
        eligible_cnt = sum(
            1 for emp in employees
            if emp.work_regime == s_obj.regime and is_employee_eligible_for_shift(emp, s_obj)
        )
        if eligible_cnt < max_min_s:
            raise ValueError(
                f"Cargo '{s_obj.role_tag}' do turno '{s_obj.name}' exige no mínimo {max_min_s} "
                f"colaborador(es) habilitado(s) no regime {s_obj.regime}, mas há apenas {eligible_cnt} no cadastro."
            )

    # Validação de capacidade mínima por pool 12x36 (exige alternância sem dias seguidos apenas sobre o mínimo rígido)
    if shifts_12x36_indices:
        pair_demands = [
            sum(
                _eff_min_staff(shifts[i], d) + _eff_min_staff(shifts[i], d + 1)
                for i in shifts_12x36_indices
            )
            for d in range(num_days - 1)
        ]
        min_needed_12x36 = max(pair_demands) if pair_demands else 0
        if len(emps_12x36_indices) < min_needed_12x36:
            raise ValueError(
                f"Equipe 12x36 insuficiente: os turnos 12x36 exigem no mínimo {min_needed_12x36} frentista(s) "
                f"em regime 12x36 para alternância sem dias seguidos, mas há apenas {len(emps_12x36_indices)} cadastrado(s)."
            )
        for s_idx in shifts_12x36_indices:
            s_obj = shifts[s_idx]
            min_needed_s = max(
                (_eff_min_staff(s_obj, d) + _eff_min_staff(s_obj, d + 1) for d in range(num_days - 1)),
                default=0,
            )
            eligible_for_s = sum(
                1 for e_idx in emps_12x36_indices
                if is_employee_eligible_for_shift(employees[e_idx], s_obj)
                and (ignore_fixed_shift or employees[e_idx].fixed_shift is None or employees[e_idx].fixed_shift == s_obj.name)
            )
            if eligible_for_s < min_needed_s:
                raise ValueError(
                    f"Turno 12x36 '{s_obj.name}' exige no mínimo {min_needed_s} elegível(is) em 12x36 para "
                    f"alternância sem dias seguidos, mas dispõe de apenas {eligible_for_s}."
                )

    # OJ 360 TST aplicada POR FRENTISTA em turno variável do regime 5x2 (não bloqueia fixos nem 12x36):
    blocked_night_for_variable: set[int] = set()
    if has_rotation_5x2 and len(shifts_5x2_indices) >= 2 and has_night_work_5x2 and not allow_8h_revezamento_cct:
        long_night_shifts = {
            s_idx for s_idx in shifts_5x2_indices
            if shift_metrics[s_idx]["night_min"] > 0 and shift_metrics[s_idx]["computed_min"] > 360 + 0.01
        }
        eligible_var_for_long_night = [
            e_idx for e_idx in variable_5x2_indices
            if any(is_employee_eligible_for_shift(employees[e_idx], shifts[s_idx]) for s_idx in long_night_shifts)
            and sum(1 for s_idx in shifts_5x2_indices if is_employee_eligible_for_shift(employees[e_idx], shifts[s_idx])) >= 2
        ]
        non_night_shifts = [s_idx for s_idx in shifts_5x2_indices if shift_metrics[s_idx]["night_min"] == 0]
        if long_night_shifts and eligible_var_for_long_night:
            if not non_night_shifts:
                var_names = ", ".join(employees[i].name for i in eligible_var_for_long_night[:4])
                raise ValueError(
                    f"Frentista(s) em rodízio ({var_names}) não podem passar por turno da noite com mais de 6h, "
                    "a não ser que a convenção do sindicato permita (OJ 360 TST). Defina um turno fixo para eles na Etapa 2 "
                    "ou, se a convenção permitir, ligue \"Rodízio com turno da noite de até 8 horas\" na Etapa 4."
                )
            for s_idx in long_night_shifts:
                if not any(is_employee_eligible_for_shift(employees[e_idx], shifts[s_idx]) for e_idx in eligible_var_for_long_night):
                    continue
                s_obj = shifts[s_idx]
                fixed_on_s = sum(
                    1 for e_idx in emps_5x2_indices
                    if e_idx not in variable_5x2_indices and employees[e_idx].fixed_shift == s_obj.name
                )
                max_min_s = max((_eff_min_staff(s_obj, d) for d in range(num_days)), default=0)
                if fixed_on_s < max_min_s:
                    raise ValueError(
                        f"O turno '{s_obj.name}' entra no horário noturno (depois das 22h) e tem mais de 6h: "
                        "precisa de frentistas com turno fixo nele (Etapa 2) ou, se a convenção do sindicato permitir, "
                        "ligue \"Rodízio com turno da noite de até 8 horas\" na Etapa 4 (OJ 360 TST)."
                    )
            blocked_night_for_variable = long_night_shifts

    absence_map = _expand_absences(employees, dates)
    model = cp_model.CpModel()

    work = {}
    worked_day = {}
    for e_idx, emp in enumerate(employees):
        for d in range(num_days):
            worked_day[e_idx, d] = model.NewBoolVar(f"wd_{e_idx}_{d}")
            for s_idx in range(len(shifts)):
                work[e_idx, d, s_idx] = model.NewBoolVar(f"w_{e_idx}_{d}_{s_idx}")
                # Isolamento rígido de regime (5x2 nunca cruza com 12x36) e de cargo (role_tag)
                if shifts[s_idx].regime != emp.work_regime or not is_employee_eligible_for_shift(emp, shifts[s_idx]):
                    model.Add(work[e_idx, d, s_idx] == 0)
            model.Add(sum(work[e_idx, d, s_idx] for s_idx in range(len(shifts))) == worked_day[e_idx, d])

            if (e_idx, d) in absence_map or d in closed_day_indices:
                model.Add(worked_day[e_idx, d] == 0)

            if not ignore_fixed_shift and emp.fixed_shift is not None:
                f_idx = shift_by_name[emp.fixed_shift]
                for s_idx in range(len(shifts)):
                    if s_idx != f_idx:
                        model.Add(work[e_idx, d, s_idx] == 0)
            elif e_idx in variable_5x2_indices and blocked_night_for_variable:
                for s_idx in blocked_night_for_variable:
                    model.Add(work[e_idx, d, s_idx] == 0)

    # 1. Cobertura mínima por turno e dia da semana (restrição rígida; dispensada em datas com posto fechado)
    #    Quando min == 0 e desired == 0 no dia da semana, o turno está inativo e não recebe alocações.
    for d in range(num_days):
        if d in closed_day_indices:
            continue
        wd_idx = dates[d].weekday()
        for s_idx, s in enumerate(shifts):
            min_req = s.min_staff_for_weekday(wd_idx)
            des_req = s.desired_staff_for_weekday(wd_idx)
            if min_req == 0 and des_req == 0:
                for e_idx in range(len(employees)):
                    model.Add(work[e_idx, d, s_idx] == 0)
            elif min_req > 0:
                model.Add(
                    sum(work[e_idx, d, s_idx] for e_idx in range(len(employees)))
                    >= min_req
                )

    def _emp_has_active_shift_on_weekday(e_idx: int, wd_idx: int) -> bool:
        emp = employees[e_idx]
        for s_idx, s in enumerate(shifts):
            if s.regime != emp.work_regime:
                continue
            if not is_employee_eligible_for_shift(emp, s):
                continue
            if not ignore_fixed_shift and emp.fixed_shift is not None and s.name != emp.fixed_shift:
                continue
            if e_idx in variable_5x2_indices and s_idx in blocked_night_for_variable:
                continue
            if not s.is_inactive_on_weekday(wd_idx):
                return True
        return False

    # 2. Restrições exclusivas do regime 5x2 (EC 141 + abatimento de ausências e datas fechadas pontuais)
    #    Dias recorrentes sem operação (min=0, desired=0 em todos os turnos elegíveis) contam como folga/DSR
    #    normal da semana 5x2, sem abater a meta de 5 dias trabalhados para 4.
    weeks: dict[tuple[int, int], list[int]] = {}
    for d, dt in enumerate(dates):
        iso = dt.isocalendar()
        weeks.setdefault((iso.year, iso.week), []).append(d)

    for e_idx in emps_5x2_indices:
        for _, week_days in weeks.items():
            weekly_limit_units = int(legal_weekly_hours_for_date(dates[week_days[-1]]) * 60 * 7)
            hol_in_week = [
                d for d in week_days
                if (
                    dates[d] in holiday_set
                    and d not in closed_day_indices
                    and (e_idx, d) not in absence_map
                    and _emp_has_active_shift_on_weekday(e_idx, dates[d].weekday())
                )
            ]

            u_af = sum(1 for d in week_days if absence_map.get((e_idx, d)) in ("ferias", "atestado"))
            u_abs = sum(1 for d in week_days if (e_idx, d) in absence_map)
            u_closed = sum(
                1 for d in week_days
                if (
                    d in closed_day_indices
                    and (e_idx, d) not in absence_map
                    and _emp_has_active_shift_on_weekday(e_idx, dates[d].weekday())
                )
            )
            u_unavail = u_abs + u_closed
            op_avail = sum(
                1 for d in week_days
                if (
                    (e_idx, d) not in absence_map
                    and d not in closed_day_indices
                    and _emp_has_active_shift_on_weekday(e_idx, dates[d].weekday())
                )
            )

            if len(week_days) == 7:
                max_work = min(op_avail, max(0, 5 - u_af))
                min_work = (
                    min(max_work, max(0, 5 - u_unavail))
                    if (u_af > 0 or u_closed > 0)
                    else min(op_avail, 5)
                )
                if compensate_holidays_in_scale and hol_in_week:
                    worked_hol = sum(worked_day[e_idx, d] for d in hol_in_week)
                    model.Add(sum(worked_day[e_idx, d] for d in week_days) <= max_work - worked_hol)
                    model.Add(sum(worked_day[e_idx, d] for d in week_days) >= max(0, min_work) - worked_hol)
                else:
                    model.Add(sum(worked_day[e_idx, d] for d in week_days) >= min_work)
                    model.Add(sum(worked_day[e_idx, d] for d in week_days) <= max_work)

                eff_weekly_limit_units = (
                    int(weekly_limit_units * max(0, 5 - u_af) // 5) if u_af > 0 else weekly_limit_units
                )
                model.Add(
                    sum(
                        work[e_idx, d, s_idx] * shift_metrics[s_idx]["units"]
                        for d in week_days
                        for s_idx in shifts_5x2_indices
                    ) <= eff_weekly_limit_units
                )
            else:
                is_first_partial = week_days[0] == 0
                prev_w_days = max(0, int(employees[e_idx].prev_iso_week_days_worked or 0)) if is_first_partial else 0
                prev_w_units = max(0, int(employees[e_idx].prev_iso_week_units_worked or 0)) if is_first_partial else 0
                max_work = min(op_avail, max(0, 5 - u_af - prev_w_days))
                model.Add(sum(worked_day[e_idx, d] for d in week_days) <= max_work)
                model.Add(sum(worked_day[e_idx, d] for d in week_days) >= max(0, min(max_work, len(week_days) - 2 - u_unavail)))
                if is_first_partial and (prev_w_days > 0 or prev_w_units > 0):
                    eff_weekly_limit_units = (
                        int(weekly_limit_units * max(0, 5 - u_af) // 5) if u_af > 0 else weekly_limit_units
                    )
                    remaining_units = max(0, eff_weekly_limit_units - prev_w_units)
                    model.Add(
                        sum(
                            work[e_idx, d, s_idx] * shift_metrics[s_idx]["units"]
                            for d in week_days
                            for s_idx in shifts_5x2_indices
                        ) <= remaining_units
                    )

    # 3. Máximo 6 dias seguidos (5x2 — OJ 410)
    for e_idx in emps_5x2_indices:
        emp = employees[e_idx]
        k = emp.prev_consecutive_days
        if 1 <= k <= 6:
            limit = 6 - k
            model.Add(sum(worked_day[e_idx, d] for d in range(min(num_days, limit + 1))) <= limit)
        for d in range(num_days - 6):
            model.Add(sum(worked_day[e_idx, d + o] for o in range(7)) <= 6)

    # 3b. Regime 12x36: nunca 2 dias seguidos + descanso >= 36h ininterruptas + carryover de virada
    for e_idx in emps_12x36_indices:
        emp = employees[e_idx]
        for d in range(num_days - 1):
            model.Add(worked_day[e_idx, d] + worked_day[e_idx, d + 1] <= 1)

        for s1_idx in shifts_12x36_indices:
            s1 = shifts[s1_idx]
            for s2_idx in shifts_12x36_indices:
                s2 = shifts[s2_idx]
                if (2880 + s2.start_min) - s1.end_min < REST_12X36_MIN:
                    for d in range(num_days - 2):
                        model.Add(work[e_idx, d, s1_idx] + work[e_idx, d + 2, s2_idx] <= 1)

        prev_end = resolve_12x36_prev_end_offset(emp, shifts, shift_by_name)
        if prev_end is not None:
            if emp.prev_consecutive_days >= 1 and num_days > 0:
                model.Add(worked_day[e_idx, 0] == 0)
            for d in range(min(2, num_days)):
                for s_idx in shifts_12x36_indices:
                    if (1440 * d + shifts[s_idx].start_min) - prev_end < REST_12X36_MIN:
                        model.Add(work[e_idx, d, s_idx] == 0)

    # 4. Domingos (5x2: M 2x1, F 1x1; 12x36: F 1x1 rígido Art. 386 CLT)
    sundays = [d for d, dt in enumerate(dates) if dt.weekday() == 6]
    for e_idx, emp in enumerate(employees):
        streak = emp.prev_sundays_streak
        if emp.gender.upper() == "F":
            if streak >= 1 and sundays:
                model.Add(worked_day[e_idx, sundays[0]] == 0)
            for i in range(len(sundays) - 1):
                model.Add(worked_day[e_idx, sundays[i]] + worked_day[e_idx, sundays[i + 1]] <= 1)
        elif emp.work_regime == "5x2":
            if streak >= 2 and sundays:
                model.Add(worked_day[e_idx, sundays[0]] == 0)
            if streak >= 1 and len(sundays) >= 2:
                model.Add(worked_day[e_idx, sundays[0]] + worked_day[e_idx, sundays[1]] <= 1)
            for i in range(len(sundays) - 2):
                model.Add(
                    worked_day[e_idx, sundays[i]]
                    + worked_day[e_idx, sundays[i + 1]]
                    + worked_day[e_idx, sundays[i + 2]] <= 2
                )

    # 5. Interjornada (11h), Súmula 110 (35h/59h) e Janela móvel 24h (somente 5x2)
    max_daily_units = int(max_daily_min * 7)
    for s1_idx in shifts_5x2_indices:
        s1 = shifts[s1_idx]
        m1 = shift_metrics[s1_idx]
        for s2_idx in shifts_5x2_indices:
            s2 = shifts[s2_idx]
            m2 = shift_metrics[s2_idx]
            violates_11h = (1440 + s2.start_min) - s1.end_min < 660
            violates_24h_cap = False
            if prevent_24h_window_overtime:
                ov = overlap_units_in_24h(s1.start_min, s2.start_min, s2.end_min, m2["b_start"], m2["b_end"])
                if m1["units"] + ov > max_daily_units:
                    violates_24h_cap = True

            if violates_11h or violates_24h_cap:
                for e_idx in emps_5x2_indices:
                    for d in range(num_days - 1):
                        model.Add(work[e_idx, d, s1_idx] + work[e_idx, d + 1, s2_idx] <= 1)

            if (2880 + s2.start_min) - s1.end_min < 2100:
                for e_idx in emps_5x2_indices:
                    for d in range(num_days - 2):
                        model.Add(work[e_idx, d, s1_idx] - worked_day[e_idx, d + 1] + work[e_idx, d + 2, s2_idx] <= 1)

            if (4320 + s2.start_min) - s1.end_min < 3540:
                for e_idx in emps_5x2_indices:
                    for d in range(num_days - 3):
                        model.Add(
                            work[e_idx, d, s1_idx]
                            - worked_day[e_idx, d + 1]
                            - worked_day[e_idx, d + 2]
                            + work[e_idx, d + 3, s2_idx] <= 1
                        )

    # 5b. Fronteira inicial 5x2: Interjornada 11h, Janela 24h e Súmula 110 (35h/59h)
    for e_idx in emps_5x2_indices:
        emp = employees[e_idx]
        days_ago, prev_end, prev_s_idx = resolve_5x2_prev_boundary(emp, shifts, shift_by_name)
        if prev_end is None or days_ago is None:
            continue
        for s2_idx in shifts_5x2_indices:
            s2 = shifts[s2_idx]
            m2 = shift_metrics[s2_idx]
            if days_ago == 1:
                if (s2.start_min - prev_end) < 660:
                    model.Add(work[e_idx, 0, s2_idx] == 0)
                elif prevent_24h_window_overtime and prev_s_idx is not None:
                    s1 = shifts[prev_s_idx]
                    m1 = shift_metrics[prev_s_idx]
                    ov = overlap_units_in_24h(s1.start_min, s2.start_min, s2.end_min, m2["b_start"], m2["b_end"])
                    if m1["units"] + ov > max_daily_units:
                        model.Add(work[e_idx, 0, s2_idx] == 0)
                if num_days >= 2 and (1440 + s2.start_min) - prev_end < 2100:
                    model.Add(work[e_idx, 1, s2_idx] - worked_day[e_idx, 0] <= 0)
                if num_days >= 3 and (2880 + s2.start_min) - prev_end < 3540:
                    model.Add(work[e_idx, 2, s2_idx] - worked_day[e_idx, 0] - worked_day[e_idx, 1] <= 0)
            elif days_ago == 2:
                if (s2.start_min - prev_end) < 2100:
                    model.Add(work[e_idx, 0, s2_idx] == 0)
                if num_days >= 2 and (1440 + s2.start_min) - prev_end < 3540:
                    model.Add(work[e_idx, 1, s2_idx] - worked_day[e_idx, 0] <= 0)
            else:
                if (s2.start_min - prev_end) < 3540:
                    model.Add(work[e_idx, 0, s2_idx] == 0)

    # 6. Objetivos
    penalties = []
    for reg in VALID_REGIMES:
        for gender in ("M", "F"):
            group = [
                i for i, e in enumerate(employees)
                if e.work_regime == reg and e.gender.upper() == gender
            ]
            if len(group) > 1 and sundays:
                sun_counts = []
                for e_idx in group:
                    c = model.NewIntVar(0, len(sundays), f"sc_{reg}_{e_idx}")
                    model.Add(c == sum(worked_day[e_idx, d] for d in sundays))
                    sun_counts.append(c)
                min_s = model.NewIntVar(0, len(sundays), f"mins_{reg}_{gender}")
                max_s = model.NewIntVar(0, len(sundays), f"maxs_{reg}_{gender}")
                model.AddMinEquality(min_s, sun_counts)
                model.AddMaxEquality(max_s, sun_counts)
                diff = model.NewIntVar(0, len(sundays), f"diffs_{reg}_{gender}")
                model.Add(diff == max_s - min_s)
                penalties.append(diff * 20)

    # Equidade de plantões e estabilidade de cadência par/ímpar na 12x36
    if emps_12x36_indices:
        # Agrupa por turno fixo (ou pool variável) para equilibrar plantões entre pares compatíveis
        groups_12: dict[str, list[int]] = {}
        for e_idx in emps_12x36_indices:
            key = "__var__" if (ignore_fixed_shift or not employees[e_idx].fixed_shift) else employees[e_idx].fixed_shift
            groups_12.setdefault(key, []).append(e_idx)
        for g_key, g_emps in groups_12.items():
            # Equilibra somente entre quem não tem ausência no período (para não distorcer férias/atestados)
            full_avail = [i for i in g_emps if not any((i, d) in absence_map for d in range(num_days))]
            if len(full_avail) > 1:
                w_counts = []
                for e_idx in full_avail:
                    wc = model.NewIntVar(0, num_days, f"wc12_{e_idx}")
                    model.Add(wc == sum(worked_day[e_idx, d] for d in range(num_days)))
                    w_counts.append(wc)
                min_w = model.NewIntVar(0, num_days, f"minw12_{g_key}")
                max_w = model.NewIntVar(0, num_days, f"maxw12_{g_key}")
                model.AddMinEquality(min_w, w_counts)
                model.AddMaxEquality(max_w, w_counts)
                diff_w = model.NewIntVar(0, num_days, f"diffw12_{g_key}")
                model.Add(diff_w == max_w - min_w)
                penalties.append(diff_w * 15)

        for e_idx in emps_12x36_indices:
            for d in range(num_days - 2):
                if (
                    (e_idx, d) in absence_map
                    or (e_idx, d + 2) in absence_map
                    or d in closed_day_indices
                    or (d + 2) in closed_day_indices
                ):
                    continue
                cad = model.NewBoolVar(f"cad12_{e_idx}_{d}")
                model.Add(worked_day[e_idx, d] - worked_day[e_idx, d + 2] <= cad)
                model.Add(worked_day[e_idx, d + 2] - worked_day[e_idx, d] <= cad)
                penalties.append(cad * 2)

    # Reforço desejado por turno e dia da semana (meta soft: reforça picos conforme disponibilidade sem violar CLT)
    for d in range(num_days):
        if d in closed_day_indices:
            continue
        wd_idx = dates[d].weekday()
        for s_idx, s in enumerate(shifts):
            min_req = s.min_staff_for_weekday(wd_idx)
            des_req = s.desired_staff_for_weekday(wd_idx)
            extra_needed = des_req - min_req
            if extra_needed > 0:
                shift_sum = sum(work[e_idx, d, s_idx] for e_idx in range(len(employees)))
                deficit = model.NewIntVar(0, extra_needed, f"des_def_{d}_{s_idx}")
                model.Add(shift_sum + deficit >= des_req)
                penalties.append(deficit * WEIGHT_DESIRED_DEFICIT)
                if extra_needed >= 2:
                    no_reinf = model.NewBoolVar(f"des_noreinf_{d}_{s_idx}")
                    model.Add(shift_sum + no_reinf >= min_req + 1)
                    penalties.append(no_reinf * WEIGHT_DESIRED_ZERO_REINF)

    # Penalidade leve para blocos de 6 dias consecutivos na 5x2 (mantém OJ 410 <= 6 rígida)
    for e_idx in emps_5x2_indices:
        k = employees[e_idx].prev_consecutive_days
        if 1 <= k <= 5:
            need = 6 - k
            if num_days >= need and not any((e_idx, d) in absence_map or d in closed_day_indices for d in range(need)):
                run6_prev = model.NewBoolVar(f"run6_prev_{e_idx}")
                model.Add(run6_prev >= sum(worked_day[e_idx, d] for d in range(need)) - (need - 1))
                penalties.append(run6_prev * WEIGHT_CONSECUTIVE_6_DAYS)
        for d in range(num_days - 5):
            if any((e_idx, d + o) in absence_map or (d + o) in closed_day_indices for o in range(6)):
                continue
            run6 = model.NewBoolVar(f"run6_{e_idx}_{d}")
            model.Add(run6 >= sum(worked_day[e_idx, d + o] for o in range(6)) - 5)
            penalties.append(run6 * WEIGHT_CONSECUTIVE_6_DAYS)

    if prefer_lunch_backup:
        for d in range(num_days):
            if d in closed_day_indices:
                continue
            wd_idx = dates[d].weekday()
            for s_idx, s in enumerate(shifts):
                min_req = s.min_staff_for_weekday(wd_idx)
                if s.regime == "5x2" and s.break_minutes > 0 and 1 <= min_req <= 2:
                    u3 = model.NewBoolVar(f"u3_{d}_{s_idx}")
                    model.Add(sum(work[e_idx, d, s_idx] for e_idx in range(len(employees))) + 3 * u3 >= 3)
                    penalties.append(u3 * 3)
                elif s.regime == "12x36" and s.intrajornada_mode == "granted" and s.break_minutes > 0 and min_req == 1:
                    u2 = model.NewBoolVar(f"u2_{d}_{s_idx}")
                    model.Add(sum(work[e_idx, d, s_idx] for e_idx in range(len(employees))) + 2 * u2 >= 2)
                    penalties.append(u2 * 3)

    if len(shifts) > 1:
        for e_idx, emp in enumerate(employees):
            if ignore_fixed_shift or emp.fixed_shift is None:
                base_reg_shifts = shifts_12x36_indices if emp.work_regime == "12x36" else shifts_5x2_indices
                reg_shifts = [s_idx for s_idx in base_reg_shifts if is_employee_eligible_for_shift(emp, shifts[s_idx])]
                if len(reg_shifts) <= 1:
                    continue
                for d in range(num_days - 1):
                    for s1_idx in reg_shifts:
                        for s2_idx in reg_shifts:
                            if s1_idx != s2_idx:
                                sw = model.NewBoolVar(f"sw_{e_idx}_{d}_{s1_idx}_{s2_idx}")
                                model.AddBoolAnd([work[e_idx, d, s1_idx], work[e_idx, d + 1, s2_idx]]).OnlyEnforceIf(sw)
                                model.AddBoolOr([work[e_idx, d, s1_idx].Not(), work[e_idx, d + 1, s2_idx].Not()]).OnlyEnforceIf(sw.Not())
                                penalties.append(sw * 6)

    if penalties:
        model.Minimize(sum(penalties))

    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = 15.0
    status = solver.Solve(model)
    if status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        has_role_tags = any(bool(s.role_tag) for s in shifts)
        if has_role_tags:
            raise ValueError(
                "Escala inviável. Verifique quantidade de colaboradores disponíveis por cargo/função "
                "(considerando regimes 5x2/12x36, férias/atestados e domingos)."
            )
        raise ValueError("Escala inviável. Verifique quantidade de frentistas disponíveis (considerando regimes 5x2/12x36, férias/atestados e domingos).")

    dias_pt = ["Seg", "Ter", "Qua", "Qui", "Sex", "Sáb", "Dom"]
    days_out = []
    lunch_alerts = 0
    shift_switches_total = 0

    for d, dt in enumerate(dates):
        is_closed = d in closed_day_indices
        assignments = {}
        shift_counts = {s.name: 0 for s in shifts}
        for e_idx, emp in enumerate(employees):
            if (e_idx, d) in absence_map:
                assigned = ABSENCE_LABELS[absence_map[(e_idx, d)]]
            elif is_closed:
                assigned = CLOSED_DAY_LABEL
            else:
                assigned = "FOLGA"
            for s_idx, s in enumerate(shifts):
                if solver.Value(work[e_idx, d, s_idx]) == 1:
                    assigned = s.name
                    shift_counts[s.name] += 1
                    break
            assignments[emp.id] = assigned

        tight = [] if is_closed else [
            s.name for s in shifts
            if shift_counts[s.name] > 0 and (
                (s.regime == "5x2" and s.break_minutes > 0 and shift_counts[s.name] < 3)
                or (s.regime == "12x36" and s.intrajornada_mode == "granted" and s.break_minutes > 0 and shift_counts[s.name] < 2)
            )
        ]
        if tight:
            lunch_alerts += 1
        days_out.append({
            "date": dt.isoformat(),
            "date_br": dt.strftime("%d/%m/%Y"),
            "weekday": dias_pt[dt.weekday()],
            "is_sunday": dt.weekday() == 6,
            "is_holiday": dt in holiday_set,
            "is_closed": is_closed,
            "holiday_name": h_names.get(dt, "") if (dt in holiday_set or is_closed) else "",
            "assignments": assignments,
            "shift_counts": shift_counts,
            "tight_lunch_shifts": tight,
        })

    non_work_set = {"FOLGA", CLOSED_DAY_LABEL, *ABSENCE_LABELS.values()}
    emp_summary = []
    for e_idx, emp in enumerate(employees):
        total_days = sundays_w = holidays_w = night_min = switches = abs_days = 0
        night_prorog_min = 0.0
        night_ficta_min = 0.0
        indemnified_min = 0.0
        consec = emp.prev_consecutive_days if emp.work_regime == "5x2" else 0
        max_consec = 0
        last_shift = None
        for d in range(num_days):
            st = days_out[d]["assignments"][emp.id]
            if st in ABSENCE_LABELS.values():
                abs_days += 1
            if st not in non_work_set:
                if last_shift is not None and st != last_shift:
                    switches += 1
                last_shift = st
                total_days += 1
                consec += 1
                max_consec = max(max_consec, consec)
                if dates[d].weekday() == 6:
                    sundays_w += 1
                if dates[d] in holiday_set:
                    holidays_w += 1
                m = shift_metrics[shift_by_name[st]]
                night_min += m["night_min"]
                night_prorog_min += m["night_prorogation_min"]
                night_ficta_min += m["night_ficta_extra_min"]
                indemnified_min += m["indemnified_break_min"]
            else:
                consec = 0
        shift_switches_total += switches

        max_week_h = 0.0
        for _, week_days in weeks.items():
            if emp.work_regime == "12x36":
                w_min = sum(
                    solver.Value(work[e_idx, d, s_idx]) * shift_metrics[s_idx]["span_min"]
                    for d in week_days
                    for s_idx in range(len(shifts))
                )
                max_week_h = max(max_week_h, round(w_min / 60.0, 2))
            else:
                w_u = sum(
                    solver.Value(work[e_idx, d, s_idx]) * shift_metrics[s_idx]["units"]
                    for d in week_days
                    for s_idx in range(len(shifts))
                )
                max_week_h = max(max_week_h, round(w_u / (60 * 7), 2))

        if emp.work_regime == "12x36" and not pay_holidays_100_in_12x36_cct:
            hol_100 = 0
            hol_comp = holidays_w
        else:
            hol_100 = holidays_w
            hol_comp = 0

        emp_summary.append({
            "id": emp.id,
            "registration_code": emp.registration_code or "",
            "cpf": emp.cpf or "",
            "name": emp.name,
            "gender": emp.gender,
            "work_regime": emp.work_regime,
            "fixed_shift": "Variável" if (ignore_fixed_shift or not emp.fixed_shift) else emp.fixed_shift,
            "primary_role": emp.primary_role,
            "allowed_roles": list(emp.allowed_roles),
            "days_worked": total_days,
            "days_off": num_days - total_days - abs_days,
            "absence_days": abs_days,
            "sundays_worked": sundays_w,
            "holidays_worked": holidays_w,
            "holidays_worked_100": hol_100,
            "holidays_worked_compensated": hol_comp,
            "max_consecutive_days": max_consec,
            "max_weekly_hours": max_week_h,
            "night_hours": round(night_min / 60.0, 2),
            "night_prorogation_hours": round(night_prorog_min / 60.0, 2),
            "night_ficta_extra_hours": round(night_ficta_min / 60.0, 2),
            "indemnified_break_hours": round(indemnified_min / 60.0, 2),
            "shift_switches": switches,
        })

    shift_defs_gen = {s.name: s for s in shifts}
    coverage_summary = _compute_coverage_report(
        days_list=days_out,
        dates=dates,
        ordered_shift_names=[s.name for s in shifts],
        shift_defs=shift_defs_gen,
        active_counts_by_day=[d["shift_counts"] for d in days_out],
    )

    return {
        "legal_ruleset_version": LEGAL_RULESET_VERSION,
        "legal_weekly_cap": legal_weekly_hours_for_date(start_date),
        "num_days": num_days,
        "lunch_alert_days": lunch_alerts,
        "shift_switches_total": shift_switches_total,
        "allow_8h_revezamento_cct": allow_8h_revezamento_cct,
        "has_12x36": has_12x36,
        "regime_12x36_legal_basis": basis_clean if has_12x36 else "",
        "max_12x36_shift_minutes": int(max_12x36_shift_minutes),
        "pay_holidays_100_in_12x36_cct": bool(pay_holidays_100_in_12x36_cct),
        "apply_reduced_hour_on_prorogation": bool(apply_reduced_hour_on_prorogation),
        "shifts_snapshot": [s.to_snapshot_dict() for s in shifts],
        "coverage_summary": coverage_summary,
        "days": days_out,
        "employee_summary": emp_summary,
    }


def _compute_coverage_report(
    days_list: list[dict],
    dates: list[date],
    ordered_shift_names: list[str],
    shift_defs: dict[str, ShiftConfig],
    active_counts_by_day: list[dict[str, int]],
) -> dict:
    """Anexa shift_coverage em cada dia e consolida mínimo × desejado × alocado da escala."""
    total_periods = 0
    closed_days_count = 0
    inactive_periods = 0
    below_min_periods = 0
    min_met_periods = 0
    desired_target_periods = 0
    desired_met_periods = 0
    desired_partial_periods = 0
    desired_at_min_periods = 0
    desired_slots_requested = 0
    desired_slots_filled = 0
    unmet_desired_periods: list[dict] = []

    per_shift_stats: dict[str, dict] = {}
    for s_name in ordered_shift_names:
        sc = shift_defs.get(s_name)
        if not sc:
            continue
        per_shift_stats[s_name] = {
            "shift": s_name,
            "regime": sc.regime,
            "min_staff": sc.min_staff,
            "desired_staff": sc.desired_staff,
            "has_desired_targets": False,
            "total_days": 0,
            "inactive_days": 0,
            "below_min_days": 0,
            "desired_target_days": 0,
            "desired_met_days": 0,
            "desired_partial_days": 0,
            "desired_at_min_days": 0,
            "desired_slots_requested": 0,
            "desired_slots_filled": 0,
            "_sum_allocated": 0,
        }

    for d_idx, day_obj in enumerate(days_list):
        wd_idx = dates[d_idx].weekday()
        counts = active_counts_by_day[d_idx]
        day_cov: dict[str, dict] = {}
        if bool(day_obj.get("is_closed")):
            closed_days_count += 1
            for s_name in ordered_shift_names:
                if s_name not in shift_defs:
                    continue
                day_cov[s_name] = {
                    "min": 0,
                    "desired": 0,
                    "allocated": int(counts.get(s_name, 0)),
                    "status": "closed",
                }
            day_obj["shift_coverage"] = day_cov
            continue

        for s_name in ordered_shift_names:
            sc = shift_defs.get(s_name)
            if not sc:
                continue
            min_req = sc.min_staff_for_weekday(wd_idx)
            des_req = sc.desired_staff_for_weekday(wd_idx)
            alloc = int(counts.get(s_name, 0))
            if min_req == 0 and des_req == 0:
                day_cov[s_name] = {
                    "min": 0,
                    "desired": 0,
                    "allocated": alloc,
                    "status": "inactive",
                }
                inactive_periods += 1
                per_shift_stats[s_name]["inactive_days"] += 1
                continue

            extra_req = max(0, des_req - min_req)
            extra_filled = max(0, min(des_req, alloc) - min_req) if extra_req > 0 else 0

            if alloc < min_req:
                cov_status = "below_min"
            elif extra_req > 0:
                if alloc >= des_req:
                    cov_status = "desired_met"
                elif alloc > min_req:
                    cov_status = "partial"
                else:
                    cov_status = "at_min"
            else:
                cov_status = "min_met"

            day_cov[s_name] = {
                "min": min_req,
                "desired": des_req,
                "allocated": alloc,
                "status": cov_status,
            }

            st = per_shift_stats[s_name]
            st["total_days"] += 1
            st["_sum_allocated"] += alloc
            total_periods += 1

            if alloc < min_req:
                below_min_periods += 1
                st["below_min_days"] += 1
            else:
                min_met_periods += 1

            if extra_req > 0:
                st["has_desired_targets"] = True
                st["desired_target_days"] += 1
                st["desired_slots_requested"] += extra_req
                st["desired_slots_filled"] += extra_filled
                desired_target_periods += 1
                desired_slots_requested += extra_req
                desired_slots_filled += extra_filled

                if cov_status == "desired_met":
                    desired_met_periods += 1
                    st["desired_met_days"] += 1
                elif cov_status == "partial":
                    desired_partial_periods += 1
                    st["desired_partial_days"] += 1
                elif cov_status == "at_min":
                    desired_at_min_periods += 1
                    st["desired_at_min_days"] += 1

                if alloc < des_req:
                    unmet_desired_periods.append({
                        "date": day_obj.get("date", dates[d_idx].isoformat()),
                        "date_br": day_obj.get("date_br", dates[d_idx].strftime("%d/%m/%Y")),
                        "weekday": day_obj.get("weekday", WEEKDAY_LABELS_PT[WEEKDAY_KEYS[wd_idx]]),
                        "shift": s_name,
                        "min": min_req,
                        "desired": des_req,
                        "allocated": alloc,
                        "gap": des_req - alloc,
                        "status": cov_status,
                    })

        day_obj["shift_coverage"] = day_cov

    by_shift_out = []
    for s_name in ordered_shift_names:
        if s_name not in per_shift_stats:
            continue
        st = per_shift_stats[s_name]
        tot_d = st["total_days"]
        avg_alloc = round(st.pop("_sum_allocated") / tot_d, 2) if tot_d > 0 else 0.0
        st["avg_allocated"] = avg_alloc
        by_shift_out.append(st)

    fill_rate_pct = (
        round((desired_slots_filled / desired_slots_requested) * 100.0, 1)
        if desired_slots_requested > 0
        else 100.0
    )

    return {
        "has_desired_targets": desired_target_periods > 0,
        "closed_days": closed_days_count,
        "inactive_periods": inactive_periods,
        "total_periods": total_periods,
        "below_min_periods": below_min_periods,
        "min_met_periods": min_met_periods,
        "desired_target_periods": desired_target_periods,
        "desired_met_periods": desired_met_periods,
        "desired_partial_periods": desired_partial_periods,
        "desired_at_min_periods": desired_at_min_periods,
        "desired_slots_requested": desired_slots_requested,
        "desired_slots_filled": desired_slots_filled,
        "desired_fill_rate_pct": fill_rate_pct,
        "by_shift": by_shift_out,
        "unmet_desired_periods": unmet_desired_periods,
    }


def audit_schedule_consistency(
    schedule_data: dict,
    current_shifts: list[ShiftConfig],
    current_employees: list[EmployeeConfig],
    override_days: Optional[list[dict]] = None,
) -> dict:
    """Recalcula métricas e audita consistência operacional e legal CLT (5x2 e 12x36) de uma escala salva ou editada."""
    non_work_set = {"FOLGA", CLOSED_DAY_LABEL, *ABSENCE_LABELS.values()}
    raw_days = schedule_data.get("days") or []
    num_days = len(raw_days)
    if num_days == 0:
        return {
            **schedule_data,
            "payroll_by_competence": [],
            "competences": [],
            "consistency": {
                "status": "ok",
                "error_count": 0,
                "warning_count": 0,
                "missing_employees": [],
                "issues": [],
            },
        }

    apply_reduced_prorog = bool(schedule_data.get("apply_reduced_hour_on_prorogation", True))
    pay_hol_100_12x36 = bool(schedule_data.get("pay_holidays_100_in_12x36_cct", False))
    regime_12x36_basis = str(schedule_data.get("regime_12x36_legal_basis") or "").strip().lower()
    max_12x36_min = int(schedule_data.get("max_12x36_shift_minutes") or DEFAULT_MAX_12X36_SHIFT_MIN)
    if max_12x36_min < MIN_MAX_12X36_SHIFT_MIN or max_12x36_min > DEFAULT_MAX_12X36_SHIFT_MIN:
        max_12x36_min = DEFAULT_MAX_12X36_SHIFT_MIN

    # Resolve shift definitions: prefer current station shifts, supplement with snapshot if needed
    shift_defs: dict[str, ShiftConfig] = {}
    for snap in schedule_data.get("shifts_snapshot") or []:
        try:
            snap_clean = {
                "name": snap["name"],
                "start_hhmm": snap["start_hhmm"],
                "end_hhmm": snap["end_hhmm"],
                "break_minutes": int(snap.get("break_minutes", 60)),
                "min_staff": int(snap.get("min_staff", 2)),
                "desired_staff": int(snap["desired_staff"]) if snap.get("desired_staff") is not None else None,
                "min_staff_by_weekday": snap.get("min_staff_by_weekday") or {},
                "desired_staff_by_weekday": snap.get("desired_staff_by_weekday") or {},
                "regime": str(snap.get("regime") or "5x2"),
                "intrajornada_mode": str(snap.get("intrajornada_mode") or "granted"),
                "role_tag": str(snap.get("role_tag") or ""),
            }
            sc = ShiftConfig(**snap_clean)
            shift_defs[sc.name] = sc
        except Exception:
            pass
    for sc in current_shifts:
        shift_defs[sc.name] = sc

    ordered_shift_names: list[str] = []
    for sc in current_shifts:
        if sc.name not in ordered_shift_names:
            ordered_shift_names.append(sc.name)
    for k in (raw_days[0].get("shift_counts") or {}).keys():
        if k not in ordered_shift_names and k in shift_defs:
            ordered_shift_names.append(k)

    shift_metrics_map: dict[str, dict] = {}
    for name, sc in shift_defs.items():
        try:
            shift_metrics_map[name] = compute_shift_metrics(
                sc.start_min,
                sc.end_min,
                sc.break_minutes,
                regime=sc.regime,
                intrajornada_mode=sc.intrajornada_mode,
                apply_reduced_hour_on_prorogation=apply_reduced_prorog,
            )
        except Exception:
            pass

    current_emp_by_id = {e.id: e for e in current_employees}
    override_by_date: dict[str, dict[str, str]] = {}
    if override_days:
        for item in override_days:
            if isinstance(item, dict) and item.get("date") and isinstance(item.get("assignments"), dict):
                override_by_date[item["date"]] = item["assignments"]

    # Build roster list preserving schedule order, plus any newly added employee if present in override_days
    orig_summary = schedule_data.get("employee_summary") or []
    roster: list[dict] = []
    seen_ids: set[str] = set()
    for s in orig_summary:
        eid = s["id"]
        seen_ids.add(eid)
        cur = current_emp_by_id.get(eid)
        roster.append({
            "id": eid,
            "registration_code": (cur.registration_code or "") if cur else str(s.get("registration_code") or ""),
            "cpf": (cur.cpf or "") if cur else str(s.get("cpf") or ""),
            "name": cur.name if cur else s["name"],
            "gender": cur.gender if cur else s.get("gender", "M"),
            "work_regime": cur.work_regime if cur else str(s.get("work_regime") or "5x2"),
            "fixed_shift": (cur.fixed_shift or "Variável") if cur else s.get("fixed_shift", "Variável"),
            "raw_fixed_shift": cur.fixed_shift if cur else None,
            "primary_role": cur.primary_role if cur else normalize_role_label(s.get("primary_role") or ""),
            "allowed_roles": list(cur.allowed_roles) if cur else normalize_allowed_roles(s.get("allowed_roles") or []),
            "active": cur is not None,
            "absences": cur.absences if cur else [],
        })
    for emp in current_employees:
        if emp.id not in seen_ids:
            if any(emp.id in ov for ov in override_by_date.values()):
                seen_ids.add(emp.id)
                roster.append({
                    "id": emp.id,
                    "registration_code": emp.registration_code or "",
                    "cpf": emp.cpf or "",
                    "name": emp.name,
                    "gender": emp.gender,
                    "work_regime": emp.work_regime,
                    "fixed_shift": emp.fixed_shift or "Variável",
                    "raw_fixed_shift": emp.fixed_shift,
                    "primary_role": emp.primary_role,
                    "allowed_roles": list(emp.allowed_roles),
                    "active": True,
                    "absences": emp.absences,
                })

    dates = [date.fromisoformat(d["date"]) for d in raw_days]
    start_date = dates[0]
    weekly_cap = float(schedule_data.get("legal_weekly_cap") or legal_weekly_hours_for_date(start_date))
    max_daily_min = 504 if weekly_cap == 42.0 else 480
    max_daily_units = int(round(max_daily_min * 7))

    issues: list[dict] = []
    rebuilt_days: list[dict] = []
    active_counts_by_day: list[dict[str, int]] = []
    lunch_alerts = 0
    uncovered_12x36_break_by_shift: dict[str, int] = {}

    has_12x36 = (
        any(sc.regime == "12x36" for sc in shift_defs.values() if sc.name in ordered_shift_names)
        or any(r["work_regime"] == "12x36" for r in roster if r["active"])
        or bool(schedule_data.get("has_12x36", False))
    )
    has_5x2 = (
        any(sc.regime == "5x2" for sc in shift_defs.values() if sc.name in ordered_shift_names)
        or any(r["work_regime"] == "5x2" for r in roster if r["active"])
    )

    for s_name in ordered_shift_names:
        sc = shift_defs.get(s_name)
        if sc and sc.regime == "12x36":
            span = sc.end_min - sc.start_min
            if span > max_12x36_min:
                issues.append({
                    "severity": "error",
                    "code": "SHIFT_12X36_EXCEEDS_12H",
                    "date": None,
                    "date_br": None,
                    "employee_id": None,
                    "employee_name": None,
                    "shift": s_name,
                    "message": (
                        f"Turno 12x36 '{s_name}' possui {span/60:.2f}h de relógio, acima do limite de "
                        f"{max_12x36_min/60:.2f}h (máx. legal 12h — Art. 59-A CLT)."
                    ),
                })

    if has_12x36 and regime_12x36_basis not in VALID_12X36_LEGAL_BASES:
        issues.append({
            "severity": "warning",
            "code": "BASIS_12X36_UNCONFIRMED",
            "date": None,
            "date_br": None,
            "employee_id": None,
            "employee_name": None,
            "shift": None,
            "message": "Escala com regime 12x36 sem declaração do instrumento jurídico (Acordo Individual Escrito, CCT ou ACT — Art. 59-A CLT).",
        })

    for d_idx, orig_day in enumerate(raw_days):
        iso = orig_day["date"]
        dt_br = orig_day.get("date_br") or dates[d_idx].strftime("%d/%m/%Y")
        is_closed = bool(orig_day.get("is_closed", False))
        base_assign = dict(orig_day.get("assignments") or {})
        if iso in override_by_date:
            for eid, val in override_by_date[iso].items():
                base_assign[eid] = str(val).strip() if val is not None else (CLOSED_DAY_LABEL if is_closed else "FOLGA")

        shift_counts = {name: 0 for name in ordered_shift_names}
        active_shift_counts = {name: 0 for name in ordered_shift_names}

        for r in roster:
            eid = r["id"]
            val = base_assign.get(eid, CLOSED_DAY_LABEL if is_closed else "FOLGA")
            base_assign[eid] = val
            if val in non_work_set:
                continue
            if is_closed and r["active"]:
                issues.append({
                    "severity": "error",
                    "code": "CLOSED_DAY_WORK",
                    "date": iso,
                    "date_br": dt_br,
                    "employee_id": eid,
                    "employee_name": r["name"],
                    "shift": val,
                    "message": f"{r['name']} está escalado(a) em '{val}' em {dt_br}, mas o posto está fechado nesta data.",
                })
            if val not in shift_defs:
                issues.append({
                    "severity": "error",
                    "code": "UNKNOWN_SHIFT",
                    "date": iso,
                    "date_br": dt_br,
                    "employee_id": eid,
                    "employee_name": r["name"],
                    "shift": val,
                    "message": f"{r['name']} em {dt_br} está alocado no turno inexistente '{val}'.",
                })
                continue
            if val not in shift_counts:
                shift_counts[val] = 0
                active_shift_counts[val] = 0
            shift_counts[val] += 1
            if r["active"]:
                active_shift_counts[val] += 1
                if shift_defs[val].regime != r["work_regime"]:
                    issues.append({
                        "severity": "error",
                        "code": "REGIME_MISMATCH",
                        "date": iso,
                        "date_br": dt_br,
                        "employee_id": eid,
                        "employee_name": r["name"],
                        "shift": val,
                        "message": (
                            f"{r['name']} está no regime {r['work_regime']}, mas foi alocado(a) no turno "
                            f"'{val}' ({shift_defs[val].regime}) em {dt_br} — cruzamento de regime vedado pela CLT."
                        ),
                    })
                if shift_defs[val].role_tag and not is_role_eligible_for_tag(
                    r.get("primary_role", ""), r.get("allowed_roles") or [], shift_defs[val].role_tag
                ):
                    emp_roles_desc = _format_employee_roles(r.get("primary_role", ""), r.get("allowed_roles") or [])
                    issues.append({
                        "severity": "error",
                        "code": "ROLE_MISMATCH",
                        "date": iso,
                        "date_br": dt_br,
                        "employee_id": eid,
                        "employee_name": r["name"],
                        "shift": val,
                        "message": (
                            f"{r['name']} ({emp_roles_desc}) não está habilitado(a) para o cargo "
                            f"'{shift_defs[val].role_tag}' exigido pelo turno '{val}' em {dt_br}."
                        ),
                    })
                if r["raw_fixed_shift"] and val != r["raw_fixed_shift"]:
                    issues.append({
                        "severity": "warning",
                        "code": "FIXED_SHIFT_VIOLATION",
                        "date": iso,
                        "date_br": dt_br,
                        "employee_id": eid,
                        "employee_name": r["name"],
                        "shift": val,
                        "message": f"{r['name']} tem turno fixo '{r['raw_fixed_shift']}', mas está alocado em '{val}' no dia {dt_br}.",
                    })

            # Check conflict with registered absences on active employees
            if r["active"] and r["absences"]:
                for ab in r["absences"]:
                    a_start = ab.get("start")
                    a_end = ab.get("end") or a_start
                    if a_start and a_start <= iso <= a_end:
                        ab_label = ABSENCE_LABELS.get(ab.get("type", "folga"), "AUSÊNCIA")
                        issues.append({
                            "severity": "warning",
                            "code": "ABSENCE_CONFLICT",
                            "date": iso,
                            "date_br": dt_br,
                            "employee_id": eid,
                            "employee_name": r["name"],
                            "shift": val,
                            "message": f"{r['name']} está escalado em '{val}' no dia {dt_br}, mas possui registro de {ab_label} nesse dia.",
                        })
                        break

        # Check min_staff per shift (dispensado quando posto está fechado na data)
        wd_idx = dates[d_idx].weekday()
        if not is_closed:
            for s_name in ordered_shift_names:
                sc = shift_defs.get(s_name)
                if not sc:
                    continue
                min_req = sc.min_staff_for_weekday(wd_idx)
                act_cnt = active_shift_counts.get(s_name, 0)
                tot_cnt = shift_counts.get(s_name, 0)
                if act_cnt < min_req:
                    extra = f" ({tot_cnt - act_cnt} vaga(s) ocupada(s) por frentista excluído)" if tot_cnt > act_cnt else ""
                    issues.append({
                        "severity": "error",
                        "code": "MIN_STAFF",
                        "date": iso,
                        "date_br": dt_br,
                        "employee_id": None,
                        "employee_name": None,
                        "shift": s_name,
                        "message": f"Turno '{s_name}' em {dt_br} tem {act_cnt} frentista(s) ativo(s) — abaixo do mínimo exigido ({min_req}){extra}.",
                    })
                if sc.regime == "12x36" and sc.intrajornada_mode == "granted" and sc.break_minutes > 0 and act_cnt == 1:
                    uncovered_12x36_break_by_shift[s_name] = uncovered_12x36_break_by_shift.get(s_name, 0) + 1

        tight = [] if is_closed else [
            s_name for s_name in ordered_shift_names
            if s_name in shift_defs and active_shift_counts.get(s_name, 0) > 0 and (
                (shift_defs[s_name].regime == "5x2" and shift_defs[s_name].break_minutes > 0 and active_shift_counts.get(s_name, 0) < 3)
                or (shift_defs[s_name].regime == "12x36" and shift_defs[s_name].intrajornada_mode == "granted" and shift_defs[s_name].break_minutes > 0 and active_shift_counts.get(s_name, 0) < 2)
            )
        ]
        if tight:
            lunch_alerts += 1

        active_counts_by_day.append(active_shift_counts)
        rebuilt_days.append({
            **orig_day,
            "is_closed": is_closed,
            "assignments": base_assign,
            "shift_counts": shift_counts,
            "tight_lunch_shifts": tight,
        })

    for s_name, cnt_days in uncovered_12x36_break_by_shift.items():
        issues.append({
            "severity": "warning",
            "code": "INTRABREAK_12X36_UNCOVERED",
            "date": None,
            "date_br": None,
            "employee_id": None,
            "employee_name": None,
            "shift": s_name,
            "message": (
                f"Turno 12x36 '{s_name}' com intervalo concedido opera com apenas 1 frentista em {cnt_days} dia(s) "
                "— garanta rendição externa para o intervalo ou configure o turno como 'Indenizado' (+50%, Art. 59-A CLT)."
            ),
        })

    # Per-employee legal and consistency checks
    weeks: dict[tuple[int, int], list[int]] = {}
    for d_idx, dt in enumerate(dates):
        iso_cal = dt.isocalendar()
        weeks.setdefault((iso_cal.year, iso_cal.week), []).append(d_idx)

    sundays = [d_idx for d_idx, dt in enumerate(dates) if dt.weekday() == 6]
    co_snap = schedule_data.get("carryover_snapshot")
    co_by_emp = (
        co_snap.get("by_employee")
        if isinstance(co_snap, dict) and isinstance(co_snap.get("by_employee"), dict)
        else None
    )
    shift_list_all = list(shift_defs.values())
    shift_idx_all = {s.name: idx for idx, s in enumerate(shift_list_all)}

    missing_employees: list[dict] = []
    emp_summary: list[dict] = []
    shift_switches_total = 0

    for r in roster:
        eid = r["id"]
        is_12x36 = r["work_regime"] == "12x36"
        emp_co = co_by_emp.get(eid) if (co_by_emp is not None and isinstance(co_by_emp.get(eid), dict)) else None
        total_days = sundays_w = holidays_w = night_min = switches = abs_days = 0
        night_prorog_min = 0.0
        night_ficta_min = 0.0
        indemnified_min = 0.0
        consec = max(0, int(emp_co.get("prev_consecutive_days") or 0)) if (emp_co and not is_12x36) else 0
        max_consec = 0
        last_shift = None
        consec_flagged_streak = False
        worked_shifts_set: set[str] = set()
        last_worked_iso = ""

        # Build registered ferias/atestado map for this employee
        emp_obj = current_emp_by_id.get(eid)
        emp_mandatory_absences: dict[str, str] = {}
        if emp_obj:
            for ab in emp_obj.absences:
                ab_t = ab.get("type", "")
                if ab_t in ("ferias", "atestado"):
                    try:
                        s_dt = date.fromisoformat(ab["start"])
                        e_dt = date.fromisoformat(ab.get("end", ab["start"]))
                        cur = s_dt
                        while cur <= e_dt:
                            emp_mandatory_absences[cur.isoformat()] = ab_t
                            cur += timedelta(days=1)
                    except Exception:
                        pass

        for d_idx in range(num_days):
            val = rebuilt_days[d_idx]["assignments"].get(eid, "FOLGA")
            iso = rebuilt_days[d_idx]["date"]
            dt_br = rebuilt_days[d_idx]["date_br"]
            if val not in non_work_set and iso in emp_mandatory_absences:
                ab_lbl = ABSENCE_LABELS[emp_mandatory_absences[iso]]
                issues.append({
                    "severity": "error",
                    "code": "ABSENCE_CONFLICT",
                    "date": iso,
                    "date_br": dt_br,
                    "employee_id": eid,
                    "employee_name": r["name"],
                    "shift": val,
                    "message": f"{r['name']} está escalado no turno '{val}' em {dt_br}, mas possui {ab_lbl} registrado(a) nesta data (vedado pela CLT).",
                })
            if val in ABSENCE_LABELS.values():
                abs_days += 1
            if val not in non_work_set:
                worked_shifts_set.add(val)
                last_worked_iso = iso
                if last_shift is not None and val != last_shift:
                    switches += 1
                last_shift = val
                total_days += 1
                consec += 1
                max_consec = max(max_consec, consec)
                if not is_12x36 and consec > 6 and not consec_flagged_streak and r["active"]:
                    consec_flagged_streak = True
                    issues.append({
                        "severity": "error",
                        "code": "MAX_CONSECUTIVE",
                        "date": iso,
                        "date_br": dt_br,
                        "employee_id": eid,
                        "employee_name": r["name"],
                        "shift": val,
                        "message": f"{r['name']} atingiu {consec} dias seguidos trabalhados em {dt_br} (máximo legal: 6 dias — OJ 410 TST).",
                    })
                if dates[d_idx].weekday() == 6:
                    sundays_w += 1
                if rebuilt_days[d_idx].get("is_holiday"):
                    holidays_w += 1
                if val in shift_metrics_map:
                    m = shift_metrics_map[val]
                    night_min += m["night_min"]
                    night_prorog_min += m["night_prorogation_min"]
                    night_ficta_min += m["night_ficta_extra_min"]
                    indemnified_min += m["indemnified_break_min"]
            else:
                consec = 0
                consec_flagged_streak = False

        shift_switches_total += switches

        # OJ 360 TST check per employee (exclusivo 5x2: revezamento com turno noturno >6h sem CCT)
        if not is_12x36 and r["active"] and len(worked_shifts_set) >= 2 and not schedule_data.get("allow_8h_revezamento_cct", False):
            has_night_used = any(
                val in shift_metrics_map and shift_metrics_map[val]["night_min"] > 0 for val in worked_shifts_set
            )
            has_over_6h_used = any(
                val in shift_metrics_map and shift_metrics_map[val]["computed_min"] > 360 + 0.01 for val in worked_shifts_set
            )
            if has_night_used and has_over_6h_used:
                issues.append({
                    "severity": "warning",
                    "code": "OJ360_REVEZAMENTO",
                    "date": None,
                    "date_br": None,
                    "employee_id": eid,
                    "employee_name": r["name"],
                    "shift": None,
                    "message": f"{r['name']} alternou entre múltiplos turnos incluindo horário noturno acima de 6h ({', '.join(sorted(worked_shifts_set))}) — OJ 360 TST exige autorização em CCT/ACT.",
                })

        effective_from = str(schedule_data.get("effective_from") or "")
        if not r["active"] and total_days > 0 and effective_from and last_worked_iso < effective_from:
            issues.append({
                "severity": "warning",
                "code": "EMPLOYEE_OFFBOARDED",
                "date": None,
                "date_br": None,
                "employee_id": eid,
                "employee_name": r["name"],
                "shift": None,
                "message": f"'{r['name']}' não está mais no cadastro; {total_days} dia(s) trabalhado(s) antes de {date.fromisoformat(effective_from).strftime('%d/%m/%Y')} preservados para a folha.",
            })
        elif not r["active"] and total_days > 0:
            missing_employees.append({
                "id": eid,
                "name": r["name"],
                "days_worked": total_days,
            })
            issues.append({
                "severity": "error",
                "code": "MISSING_EMPLOYEE",
                "date": None,
                "date_br": None,
                "employee_id": eid,
                "employee_name": r["name"],
                "shift": None,
                "message": f"Frentista '{r['name']}' foi excluído do cadastro do posto, mas ainda está escalado em {total_days} dia(s) nesta escala.",
            })

        if r["active"] and is_12x36:
            # 12x36: fronteira inicial com carryover_snapshot (quando presente)
            if emp_co is not None and num_days > 0:
                co_consec_12 = max(0, int(emp_co.get("prev_consecutive_days") or 0))
                co_prev_end_raw = emp_co.get("prev_last_shift_end_offset_min")
                co_emp_tmp = EmployeeConfig(
                    id=eid,
                    name=r["name"],
                    gender=r["gender"],
                    fixed_shift=r["fixed_shift"] if r["fixed_shift"] != "Variável" else None,
                    prev_consecutive_days=co_consec_12,
                    work_regime="12x36",
                    prev_last_shift_end_offset_min=int(co_prev_end_raw) if co_prev_end_raw is not None else None,
                )
                co_prev_end_12 = resolve_12x36_prev_end_offset(co_emp_tmp, shift_list_all, shift_idx_all)
                v0 = rebuilt_days[0]["assignments"].get(eid, "FOLGA")
                d0_consec_err = False
                if co_consec_12 >= 1 and v0 not in non_work_set:
                    d0_consec_err = True
                    issues.append({
                        "severity": "error",
                        "code": "CONSECUTIVE_12X36",
                        "date": rebuilt_days[0]["date"],
                        "date_br": rebuilt_days[0]["date_br"],
                        "employee_id": eid,
                        "employee_name": r["name"],
                        "shift": v0,
                        "message": (
                            f"{r['name']} (12x36) trabalhou no último dia da escala anterior e foi escalado(a) em "
                            f"{rebuilt_days[0]['date_br']} ('{v0}') — viola 36h ininterruptas (Art. 59-A CLT)."
                        ),
                    })
                if co_prev_end_12 is not None:
                    for d_bound in range(min(2, num_days)):
                        if d_bound == 0 and d0_consec_err:
                            continue
                        vb = rebuilt_days[d_bound]["assignments"].get(eid, "FOLGA")
                        if vb in shift_defs:
                            rest_bound = (1440 * d_bound + shift_defs[vb].start_min) - co_prev_end_12
                            if rest_bound < REST_12X36_MIN:
                                issues.append({
                                    "severity": "error",
                                    "code": "REST_36H_VIOLATION",
                                    "date": rebuilt_days[d_bound]["date"],
                                    "date_br": rebuilt_days[d_bound]["date_br"],
                                    "employee_id": eid,
                                    "employee_name": r["name"],
                                    "shift": vb,
                                    "message": (
                                        f"{r['name']} (12x36) tem apenas {round(rest_bound / 60, 1)}h de descanso desde o "
                                        f"último plantão anterior até {rebuilt_days[d_bound]['date_br']} ('{vb}') "
                                        "— mínimo legal: 36h ininterruptas (Art. 59-A CLT)."
                                    ),
                                })

            # 12x36: nunca 2 dias seguidos + descanso >= 36h ininterruptas
            for d_idx in range(num_days - 1):
                v1 = rebuilt_days[d_idx]["assignments"].get(eid, "FOLGA")
                v2 = rebuilt_days[d_idx + 1]["assignments"].get(eid, "FOLGA")
                if v1 not in non_work_set and v2 not in non_work_set:
                    issues.append({
                        "severity": "error",
                        "code": "CONSECUTIVE_12X36",
                        "date": rebuilt_days[d_idx + 1]["date"],
                        "date_br": rebuilt_days[d_idx + 1]["date_br"],
                        "employee_id": eid,
                        "employee_name": r["name"],
                        "shift": v2,
                        "message": (
                            f"{r['name']} (12x36) trabalha dois dias seguidos em {rebuilt_days[d_idx]['date_br']} ('{v1}') "
                            f"e {rebuilt_days[d_idx + 1]['date_br']} ('{v2}') — viola 36h ininterruptas (Art. 59-A CLT)."
                        ),
                    })

            for d_idx in range(num_days - 2):
                v1 = rebuilt_days[d_idx]["assignments"].get(eid, "FOLGA")
                vmid = rebuilt_days[d_idx + 1]["assignments"].get(eid, "FOLGA")
                v2 = rebuilt_days[d_idx + 2]["assignments"].get(eid, "FOLGA")
                if v1 in shift_defs and vmid in non_work_set and v2 in shift_defs:
                    s1, s2 = shift_defs[v1], shift_defs[v2]
                    rest_36 = (2880 + s2.start_min) - s1.end_min
                    if rest_36 < REST_12X36_MIN:
                        issues.append({
                            "severity": "error",
                            "code": "REST_36H_VIOLATION",
                            "date": rebuilt_days[d_idx + 2]["date"],
                            "date_br": rebuilt_days[d_idx + 2]["date_br"],
                            "employee_id": eid,
                            "employee_name": r["name"],
                            "shift": v2,
                            "message": (
                                f"{r['name']} (12x36) tem apenas {round(rest_36 / 60, 1)}h de descanso entre "
                                f"{rebuilt_days[d_idx]['date_br']} ('{v1}') e {rebuilt_days[d_idx + 2]['date_br']} ('{v2}') "
                                "— mínimo legal: 36h ininterruptas (Art. 59-A CLT)."
                            ),
                        })

            # Domingos na 12x36: Mulheres 1x1 rígido (Art. 386 CLT); Homens aviso se quebrar paridade
            sun_streak = max(0, int(emp_co.get("prev_sundays_streak") or 0)) if (emp_co and r["gender"] == "F") else 0
            for d_idx in sundays:
                val = rebuilt_days[d_idx]["assignments"].get(eid, "FOLGA")
                if val not in non_work_set:
                    sun_streak += 1
                    if sun_streak > 1:
                        if r["gender"] == "F":
                            issues.append({
                                "severity": "error",
                                "code": "SUNDAY_STREAK",
                                "date": rebuilt_days[d_idx]["date"],
                                "date_br": rebuilt_days[d_idx]["date_br"],
                                "employee_id": eid,
                                "employee_name": r["name"],
                                "shift": val,
                                "message": f"{r['name']} (F • 12x36) trabalha {sun_streak} domingos seguidos em {rebuilt_days[d_idx]['date_br']} — viola folga dominical 1x1 (Art. 386 CLT).",
                            })
                        else:
                            issues.append({
                                "severity": "warning",
                                "code": "SUNDAY_STREAK_12X36",
                                "date": rebuilt_days[d_idx]["date"],
                                "date_br": rebuilt_days[d_idx]["date_br"],
                                "employee_id": eid,
                                "employee_name": r["name"],
                                "shift": val,
                                "message": f"{r['name']} (M • 12x36) trabalha {sun_streak} domingos seguidos em {rebuilt_days[d_idx]['date_br']} (quebra de paridade na alternância).",
                            })
                else:
                    sun_streak = 0

        elif r["active"]:
            # 5x2: Sunday streak check (inclui carryover_snapshot quando presente)
            max_sun_streak = 1 if r["gender"] == "F" else 2
            sun_streak = max(0, int(emp_co.get("prev_sundays_streak") or 0)) if emp_co else 0
            for d_idx in sundays:
                val = rebuilt_days[d_idx]["assignments"].get(eid, "FOLGA")
                if val not in non_work_set:
                    sun_streak += 1
                    if sun_streak > max_sun_streak:
                        rule_desc = "1x1 feminino (Art. 386 CLT)" if r["gender"] == "F" else "2x1 masculino"
                        issues.append({
                            "severity": "error",
                            "code": "SUNDAY_STREAK",
                            "date": rebuilt_days[d_idx]["date"],
                            "date_br": rebuilt_days[d_idx]["date_br"],
                            "employee_id": eid,
                            "employee_name": r["name"],
                            "shift": val,
                            "message": f"{r['name']} ({r['gender']}) trabalha {sun_streak} domingos seguidos em {rebuilt_days[d_idx]['date_br']} — viola rodízio {rule_desc}.",
                        })
                else:
                    sun_streak = 0

            # 5x2: Fronteira inicial de interjornada 11h, janela 24h e Súmula 110 (35h/59h) com carryover_snapshot
            if emp_co is not None and emp_co.get("prev_last_shift_end_offset_min") is not None and num_days > 0:
                co_emp_5 = EmployeeConfig(
                    id=eid,
                    name=r["name"],
                    gender=r["gender"],
                    fixed_shift=r["fixed_shift"] if r["fixed_shift"] != "Variável" else None,
                    prev_consecutive_days=max(0, int(emp_co.get("prev_consecutive_days") or 0)),
                    work_regime="5x2",
                    prev_last_shift_end_offset_min=int(emp_co["prev_last_shift_end_offset_min"]),
                )
                days_ago_5, prev_end_5, prev_s_idx_5 = resolve_5x2_prev_boundary(co_emp_5, shift_list_all, shift_idx_all)
                if days_ago_5 is not None and prev_end_5 is not None:
                    first_d = next(
                        (d_b for d_b in range(min(3, num_days)) if rebuilt_days[d_b]["assignments"].get(eid, "FOLGA") in shift_defs),
                        None,
                    )
                    if first_d is not None:
                        off_between = (days_ago_5 - 1) + first_d
                        v_first = rebuilt_days[first_d]["assignments"].get(eid, "FOLGA")
                        s2 = shift_defs[v_first]
                        rest_bound = (1440 * first_d + s2.start_min) - prev_end_5
                        if off_between == 0:
                            if rest_bound < 660:
                                issues.append({
                                    "severity": "error",
                                    "code": "INTERJORNADA_11H",
                                    "date": rebuilt_days[first_d]["date"],
                                    "date_br": rebuilt_days[first_d]["date_br"],
                                    "employee_id": eid,
                                    "employee_name": r["name"],
                                    "shift": v_first,
                                    "message": f"{r['name']} tem apenas {round(rest_bound / 60, 1)}h de descanso desde o último turno anterior até '{v_first}' ({rebuilt_days[first_d]['date_br']}) — mínimo 11h (Art. 66 CLT).",
                                })
                            elif prev_s_idx_5 is not None:
                                s1 = shift_list_all[prev_s_idx_5]
                                if s1.name != s2.name and s1.name in shift_metrics_map and v_first in shift_metrics_map:
                                    m2 = shift_metrics_map[v_first]
                                    overlap_u = overlap_units_in_24h(s1.start_min, s2.start_min, s2.end_min, m2["b_start"], m2["b_end"])
                                    if overlap_u > 0 and shift_metrics_map[s1.name]["units"] + overlap_u > max_daily_units:
                                        issues.append({
                                            "severity": "warning",
                                            "code": "WINDOW_24H",
                                            "date": rebuilt_days[first_d]["date"],
                                            "date_br": rebuilt_days[first_d]["date_br"],
                                            "employee_id": eid,
                                            "employee_name": r["name"],
                                            "shift": v_first,
                                            "message": f"{r['name']} troca de '{s1.name}' (escala anterior) para '{v_first}' em {rebuilt_days[first_d]['date_br']} excedendo o limite diário em janela móvel de 24h (risco de hora extra).",
                                        })
                        elif off_between == 1 and rest_bound < 2100:
                            issues.append({
                                "severity": "error",
                                "code": "SUMULA_110",
                                "date": rebuilt_days[first_d]["date"],
                                "date_br": rebuilt_days[first_d]["date_br"],
                                "employee_id": eid,
                                "employee_name": r["name"],
                                "shift": v_first,
                                "message": f"{r['name']} tem apenas {round(rest_bound / 60, 1)}h de descanso no DSR desde o último turno anterior até {rebuilt_days[first_d]['date_br']} ('{v_first}') — mínimo 35h (Súmula 110 TST).",
                            })
                        elif off_between == 2 and rest_bound < 3540:
                            issues.append({
                                "severity": "error",
                                "code": "SUMULA_110",
                                "date": rebuilt_days[first_d]["date"],
                                "date_br": rebuilt_days[first_d]["date_br"],
                                "employee_id": eid,
                                "employee_name": r["name"],
                                "shift": v_first,
                                "message": f"{r['name']} tem apenas {round(rest_bound / 60, 1)}h de descanso após 2 folgas desde o último turno anterior até {rebuilt_days[first_d]['date_br']} ('{v_first}') — mínimo 59h (Súmula 110 TST).",
                            })

            # Interjornada 11h + 24h rolling window on consecutive worked days
            for d_idx in range(num_days - 1):
                v1 = rebuilt_days[d_idx]["assignments"].get(eid, "FOLGA")
                v2 = rebuilt_days[d_idx + 1]["assignments"].get(eid, "FOLGA")
                if v1 in shift_defs and v2 in shift_defs:
                    s1, s2 = shift_defs[v1], shift_defs[v2]
                    rest_min = (1440 + s2.start_min) - s1.end_min
                    if rest_min < 660:
                        issues.append({
                            "severity": "error",
                            "code": "INTERJORNADA_11H",
                            "date": rebuilt_days[d_idx + 1]["date"],
                            "date_br": rebuilt_days[d_idx + 1]["date_br"],
                            "employee_id": eid,
                            "employee_name": r["name"],
                            "shift": v2,
                            "message": f"{r['name']} tem apenas {round(rest_min / 60, 1)}h de descanso entre '{v1}' ({rebuilt_days[d_idx]['date_br']}) e '{v2}' ({rebuilt_days[d_idx + 1]['date_br']}) — mínimo 11h (Art. 66 CLT).",
                        })
                    elif s1.name != s2.name and v1 in shift_metrics_map and v2 in shift_metrics_map:
                        m2 = shift_metrics_map[v2]
                        overlap_u = overlap_units_in_24h(s1.start_min, s2.start_min, s2.end_min, m2["b_start"], m2["b_end"])
                        if overlap_u > 0 and shift_metrics_map[v1]["units"] + overlap_u > max_daily_units:
                            issues.append({
                                "severity": "warning",
                                "code": "WINDOW_24H",
                                "date": rebuilt_days[d_idx + 1]["date"],
                                "date_br": rebuilt_days[d_idx + 1]["date_br"],
                                "employee_id": eid,
                                "employee_name": r["name"],
                                "shift": v2,
                                "message": f"{r['name']} troca de '{v1}' para '{v2}' em {rebuilt_days[d_idx + 1]['date_br']} excedendo o limite diário em janela móvel de 24h (risco de hora extra).",
                            })

            # Súmula 110 TST (35h across 1-day rest)
            for d_idx in range(num_days - 2):
                v1 = rebuilt_days[d_idx]["assignments"].get(eid, "FOLGA")
                vmid = rebuilt_days[d_idx + 1]["assignments"].get(eid, "FOLGA")
                v2 = rebuilt_days[d_idx + 2]["assignments"].get(eid, "FOLGA")
                if v1 in shift_defs and vmid in non_work_set and v2 in shift_defs:
                    s1, s2 = shift_defs[v1], shift_defs[v2]
                    rest_dsr = (2880 + s2.start_min) - s1.end_min
                    if rest_dsr < 2100:
                        issues.append({
                            "severity": "error",
                            "code": "SUMULA_110",
                            "date": rebuilt_days[d_idx + 2]["date"],
                            "date_br": rebuilt_days[d_idx + 2]["date_br"],
                            "employee_id": eid,
                            "employee_name": r["name"],
                            "shift": v2,
                            "message": f"{r['name']} tem apenas {round(rest_dsr / 60, 1)}h de descanso no DSR entre {rebuilt_days[d_idx]['date_br']} ('{v1}') e {rebuilt_days[d_idx + 2]['date_br']} ('{v2}') — mínimo 35h (Súmula 110 TST).",
                        })

        # Weekly hours & 5x2 weekly cap (exclusivo 5x2; na 12x36 calcula apenas max_week_h relógio para resumo)
        max_week_h = 0.0
        for _, week_days in weeks.items():
            w_worked = 0
            w_units = 0
            w_span_min = 0
            w_ferias = 0
            w_atestado = 0
            for d_idx in week_days:
                val = rebuilt_days[d_idx]["assignments"].get(eid, "FOLGA")
                if val == ABSENCE_LABELS["ferias"]:
                    w_ferias += 1
                elif val == ABSENCE_LABELS["atestado"]:
                    w_atestado += 1
                if val not in non_work_set:
                    w_worked += 1
                    if val in shift_metrics_map:
                        w_units += shift_metrics_map[val]["units"]
                        w_span_min += shift_metrics_map[val]["span_min"]
            if is_12x36:
                max_week_h = max(max_week_h, round(w_span_min / 60.0, 2))
                continue

            w_abated = w_ferias + w_atestado
            w_hours = round(w_units / (60 * 7), 2)
            max_week_h = max(max_week_h, w_hours)
            if r["active"]:
                w_start_br = rebuilt_days[week_days[0]]["date_br"]
                w_end_br = rebuilt_days[week_days[-1]]["date_br"]
                is_first_partial = week_days[0] == 0 and len(week_days) < 7
                prev_w_days = max(0, int(emp_co.get("prev_iso_week_days_worked") or 0)) if (emp_co and is_first_partial) else 0
                prev_w_units = max(0, int(emp_co.get("prev_iso_week_units_worked") or 0)) if (emp_co and is_first_partial) else 0
                eff_w_worked = w_worked + prev_w_days
                eff_w_hours = round((w_units + prev_w_units) / (60 * 7), 2) if prev_w_units > 0 else w_hours
                if len(week_days) == 7 or (is_first_partial and prev_w_days > 0):
                    max_allowed_days = max(0, 5 - w_abated)
                    if len(week_days) == 7 and w_abated > 0 and w_worked > 0 and (w_worked + w_abated) >= 7:
                        issues.append({
                            "severity": "error",
                            "code": "NO_WEEKLY_DSR",
                            "date": rebuilt_days[week_days[0]]["date"],
                            "date_br": w_start_br,
                            "employee_id": eid,
                            "employee_name": r["name"],
                            "shift": None,
                            "message": f"{r['name']} fica sem nenhum dia de folga/DSR na semana de {w_start_br} a {w_end_br} ({w_worked} trabalhado(s) + {w_abated} férias/atestado — Art. 67 CLT / Lei 605/49).",
                        })
                    elif eff_w_worked > max_allowed_days:
                        prev_note = f" (+ {prev_w_days} dia(s) da escala anterior na mesma semana)" if prev_w_days > 0 else ""
                        if w_abated > 0:
                            issues.append({
                                "severity": "error" if w_ferias > 0 else "warning",
                                "code": "WEEKLY_5X2_ABATED",
                                "date": rebuilt_days[week_days[0]]["date"],
                                "date_br": w_start_br,
                                "employee_id": eid,
                                "employee_name": r["name"],
                                "shift": None,
                                "message": f"{r['name']} trabalha {eff_w_worked} dia(s){prev_note} com {w_abated} dia(s) de férias/atestado na semana de {w_start_br} a {w_end_br} — acima do limite abatido ({max_allowed_days} dia(s) no regime 5x2).",
                            })
                        else:
                            issues.append({
                                "severity": "error",
                                "code": "WEEKLY_5X2",
                                "date": rebuilt_days[week_days[0]]["date"],
                                "date_br": w_start_br,
                                "employee_id": eid,
                                "employee_name": r["name"],
                                "shift": None,
                                "message": f"{r['name']} trabalha {eff_w_worked} dias{prev_note} na semana de {w_start_br} a {w_end_br} — excede a escala 5x2 (máx. 5 dias).",
                            })
                eff_weekly_cap = round(weekly_cap * max(0, 5 - w_abated) / 5.0, 2) if ((len(week_days) == 7 or is_first_partial) and w_abated > 0) else weekly_cap
                if eff_w_hours > eff_weekly_cap + 0.05:
                    cap_note = f"{eff_weekly_cap}h/sem abatido por férias/atestado" if w_abated > 0 else f"{weekly_cap}h/sem"
                    prev_h_note = " (somando horas anteriores na mesma semana)" if prev_w_units > 0 else ""
                    issues.append({
                        "severity": "error" if (w_abated == 0 or w_ferias > 0 or (w_worked + w_abated) >= 7) else "warning",
                        "code": "WEEKLY_HOURS_CAP",
                        "date": rebuilt_days[week_days[0]]["date"],
                        "date_br": w_start_br,
                        "employee_id": eid,
                        "employee_name": r["name"],
                        "shift": None,
                        "message": f"{r['name']} soma {eff_w_hours}h{prev_h_note} na semana de {w_start_br} a {w_end_br} — acima do teto EC 141 ({cap_note}).",
                    })

        if is_12x36 and not pay_hol_100_12x36:
            hol_100 = 0
            hol_comp = holidays_w
        else:
            hol_100 = holidays_w
            hol_comp = 0

        vacation_days = sum(1 for d_idx in range(num_days) if rebuilt_days[d_idx]["assignments"].get(eid) == "FÉRIAS")
        medical_leave_days = sum(1 for d_idx in range(num_days) if rebuilt_days[d_idx]["assignments"].get(eid) == "ATESTADO")
        requested_off_days = sum(1 for d_idx in range(num_days) if rebuilt_days[d_idx]["assignments"].get(eid) == "FOLGA SOLIC.")
        emp_summary.append({
            "id": eid,
            "registration_code": r.get("registration_code", ""),
            "cpf": r.get("cpf", ""),
            "name": r["name"],
            "gender": r["gender"],
            "work_regime": r["work_regime"],
            "fixed_shift": r["fixed_shift"],
            "primary_role": r.get("primary_role", ""),
            "allowed_roles": list(r.get("allowed_roles") or []),
            "active": r["active"],
            "days_worked": total_days,
            "days_off": num_days - total_days - abs_days,
            "absence_days": abs_days,
            "vacation_days": vacation_days,
            "medical_leave_days": medical_leave_days,
            "requested_off_days": requested_off_days,
            "sundays_worked": sundays_w,
            "holidays_worked": holidays_w,
            "holidays_worked_100": hol_100,
            "holidays_worked_compensated": hol_comp,
            "max_consecutive_days": max_consec,
            "max_weekly_hours": max_week_h,
            "night_hours": round(night_min / 60.0, 2),
            "night_prorogation_hours": round(night_prorog_min / 60.0, 2),
            "night_ficta_extra_hours": round(night_ficta_min / 60.0, 2),
            "indemnified_break_hours": round(indemnified_min / 60.0, 2),
            "shift_switches": switches,
        })

    error_count = sum(1 for i in issues if i["severity"] == "error")
    warning_count = sum(1 for i in issues if i["severity"] == "warning")
    status = "error" if error_count > 0 else ("warning" if warning_count > 0 else "ok")

    legal_report = _build_legal_report(
        rebuilt_days=rebuilt_days,
        emp_summary=emp_summary,
        shift_defs=shift_defs,
        issues=issues,
        weekly_cap=weekly_cap,
        lunch_alerts=lunch_alerts,
        schedule_data=schedule_data,
        has_5x2=has_5x2,
        has_12x36=has_12x36,
        regime_12x36_basis=regime_12x36_basis,
        max_12x36_min=max_12x36_min,
        pay_hol_100_12x36=pay_hol_100_12x36,
    )

    payroll_by_competence = _build_payroll_by_competence(
        rebuilt_days=rebuilt_days,
        dates=dates,
        roster=roster,
        emp_summary=emp_summary,
        shift_metrics_map=shift_metrics_map,
        non_work_set=non_work_set,
        issues=issues,
        pay_hol_100_12x36=pay_hol_100_12x36,
    )

    coverage_summary = _compute_coverage_report(
        days_list=rebuilt_days,
        dates=dates,
        ordered_shift_names=ordered_shift_names,
        shift_defs=shift_defs,
        active_counts_by_day=active_counts_by_day,
    )

    return {
        **schedule_data,
        "has_12x36": has_12x36,
        "regime_12x36_legal_basis": regime_12x36_basis if has_12x36 else "",
        "max_12x36_shift_minutes": max_12x36_min,
        "pay_holidays_100_in_12x36_cct": pay_hol_100_12x36,
        "apply_reduced_hour_on_prorogation": apply_reduced_prorog,
        "lunch_alert_days": lunch_alerts,
        "shift_switches_total": shift_switches_total,
        "coverage_summary": coverage_summary,
        "days": rebuilt_days,
        "employee_summary": emp_summary,
        "payroll_by_competence": payroll_by_competence,
        "competences": [c["competence"] for c in payroll_by_competence],
        "legal_report": legal_report,
        "consistency": {
            "status": status,
            "error_count": error_count,
            "warning_count": warning_count,
            "missing_employees": missing_employees,
            "issues": issues,
        },
    }


def _build_legal_report(
    rebuilt_days: list[dict],
    emp_summary: list[dict],
    shift_defs: dict[str, ShiftConfig],
    issues: list[dict],
    weekly_cap: float,
    lunch_alerts: int,
    schedule_data: dict,
    has_5x2: bool = True,
    has_12x36: bool = False,
    regime_12x36_basis: str = "",
    max_12x36_min: int = DEFAULT_MAX_12X36_SHIFT_MIN,
    pay_hol_100_12x36: bool = False,
) -> dict:
    """Constrói o Laudo Técnico-Trabalhista estruturado com regras CLT 5x2 e 12x36 avaliadas na escala."""

    def _rule_status(codes: set[str]) -> tuple[str, list[str]]:
        matched = [i for i in issues if i.get("code") in codes]
        if any(i.get("severity") == "error" for i in matched):
            return "error", [i["message"] for i in matched[:8]]
        if matched:
            return "warning", [i["message"] for i in matched[:8]]
        return "ok", []

    active_emps = [e for e in emp_summary if e.get("active", True)]
    emps_5x2 = [e for e in active_emps if e.get("work_regime", "5x2") == "5x2"]
    emps_12x36 = [e for e in active_emps if e.get("work_regime", "5x2") == "12x36"]
    men_cnt = sum(1 for e in active_emps if e.get("gender") == "M")
    women_cnt = sum(1 for e in active_emps if e.get("gender") == "F")
    max_week_obs_5x2 = max((float(e.get("max_weekly_hours") or 0.0) for e in emps_5x2), default=0.0)
    max_consec_obs_5x2 = max((int(e.get("max_consecutive_days") or 0) for e in emps_5x2), default=0)
    total_night_h = round(sum(float(e.get("night_hours") or 0.0) for e in active_emps), 2)
    total_prorog_h = round(sum(float(e.get("night_prorogation_hours") or 0.0) for e in active_emps), 2)
    total_ficta_h = round(sum(float(e.get("night_ficta_extra_hours") or 0.0) for e in active_emps), 2)
    total_indem_h = round(sum(float(e.get("indemnified_break_hours") or 0.0) for e in active_emps), 2)
    total_abs_days = sum(int(e.get("absence_days") or 0) for e in active_emps)
    emps_with_abs = sum(1 for e in active_emps if (e.get("absence_days") or 0) > 0)
    holiday_days = [d for d in rebuilt_days if d.get("is_holiday")]
    closed_days = [d for d in rebuilt_days if d.get("is_closed")]
    total_hol_shifts = sum(int(e.get("holidays_worked") or 0) for e in active_emps)
    total_hol_100 = sum(int(e.get("holidays_worked_100") or 0) for e in active_emps)
    total_hol_comp_12 = sum(int(e.get("holidays_worked_compensated") or 0) for e in active_emps)
    min_break = min(
        (s.break_minutes for s in shift_defs.values() if not (s.regime == "12x36" and s.intrajornada_mode == "indemnified")),
        default=0,
    )

    rules: list[dict] = []

    if has_5x2 or not has_12x36:
        st, det = _rule_status({"WEEKLY_5X2", "WEEKLY_HOURS_CAP"})
        rules.append({
            "id": "weekly_5x2_cap",
            "title": "Jornada 5x2 e Teto Semanal Escalonado",
            "legal_basis": "EC nº 141/2026 • Portaria MTE nº 2.041/2026 • Art. 7º XIII CF",
            "status": st,
            "summary": (
                f"Regime 5x2 verificado com teto legal de {weekly_cap:g}h/semana ({len(emps_5x2)} frentista(s)). "
                f"Maior carga semanal observada: {max_week_obs_5x2:g}h."
                if st == "ok"
                else f"Detectada(s) {len(det)} ocorrência(s) de excesso semanal acima do regime 5x2 ou teto de {weekly_cap:g}h/sem."
            ),
            "details": det,
        })

        st, det = _rule_status({"MAX_CONSECUTIVE", "NO_WEEKLY_DSR"})
        rules.append({
            "id": "max_consecutive_dsr",
            "title": "Descanso Semanal Remunerado (DSR) e Limite de 6 Dias Seguidos",
            "legal_basis": "Art. 67 CLT • Lei nº 605/1949 • OJ 410 SDI-1 TST",
            "status": st,
            "summary": (
                f"Nenhuma sequência acima de 6 dias trabalhados e DSR preservado em todas as semanas (5x2). "
                f"Maior sequência observada: {max_consec_obs_5x2} dia(s)."
                if st == "ok"
                else f"Detectada violação ao limite de 6 dias consecutivos ou semana sem DSR ({len(det)} ocorrência(s))."
            ),
            "details": det,
        })
    else:
        rules.append({
            "id": "weekly_5x2_cap",
            "title": "Jornada 5x2 e Teto Semanal Escalonado",
            "legal_basis": "EC nº 141/2026 • Portaria MTE nº 2.041/2026 • Art. 7º XIII CF",
            "status": "na",
            "summary": "Não aplicável — posto configurado exclusivamente em regime 12x36 (Art. 59-A CLT; média 42h/sem em semanas alternadas de 36h/48h).",
            "details": [],
        })
        rules.append({
            "id": "max_consecutive_dsr",
            "title": "Descanso Semanal Remunerado (DSR) e Limite de 6 Dias Seguidos",
            "legal_basis": "Art. 67 CLT • Lei nº 605/1949 • OJ 410 SDI-1 TST",
            "status": "na",
            "summary": "Não aplicável — regime exclusivo 12x36 garante 36h ininterruptas de descanso após cada plantão (Art. 59-A CLT).",
            "details": [],
        })

    st, det = _rule_status({"SUNDAY_STREAK", "SUNDAY_STREAK_12X36"})
    rules.append({
        "id": "sunday_rotation",
        "title": "Rodízio Legal de Domingos por Gênero",
        "legal_basis": "Art. 386 CLT / Portaria MTE 2.041 (Mulheres 1x1) • Lei nº 10.101/2000 (Homens 2x1)",
        "status": st,
        "summary": (
            f"Escala de domingos conforme para {women_cnt} mulher(es) em 1x1 e {men_cnt} homem(ns) (5x2 em 2x1 / 12x36 em alternância)."
            if st == "ok"
            else f"Rodízio de domingos com {len(det)} ocorrência(s) sinalizada(s)."
        ),
        "details": det,
    })

    if has_5x2 or not has_12x36:
        st, det = _rule_status({"INTERJORNADA_11H"})
        rules.append({
            "id": "interjornada_11h",
            "title": "Intervalo Interjornada Mínimo de 11 Horas",
            "legal_basis": "Art. 66 CLT",
            "status": st,
            "summary": (
                "Descanso mínimo de 11h consecutivas entre o término de um turno e o início do seguinte cumprido em 100% dos dias (5x2)."
                if st == "ok"
                else f"Intervalo interjornada abaixo de 11h detectado em {len(det)} transição(ões)."
            ),
            "details": det,
        })

        st, det = _rule_status({"SUMULA_110"})
        rules.append({
            "id": "sumula_110_dsr",
            "title": "Descanso de 35h/59h em Folga Semanal (DSR + Interjornada)",
            "legal_basis": "Súmula nº 110 TST • Portaria MTE nº 2.041/2026 Art. 4º",
            "status": st,
            "summary": (
                "Intervalo mínimo de 35h (1 dia de folga + 11h) e 59h (2 dias + 11h) integralmente preservado (5x2)."
                if st == "ok"
                else f"Descanso inferior a 35h após folga detectado em {len(det)} ocorrência(s)."
            ),
            "details": det,
        })

        st, det = _rule_status({"WINDOW_24H"})
        rules.append({
            "id": "rolling_24h_window",
            "title": "Janela Móvel de 24h (Prevenção de Hora Extra Oculta)",
            "legal_basis": "Art. 58 e Art. 59 CLT",
            "status": st,
            "summary": (
                "Trocas de turno sem sobreposição de jornada acima do teto diário na janela móvel de 24h (5x2)."
                if st == "ok"
                else f"Atenção: {len(det)} troca(s) de turno com risco de hora extra na janela móvel de 24h."
            ),
            "details": det,
        })
    else:
        for r_id, r_title, r_basis in (
            ("interjornada_11h", "Intervalo Interjornada Mínimo de 11 Horas", "Art. 66 CLT"),
            ("sumula_110_dsr", "Descanso de 35h/59h em Folga Semanal (DSR + Interjornada)", "Súmula nº 110 TST • Portaria MTE nº 2.041/2026 Art. 4º"),
            ("rolling_24h_window", "Janela Móvel de 24h (Prevenção de Hora Extra Oculta)", "Art. 58 e Art. 59 CLT"),
        ):
            rules.append({
                "id": r_id,
                "title": r_title,
                "legal_basis": r_basis,
                "status": "na",
                "summary": "Não aplicável — substituído pela regra mais rigorosa de 36h ininterruptas da jornada 12x36 (Art. 59-A CLT).",
                "details": [],
            })

    lunch_status = "ok" if lunch_alerts == 0 else "warning"
    rules.append({
        "id": "intrajornada_break",
        "title": "Intervalo Intrajornada (Refeição) e Cobertura de Almoço",
        "legal_basis": "Art. 71 CLT • Art. 59-A CLT • Art. 611-A III CLT (CCT)",
        "status": lunch_status,
        "summary": (
            f"Intervalo configurado (mín. {min_break} min nos turnos concedidos) com cobertura confortável em todos os dias."
            if lunch_alerts == 0
            else f"Intervalo configurado (mín. {min_break} min). {lunch_alerts} dia(s) possuem turno com cobertura apertada para rendição de intervalo."
        ),
        "details": [],
    })

    st, det = _rule_status({"OJ360_REVEZAMENTO"})
    rules.append({
        "id": "night_and_oj360",
        "title": "Hora Noturna Reduzida (52m30s — 7/8) e Turnos de Revezamento",
        "legal_basis": "Art. 73 §§1º e 5º CLT • Súmula nº 60 II TST • OJ 360 SDI-1 TST",
        "status": st,
        "summary": (
            f"Redução noturna (22h–05h, fator 8/7) computada integralmente ({total_night_h:g}h noturnas"
            + (f", {total_prorog_h:g}h prorrogadas pós-05h" if total_prorog_h > 0 else "")
            + ") e revezamento regular."
            if st == "ok"
            else f"Alternância envolvendo turno noturno acima de 6h sem marcação de CCT ({len(det)} ocorrência(s) — verificar ACT/CCT)."
        ),
        "details": det,
    })

    st, det = _rule_status({"ABSENCE_CONFLICT", "WEEKLY_5X2_ABATED", "NO_WEEKLY_DSR"})
    rules.append({
        "id": "absences_and_vacations",
        "title": "Férias, Atestados e Abatimento Proporcional sem Perda de DSR",
        "legal_basis": "Art. 134 §1º e §3º CLT • Lei nº 605/1949 • Art. 67 CLT",
        "status": st,
        "summary": (
            f"{total_abs_days} dia(s) de ausência respeitados em {emps_with_abs} frentista(s), com preservação do descanso legal."
            if st == "ok"
            else f"Detectado conflito ou descumprimento do abatimento proporcional de férias/atestado ({len(det)} ocorrência(s))."
        ),
        "details": det,
    })

    st, det = _rule_status({"MIN_STAFF", "MISSING_EMPLOYEE", "UNKNOWN_SHIFT", "CLOSED_DAY_WORK", "ROLE_MISMATCH"})
    closed_note = f" {len(closed_days)} data(s) com posto fechado (sem operação)." if closed_days else ""
    rules.append({
        "id": "holidays_and_coverage",
        "title": "Feriados (Folga Compensatória / Dobra) e Cobertura Mínima",
        "legal_basis": "Súmula nº 146 TST • Art. 59-A § único CLT • Portaria MTE nº 1.316/2026",
        "status": st,
        "summary": (
            f"Cobertura mínima atendida em 100% dos turnos operacionais.{closed_note} "
            f"{len(holiday_days)} feriado(s) no período ({total_hol_100} plantão(ões) p/ dobra 100%/folga"
            + (f" e {total_hol_comp_12} compensado(s) na 12x36" if total_hol_comp_12 > 0 else "")
            + ")."
            if st == "ok"
            else f"Cobertura mínima ou consistência de cadastro comprometida em {len(det)} ocorrência(s)."
        ),
        "details": det,
    })

    if has_12x36:
        basis_lbl = LEGAL_BASIS_12X36_LABELS.get(regime_12x36_basis, "Não declarado")
        st, det = _rule_status({"CONSECUTIVE_12X36", "REST_36H_VIOLATION", "SHIFT_12X36_EXCEEDS_12H", "REGIME_MISMATCH", "BASIS_12X36_UNCONFIRMED"})
        rules.append({
            "id": "regime_12x36_rest_36h",
            "title": "Regime 12x36 — Plantão Máx. 12h e Descanso Ininterrupto de 36h",
            "legal_basis": "Art. 59-A CLT • STF ADI nº 5994",
            "status": st,
            "summary": (
                f"{len(emps_12x36)} frentista(s) em 12x36 com plantão até {max_12x36_min/60:g}h e 36h ininterruptas cumpridas em 100% da escala. "
                f"Instrumento declarado: {basis_lbl}."
                if st == "ok"
                else f"Inconsistência ou pendência no regime 12x36 ({len(det)} ocorrência(s)). Instrumento declarado: {basis_lbl}."
            ),
            "details": det,
        })

        st, det = _rule_status({"INTRABREAK_12X36_UNCOVERED"})
        rules.append({
            "id": "regime_12x36_intrajornada_night",
            "title": "12x36 — Intrajornada (Concedida/Indenizada) e Prorrogação Noturna Pós-05h",
            "legal_basis": "Art. 59-A, Art. 71 §4º e Art. 73 §§1º e 5º CLT • Súmula nº 60 II TST • OJ 388 SDI-1",
            "status": st,
            "summary": (
                f"Apuração 12x36 para folha: {total_night_h:g}h noturnas (22h–05h), {total_prorog_h:g}h prorrogadas pós-05h, "
                f"{total_ficta_h:g}h fictas (52m30s) e {total_indem_h:g}h de intrajornada indenizada (+50%)."
                + (" Atenção: há plantão concedido com apenas 1 frentista." if st != "ok" else "")
            ),
            "details": det,
        })

        hol_note = (
            f"{total_hol_100} plantão(ões) em feriado marcados para dobra 100% conforme CCT."
            if pay_hol_100_12x36
            else f"{total_hol_comp_12} plantão(ões) 12x36 em feriado compensados pelo Art. 59-A § único CLT (verificar se a CCT local exige dobra 100%)."
        )
        rules.append({
            "id": "regime_12x36_holidays_and_health",
            "title": "12x36 em Postos — Feriados, Periculosidade (Art. 193) vs. Insalubridade (Art. 60)",
            "legal_basis": "Art. 59-A § único, Art. 60 § único e Art. 193 CLT • NR-15 / NR-16 / Portaria MTb nº 1.109/2016",
            "status": "warning",
            "summary": (
                f"{hol_note} ATENÇÃO OBRIGATÓRIA EM POSTOS: frentistas atuam sob Periculosidade (Art. 193 CLT / NR-16 — inflamáveis 30%), "
                "mas há risco de agentes insalubres (benzeno — Portaria MTb 1.109/2016, óleos/graxas/lavagem — NR-15). "
                "Embora o Art. 60 § único CLT dispense licença prévia do MTE para 12x36, valide a CCT do SINPOSPETRO local "
                "(muitas vedam 12x36 na pista) e mantenha PGR/PCMSO/LTCAT e o acordo escrito/ACT arquivados no RH. "
                "Acompanhe eventual ajuste normativo da EC 141 na fase de 40h (dez/2027)."
            ),
            "details": [],
        })

    rules_passed = sum(1 for r in rules if r["status"] == "ok")
    rules_warning = sum(1 for r in rules if r["status"] == "warning")
    rules_failed = sum(1 for r in rules if r["status"] == "error")
    rules_na = sum(1 for r in rules if r["status"] == "na")
    overall = "inconsistente" if rules_failed > 0 else ("ressalvas" if rules_warning > 0 else "conforme")

    disclaimer = (
        "Este laudo certifica a verificação algorítmica das regras gerais da CLT (regimes 5x2 e 12x36 — Art. 59-A / STF ADI 5994), "
        "EC nº 141/2026 e jurisprudência do TST para a escala gerada. A guarda do acordo individual escrito/CCT/ACT, "
        "conformidade de SST (NR-15/NR-16/benzeno — PGR/PCMSO/LTCAT), convenções sindicais locais (SINPOSPETRO) e "
        "fechamento da folha permanecem sob validação final do empregador e do escritório contábil."
        if has_12x36
        else (
            "Este laudo certifica a verificação algorítmica das regras gerais da CLT, EC nº 141/2026 e jurisprudência do TST "
            "para a escala gerada. Convenções Coletivas (CCT/ACT) locais, adicionais regionais e fechamento da folha "
            "permanecem sob validação final do empregador e do escritório contábil."
        )
    )

    return {
        "ruleset_version": schedule_data.get("legal_ruleset_version") or LEGAL_RULESET_VERSION,
        "overall_status": overall,
        "has_5x2": has_5x2,
        "has_12x36": has_12x36,
        "regime_12x36_legal_basis": regime_12x36_basis if has_12x36 else "",
        "period_start": rebuilt_days[0]["date"] if rebuilt_days else "",
        "period_start_br": rebuilt_days[0].get("date_br", "") if rebuilt_days else "",
        "period_end": rebuilt_days[-1]["date"] if rebuilt_days else "",
        "period_end_br": rebuilt_days[-1].get("date_br", "") if rebuilt_days else "",
        "num_days": len(rebuilt_days),
        "weekly_cap_hours": weekly_cap,
        "active_employees_count": len(active_emps),
        "holidays_count": len(holiday_days),
        "closed_days_count": len(closed_days),
        "holiday_shifts_worked": total_hol_shifts,
        "holiday_shifts_100": total_hol_100,
        "holiday_shifts_compensated_12x36": total_hol_comp_12,
        "total_night_hours": total_night_h,
        "total_night_prorogation_hours": total_prorog_h,
        "total_night_ficta_extra_hours": total_ficta_h,
        "total_indemnified_break_hours": total_indem_h,
        "total_absence_days": total_abs_days,
        "rules_total": len(rules),
        "rules_passed": rules_passed,
        "rules_warning": rules_warning,
        "rules_failed": rules_failed,
        "rules_na": rules_na,
        "rules": rules,
        "disclaimer": disclaimer,
    }


def _build_payroll_by_competence(
    rebuilt_days: list[dict],
    dates: list[date],
    roster: list[dict],
    emp_summary: list[dict],
    shift_metrics_map: dict[str, dict],
    non_work_set: set[str],
    issues: list[dict],
    pay_hol_100_12x36: bool = False,
) -> list[dict]:
    """Agrupa métricas trabalhistas por competência mensal (YYYY-MM) para fechamento de folha/eSocial."""
    if not rebuilt_days:
        return []

    overall_by_id = {e["id"]: e for e in emp_summary}
    comp_day_indices: dict[str, list[int]] = {}
    for idx, dt in enumerate(dates):
        comp = f"{dt.year:04d}-{dt.month:02d}"
        comp_day_indices.setdefault(comp, []).append(idx)

    result: list[dict] = []
    for comp in sorted(comp_day_indices.keys()):
        idxs = comp_day_indices[comp]
        comp_emps: list[dict] = []
        for r in roster:
            eid = r["id"]
            is_12x36 = r.get("work_regime", "5x2") == "12x36"
            days_worked = 0
            vacation_days = 0
            medical_leave_days = 0
            requested_off_days = 0
            sundays_worked = 0
            holidays_worked = 0
            night_min = 0.0
            night_prorog_min = 0.0
            night_ficta_min = 0.0
            indemnified_min = 0.0
            switches = 0
            last_shift: Optional[str] = None
            shifts_worked: dict[str, int] = {}

            for d_idx in idxs:
                val = rebuilt_days[d_idx]["assignments"].get(eid, "FOLGA")
                if val == "FÉRIAS":
                    vacation_days += 1
                elif val == "ATESTADO":
                    medical_leave_days += 1
                elif val == "FOLGA SOLIC.":
                    requested_off_days += 1
                elif val not in non_work_set:
                    days_worked += 1
                    shifts_worked[val] = shifts_worked.get(val, 0) + 1
                    if last_shift is not None and val != last_shift:
                        switches += 1
                    last_shift = val
                    if dates[d_idx].weekday() == 6:
                        sundays_worked += 1
                    if rebuilt_days[d_idx].get("is_holiday"):
                        holidays_worked += 1
                    if val in shift_metrics_map:
                        m = shift_metrics_map[val]
                        night_min += m["night_min"]
                        night_prorog_min += m["night_prorogation_min"]
                        night_ficta_min += m["night_ficta_extra_min"]
                        indemnified_min += m["indemnified_break_min"]

            if is_12x36 and not pay_hol_100_12x36:
                hol_100 = 0
                hol_comp = holidays_worked
            else:
                hol_100 = holidays_worked
                hol_comp = 0

            abs_days = vacation_days + medical_leave_days + requested_off_days
            days_off = len(idxs) - days_worked - abs_days
            emp_has_error = any(
                iss["severity"] == "error"
                and iss.get("employee_id") == eid
                and (iss.get("date") is None or str(iss["date"]).startswith(comp))
                for iss in issues
            )
            ov = overall_by_id.get(eid, {})
            comp_emps.append({
                "id": eid,
                "registration_code": r.get("registration_code", ""),
                "cpf": r.get("cpf", ""),
                "name": r["name"],
                "gender": r["gender"],
                "work_regime": r.get("work_regime", "5x2"),
                "fixed_shift": r["fixed_shift"],
                "active": r["active"],
                "days_worked": days_worked,
                "days_off": days_off,
                "absence_days": abs_days,
                "vacation_days": vacation_days,
                "medical_leave_days": medical_leave_days,
                "requested_off_days": requested_off_days,
                "sundays_worked": sundays_worked,
                "holidays_worked": holidays_worked,
                "holidays_worked_100": hol_100,
                "holidays_worked_compensated": hol_comp,
                "max_consecutive_days": ov.get("max_consecutive_days", 0),
                "max_weekly_hours": ov.get("max_weekly_hours", 0.0),
                "night_hours": round(night_min / 60.0, 2),
                "night_prorogation_hours": round(night_prorog_min / 60.0, 2),
                "night_ficta_extra_hours": round(night_ficta_min / 60.0, 2),
                "indemnified_break_hours": round(indemnified_min / 60.0, 2),
                "shift_switches": switches,
                "shifts_worked": shifts_worked,
                "conforme_clt": not emp_has_error,
            })

        result.append({
            "competence": comp,
            "start_date": rebuilt_days[idxs[0]]["date"],
            "start_date_br": rebuilt_days[idxs[0]].get("date_br", ""),
            "end_date": rebuilt_days[idxs[-1]]["date"],
            "end_date_br": rebuilt_days[idxs[-1]].get("date_br", ""),
            "days_in_period": len(idxs),
            "employees": comp_emps,
        })

    return result


def _schedule_uses_12x36(audited_data: dict) -> bool:
    if audited_data.get("has_12x36"):
        return True
    lr = audited_data.get("legal_report") or {}
    if lr.get("has_12x36"):
        return True
    if any(e.get("work_regime") == "12x36" for e in (audited_data.get("employee_summary") or [])):
        return True
    if any(s.get("regime") == "12x36" for s in (audited_data.get("shifts_snapshot") or [])):
        return True
    return False


def detect_schedule_hash_schema(audited_data: dict) -> str:
    return "escala-legal-hash-v2" if _schedule_uses_12x36(audited_data) else "escala-legal-hash-v1"


def compute_schedule_legal_hash(
    station_id: int,
    audited_data: dict,
    schema_version: Optional[str] = None,
) -> str:
    """Calcula assinatura criptográfica SHA-256 determinística da escala e do laudo técnico-trabalhista.

    Preserva 'escala-legal-hash-v1' byte-a-byte para escalas puramente 5x2 e usa 'escala-legal-hash-v2'
    quando a escala inclui regime 12x36 (ADR-0004).
    """
    use_v2 = (
        schema_version == "v2"
        or schema_version == "escala-legal-hash-v2"
        or (schema_version is None and _schedule_uses_12x36(audited_data))
    )

    days_canonical = [
        {
            "date": d.get("date", ""),
            "is_holiday": bool(d.get("is_holiday", False)),
            **({"is_closed": True} if d.get("is_closed") else {}),
            "assignments": dict(sorted((d.get("assignments") or {}).items())),
        }
        for d in (audited_data.get("days") or [])
    ]
    lr = audited_data.get("legal_report") or {}
    report_canonical = {
        "ruleset_version": lr.get("ruleset_version") or LEGAL_RULESET_VERSION,
        "overall_status": lr.get("overall_status", ""),
        "weekly_cap_hours": lr.get("weekly_cap_hours", 0),
        "rules": [
            {"id": r.get("id", ""), "status": r.get("status", "")}
            for r in (lr.get("rules") or [])
        ],
    }

    if not use_v2:
        summary_canonical = [
            {
                "id": e.get("id", ""),
                "registration_code": e.get("registration_code", ""),
                "cpf": e.get("cpf", ""),
                "name": e.get("name", ""),
                "days_worked": e.get("days_worked", 0),
                "days_off": e.get("days_off", 0),
                "absence_days": e.get("absence_days", 0),
                "sundays_worked": e.get("sundays_worked", 0),
                "holidays_worked": e.get("holidays_worked", 0),
                "night_hours": e.get("night_hours", 0.0),
                "max_weekly_hours": e.get("max_weekly_hours", 0.0),
            }
            for e in (audited_data.get("employee_summary") or [])
        ]
        payload = {
            "schema": "escala-legal-hash-v1",
            "station_id": int(station_id),
            "num_days": len(days_canonical),
            "days": days_canonical,
            "employee_summary": summary_canonical,
            "legal_report": report_canonical,
        }
    else:
        summary_canonical = [
            {
                "id": e.get("id", ""),
                "registration_code": e.get("registration_code", ""),
                "cpf": e.get("cpf", ""),
                "name": e.get("name", ""),
                "work_regime": e.get("work_regime", "5x2"),
                "days_worked": e.get("days_worked", 0),
                "days_off": e.get("days_off", 0),
                "absence_days": e.get("absence_days", 0),
                "sundays_worked": e.get("sundays_worked", 0),
                "holidays_worked": e.get("holidays_worked", 0),
                "holidays_worked_100": e.get("holidays_worked_100", 0),
                "holidays_worked_compensated": e.get("holidays_worked_compensated", 0),
                "night_hours": e.get("night_hours", 0.0),
                "night_prorogation_hours": e.get("night_prorogation_hours", 0.0),
                "night_ficta_extra_hours": e.get("night_ficta_extra_hours", 0.0),
                "indemnified_break_hours": e.get("indemnified_break_hours", 0.0),
                "max_weekly_hours": e.get("max_weekly_hours", 0.0),
            }
            for e in (audited_data.get("employee_summary") or [])
        ]
        payload = {
            "schema": "escala-legal-hash-v2",
            "station_id": int(station_id),
            "num_days": len(days_canonical),
            "regime_12x36_legal_basis": audited_data.get("regime_12x36_legal_basis", ""),
            "max_12x36_shift_minutes": int(audited_data.get("max_12x36_shift_minutes") or DEFAULT_MAX_12X36_SHIFT_MIN),
            "pay_holidays_100_in_12x36_cct": bool(audited_data.get("pay_holidays_100_in_12x36_cct", False)),
            "apply_reduced_hour_on_prorogation": bool(audited_data.get("apply_reduced_hour_on_prorogation", True)),
            "days": days_canonical,
            "employee_summary": summary_canonical,
            "legal_report": report_canonical,
        }

    canonical_bytes = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(canonical_bytes).hexdigest()


def verify_schedule_legal_hash(station_id: int, audited_data: dict, stored_hash: str) -> bool:
    """Verifica integridade da assinatura SHA-256 suportando v2 (com 12x36) e v1 (legado 5x2)."""
    if not stored_hash:
        return False
    import hmac as _hmac
    primary = compute_schedule_legal_hash(station_id, audited_data)
    if _hmac.compare_digest(stored_hash, primary):
        return True
    if _schedule_uses_12x36(audited_data):
        v1_fallback = compute_schedule_legal_hash(station_id, audited_data, schema_version="v1")
        return _hmac.compare_digest(stored_hash, v1_fallback)
    return False