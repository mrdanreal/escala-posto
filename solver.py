from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Optional
from ortools.sat.python import cp_model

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

    shift_by_name = {s.name: idx for idx, s in enumerate(shifts)}
    if not ignore_fixed_shift:
        for emp in employees:
            if emp.fixed_shift and emp.fixed_shift not in shift_by_name:
                raise ValueError(f"Turno fixo '{emp.fixed_shift}' de {emp.name} não existe.")

    shift_metrics = [compute_shift_metrics(s.start_min, s.end_min, s.break_minutes) for s in shifts]
    has_night_work = any(m["night_min"] > 0 for m in shift_metrics)
    has_rotation = ignore_fixed_shift or any(e.fixed_shift is None for e in employees)
    weekly_h = legal_weekly_hours_for_date(start_date)

    if has_rotation and len(shifts) >= 2 and has_night_work and not allow_8h_revezamento_cct:
        max_daily_min = 360
    elif weekly_h == 42.0 and allow_8h24_transition:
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
                f"de {max_daily_min/60:.2f}h (verifique redução noturna ou revezamento OJ 360)."
            )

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
                max_work = min(avail, 5)
                min_work = max(0, 5 - u_total) if u_af > 0 else min(avail, 5)
                if compensate_holidays_in_scale and hol_in_week:
                    worked_hol = sum(worked_day[e_idx, d] for d in hol_in_week)
                    model.Add(sum(worked_day[e_idx, d] for d in week_days) <= max_work - worked_hol)
                    model.Add(sum(worked_day[e_idx, d] for d in week_days) >= max(0, min_work) - worked_hol)
                else:
                    model.Add(sum(worked_day[e_idx, d] for d in week_days) >= min_work)
                    model.Add(sum(worked_day[e_idx, d] for d in week_days) <= max_work)

                model.Add(
                    sum(
                        work[e_idx, d, s_idx] * shift_metrics[s_idx]["units"]
                        for d in week_days
                        for s_idx in range(len(shifts))
                    ) <= weekly_limit_units
                )
            else:
                model.Add(sum(worked_day[e_idx, d] for d in week_days) <= min(avail, 5))
                model.Add(sum(worked_day[e_idx, d] for d in week_days) >= max(0, len(week_days) - 2 - u_total))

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
            "name": emp.name,
            "gender": emp.gender,
            "fixed_shift": "Sem turno fixo" if ignore_fixed_shift else (emp.fixed_shift or "Rodízio"),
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
        "legal_weekly_cap": legal_weekly_hours_for_date(start_date),
        "num_days": num_days,
        "lunch_alert_days": lunch_alerts,
        "shift_switches_total": shift_switches_total,
        "days": days_out,
        "employee_summary": emp_summary,
    }