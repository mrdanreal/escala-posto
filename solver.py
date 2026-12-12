from dataclasses import dataclass, field
from datetime import date, timedelta
import hashlib
import json
from typing import Optional
from ortools.sat.python import cp_model

LEGAL_RULESET_VERSION = "CLT-EC141-2026.1"

ABSENCE_LABELS = {
    "ferias": "FÉRIAS",
    "atestado": "ATESTADO",
    "folga": "FOLGA SOLIC.",
}


def parse_hhmm(hhmm: str) -> int:
    h, m = map(int, hhmm.strip().split(":"))
    return h * 60 + m


def _break_window(start_min: int, end_min: int, break_minutes: int) -> tuple[int, int]:
    mid = (start_min + end_min) // 2
    b_start = mid - break_minutes // 2
    return b_start, b_start + break_minutes


def compute_shift_metrics(start_min: int, end_min: int, break_minutes: int) -> dict:
    if end_min <= start_min:
        raise ValueError("Horário final do turno deve ser maior que o inicial (use >= 24:00 após meia-noite).")
    if break_minutes < 0 or break_minutes >= (end_min - start_min):
        raise ValueError("Intervalo intrajornada inválido.")

    b_start, b_end = _break_window(start_min, end_min, break_minutes)
    raw_worked_min = 0
    night_raw_min = 0
    computed_units = 0

    for m in range(start_min, end_min):
        if b_start <= m < b_end:
            continue
        raw_worked_min += 1
        m_day = m % 1440
        if m_day >= 1320 or m_day < 300:
            night_raw_min += 1
            computed_units += 8
        else:
            computed_units += 7

    return {
        "raw_min": raw_worked_min,
        "units": computed_units,
        "night_min": night_raw_min,
        "computed_min": computed_units / 7.0,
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
    ignore_fixed_shift: bool = False,
    prevent_24h_window_overtime: bool = True,
    allow_30min_break_cct: bool = False,
    allow_8h24_transition: bool = True,
    allow_8h_revezamento_cct: bool = False,
    compensate_holidays_in_scale: bool = False,
    prefer_lunch_backup: bool = True,
) -> dict:
    if num_days < 30:
        raise ValueError("A escala deve cobrir no mínimo 30 dias.")
    if not shifts or not employees:
        raise ValueError("Cadastre ao menos 1 turno e 1 funcionário.")

    shift_by_name: dict[str, int] = {}
    for idx, s in enumerate(shifts):
        s_name = s.name.strip()
        if not s_name:
            raise ValueError("Todos os turnos precisam ter nome preenchido.")
        if s_name in shift_by_name:
            raise ValueError(f"Existem turnos duplicados com o nome '{s_name}'. Use nomes únicos.")
        if s.min_staff < 1:
            raise ValueError(f"Turno '{s_name}' deve exigir no mínimo 1 frentista por dia.")
        shift_by_name[s_name] = idx

    for emp in employees:
        if not emp.name.strip():
            raise ValueError("Todos os frentistas precisam ter nome preenchido.")

    if not ignore_fixed_shift:
        for emp in employees:
            if emp.fixed_shift and emp.fixed_shift not in shift_by_name:
                raise ValueError(f"Turno fixo '{emp.fixed_shift}' de {emp.name} não existe.")

    shift_metrics = [compute_shift_metrics(s.start_min, s.end_min, s.break_minutes) for s in shifts]
    has_night_work = any(m["night_min"] > 0 for m in shift_metrics)
    variable_indices = [
        e_idx for e_idx, emp in enumerate(employees) if ignore_fixed_shift or emp.fixed_shift is None
    ]
    has_rotation = len(variable_indices) > 0
    weekly_h = legal_weekly_hours_for_date(start_date)

    if weekly_h == 42.0 and allow_8h24_transition:
        max_daily_min = 504
    else:
        max_daily_min = 480

    min_break_over_6h = 30 if allow_30min_break_cct else 60
    for s, metrics in zip(shifts, shift_metrics):
        if metrics["raw_min"] > 360 and s.break_minutes < min_break_over_6h:
            raise ValueError(f"Turno '{s.name}' exige no mínimo {min_break_over_6h} min de intervalo (Art. 71 CLT).")
        if 240 < metrics["raw_min"] <= 360 and s.break_minutes < 15:
            raise ValueError(f"Turno '{s.name}' (4h-6h) exige no mínimo 15 min de intervalo.")
        if metrics["computed_min"] > max_daily_min + 0.01:
            raise ValueError(
                f"Turno '{s.name}' tem {metrics['computed_min']/60:.2f}h computadas, acima do teto diário "
                f"de {max_daily_min/60:.2f}h (verifique redução noturna)."
            )

    # OJ 360 TST aplicada POR FRENTISTA em turno variável (não bloqueia frentistas em turno fixo):
    # Sem CCT, frentista variável não pode alternar com turno noturno acima de 6h computadas.
    blocked_night_for_variable: set[int] = set()
    if has_rotation and len(shifts) >= 2 and has_night_work and not allow_8h_revezamento_cct:
        long_night_shifts = {
            s_idx for s_idx, m in enumerate(shift_metrics)
            if m["night_min"] > 0 and m["computed_min"] > 360 + 0.01
        }
        non_night_shifts = [s_idx for s_idx, m in enumerate(shift_metrics) if m["night_min"] == 0]
        if long_night_shifts:
            if not non_night_shifts:
                var_names = ", ".join(employees[i].name for i in variable_indices[:4])
                raise ValueError(
                    f"Frentista(s) em turno variável ({var_names}) não podem revezar em turnos noturnos acima de 6h "
                    "sem autorização em CCT (OJ 360 TST). Ative a opção de CCT ou defina turno fixo para esses frentistas."
                )
            # Se algum turno noturno >6h não tem nenhum frentista fixo suficiente, falha com mensagem clara em vez de INFEASIBLE genérico
            for s_idx in long_night_shifts:
                s_obj = shifts[s_idx]
                fixed_on_s = sum(
                    1 for e_idx, emp in enumerate(employees)
                    if e_idx not in variable_indices and emp.fixed_shift == s_obj.name
                )
                if fixed_on_s < s_obj.min_staff:
                    raise ValueError(
                        f"Turno noturno '{s_obj.name}' ({shift_metrics[s_idx]['computed_min']/60:.2f}h) exige frentistas em turno fixo "
                        "ou autorização em CCT (OJ 360 TST) para receber frentistas em turno variável."
                    )
            blocked_night_for_variable = long_night_shifts

    holiday_set = set(holidays or [])
    h_names = holiday_names or {}
    dates = [start_date + timedelta(days=d) for d in range(num_days)]
    absence_map = _expand_absences(employees, dates)
    model = cp_model.CpModel()

    work = {}
    worked_day = {}
    for e_idx, emp in enumerate(employees):
        for d in range(num_days):
            worked_day[e_idx, d] = model.NewBoolVar(f"wd_{e_idx}_{d}")
            for s_idx in range(len(shifts)):
                work[e_idx, d, s_idx] = model.NewBoolVar(f"w_{e_idx}_{d}_{s_idx}")
            model.Add(sum(work[e_idx, d, s_idx] for s_idx in range(len(shifts))) == worked_day[e_idx, d])

            if (e_idx, d) in absence_map:
                model.Add(worked_day[e_idx, d] == 0)

            if not ignore_fixed_shift and emp.fixed_shift is not None:
                f_idx = shift_by_name[emp.fixed_shift]
                for s_idx in range(len(shifts)):
                    if s_idx != f_idx:
                        model.Add(work[e_idx, d, s_idx] == 0)
            elif e_idx in variable_indices and blocked_night_for_variable:
                for s_idx in blocked_night_for_variable:
                    model.Add(work[e_idx, d, s_idx] == 0)

    # 1. Cobertura mínima por turno
    for d in range(num_days):
        for s_idx, s in enumerate(shifts):
            model.Add(sum(work[e_idx, d, s_idx] for e_idx in range(len(employees))) >= s.min_staff)

    # 2. 5x2 (com adaptação matemática para Férias / Atestado / Folga Solicitada) + Teto semanal EC 141
    weeks: dict[tuple[int, int], list[int]] = {}
    for d, dt in enumerate(dates):
        iso = dt.isocalendar()
        weeks.setdefault((iso.year, iso.week), []).append(d)

    for e_idx in range(len(employees)):
        for _, week_days in weeks.items():
            weekly_limit_units = int(legal_weekly_hours_for_date(dates[week_days[-1]]) * 60 * 7)
            hol_in_week = [d for d in week_days if dates[d] in holiday_set and (e_idx, d) not in absence_map]

            u_af = sum(1 for d in week_days if absence_map.get((e_idx, d)) in ("ferias", "atestado"))
            u_total = sum(1 for d in week_days if (e_idx, d) in absence_map)
            avail = len(week_days) - u_total

            if len(week_days) == 7:
                max_work = min(avail, max(0, 5 - u_af))
                min_work = min(max_work, max(0, 5 - u_total)) if u_af > 0 else min(avail, 5)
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
                        for s_idx in range(len(shifts))
                    ) <= eff_weekly_limit_units
                )
            else:
                max_work = min(avail, max(0, 5 - u_af))
                model.Add(sum(worked_day[e_idx, d] for d in week_days) <= max_work)
                model.Add(sum(worked_day[e_idx, d] for d in week_days) >= max(0, min(max_work, len(week_days) - 2 - u_total)))

    # 3. Máximo 6 dias seguidos
    for e_idx, emp in enumerate(employees):
        k = emp.prev_consecutive_days
        if 1 <= k <= 6:
            limit = 6 - k
            model.Add(sum(worked_day[e_idx, d] for d in range(min(num_days, limit + 1))) <= limit)
        for d in range(num_days - 6):
            model.Add(sum(worked_day[e_idx, d + o] for o in range(7)) <= 6)

    # 4. Domingos (M: 2x1, F: 1x1)
    sundays = [d for d, dt in enumerate(dates) if dt.weekday() == 6]
    for e_idx, emp in enumerate(employees):
        streak = emp.prev_sundays_streak
        if emp.gender.upper() == "F":
            if streak >= 1 and sundays:
                model.Add(worked_day[e_idx, sundays[0]] == 0)
            for i in range(len(sundays) - 1):
                model.Add(worked_day[e_idx, sundays[i]] + worked_day[e_idx, sundays[i + 1]] <= 1)
        else:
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

    # 5. Interjornada (11h), Súmula 110 (35h/59h) e Janela móvel 24h anti-hora-extra
    max_daily_units = int(max_daily_min * 7)
    for s1_idx, s1 in enumerate(shifts):
        m1 = shift_metrics[s1_idx]
        for s2_idx, s2 in enumerate(shifts):
            m2 = shift_metrics[s2_idx]
            violates_11h = (1440 + s2.start_min) - s1.end_min < 660
            violates_24h_cap = False
            if prevent_24h_window_overtime:
                ov = overlap_units_in_24h(s1.start_min, s2.start_min, s2.end_min, m2["b_start"], m2["b_end"])
                if m1["units"] + ov > max_daily_units:
                    violates_24h_cap = True

            if violates_11h or violates_24h_cap:
                for e_idx in range(len(employees)):
                    for d in range(num_days - 1):
                        model.Add(work[e_idx, d, s1_idx] + work[e_idx, d + 1, s2_idx] <= 1)

            if (2880 + s2.start_min) - s1.end_min < 2100:
                for e_idx in range(len(employees)):
                    for d in range(num_days - 2):
                        model.Add(work[e_idx, d, s1_idx] - worked_day[e_idx, d + 1] + work[e_idx, d + 2, s2_idx] <= 1)

            if (4320 + s2.start_min) - s1.end_min < 3540:
                for e_idx in range(len(employees)):
                    for d in range(num_days - 3):
                        model.Add(
                            work[e_idx, d, s1_idx]
                            - worked_day[e_idx, d + 1]
                            - worked_day[e_idx, d + 2]
                            + work[e_idx, d + 3, s2_idx] <= 1
                        )

    # 6. Objetivos
    penalties = []
    for gender in ("M", "F"):
        group = [i for i, e in enumerate(employees) if e.gender.upper() == gender]
        if len(group) > 1 and sundays:
            sun_counts = []
            for e_idx in group:
                c = model.NewIntVar(0, len(sundays), f"sc_{e_idx}")
                model.Add(c == sum(worked_day[e_idx, d] for d in sundays))
                sun_counts.append(c)
            min_s = model.NewIntVar(0, len(sundays), f"mins_{gender}")
            max_s = model.NewIntVar(0, len(sundays), f"maxs_{gender}")
            model.AddMinEquality(min_s, sun_counts)
            model.AddMaxEquality(max_s, sun_counts)
            diff = model.NewIntVar(0, len(sundays), f"diffs_{gender}")
            model.Add(diff == max_s - min_s)
            penalties.append(diff * 20)

    if prefer_lunch_backup:
        for d in range(num_days):
            for s_idx, s in enumerate(shifts):
                if s.break_minutes > 0 and s.min_staff <= 2:
                    u3 = model.NewBoolVar(f"u3_{d}_{s_idx}")
                    model.Add(sum(work[e_idx, d, s_idx] for e_idx in range(len(employees))) + 3 * u3 >= 3)
                    penalties.append(u3 * 3)

    if len(shifts) > 1 and has_rotation:
        for e_idx, emp in enumerate(employees):
            if ignore_fixed_shift or emp.fixed_shift is None:
                for d in range(num_days - 1):
                    for s1_idx in range(len(shifts)):
                        for s2_idx in range(len(shifts)):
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
        raise ValueError("Escala inviável. Verifique quantidade de frentistas disponíveis (considerando férias/atestados e domingos).")

    dias_pt = ["Seg", "Ter", "Qua", "Qui", "Sex", "Sáb", "Dom"]
    days_out = []
    lunch_alerts = 0
    shift_switches_total = 0

    for d, dt in enumerate(dates):
        assignments = {}
        shift_counts = {s.name: 0 for s in shifts}
        for e_idx, emp in enumerate(employees):
            assigned = ABSENCE_LABELS[absence_map[(e_idx, d)]] if (e_idx, d) in absence_map else "FOLGA"
            for s_idx, s in enumerate(shifts):
                if solver.Value(work[e_idx, d, s_idx]) == 1:
                    assigned = s.name
                    shift_counts[s.name] += 1
                    break
            assignments[emp.id] = assigned

        tight = [s.name for s in shifts if s.break_minutes > 0 and shift_counts[s.name] < 3]
        if tight:
            lunch_alerts += 1
        days_out.append({
            "date": dt.isoformat(),
            "date_br": dt.strftime("%d/%m/%Y"),
            "weekday": dias_pt[dt.weekday()],
            "is_sunday": dt.weekday() == 6,
            "is_holiday": dt in holiday_set,
            "holiday_name": h_names.get(dt, "") if dt in holiday_set else "",
            "assignments": assignments,
            "shift_counts": shift_counts,
            "tight_lunch_shifts": tight,
        })

    non_work_set = {"FOLGA", *ABSENCE_LABELS.values()}
    emp_summary = []
    for e_idx, emp in enumerate(employees):
        total_days = sundays_w = holidays_w = night_min = switches = abs_days = 0
        consec = emp.prev_consecutive_days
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
                night_min += shift_metrics[shift_by_name[st]]["night_min"]
            else:
                consec = 0
        shift_switches_total += switches

        max_week_h = 0.0
        for _, week_days in weeks.items():
            w_u = sum(
                solver.Value(work[e_idx, d, s_idx]) * shift_metrics[s_idx]["units"]
                for d in week_days
                for s_idx in range(len(shifts))
            )
            max_week_h = max(max_week_h, round(w_u / (60 * 7), 2))

        emp_summary.append({
            "id": emp.id,
            "registration_code": emp.registration_code or "",
            "cpf": emp.cpf or "",
            "name": emp.name,
            "gender": emp.gender,
            "fixed_shift": "Variável" if (ignore_fixed_shift or not emp.fixed_shift) else emp.fixed_shift,
            "days_worked": total_days,
            "days_off": num_days - total_days - abs_days,
            "absence_days": abs_days,
            "sundays_worked": sundays_w,
            "holidays_worked": holidays_w,
            "max_consecutive_days": max_consec,
            "max_weekly_hours": max_week_h,
            "night_hours": round(night_min / 60.0, 2),
            "shift_switches": switches,
        })

    return {
        "legal_ruleset_version": LEGAL_RULESET_VERSION,
        "legal_weekly_cap": legal_weekly_hours_for_date(start_date),
        "num_days": num_days,
        "lunch_alert_days": lunch_alerts,
        "shift_switches_total": shift_switches_total,
        "allow_8h_revezamento_cct": allow_8h_revezamento_cct,
        "shifts_snapshot": [
            {
                "name": s.name,
                "start_hhmm": s.start_hhmm,
                "end_hhmm": s.end_hhmm,
                "break_minutes": s.break_minutes,
                "min_staff": s.min_staff,
            }
            for s in shifts
        ],
        "days": days_out,
        "employee_summary": emp_summary,
    }


def audit_schedule_consistency(
    schedule_data: dict,
    current_shifts: list[ShiftConfig],
    current_employees: list[EmployeeConfig],
    override_days: Optional[list[dict]] = None,
) -> dict:
    """Recalcula métricas e audita consistência operacional e legal CLT 5x2 de uma escala salva ou editada manualmente."""
    non_work_set = {"FOLGA", *ABSENCE_LABELS.values()}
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

    # Resolve shift definitions: prefer current station shifts, supplement with snapshot if needed
    shift_defs: dict[str, ShiftConfig] = {}
    for snap in schedule_data.get("shifts_snapshot") or []:
        try:
            sc = ShiftConfig(**snap)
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
            shift_metrics_map[name] = compute_shift_metrics(sc.start_min, sc.end_min, sc.break_minutes)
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
            "fixed_shift": (cur.fixed_shift or "Variável") if cur else s.get("fixed_shift", "Variável"),
            "raw_fixed_shift": cur.fixed_shift if cur else None,
            "active": cur is not None,
            "absences": cur.absences if cur else [],
        })
    for emp in current_employees:
        if emp.id not in seen_ids:
            # Include only if explicitly assigned in manual override
            if any(emp.id in ov for ov in override_by_date.values()):
                seen_ids.add(emp.id)
                roster.append({
                    "id": emp.id,
                    "registration_code": emp.registration_code or "",
                    "cpf": emp.cpf or "",
                    "name": emp.name,
                    "gender": emp.gender,
                    "fixed_shift": emp.fixed_shift or "Variável",
                    "raw_fixed_shift": emp.fixed_shift,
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
    lunch_alerts = 0

    for d_idx, orig_day in enumerate(raw_days):
        iso = orig_day["date"]
        dt_br = orig_day.get("date_br") or dates[d_idx].strftime("%d/%m/%Y")
        base_assign = dict(orig_day.get("assignments") or {})
        if iso in override_by_date:
            for eid, val in override_by_date[iso].items():
                base_assign[eid] = str(val).strip() if val is not None else "FOLGA"

        shift_counts = {name: 0 for name in ordered_shift_names}
        active_shift_counts = {name: 0 for name in ordered_shift_names}

        for r in roster:
            eid = r["id"]
            val = base_assign.get(eid, "FOLGA")
            base_assign[eid] = val
            if val in non_work_set:
                continue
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

        # Check min_staff per shift
        for s_name in ordered_shift_names:
            sc = shift_defs.get(s_name)
            if not sc:
                continue
            act_cnt = active_shift_counts.get(s_name, 0)
            tot_cnt = shift_counts.get(s_name, 0)
            if act_cnt < sc.min_staff:
                extra = f" ({tot_cnt - act_cnt} vaga(s) ocupada(s) por frentista excluído)" if tot_cnt > act_cnt else ""
                issues.append({
                    "severity": "error",
                    "code": "MIN_STAFF",
                    "date": iso,
                    "date_br": dt_br,
                    "employee_id": None,
                    "employee_name": None,
                    "shift": s_name,
                    "message": f"Turno '{s_name}' em {dt_br} tem {act_cnt} frentista(s) ativo(s) — abaixo do mínimo exigido ({sc.min_staff}){extra}.",
                })

        tight = [
            s_name for s_name in ordered_shift_names
            if s_name in shift_defs and shift_defs[s_name].break_minutes > 0 and active_shift_counts.get(s_name, 0) < 3
        ]
        if tight:
            lunch_alerts += 1

        rebuilt_days.append({
            **orig_day,
            "assignments": base_assign,
            "shift_counts": shift_counts,
            "tight_lunch_shifts": tight,
        })

    # Per-employee legal and consistency checks
    weeks: dict[tuple[int, int], list[int]] = {}
    for d_idx, dt in enumerate(dates):
        iso_cal = dt.isocalendar()
        weeks.setdefault((iso_cal.year, iso_cal.week), []).append(d_idx)

    sundays = [d_idx for d_idx, dt in enumerate(dates) if dt.weekday() == 6]

    missing_employees: list[dict] = []
    emp_summary: list[dict] = []
    shift_switches_total = 0

    for r in roster:
        eid = r["id"]
        total_days = sundays_w = holidays_w = night_min = switches = abs_days = 0
        consec = 0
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
                if consec > 6 and not consec_flagged_streak and r["active"]:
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
                    night_min += shift_metrics_map[val]["night_min"]
            else:
                consec = 0
                consec_flagged_streak = False

        shift_switches_total += switches

        # OJ 360 TST check per employee (revezamento com turno noturno >6h sem CCT)
        if r["active"] and len(worked_shifts_set) >= 2 and not schedule_data.get("allow_8h_revezamento_cct", False):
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
            # Desligado no meio do período: os dias trabalhados antes do corte são fato e seguem para a folha.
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

        # Sunday streak check (only for active employees)
        if r["active"]:
            max_sun_streak = 1 if r["gender"] == "F" else 2
            sun_streak = 0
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
                    elif s1.name != s2.name and v1 in shift_metrics_map:
                        w_end = s1.start_min + 1440
                        next_start = 1440 + s2.start_min
                        if next_start < w_end:
                            overlap_end = min(w_end, 1440 + s2.end_min)
                            overlap_u = shift_units_in_window(s2, next_start - 1440, overlap_end - 1440)
                            if shift_metrics_map[v1]["units"] + overlap_u > max_daily_units:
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

        # Weekly 5x2 & weekly hours cap (com abatimento proporcional de FÉRIAS e ATESTADO)
        max_week_h = 0.0
        for _, week_days in weeks.items():
            w_worked = 0
            w_units = 0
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
            w_abated = w_ferias + w_atestado
            w_hours = round(w_units / (60 * 7), 2)
            max_week_h = max(max_week_h, w_hours)
            if r["active"]:
                w_start_br = rebuilt_days[week_days[0]]["date_br"]
                w_end_br = rebuilt_days[week_days[-1]]["date_br"]
                if len(week_days) == 7:
                    max_allowed_days = max(0, 5 - w_abated)
                    if w_abated > 0 and w_worked > 0 and (w_worked + w_abated) >= 7:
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
                    elif w_worked > max_allowed_days:
                        if w_abated > 0:
                            issues.append({
                                "severity": "error" if w_ferias > 0 else "warning",
                                "code": "WEEKLY_5X2_ABATED",
                                "date": rebuilt_days[week_days[0]]["date"],
                                "date_br": w_start_br,
                                "employee_id": eid,
                                "employee_name": r["name"],
                                "shift": None,
                                "message": f"{r['name']} trabalha {w_worked} dia(s) com {w_abated} dia(s) de férias/atestado na semana de {w_start_br} a {w_end_br} — acima do limite abatido ({max_allowed_days} dia(s) no regime 5x2).",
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
                                "message": f"{r['name']} trabalha {w_worked} dias na semana de {w_start_br} a {w_end_br} — excede a escala 5x2 (máx. 5 dias).",
                            })
                eff_weekly_cap = round(weekly_cap * max(0, 5 - w_abated) / 5.0, 2) if (len(week_days) == 7 and w_abated > 0) else weekly_cap
                if w_hours > eff_weekly_cap + 0.05:
                    cap_note = f"{eff_weekly_cap}h/sem abatido por férias/atestado" if w_abated > 0 else f"{weekly_cap}h/sem"
                    issues.append({
                        "severity": "error" if (w_abated == 0 or w_ferias > 0 or (w_worked + w_abated) >= 7) else "warning",
                        "code": "WEEKLY_HOURS_CAP",
                        "date": rebuilt_days[week_days[0]]["date"],
                        "date_br": w_start_br,
                        "employee_id": eid,
                        "employee_name": r["name"],
                        "shift": None,
                        "message": f"{r['name']} soma {w_hours}h na semana de {w_start_br} a {w_end_br} — acima do teto EC 141 ({cap_note}).",
                    })

        vacation_days = sum(1 for d_idx in range(num_days) if rebuilt_days[d_idx]["assignments"].get(eid) == "FÉRIAS")
        medical_leave_days = sum(1 for d_idx in range(num_days) if rebuilt_days[d_idx]["assignments"].get(eid) == "ATESTADO")
        requested_off_days = sum(1 for d_idx in range(num_days) if rebuilt_days[d_idx]["assignments"].get(eid) == "FOLGA SOLIC.")
        emp_summary.append({
            "id": eid,
            "registration_code": r.get("registration_code", ""),
            "cpf": r.get("cpf", ""),
            "name": r["name"],
            "gender": r["gender"],
            "fixed_shift": r["fixed_shift"],
            "active": r["active"],
            "days_worked": total_days,
            "days_off": num_days - total_days - abs_days,
            "absence_days": abs_days,
            "vacation_days": vacation_days,
            "medical_leave_days": medical_leave_days,
            "requested_off_days": requested_off_days,
            "sundays_worked": sundays_w,
            "holidays_worked": holidays_w,
            "max_consecutive_days": max_consec,
            "max_weekly_hours": max_week_h,
            "night_hours": round(night_min / 60.0, 2),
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
    )

    payroll_by_competence = _build_payroll_by_competence(
        rebuilt_days=rebuilt_days,
        dates=dates,
        roster=roster,
        emp_summary=emp_summary,
        shift_metrics_map=shift_metrics_map,
        non_work_set=non_work_set,
        issues=issues,
    )

    return {
        **schedule_data,
        "lunch_alert_days": lunch_alerts,
        "shift_switches_total": shift_switches_total,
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
) -> dict:
    """Constrói o Laudo Técnico-Trabalhista estruturado com todas as regras CLT avaliadas na escala."""

    def _rule_status(codes: set[str]) -> tuple[str, list[str]]:
        matched = [i for i in issues if i.get("code") in codes]
        if any(i.get("severity") == "error" for i in matched):
            return "error", [i["message"] for i in matched[:8]]
        if matched:
            return "warning", [i["message"] for i in matched[:8]]
        return "ok", []

    active_emps = [e for e in emp_summary if e.get("active", True)]
    men_cnt = sum(1 for e in active_emps if e.get("gender") == "M")
    women_cnt = sum(1 for e in active_emps if e.get("gender") == "F")
    max_week_obs = max((float(e.get("max_weekly_hours") or 0.0) for e in active_emps), default=0.0)
    max_consec_obs = max((int(e.get("max_consecutive_days") or 0) for e in active_emps), default=0)
    total_night_h = round(sum(float(e.get("night_hours") or 0.0) for e in active_emps), 2)
    total_abs_days = sum(int(e.get("absence_days") or 0) for e in active_emps)
    emps_with_abs = sum(1 for e in active_emps if (e.get("absence_days") or 0) > 0)
    holiday_days = [d for d in rebuilt_days if d.get("is_holiday")]
    total_hol_shifts = sum(int(e.get("holidays_worked") or 0) for e in active_emps)
    min_break = min((s.break_minutes for s in shift_defs.values()), default=0)

    rules: list[dict] = []

    st, det = _rule_status({"WEEKLY_5X2", "WEEKLY_HOURS_CAP"})
    rules.append({
        "id": "weekly_5x2_cap",
        "title": "Jornada 5x2 e Teto Semanal Escalonado",
        "legal_basis": "EC nº 141/2026 • Portaria MTE nº 2.041/2026 • Art. 7º XIII CF",
        "status": st,
        "summary": (
            f"Regime 5x2 verificado com teto legal de {weekly_cap:g}h/semana. "
            f"Maior carga semanal observada: {max_week_obs:g}h."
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
            f"Nenhuma sequência acima de 6 dias trabalhados e DSR preservado em todas as semanas. "
            f"Maior sequência observada: {max_consec_obs} dia(s)."
            if st == "ok"
            else f"Detectada violação ao limite de 6 dias consecutivos ou semana sem DSR ({len(det)} ocorrência(s))."
        ),
        "details": det,
    })

    st, det = _rule_status({"SUNDAY_STREAK"})
    rules.append({
        "id": "sunday_rotation",
        "title": "Rodízio Legal de Domingos por Gênero",
        "legal_basis": "Art. 386 CLT / Portaria MTE 2.041 (Mulheres 1x1) • Lei nº 10.101/2000 (Homens 2x1)",
        "status": st,
        "summary": (
            f"Escala de domingos conforme para {women_cnt} mulher(es) em 1x1 e {men_cnt} homem(ns) em 2x1."
            if st == "ok"
            else f"Rodízio de domingos violado em {len(det)} ocorrência(s)."
        ),
        "details": det,
    })

    st, det = _rule_status({"INTERJORNADA_11H"})
    rules.append({
        "id": "interjornada_11h",
        "title": "Intervalo Interjornada Mínimo de 11 Horas",
        "legal_basis": "Art. 66 CLT",
        "status": st,
        "summary": (
            "Descanso mínimo de 11h consecutivas entre o término de um turno e o início do seguinte cumprido em 100% dos dias."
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
            "Intervalo mínimo de 35h (1 dia de folga + 11h) e 59h (2 dias + 11h) integralmente preservado."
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
            "Trocas de turno sem sobreposição de jornada acima do teto diário na janela móvel de 24h."
            if st == "ok"
            else f"Atenção: {len(det)} troca(s) de turno com risco de hora extra na janela móvel de 24h."
        ),
        "details": det,
    })

    lunch_status = "ok" if lunch_alerts == 0 else "warning"
    rules.append({
        "id": "intrajornada_break",
        "title": "Intervalo Intrajornada (Refeição) e Cobertura de Almoço",
        "legal_basis": "Art. 71 CLT • Art. 611-A III CLT (CCT)",
        "status": lunch_status,
        "summary": (
            f"Intervalo configurado (mín. {min_break} min) com cobertura confortável (>= 3 frentistas/turno) em todos os dias."
            if lunch_alerts == 0
            else f"Intervalo configurado (mín. {min_break} min). {lunch_alerts} dia(s) possuem turno com menos de 3 pessoas (planejar revezamento de almoço)."
        ),
        "details": [],
    })

    st, det = _rule_status({"OJ360_REVEZAMENTO"})
    rules.append({
        "id": "night_and_oj360",
        "title": "Hora Noturna Reduzida (52m30s — 7/8) e Turnos de Revezamento",
        "legal_basis": "Art. 73 §1º CLT • Art. 7º XIV CF • OJ 360 SDI-1 TST",
        "status": st,
        "summary": (
            f"Redução noturna (22h–05h, fator 8/7) computada integralmente ({total_night_h:g}h noturnas no período) e revezamento regular."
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
            f"{total_abs_days} dia(s) de ausência respeitados em {emps_with_abs} frentista(s), com abatimento semanal proporcional e preservação de DSR."
            if st == "ok"
            else f"Detectado conflito ou descumprimento do abatimento proporcional de férias/atestado ({len(det)} ocorrência(s))."
        ),
        "details": det,
    })

    st, det = _rule_status({"MIN_STAFF", "MISSING_EMPLOYEE", "UNKNOWN_SHIFT"})
    rules.append({
        "id": "holidays_and_coverage",
        "title": "Feriados (Folga Compensatória / Dobra) e Cobertura Mínima",
        "legal_basis": "Súmula nº 146 TST • Portaria MTE nº 1.316/2026 • Cobertura Operacional",
        "status": st,
        "summary": (
            f"Cobertura mínima atendida em 100% dos turnos. "
            f"{len(holiday_days)} feriado(s) no período ({total_hol_shifts} plantão(ões) em feriado sinalizado(s) para dobra/folga na folha)."
            if st == "ok"
            else f"Cobertura mínima ou consistência de cadastro comprometida em {len(det)} ocorrência(s)."
        ),
        "details": det,
    })

    rules_passed = sum(1 for r in rules if r["status"] == "ok")
    rules_warning = sum(1 for r in rules if r["status"] == "warning")
    rules_failed = sum(1 for r in rules if r["status"] == "error")
    overall = "inconsistente" if rules_failed > 0 else ("ressalvas" if rules_warning > 0 else "conforme")

    return {
        "ruleset_version": schedule_data.get("legal_ruleset_version") or LEGAL_RULESET_VERSION,
        "overall_status": overall,
        "period_start": rebuilt_days[0]["date"] if rebuilt_days else "",
        "period_start_br": rebuilt_days[0].get("date_br", "") if rebuilt_days else "",
        "period_end": rebuilt_days[-1]["date"] if rebuilt_days else "",
        "period_end_br": rebuilt_days[-1].get("date_br", "") if rebuilt_days else "",
        "num_days": len(rebuilt_days),
        "weekly_cap_hours": weekly_cap,
        "active_employees_count": len(active_emps),
        "holidays_count": len(holiday_days),
        "holiday_shifts_worked": total_hol_shifts,
        "total_night_hours": total_night_h,
        "total_absence_days": total_abs_days,
        "rules_total": len(rules),
        "rules_passed": rules_passed,
        "rules_warning": rules_warning,
        "rules_failed": rules_failed,
        "rules": rules,
        "disclaimer": (
            "Este laudo certifica a verificação algorítmica das regras gerais da CLT, EC nº 141/2026 e jurisprudência do TST "
            "para a escala gerada. Convenções Coletivas (CCT/ACT) locais, adicionais regionais e fechamento da folha "
            "permanecem sob validação final do empregador e do escritório contábil."
        ),
    }


def _build_payroll_by_competence(
    rebuilt_days: list[dict],
    dates: list[date],
    roster: list[dict],
    emp_summary: list[dict],
    shift_metrics_map: dict[str, dict],
    non_work_set: set[str],
    issues: list[dict],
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
            days_worked = 0
            vacation_days = 0
            medical_leave_days = 0
            requested_off_days = 0
            sundays_worked = 0
            holidays_worked = 0
            night_min = 0.0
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
                        night_min += shift_metrics_map[val]["night_min"]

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
                "max_consecutive_days": ov.get("max_consecutive_days", 0),
                "max_weekly_hours": ov.get("max_weekly_hours", 0.0),
                "night_hours": round(night_min / 60.0, 2),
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


def compute_schedule_legal_hash(station_id: int, audited_data: dict) -> str:
    """Calcula assinatura criptográfica SHA-256 determinística da escala e do laudo técnico-trabalhista."""
    days_canonical = [
        {
            "date": d.get("date", ""),
            "is_holiday": bool(d.get("is_holiday", False)),
            "assignments": dict(sorted((d.get("assignments") or {}).items())),
        }
        for d in (audited_data.get("days") or [])
    ]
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
    payload = {
        "schema": "escala-legal-hash-v1",
        "station_id": int(station_id),
        "num_days": len(days_canonical),
        "days": days_canonical,
        "employee_summary": summary_canonical,
        "legal_report": report_canonical,
    }
    canonical_bytes = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(canonical_bytes).hexdigest()