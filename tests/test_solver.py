from datetime import date
import pytest

from solver import EmployeeConfig, ShiftConfig, generate_schedule


def _default_shifts():
    return [
        ShiftConfig("Manhã", "05:00", "13:00", break_minutes=60, min_staff=2),
        ShiftConfig("Tarde", "13:00", "22:00", break_minutes=60, min_staff=2),
    ]


def _default_team():
    return [
        EmployeeConfig("E1", "Carlos", "M", "Manhã"),
        EmployeeConfig("E2", "João", "M", "Manhã"),
        EmployeeConfig("E3", "Ana", "F", "Manhã"),
        EmployeeConfig("E4", "Mariana", "F", "Manhã"),
        EmployeeConfig("E5", "Pedro", "M", "Tarde"),
        EmployeeConfig("E6", "Lucas", "M", "Tarde"),
        EmployeeConfig("E7", "Rafael", "M", "Tarde"),
        EmployeeConfig("E8", "Juliana", "F", "Tarde"),
        EmployeeConfig("E9", "Beatriz", "F", "Tarde"),
    ]


def test_escala_basica_5x2_e_regras_clt():
    res = generate_schedule(_default_team(), _default_shifts(), date(2026, 12, 21), num_days=35)
    assert res["num_days"] == 35
    assert res["legal_weekly_cap"] == 42.0

    for d in res["days"]:
        assert d["shift_counts"]["Manhã"] >= 2
        assert d["shift_counts"]["Tarde"] >= 2

    for emp_sum in res["employee_summary"]:
        assert emp_sum["max_consecutive_days"] <= 6
        assert emp_sum["max_weekly_hours"] <= 42.0

    sundays = [d for d in res["days"] if d["is_sunday"]]
    for emp in _default_team():
        worked_sun = [1 if d["assignments"][emp.id] not in ("FOLGA",) else 0 for d in sundays]
        if emp.gender == "F":
            for i in range(len(worked_sun) - 1):
                assert worked_sun[i] + worked_sun[i + 1] <= 1
        else:
            for i in range(len(worked_sun) - 2):
                assert worked_sun[i] + worked_sun[i + 1] + worked_sun[i + 2] <= 2


def test_continuidade_virada_de_mes():
    team = _default_team()
    team[2].prev_sundays_streak = 1    # Ana (F) trabalhou último domingo -> 1º domingo folga
    team[0].prev_sundays_streak = 2    # Carlos (M) trabalhou 2 últimos -> 1º domingo folga
    team[4].prev_consecutive_days = 6  # Pedro trabalhou 6 dias seguidos -> dia 0 folga

    res = generate_schedule(team, _default_shifts(), date(2026, 12, 21), num_days=35)
    first_sunday = next(d for d in res["days"] if d["is_sunday"])
    assert first_sunday["assignments"]["E3"] == "FOLGA"
    assert first_sunday["assignments"]["E1"] == "FOLGA"
    assert res["days"][0]["assignments"]["E5"] == "FOLGA"


def test_rodizio_sem_turno_fixo_bloqueia_troca_ilegal():
    res = generate_schedule(
        _default_team(),
        _default_shifts(),
        date(2026, 12, 21),
        num_days=35,
        ignore_fixed_shift=True,
        prevent_24h_window_overtime=True,
    )
    for emp in _default_team():
        seq = [d["assignments"][emp.id] for d in res["days"]]
        for i in range(len(seq) - 1):
            assert not (seq[i] == "Tarde" and seq[i + 1] == "Manhã")
        for i in range(len(seq) - 2):
            assert not (seq[i] == "Tarde" and seq[i + 1] == "FOLGA" and seq[i + 2] == "Manhã")


def test_janela_24h_bloqueia_hora_extra():
    shifts = [
        ShiftConfig("A", "10:00", "18:00", break_minutes=60, min_staff=1),
        ShiftConfig("B", "06:00", "14:00", break_minutes=60, min_staff=1),
    ]
    emps = [EmployeeConfig(f"E{i}", f"F{i}", "M", None) for i in range(1, 5)]
    res = generate_schedule(emps, shifts, date(2026, 12, 21), num_days=35, ignore_fixed_shift=True, prevent_24h_window_overtime=True)
    for emp in emps:
        seq = [d["assignments"][emp.id] for d in res["days"]]
        for i in range(len(seq) - 1):
            assert not (seq[i] == "A" and seq[i + 1] == "B")


def test_ausencias_ferias_atestado_e_folga_solicitada():
    team = _default_team()
    team[1].absences = [{"start": "2026-12-21", "end": "2027-01-03", "type": "ferias"}]
    team[7].absences = [{"start": "2026-12-23", "end": "2026-12-24", "type": "atestado"}]
    team[4].absences = [{"start": "2026-12-28", "end": "2026-12-28", "type": "folga"}]

    res = generate_schedule(team, _default_shifts(), date(2026, 12, 21), num_days=35)
    for d in res["days"]:
        if "2026-12-21" <= d["date"] <= "2027-01-03":
            assert d["assignments"]["E2"] == "FÉRIAS"
        if d["date"] in ("2026-12-23", "2026-12-24"):
            assert d["assignments"]["E8"] == "ATESTADO"
        if d["date"] == "2026-12-28":
            assert d["assignments"]["E5"] == "FOLGA SOLIC."


def test_reducao_noturna_ec141_2027():
    shifts = [ShiftConfig("Madrugada", "22:00", "30:00", break_minutes=60, min_staff=2)]
    emps = [
        EmployeeConfig("E1", "M1", "M", "Madrugada"),
        EmployeeConfig("E2", "M2", "M", "Madrugada"),
        EmployeeConfig("E3", "F1", "F", "Madrugada"),
        EmployeeConfig("E4", "F2", "F", "Madrugada"),
    ]
    res = generate_schedule(emps, shifts, date(2027, 12, 20), num_days=35)
    assert res["legal_weekly_cap"] == 40.0
    for s in res["employee_summary"]:
        assert s["night_hours"] > 0
        assert s["max_weekly_hours"] <= 40.0