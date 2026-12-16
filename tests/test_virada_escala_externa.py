"""Testes da virada de escala vigente externa (Caminho B):
- Fronteira 5x2: interjornada 11h, janela 24h e Súmula 110 (35h/59h) em solver e repair
- Semana ISO parcial (start_date != segunda-feira) com limite 5x2 e teto EC 141
- 12x36 noturno no dia -2 (bloqueando turno diurno no dia 0 por < 36h)
- carryover_snapshot persistido em schedules.result_json isolando reparo mid-month
- audit_schedule_consistency e coverage_candidates conscientes da fronteira + retrocompatibilidade de hashes
- compute_carryover_for_station priorizando escalas published sobre draft
"""

from datetime import date

from repair import coverage_candidates, plan_schedule_repair
from solver import (
    EmployeeConfig,
    ShiftConfig,
    audit_schedule_consistency,
    build_carryover_snapshot,
    compute_schedule_legal_hash,
    generate_schedule,
    verify_schedule_legal_hash,
)
from test_api import _load_app_with_tmp_db


def test_5x2_fronteira_interjornada_11h_e_sumula_110_no_solver_e_reparo():
    shifts = [
        ShiftConfig("Manhã", "06:00", "14:00", 60, 1),
        ShiftConfig("Tarde", "14:00", "22:00", 60, 1),
        ShiftConfig("Noite", "22:00", "30:00", 60, 1),
    ]
    # E1 (variável): trabalhou Tarde (14h-22h) ontem (day -1, offset = -1440 + 1320 = -120) -> 06h daria 8h (< 11h!)
    # E2 (variável): trabalhou Noite (22h-30h) anteontem (day -2) e folgou ontem (day -1, offset = -2880 + 1800 = -1080) -> 06h daria 24h (< 35h Súmula 110!)
    employees = [
        EmployeeConfig("E1", "Carlos", "M", None, prev_consecutive_days=1, prev_last_shift_end_offset_min=-120),
        EmployeeConfig("E2", "Bruno", "M", None, prev_consecutive_days=0, prev_last_shift_end_offset_min=-1080),
        EmployeeConfig("E3", "Ana", "F", "Manhã"),
        EmployeeConfig("E4", "Bia", "F", "Manhã"),
        EmployeeConfig("E5", "Pedro", "M", "Tarde"),
        EmployeeConfig("E6", "Lucas", "M", "Tarde"),
        EmployeeConfig("E7", "Rafael", "M", "Noite"),
        EmployeeConfig("E8", "Diego", "M", "Noite"),
    ]
    res = generate_schedule(
        employees=employees,
        shifts=shifts,
        start_date=date(2027, 1, 4),
        num_days=35,
        allow_8h_revezamento_cct=True,
    )
    res["carryover_snapshot"] = build_carryover_snapshot(employees, source="external_manual")

    # E1 não pode abrir Manhã no dia 0 (8h < 11h)
    assert res["days"][0]["assignments"]["E1"] != "Manhã"
    # E2 não pode abrir Manhã no dia 0 (24h < 35h Súmula 110) nem Tarde no dia 0 (32h < 35h Súmula 110!)
    assert res["days"][0]["assignments"]["E2"] not in ("Manhã", "Tarde")

    audited = audit_schedule_consistency(res, shifts, employees)
    assert audited["consistency"]["error_count"] == 0

    # Reparo com corte no dia 0 também respeita 11h e Súmula 110 na fronteira
    plan = plan_schedule_repair(
        res["days"],
        shifts,
        employees,
        cutoff=date(2027, 1, 4),
        mode="regenerate",
        allow_8h_revezamento_cct=True,
    )
    assert plan["feasible"] is True
    assert plan["days"][0]["assignments"]["E1"] != "Manhã"
    assert plan["days"][0]["assignments"]["E2"] not in ("Manhã", "Tarde")


def test_semana_iso_parcial_respeita_5x2_e_teto_ec141_no_solver_reparo_e_auditoria():
    shifts = [
        ShiftConfig("Manhã", "06:00", "15:00", 60, 1),  # 8h efetivas = 3360 unidades
        ShiftConfig("Tarde", "14:00", "23:00", 60, 1),
    ]
    # Quarta-feira 06/01/2027: 1ª semana ISO tem 5 dias (qua..dom). E1 já trabalhou seg e ter (2d = 16h)
    # E2 já trabalhou seg, ter e folgou? Não, 3 dias não cabem antes de quarta, então testamos quinta 07/01 com 3 dias (seg, ter, qua)
    employees = [
        EmployeeConfig(
            "E1", "Carlos", "M", "Manhã",
            prev_consecutive_days=3,
            prev_iso_week_days_worked=3,
            prev_iso_week_units_worked=3 * 480 * 7,  # 24h já trabalhadas na semana
        ),
        EmployeeConfig("E2", "Bruno", "M", "Manhã"),
        EmployeeConfig("E3", "Ana", "F", "Manhã"),
        EmployeeConfig("E4", "Pedro", "M", "Tarde"),
        EmployeeConfig("E5", "Lucas", "M", "Tarde"),
        EmployeeConfig("E6", "Bia", "F", "Tarde"),
    ]
    res = generate_schedule(
        employees=employees,
        shifts=shifts,
        start_date=date(2027, 1, 7),  # Quinta-feira (fatia: qui, sex, sab, dom = 4 dias)
        num_days=35,
    )
    res["carryover_snapshot"] = build_carryover_snapshot(employees, source="external_manual")

    # E1 já tinha 3 dias na semana ISO -> na fatia qui..dom só pode trabalhar no máximo 2 dias (3 + 2 = 5)
    e1_first_week = sum(1 for d in res["days"][:4] if d["assignments"]["E1"] != "FOLGA")
    assert e1_first_week <= 2

    audited = audit_schedule_consistency(res, shifts, employees)
    assert audited["consistency"]["error_count"] == 0

    # Edição manual forçando E1 a trabalhar 3 dias na fatia (3 + 3 = 6 dias e 48h > 42h) -> auditoria acusa erro!
    bad_days = [
        {"date": d["date"], "assignments": dict(d["assignments"])}
        for d in res["days"]
    ]
    for i in range(3):
        bad_days[i]["assignments"]["E1"] = "Manhã"
    bad_audit = audit_schedule_consistency(res, shifts, employees, override_days=bad_days)
    codes = {iss["code"] for iss in bad_audit["consistency"]["issues"] if iss["employee_id"] == "E1"}
    assert "WEEKLY_5X2" in codes
    assert "WEEKLY_HOURS_CAP" in codes

    # Reparo com corte no dia 0 também respeita <= 2 dias na fatia
    plan = plan_schedule_repair(res["days"], shifts, employees, cutoff=date(2027, 1, 7), mode="regenerate")
    assert plan["feasible"] is True
    e1_rep_week = sum(1 for d in plan["days"][:4] if d["assignments"]["E1"] != "FOLGA")
    assert e1_rep_week <= 2


def test_12x36_noturno_anteontem_bloqueia_diurno_dia_0_no_solver_e_auditoria():
    shifts = [
        ShiftConfig("Dia 12x36", "07:00", "19:00", 60, 1, regime="12x36"),
        ShiftConfig("Noite 12x36", "19:00", "31:00", 60, 1, regime="12x36"),
    ]
    # M1 trabalhou Noite 12x36 (19:00-31:00) no dia -2 e folgou no dia -1:
    # prev_consecutive_days = 0, prev_last_shift_end_offset_min = -2880 + 1860 = -1020 (07:00 de ontem)
    # No dia 0, Dia 12x36 (07:00 = 420) daria apenas 420 - (-1020) = 1440 min (24h < 36h) -> PROIBIDO!
    employees = [
        EmployeeConfig("M1", "Marcos", "M", None, work_regime="12x36", prev_consecutive_days=0, prev_last_shift_end_offset_min=-1020),
        EmployeeConfig("M2", "Paulo", "M", None, work_regime="12x36"),
        EmployeeConfig("M3", "Carlos", "M", None, work_regime="12x36"),
        EmployeeConfig("F1", "Carla", "F", None, work_regime="12x36", prev_sundays_streak=1),
        EmployeeConfig("F2", "Lia", "F", None, work_regime="12x36"),
    ]
    res = generate_schedule(
        employees=employees,
        shifts=shifts,
        start_date=date(2027, 1, 4),
        num_days=31,
        regime_12x36_legal_basis="acordo_individual",
    )
    res["carryover_snapshot"] = build_carryover_snapshot(employees, source="external_manual")

    assert res["days"][0]["assignments"]["M1"] != "Dia 12x36"
    first_sun = next(d for d in res["days"] if d["is_sunday"])
    assert first_sun["assignments"]["F1"] == "FOLGA"

    audited = audit_schedule_consistency(res, shifts, employees)
    assert audited["consistency"]["error_count"] == 0

    # Edição manual forçando M1 em Dia 12x36 no dia 0 e F1 trabalhando no 1º domingo -> auditoria detecta ambos!
    bad_days = [{"date": d["date"], "assignments": dict(d["assignments"])} for d in res["days"]]
    bad_days[0]["assignments"]["M1"] = "Dia 12x36"
    sun_idx = next(i for i, d in enumerate(res["days"]) if d["is_sunday"])
    bad_days[sun_idx]["assignments"]["F1"] = "Noite 12x36"
    bad_audit = audit_schedule_consistency(res, shifts, employees, override_days=bad_days)
    m1_codes = {iss["code"] for iss in bad_audit["consistency"]["issues"] if iss["employee_id"] == "M1"}
    f1_codes = {iss["code"] for iss in bad_audit["consistency"]["issues"] if iss["employee_id"] == "F1"}
    assert "REST_36H_VIOLATION" in m1_codes
    assert "SUNDAY_STREAK" in f1_codes


def test_auditoria_e_coverage_candidates_detectam_violacao_fronteira_e_preservam_hash_legado():
    shifts = [
        ShiftConfig("Manhã", "06:00", "14:00", 60, 1),
        ShiftConfig("Tarde", "14:00", "22:00", 60, 1),
    ]
    employees = [
        EmployeeConfig("E1", "Ana", "F", "Manhã", prev_sundays_streak=1),
        EmployeeConfig("E2", "Carlos", "M", "Manhã", prev_consecutive_days=6),
        EmployeeConfig("E3", "Bruno", "M", "Manhã"),
        EmployeeConfig("E4", "Pedro", "M", "Tarde"),
        EmployeeConfig("E5", "Lucas", "M", "Tarde"),
        EmployeeConfig("E6", "Bia", "F", "Tarde"),
    ]
    res = generate_schedule(
        employees=employees,
        shifts=shifts,
        start_date=date(2027, 1, 4),
        num_days=35,
    )
    # 1. Retrocompatibilidade de hash: escala legada sem carryover_snapshot mantém hash estável
    audited_legacy = audit_schedule_consistency(res, shifts, employees)
    legacy_hash = compute_schedule_legal_hash(1, audited_legacy)
    assert verify_schedule_legal_hash(1, audited_legacy, legacy_hash)

    # 2. Com carryover_snapshot presente: hash da escala conforme permanece válido e violações manuais são barradas
    res_snap = {**res, "carryover_snapshot": build_carryover_snapshot(employees, source="external_manual")}
    audited_snap = audit_schedule_consistency(res_snap, shifts, employees)
    assert audited_snap["consistency"]["error_count"] == 0
    assert verify_schedule_legal_hash(1, audited_snap, legacy_hash)

    # coverage_candidates no dia 0 (Carlos tem 6 dias seguidos) e no 1º domingo (Ana tem streak=1)
    cands_day0 = coverage_candidates(res_snap, res_snap["days"], shifts, employees, res_snap["days"][0]["date"], "Manhã")
    carlos_cand = next(c for c in cands_day0["candidates"] if c["employee_id"] == "E2")
    assert carlos_cand["ok"] is False
    assert any("6 dias" in err or "7 dias" in err for err in carlos_cand["new_errors"])

    first_sun_iso = next(d["date"] for d in res_snap["days"] if d["is_sunday"])
    cands_sun = coverage_candidates(res_snap, res_snap["days"], shifts, employees, first_sun_iso, "Manhã")
    ana_cand = next(c for c in cands_sun["candidates"] if c["employee_id"] == "E1")
    assert ana_cand["ok"] is False
    assert any("domingos seguidos" in err for err in ana_cand["new_errors"])


def test_api_carryover_prioriza_published_sobre_draft_e_snapshot_isola_reparo_mid_month(tmp_path):
    _, _, client = _load_app_with_tmp_db(tmp_path)

    # Login como admin seed
    r_login = client.post("/api/login", json={"username": "admin", "password": "SenhaForte123"})
    assert r_login.status_code == 200
    st_id = client.get("/api/stations").json()[0]["id"]
    cfg = client.get(f"/api/stations/{st_id}/config").json()
    shifts = cfg["shifts"]
    emps = cfg["employees"]

    # Marca Ana (primeira mulher) com prev_sundays_streak=1 vindo de escala externa em Jan (04/01 a 02/02 = 30d -> termina ter 02/02)
    woman = next(e for e in emps if e["gender"] == "F")
    emps_jan = [
        {**e, "prev_sundays_streak": 1 if e["id"] == woman["id"] else 0, "prev_consecutive_days": 0}
        for e in emps
    ]
    r_jan_pub = client.post(
        f"/api/stations/{st_id}/generate",
        json={
            "start_date": "2027-01-04",
            "num_days": 30,  # 04/01 (seg) a 02/02 (ter) -> próx início 03/02 (quarta = semana ISO parcial!)
            "holidays": [],
            "shifts": shifts,
            "employees": emps_jan,
            "carryover_source": "external_manual",
        },
    )
    assert r_jan_pub.status_code == 200
    jan_pub = r_jan_pub.json()
    jan_pub_id = jan_pub["schedule_id"]
    assert jan_pub["carryover_snapshot"]["source"] == "external_manual"
    assert jan_pub["carryover_snapshot"]["by_employee"][woman["id"]]["prev_sundays_streak"] == 1
    first_sun_jan = next(d for d in jan_pub["days"] if d["is_sunday"])
    assert first_sun_jan["assignments"][woman["id"]] == "FOLGA"

    # Publica a escala de Janeiro
    r_pub = client.post(f"/api/schedules/{jan_pub_id}/publish")
    assert r_pub.status_code == 200

    # Gera um RASCUNHO (draft) mais recente cobrindo exatamente o mesmo período (sem publicar)
    r_jan_draft = client.post(
        f"/api/stations/{st_id}/generate",
        json={
            "start_date": "2027-01-04",
            "num_days": 30,
            "holidays": [],
            "shifts": shifts,
            "employees": [{**e, "prev_sundays_streak": 0, "prev_consecutive_days": 0} for e in emps],
            "carryover_source": "none",
        },
    )
    assert r_jan_draft.status_code == 200
    jan_draft_id = r_jan_draft.json()["schedule_id"]
    assert jan_draft_id > jan_pub_id

    # Consulta carryover para 03/02/2027 (quarta-feira): DEVE priorizar a escala published (jan_pub_id), não o draft!
    r_co = client.get(f"/api/stations/{st_id}/carryover?start_date=2027-02-03")
    assert r_co.status_code == 200
    co = r_co.json()
    assert co["found"] is True
    assert co["source_schedule_id"] == jan_pub_id
    assert co["source_status"] == "published"
    # Como 03/02 é quarta-feira, deve calcular dias e unidades da semana ISO parcial (seg 01/02 e ter 02/02)
    any_partial = any(c["prev_iso_week_days_worked"] > 0 and c["prev_iso_week_units_worked"] > 0 for c in co["carryover"].values())
    assert any_partial is True

    # Agora gera Fevereiro sobrescrevendo employees.prev_* no banco (com prev_sundays_streak=0 para a mulher!)
    emps_fev = [
        {
            **e,
            "prev_sundays_streak": 0,
            "prev_consecutive_days": 0,
            "prev_last_shift_end_offset_min": None,
            "prev_iso_week_days_worked": co["carryover"][e["id"]]["prev_iso_week_days_worked"],
            "prev_iso_week_units_worked": co["carryover"][e["id"]]["prev_iso_week_units_worked"],
        }
        for e in emps
    ]
    r_fev = client.post(
        f"/api/stations/{st_id}/generate",
        json={
            "start_date": "2027-02-03",
            "num_days": 30,
            "holidays": [],
            "shifts": shifts,
            "employees": emps_fev,
            "carryover_source": "internal_schedule",
            "carryover_source_schedule_id": jan_pub_id,
            "carryover_source_status": "published",
            "carryover_source_end_date": "2027-02-02",
        },
    )
    assert r_fev.status_code == 200
    fev_data = r_fev.json()
    assert fev_data["carryover_snapshot"]["source"] == "internal_schedule"
    assert fev_data["carryover_snapshot"]["source_schedule_id"] == jan_pub_id

    # Agora repara a escala de JANEIRO (jan_pub_id) com corte no 1º dia:
    # mesmo com employees.prev_sundays_streak == 0 no banco (sobrescrito por Fevereiro),
    # o reparo DEVE usar o carryover_snapshot de Janeiro e manter a mulher de folga no 1º domingo!
    r_rep = client.post(
        f"/api/schedules/{jan_pub_id}/repair/plan",
        json={
            "mode": "regenerate",
            "cutoff_date": "2027-01-04",
            "days": [{"date": d["date"], "assignments": d["assignments"]} for d in jan_pub["days"]],
        },
    )
    assert r_rep.status_code == 200
    rep = r_rep.json()
    assert rep["feasible"] is True
    rep_first_sun = next(d for d in rep["days"] if d["date"] == first_sun_jan["date"])
    assert rep_first_sun["assignments"][woman["id"]] == "FOLGA"
