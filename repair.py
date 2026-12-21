"""Reparo de escala em andamento (mid-month) com passado imutável e mínima perturbação.

Escada de implicação crescente:
  1. ``minimal``      — reparo mínimo: mexe no menor número de células/pessoas, CLT e turnos fixos rígidos.
  2. ``flex_fixed``   — Plano B: permite tirar frentista do turno fixo pontualmente (penalizado, nunca noturno >6h sem CCT).
  3. ``coverage_gap`` — Plano B: mantém a CLT intacta e minimiza o furo de cobertura, sinalizando necessidade de reforço externo.
  4. ``regenerate``   — regeneração completa do período restante (mantém passado e células fixadas pelo gerente).

Nenhum modo relaxa regra trabalhista: o que relaxa é preferência operacional (turno fixo) ou cobertura mínima,
sempre explícito na resposta.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Iterable, Optional, Union

from ortools.sat.python import cp_model

from solver import (
    ABSENCE_LABELS,
    CLOSED_DAY_LABEL,
    DEFAULT_MAX_12X36_SHIFT_MIN,
    REST_12X36_MIN,
    WEIGHT_CONSECUTIVE_6_DAYS,
    WEIGHT_DESIRED_DEFICIT,
    WEIGHT_DESIRED_ZERO_REINF,
    EmployeeConfig,
    ShiftConfig,
    compute_shift_metrics,
    is_employee_eligible_for_shift,
    legal_weekly_hours_for_date,
    overlap_units_in_24h,
    resolve_5x2_prev_boundary,
    resolve_12x36_prev_end_offset,
)

REPAIR_MODES = ("minimal", "flex_fixed", "coverage_gap", "regenerate")
REPAIR_LADDER = ("minimal", "flex_fixed", "coverage_gap")

REPAIR_MODE_LABELS = {
    "minimal": "Reparo mínimo",
    "flex_fixed": "Plano B — flexibilizar turno fixo pontualmente",
    "coverage_gap": "Plano B — CLT intacta com furo de cobertura sinalizado",
    "regenerate": "Regeneração completa do período restante",
}

_ABSENCE_VALUES = set(ABSENCE_LABELS.values())
_NON_WORK = {"FOLGA", "", CLOSED_DAY_LABEL, *_ABSENCE_VALUES}

Cell = Union[int, cp_model.IntVar]


def _absence_label_map(employees: list[EmployeeConfig], dates: list[date]) -> dict[tuple[str, str], str]:
    wanted = {dt.isoformat() for dt in dates}
    out: dict[tuple[str, str], str] = {}
    for emp in employees:
        for ab in emp.absences or []:
            s_raw = ab.get("start")
            if not s_raw:
                continue
            e_raw = ab.get("end") or s_raw
            a_type = str(ab.get("type", "folga")).lower()
            label = ABSENCE_LABELS.get(a_type, ABSENCE_LABELS["folga"])
            try:
                cur = date.fromisoformat(s_raw) if isinstance(s_raw, str) else s_raw
                end = date.fromisoformat(e_raw) if isinstance(e_raw, str) else e_raw
            except ValueError:
                continue
            while cur <= end:
                iso = cur.isoformat()
                if iso in wanted:
                    out[(emp.id, iso)] = label
                cur += timedelta(days=1)
    return out


def _long_night_shift_indices(shifts: list[ShiftConfig], metrics: list[dict], allow_8h_revezamento_cct: bool) -> set[int]:
    if allow_8h_revezamento_cct or len(shifts) < 2:
        return set()
    return {
        i for i, m in enumerate(metrics)
        if shifts[i].regime == "5x2" and m["night_min"] > 0 and m["computed_min"] > 360 + 0.01
    }


def plan_schedule_repair(
    days: list[dict],
    shifts: list[ShiftConfig],
    employees: list[EmployeeConfig],
    cutoff: date,
    mode: str = "minimal",
    pinned: Optional[dict[tuple[str, str], str]] = None,
    baseline_days: Optional[list[dict]] = None,
    closed_dates: Optional[Iterable[Union[str, date]]] = None,
    allow_8h_revezamento_cct: bool = False,
    prevent_24h_window_overtime: bool = True,
    allow_8h24_transition: bool = True,
    max_12x36_shift_minutes: int = DEFAULT_MAX_12X36_SHIFT_MIN,
    apply_reduced_hour_on_prorogation: bool = True,
    time_limit_s: float = 10.0,
) -> dict:
    """Propõe nova distribuição para dias >= cutoff (suporta regimes 5x2, 12x36 e misto sem cruzamento).

    ``days``          escala de trabalho (rascunho do gerente, já com as alterações dele).
    ``pinned``        células (employee_id, iso) que o gerente fixou e o motor não pode mudar.
    ``baseline_days`` escala que a equipe conhece (referência para mínima perturbação). Default: ``days``.
    """
    if mode not in REPAIR_MODES:
        raise ValueError(f"Modo de reparo inválido: {mode}.")
    if not days:
        raise ValueError("Escala vazia.")
    if not shifts or not employees:
        raise ValueError("Cadastre ao menos 1 turno e 1 frentista.")

    pinned = dict(pinned or {})
    baseline_days = baseline_days or days
    dates = [date.fromisoformat(d["date"]) for d in days]
    isos = [d["date"] for d in days]
    num_days = len(dates)
    closed_isos: set[str] = {
        cd.isoformat() if isinstance(cd, date) else str(cd)
        for cd in (closed_dates or [])
    }
    closed_indices = {d for d, iso in enumerate(isos) if iso in closed_isos or bool(days[d].get("is_closed"))}
    cut_idx = next((i for i, dt in enumerate(dates) if dt >= cutoff), num_days)
    if cut_idx >= num_days:
        raise ValueError("A data de corte está após o fim da escala: não há período futuro para reparar.")

    shift_idx = {s.name: i for i, s in enumerate(shifts)}
    metrics = [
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
    long_night = _long_night_shift_indices(shifts, metrics, allow_8h_revezamento_cct)
    absence_labels = _absence_label_map(employees, dates)
    work_assign = [dict(d.get("assignments") or {}) for d in days]
    base_assign = {d["date"]: dict(d.get("assignments") or {}) for d in baseline_days}

    weekly_cap = legal_weekly_hours_for_date(dates[0])
    max_daily_min = 504 if (weekly_cap == 42.0 and allow_8h24_transition) else 480
    max_daily_units = int(max_daily_min * 7)

    model = cp_model.CpModel()
    S = len(shifts)
    E = len(employees)
    work: dict[tuple[int, int, int], Cell] = {}
    wd: dict[tuple[int, int], Union[int, cp_model.LinearExpr]] = {}
    labels_fixed: dict[tuple[int, int], str] = {}
    free_cells: list[tuple[int, int]] = []
    relaxed_fixed: set[int] = set()

    for e, emp in enumerate(employees):
        fixed_idx = shift_idx.get(emp.fixed_shift) if emp.fixed_shift else None
        can_relax = (
            mode in ("flex_fixed", "coverage_gap")
            and fixed_idx is not None
            and fixed_idx not in long_night
        )
        if can_relax:
            relaxed_fixed.add(e)
        for d in range(num_days):
            iso = isos[d]
            label: Optional[str] = None
            if (emp.id, iso) in absence_labels:
                # Ausência registrada é fato (inclusive atestado retroativo): prevalece até no passado.
                label = absence_labels[(emp.id, iso)]
            elif d in closed_indices:
                label = CLOSED_DAY_LABEL
            elif d < cut_idx:
                label = str(work_assign[d].get(emp.id, "FOLGA") or "FOLGA")
            elif (emp.id, iso) in pinned:
                label = str(pinned[(emp.id, iso)] or "FOLGA")

            if label is not None:
                labels_fixed[(e, d)] = label
                s_hit = shift_idx.get(label)
                for s in range(S):
                    work[e, d, s] = 1 if s == s_hit else 0
                wd[e, d] = 0 if label in _NON_WORK else 1
                continue

            free_cells.append((e, d))
            vars_ = []
            for s in range(S):
                v = model.NewBoolVar(f"w_{e}_{d}_{s}")
                work[e, d, s] = v
                vars_.append(v)
                # Isolamento estrito de regime e cargo: nunca cruza 5x2/12x36 nem cargos incompatíveis em nenhum modo de reparo
                if shifts[s].regime != emp.work_regime or not is_employee_eligible_for_shift(emp, shifts[s]):
                    model.Add(v == 0)
                elif fixed_idx is not None and e not in relaxed_fixed and s != fixed_idx:
                    model.Add(v == 0)
                elif (fixed_idx is None or e in relaxed_fixed) and s in long_night and s != fixed_idx:
                    model.Add(v == 0)
            model.Add(sum(vars_) <= 1)
            wd[e, d] = sum(vars_)

    def _split(terms):
        const = 0
        var_terms = []
        for coef, x in terms:
            if isinstance(x, int):
                const += coef * x
            else:
                var_terms.append((coef, x))
        return const, var_terms

    def add_le(terms, rhs):
        # Restrição com parte fixa (passado/fixadas): o futuro absorve o que restar, sem tornar o
        # modelo inviável por violações que já ocorreram (essas ficam para a auditoria reportar).
        const, var_terms = _split(terms)
        if not var_terms:
            return
        lo = sum(min(0, c) for c, _ in var_terms)
        hi = sum(max(0, c) for c, _ in var_terms)
        bound = max(rhs - const, lo)
        if bound >= hi:
            return
        model.Add(sum(c * v for c, v in var_terms) <= bound)

    underwork_vars: list[cp_model.IntVar] = []

    def add_ge(terms, rhs, soft: bool = False):
        const, var_terms = _split(terms)
        if not var_terms:
            return
        lo = sum(min(0, c) for c, _ in var_terms)
        hi = sum(max(0, c) for c, _ in var_terms)
        bound = min(rhs - const, hi)
        if bound <= lo:
            return
        expr = sum(c * v for c, v in var_terms)
        if soft:
            gap = model.NewIntVar(0, bound - lo, f"under_{len(underwork_vars)}")
            underwork_vars.append(gap)
            model.Add(expr + gap >= bound)
        else:
            model.Add(expr >= bound)

    def wd_terms(e, d_list, coef=1):
        out = []
        for d in d_list:
            if isinstance(wd[e, d], int):
                out.append((coef, wd[e, d]))
            else:
                for s in range(S):
                    out.append((coef, work[e, d, s]))
        return out

    # 1. Cobertura mínima (rígida) e reforço desejado (soft) por dia da semana (futuro; dispensado em dias fechados)
    #    Quando min == 0 e desired == 0 no dia da semana, o turno está inativo e não recebe novas alocações.
    shortfall_vars: dict[tuple[int, int], cp_model.IntVar] = {}
    desired_deficit_vars: list[cp_model.IntVar] = []
    desired_zero_reinf_vars: list[cp_model.IntVar] = []
    for d in range(cut_idx, num_days):
        if d in closed_indices:
            continue
        wd_idx = dates[d].weekday()
        for s, sh in enumerate(shifts):
            min_req = sh.min_staff_for_weekday(wd_idx)
            des_req = sh.desired_staff_for_weekday(wd_idx)
            if min_req == 0 and des_req == 0:
                for e in range(E):
                    if not isinstance(work[e, d, s], int):
                        model.Add(work[e, d, s] == 0)
                continue
            if min_req > 0:
                terms = [(1, work[e, d, s]) for e in range(E)]
                if mode == "coverage_gap":
                    slack = model.NewIntVar(0, min_req, f"short_{d}_{s}")
                    shortfall_vars[d, s] = slack
                    terms.append((1, slack))
                add_ge(terms, min_req)

            extra_needed = des_req - min_req
            if extra_needed > 0:
                const, var_terms = _split([(1, work[e, d, s]) for e in range(E)])
                if var_terms and const < des_req:
                    max_def = max(0, des_req - const)
                    ddef = model.NewIntVar(0, max_def, f"des_def_{d}_{s}")
                    model.Add(sum(c * v for c, v in var_terms) + const + ddef >= des_req)
                    desired_deficit_vars.append(ddef)
                    if extra_needed >= 2 and const < min_req + 1:
                        no_reinf = model.NewBoolVar(f"des_noreinf_{d}_{s}")
                        model.Add(
                            sum(c * v for c, v in var_terms) + const + (min_req + 1 - const) * no_reinf
                            >= min_req + 1
                        )
                        desired_zero_reinf_vars.append(no_reinf)

    def _emp_has_active_shift_on_weekday(e: int, wd_idx: int) -> bool:
        emp = employees[e]
        fixed_idx = shift_idx.get(emp.fixed_shift) if emp.fixed_shift else None
        for s_i, sh_i in enumerate(shifts):
            if sh_i.regime != emp.work_regime:
                continue
            if not is_employee_eligible_for_shift(emp, sh_i):
                continue
            if fixed_idx is not None and e not in relaxed_fixed and s_i != fixed_idx:
                continue
            if (fixed_idx is None or e in relaxed_fixed) and s_i in long_night and s_i != fixed_idx:
                continue
            if not sh_i.is_inactive_on_weekday(wd_idx):
                return True
        return False

    # 2. 5x2 + teto semanal EC 141 (exclusivo 5x2; 12x36 compensa via 36h ininterruptas)
    #    Dias recorrentes sem operação contam como folga/DSR da 5x2 sem abater a semana para 4 dias.
    weeks: dict[tuple[int, int], list[int]] = {}
    for d, dt in enumerate(dates):
        iso_w = dt.isocalendar()
        weeks.setdefault((iso_w[0], iso_w[1]), []).append(d)

    for e, emp in enumerate(employees):
        if emp.work_regime != "5x2":
            continue
        for week_days in weeks.values():
            if all(d < cut_idx for d in week_days):
                continue
            wk_labels = {d: labels_fixed.get((e, d)) for d in week_days}
            u_af = sum(1 for lbl in wk_labels.values() if lbl in (ABSENCE_LABELS["ferias"], ABSENCE_LABELS["atestado"]))
            u_total = sum(1 for lbl in wk_labels.values() if lbl in _ABSENCE_VALUES)
            u_closed = sum(
                1 for d in week_days
                if (
                    d in closed_indices
                    and wk_labels.get(d) not in _ABSENCE_VALUES
                    and _emp_has_active_shift_on_weekday(e, dates[d].weekday())
                )
            )
            u_unavail = u_total + u_closed
            op_avail = sum(
                1 for d in week_days
                if (
                    wk_labels.get(d) not in _ABSENCE_VALUES
                    and d not in closed_indices
                    and (
                        _emp_has_active_shift_on_weekday(e, dates[d].weekday())
                        or (isinstance(wd[e, d], int) and wd[e, d] == 1)
                    )
                )
            )
            max_work = min(op_avail, max(0, 5 - u_af))
            if len(week_days) == 7:
                min_work = (
                    min(max_work, max(0, 5 - u_unavail))
                    if (u_af > 0 or u_closed > 0)
                    else min(op_avail, 5)
                )
                add_le(wd_terms(e, week_days), max_work)
                add_ge(wd_terms(e, week_days), min_work, soft=True)
                cap_units = int(legal_weekly_hours_for_date(dates[week_days[-1]]) * 60 * 7)
                eff_cap = int(cap_units * max(0, 5 - u_af) // 5) if u_af > 0 else cap_units
                add_le(
                    [(metrics[s]["units"], work[e, d, s]) for d in week_days for s in range(S)],
                    eff_cap,
                )
            else:
                is_first_partial = week_days[0] == 0
                prev_w_days = max(0, int(emp.prev_iso_week_days_worked or 0)) if is_first_partial else 0
                prev_w_units = max(0, int(emp.prev_iso_week_units_worked or 0)) if is_first_partial else 0
                max_work_partial = min(op_avail, max(0, 5 - u_af - prev_w_days))
                add_le(wd_terms(e, week_days), max_work_partial)
                add_ge(wd_terms(e, week_days), max(0, min(max_work_partial, len(week_days) - 2 - u_unavail)), soft=True)
                if is_first_partial and (prev_w_days > 0 or prev_w_units > 0):
                    cap_units = int(legal_weekly_hours_for_date(dates[week_days[-1]]) * 60 * 7)
                    eff_cap = int(cap_units * max(0, 5 - u_af) // 5) if u_af > 0 else cap_units
                    remaining_units = max(0, eff_cap - prev_w_units)
                    add_le(
                        [(metrics[s]["units"], work[e, d, s]) for d in week_days for s in range(S)],
                        remaining_units,
                    )

    # 3. Máximo 6 dias seguidos (OJ 410 — exclusivo 5x2) + penalidade soft para blocos de 6 dias seguidos
    run6_vars: list[cp_model.IntVar] = []

    def _add_run6_penalty(e: int, window_days, var_name: str) -> None:
        free_days = [d for d in window_days if not isinstance(wd[e, d], int)]
        if not free_days:
            return
        if any(isinstance(wd[e, d], int) and wd[e, d] == 0 for d in window_days):
            return
        run6 = model.NewBoolVar(var_name)
        model.Add(run6 >= sum(wd[e, d] for d in free_days) - (len(free_days) - 1))
        run6_vars.append(run6)

    for e, emp in enumerate(employees):
        if emp.work_regime != "5x2":
            continue
        k = emp.prev_consecutive_days
        if 1 <= k <= 6:
            add_le(wd_terms(e, range(min(num_days, 6 - k + 1))), 6 - k)
        if 1 <= k <= 5 and num_days >= 6 - k:
            _add_run6_penalty(e, range(6 - k), f"run6_prev_{e}")
        for d in range(num_days - 6):
            if d + 6 < cut_idx:
                continue
            add_le(wd_terms(e, range(d, d + 7)), 6)
        for d in range(num_days - 5):
            if d + 5 < cut_idx:
                continue
            _add_run6_penalty(e, range(d, d + 6), f"run6_{e}_{d}")

    # 4. Domingos (5x2: F 1x1, M 2x1; 12x36: F 1x1 rígido Art. 386 CLT)
    sundays = [d for d, dt in enumerate(dates) if dt.weekday() == 6]
    for e, emp in enumerate(employees):
        streak = emp.prev_sundays_streak
        if emp.gender.upper() == "F":
            if streak >= 1 and sundays:
                add_le(wd_terms(e, [sundays[0]]), 0)
            for i in range(len(sundays) - 1):
                add_le(wd_terms(e, [sundays[i], sundays[i + 1]]), 1)
        elif emp.work_regime == "5x2":
            if streak >= 2 and sundays:
                add_le(wd_terms(e, [sundays[0]]), 0)
            if streak >= 1 and len(sundays) >= 2:
                add_le(wd_terms(e, [sundays[0], sundays[1]]), 1)
            for i in range(len(sundays) - 2):
                add_le(wd_terms(e, [sundays[i], sundays[i + 1], sundays[i + 2]]), 2)

    # 5a. Interjornada 11h, Súmula 110 e janela móvel de 24h (exclusivo 5x2)
    first_pair_day = max(0, cut_idx - 3)
    for s1, sh1 in enumerate(shifts):
        if sh1.regime != "5x2":
            continue
        for s2, sh2 in enumerate(shifts):
            if sh2.regime != "5x2":
                continue
            violates_11h = (1440 + sh2.start_min) - sh1.end_min < 660
            violates_24h = False
            if prevent_24h_window_overtime:
                ov = overlap_units_in_24h(sh1.start_min, sh2.start_min, sh2.end_min, metrics[s2]["b_start"], metrics[s2]["b_end"])
                violates_24h = metrics[s1]["units"] + ov > max_daily_units
            for e, emp in enumerate(employees):
                if emp.work_regime != "5x2":
                    continue
                if violates_11h or violates_24h:
                    for d in range(first_pair_day, num_days - 1):
                        add_le([(1, work[e, d, s1]), (1, work[e, d + 1, s2])], 1)
                if (2880 + sh2.start_min) - sh1.end_min < 2100:
                    for d in range(first_pair_day, num_days - 2):
                        add_le([(1, work[e, d, s1])] + wd_terms(e, [d + 1], -1) + [(1, work[e, d + 2, s2])], 1)
                if (4320 + sh2.start_min) - sh1.end_min < 3540:
                    for d in range(first_pair_day, num_days - 3):
                        add_le(
                            [(1, work[e, d, s1])] + wd_terms(e, [d + 1, d + 2], -1) + [(1, work[e, d + 3, s2])],
                            1,
                        )

    # 5a-bound. Fronteira inicial 5x2 (11h / 24h / Súmula 110) com carryover
    if cut_idx <= 2:
        for e, emp in enumerate(employees):
            if emp.work_regime != "5x2":
                continue
            days_ago, prev_end, prev_s_idx = resolve_5x2_prev_boundary(emp, shifts, shift_idx)
            if prev_end is None or days_ago is None:
                continue
            for s2, sh2 in enumerate(shifts):
                if sh2.regime != "5x2":
                    continue
                if days_ago == 1:
                    if cut_idx <= 0 and num_days > 0:
                        if (sh2.start_min - prev_end) < 660:
                            add_le([(1, work[e, 0, s2])], 0)
                        elif prevent_24h_window_overtime and prev_s_idx is not None:
                            sh1 = shifts[prev_s_idx]
                            ov = overlap_units_in_24h(sh1.start_min, sh2.start_min, sh2.end_min, metrics[s2]["b_start"], metrics[s2]["b_end"])
                            if metrics[prev_s_idx]["units"] + ov > max_daily_units:
                                add_le([(1, work[e, 0, s2])], 0)
                    if cut_idx <= 1 and num_days >= 2 and (1440 + sh2.start_min) - prev_end < 2100:
                        add_le([(1, work[e, 1, s2])] + wd_terms(e, [0], -1), 0)
                    if cut_idx <= 2 and num_days >= 3 and (2880 + sh2.start_min) - prev_end < 3540:
                        add_le([(1, work[e, 2, s2])] + wd_terms(e, [0, 1], -1), 0)
                elif days_ago == 2:
                    if cut_idx <= 0 and num_days > 0 and (sh2.start_min - prev_end) < 2100:
                        add_le([(1, work[e, 0, s2])], 0)
                    if cut_idx <= 1 and num_days >= 2 and (1440 + sh2.start_min) - prev_end < 3540:
                        add_le([(1, work[e, 1, s2])] + wd_terms(e, [0], -1), 0)
                else:
                    if cut_idx <= 0 and num_days > 0 and (sh2.start_min - prev_end) < 3540:
                        add_le([(1, work[e, 0, s2])], 0)

    # 5b. Regime 12x36: nunca 2 dias seguidos + 36h ininterruptas + virada de mês (Art. 59-A CLT)
    first_12x36_pair = max(0, cut_idx - 2)
    for e, emp in enumerate(employees):
        if emp.work_regime != "12x36":
            continue
        prev_end_offset = resolve_12x36_prev_end_offset(emp, shifts, shift_idx)
        if prev_end_offset is not None:
            if emp.prev_consecutive_days >= 1 and cut_idx <= 0 and num_days > 0:
                add_le(wd_terms(e, [0]), 0)
            for d_bound in (0, 1):
                if d_bound < cut_idx or d_bound >= num_days:
                    continue
                for s, sh in enumerate(shifts):
                    if sh.regime == "12x36" and (d_bound * 1440 + sh.start_min) - prev_end_offset < REST_12X36_MIN:
                        add_le([(1, work[e, d_bound, s])], 0)
        for d in range(max(0, cut_idx - 1), num_days - 1):
            add_le(wd_terms(e, [d, d + 1]), 1)
        for s1, sh1 in enumerate(shifts):
            if sh1.regime != "12x36":
                continue
            for s2, sh2 in enumerate(shifts):
                if sh2.regime != "12x36":
                    continue
                if (2880 + sh2.start_min) - sh1.end_min < REST_12X36_MIN:
                    for d in range(first_12x36_pair, num_days - 2):
                        add_le(
                            [(1, work[e, d, s1])] + wd_terms(e, [d + 1], -1) + [(1, work[e, d + 2, s2])],
                            1,
                        )

    # 6. Objetivo
    penalties = []
    change_weight = 1 if mode == "regenerate" else 100
    touched_weight = 0 if mode == "regenerate" else 300
    for e, emp in enumerate(employees):
        emp_changes = []
        for (ce, d) in free_cells:
            if ce != e:
                continue
            base_val = str(base_assign.get(isos[d], {}).get(emp.id, "FOLGA") or "FOLGA")
            b_idx = shift_idx.get(base_val)
            if b_idx is not None:
                emp_changes.append(1 - work[e, d, b_idx])
            else:
                emp_changes.append(wd[e, d])
        if not emp_changes:
            continue
        penalties.append(change_weight * sum(emp_changes))
        if touched_weight:
            touched = model.NewBoolVar(f"touched_{e}")
            for ch in emp_changes:
                model.Add(touched >= ch)
            penalties.append(touched_weight * touched)

    deviation_terms = []
    for e in relaxed_fixed:
        f_idx = shift_idx[employees[e].fixed_shift]
        for (ce, d) in free_cells:
            if ce == e:
                for s in range(S):
                    if s != f_idx:
                        deviation_terms.append(work[e, d, s])
    if deviation_terms:
        penalties.append(400 * sum(deviation_terms))
    if shortfall_vars:
        penalties.append(10000 * sum(shortfall_vars.values()))
    if underwork_vars:
        penalties.append(250 * sum(underwork_vars))
    if desired_deficit_vars:
        penalties.append(WEIGHT_DESIRED_DEFICIT * sum(desired_deficit_vars))
    if desired_zero_reinf_vars:
        penalties.append(WEIGHT_DESIRED_ZERO_REINF * sum(desired_zero_reinf_vars))
    if run6_vars:
        penalties.append(WEIGHT_CONSECUTIVE_6_DAYS * sum(run6_vars))

    if mode == "regenerate" and S > 1:
        for e, emp in enumerate(employees):
            if emp.fixed_shift:
                continue
            for d in range(max(cut_idx - 1, 0), num_days - 1):
                for s1 in range(S):
                    for s2 in range(S):
                        a, b = work[e, d, s1], work[e, d + 1, s2]
                        if s1 == s2 or isinstance(a, int) and isinstance(b, int):
                            continue
                        if isinstance(a, int) and a == 0 or isinstance(b, int) and b == 0:
                            continue
                        sw = model.NewBoolVar(f"sw_{e}_{d}_{s1}_{s2}")
                        lits = [x for x in (a, b) if not isinstance(x, int)]
                        model.Add(sum(lits) - len(lits) + 1 <= sw)
                        penalties.append(6 * sw)

    if penalties:
        model.Minimize(sum(penalties))

    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = time_limit_s
    solver.parameters.num_search_workers = 8
    status = solver.Solve(model)
    if status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        return {
            "feasible": False,
            "timed_out": status == cp_model.UNKNOWN,
            "mode": mode,
            "mode_label": REPAIR_MODE_LABELS[mode],
            "cutoff_date": dates[cut_idx].isoformat(),
        }

    active_ids = {emp.id for emp in employees}
    new_days = []
    for d in range(num_days):
        assign = dict(work_assign[d])
        for e, emp in enumerate(employees):
            if (e, d) in labels_fixed:
                assign[emp.id] = labels_fixed[(e, d)]
                continue
            val = "FOLGA"
            for s in range(S):
                if solver.Value(work[e, d, s]) == 1:
                    val = shifts[s].name
                    break
            assign[emp.id] = val
        if d >= cut_idx:
            for eid in list(assign.keys()):
                if eid not in active_ids:
                    assign[eid] = CLOSED_DAY_LABEL if d in closed_indices else "FOLGA"
        new_days.append({"date": isos[d], "assignments": assign})

    shortfall = []
    for (d, s), var in shortfall_vars.items():
        missing = solver.Value(var)
        if missing > 0:
            shortfall.append({
                "date": isos[d],
                "date_br": dates[d].strftime("%d/%m/%Y"),
                "shift": shifts[s].name,
                "missing": int(missing),
            })
    fixed_deviations = []
    for e in relaxed_fixed:
        emp = employees[e]
        for d in range(cut_idx, num_days):
            val = new_days[d]["assignments"].get(emp.id)
            if val in shift_idx and val != emp.fixed_shift and (e, d) not in labels_fixed:
                fixed_deviations.append({
                    "employee_id": emp.id,
                    "employee_name": emp.name,
                    "date": isos[d],
                    "date_br": dates[d].strftime("%d/%m/%Y"),
                    "fixed_shift": emp.fixed_shift,
                    "assigned_shift": val,
                })

    return {
        "feasible": True,
        "mode": mode,
        "mode_label": REPAIR_MODE_LABELS[mode],
        "optimal": status == cp_model.OPTIMAL,
        "cutoff_date": dates[cut_idx].isoformat(),
        "days": new_days,
        "coverage_shortfall": shortfall,
        "fixed_shift_deviations": fixed_deviations,
    }


def _issue_key(issue: dict) -> tuple:
    return (issue.get("code"), issue.get("employee_id"), issue.get("date"), issue.get("shift"))


def coverage_candidates(
    schedule_data: dict,
    draft_days: list[dict],
    shifts: list[ShiftConfig],
    employees: list[EmployeeConfig],
    target_iso: str,
    target_shift: str,
) -> dict:
    """Assistente pontual: quem pode cobrir ``target_shift`` em ``target_iso`` sem criar nova infração?"""
    from solver import audit_schedule_consistency

    target_shift_obj = next((s for s in shifts if s.name == target_shift), None)
    if not target_shift_obj:
        raise ValueError(f"Turno '{target_shift}' não existe neste posto.")
    by_date = {d["date"]: dict(d.get("assignments") or {}) for d in draft_days}
    base_days = [
        {"date": d["date"], "assignments": by_date.get(d["date"], dict(d.get("assignments") or {}))}
        for d in schedule_data.get("days") or []
    ]
    if target_iso not in {d["date"] for d in base_days}:
        raise ValueError("Data fora do período da escala.")
    orig_target = next((d for d in (schedule_data.get("days") or []) if d.get("date") == target_iso), None)
    if orig_target and orig_target.get("is_closed"):
        raise ValueError("Posto fechado nesta data — não há necessidade de cobertura.")
    if target_shift_obj.is_inactive_on_weekday(date.fromisoformat(target_iso).weekday()):
        raise ValueError(f"Turno '{target_shift}' não opera neste dia da semana (mínimo 0) — não há necessidade de cobertura.")

    before = audit_schedule_consistency(schedule_data, shifts, employees, override_days=base_days)
    before_keys = {_issue_key(i) for i in before["consistency"]["issues"]}
    worked_days = {e["id"]: e.get("days_worked", 0) for e in before.get("employee_summary", [])}
    absences = _absence_label_map(employees, [date.fromisoformat(target_iso)])
    target_day = next(d for d in base_days if d["date"] == target_iso)

    candidates = []
    for emp in employees:
        if emp.work_regime != target_shift_obj.regime:
            continue
        if not is_employee_eligible_for_shift(emp, target_shift_obj):
            continue
        current = str(target_day["assignments"].get(emp.id, "FOLGA") or "FOLGA")
        if current == target_shift:
            continue
        if (emp.id, target_iso) in absences or current in _ABSENCE_VALUES:
            continue
        trial = [
            {"date": d["date"], "assignments": {**d["assignments"], emp.id: target_shift}} if d["date"] == target_iso else d
            for d in base_days
        ]
        after = audit_schedule_consistency(schedule_data, shifts, employees, override_days=trial)
        new_issues = [i for i in after["consistency"]["issues"] if _issue_key(i) not in before_keys]
        new_errors = [i for i in new_issues if i["severity"] == "error"]
        new_warnings = [i for i in new_issues if i["severity"] != "error"]
        candidates.append({
            "employee_id": emp.id,
            "employee_name": emp.name,
            "work_regime": emp.work_regime,
            "primary_role": emp.primary_role,
            "allowed_roles": list(emp.allowed_roles),
            "current": current,
            "move_type": "folga_para_turno" if current == "FOLGA" else "troca_de_turno",
            "fixed_shift": emp.fixed_shift or "",
            "days_worked": worked_days.get(emp.id, 0),
            "ok": not new_errors,
            "new_errors": [i["message"] for i in new_errors],
            "new_warnings": [i["message"] for i in new_warnings],
        })
    candidates.sort(key=lambda c: (
        not c["ok"],
        len(c["new_errors"]),
        len(c["new_warnings"]),
        c["move_type"] != "folga_para_turno",
        c["days_worked"],
        c["employee_name"],
    ))
    return {
        "date": target_iso,
        "shift": target_shift,
        "candidates": candidates,
        "ok_count": sum(1 for c in candidates if c["ok"]),
    }


def diff_schedules(
    before_days: list[dict],
    after_days: list[dict],
    employee_names: dict[str, str],
    from_iso: Optional[str] = None,
) -> dict:
    """Antes × Depois por pessoa ("quem precisa ser avisado")."""
    after_by_date = {d["date"]: d.get("assignments") or {} for d in after_days}
    before_by_date = {d["date"]: d.get("assignments") or {} for d in before_days}
    per_emp: dict[str, list[dict]] = {}
    total = 0
    for iso in sorted(set(before_by_date) | set(after_by_date)):
        if from_iso and iso < from_iso:
            continue
        b = before_by_date.get(iso, {})
        a = after_by_date.get(iso, {})
        for eid in set(b) | set(a):
            bv = str(b.get(eid, "FOLGA") or "FOLGA")
            av = str(a.get(eid, "FOLGA") or "FOLGA")
            if bv == av:
                continue
            total += 1
            per_emp.setdefault(eid, []).append({
                "date": iso,
                "date_br": date.fromisoformat(iso).strftime("%d/%m/%Y"),
                "before": bv,
                "after": av,
            })
    affected = [
        {
            "employee_id": eid,
            "employee_name": employee_names.get(eid, eid),
            "active": eid in employee_names,
            "changes": sorted(changes, key=lambda c: c["date"]),
        }
        for eid, changes in per_emp.items()
    ]
    affected.sort(key=lambda a: (not a["active"], a["changes"][0]["date"], a["employee_name"]))
    return {"total_changes": total, "affected_employees": affected}
