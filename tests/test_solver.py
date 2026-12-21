from datetime import date
import pytest

from solver import EmployeeConfig, ShiftConfig, audit_schedule_consistency, compute_schedule_legal_hash, generate_schedule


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


def test_validacoes_turnos_duplicados_nomes_vazios_e_min_staff():
    team = _default_team()
    with pytest.raises(ValueError, match="duplicados"):
        generate_schedule(
            team,
            [
                ShiftConfig("Manhã", "05:00", "13:00", break_minutes=60, min_staff=1),
                ShiftConfig("Manhã", "13:00", "21:00", break_minutes=60, min_staff=1),
            ],
            date(2026, 12, 21),
            num_days=30,
        )

    with pytest.raises(ValueError, match="nome preenchido"):
        generate_schedule(
            team,
            [ShiftConfig("   ", "05:00", "13:00", break_minutes=60, min_staff=1)],
            date(2026, 12, 21),
            num_days=30,
        )

    with pytest.raises(ValueError, match="mínimo 1 frentista"):
        generate_schedule(
            team,
            [ShiftConfig("Manhã", "05:00", "13:00", break_minutes=60, min_staff=0)],
            date(2026, 12, 21),
            num_days=30,
        )

    bad_team = [EmployeeConfig("E1", "  ", "M", "Manhã")]
    with pytest.raises(ValueError, match="frentistas precisam ter nome"):
        generate_schedule(bad_team, _default_shifts(), date(2026, 12, 21), num_days=30)


def test_auditoria_consistencia_frentista_excluido_e_intervencao_manual():
    shifts = _default_shifts()
    team = _default_team()
    res = generate_schedule(team, shifts, date(2026, 12, 21), num_days=30)

    clean_audit = audit_schedule_consistency(res, shifts, team)
    assert clean_audit["consistency"]["status"] == "ok"
    assert clean_audit["consistency"]["error_count"] == 0

    # Exclui Carlos (E1) da equipe ativa -> auditoria deve apontar MISSING_EMPLOYEE
    team_without_e1 = [e for e in team if e.id != "E1"]
    removed_audit = audit_schedule_consistency(res, shifts, team_without_e1)
    assert removed_audit["consistency"]["status"] == "error"
    codes = {iss["code"] for iss in removed_audit["consistency"]["issues"]}
    assert "MISSING_EMPLOYEE" in codes
    assert any(m["id"] == "E1" for m in removed_audit["consistency"]["missing_employees"])

    # Intervenção manual violando 6 dias seguidos, 5x2, interjornada 11h (Tarde -> Manhã) e 2 domingos seguidos para mulher (E3)
    override_days = []
    for d in res["days"]:
        assign = dict(d["assignments"])
        override_days.append({"date": d["date"], "assignments": assign})

    # Força E3 (mulher) trabalhando 7 dias seguidos (seg..dom) + Tarde->Manhã no dia 1->2 + 2 domingos seguidos
    for idx in range(7):
        override_days[idx]["assignments"]["E3"] = "Tarde" if idx == 0 else "Manhã"
    # Também trabalha o segundo domingo (dia 13)
    override_days[13]["assignments"]["E3"] = "Manhã"

    manual_audit = audit_schedule_consistency(res, shifts, team, override_days=override_days)
    assert manual_audit["consistency"]["status"] == "error"
    manual_codes = {iss["code"] for iss in manual_audit["consistency"]["issues"]}
    assert "MAX_CONSECUTIVE" in manual_codes
    assert "INTERJORNADA_11H" in manual_codes
    assert "SUNDAY_STREAK" in manual_codes
    assert "WEEKLY_5X2" in manual_codes
    assert "FIXED_SHIFT_VIOLATION" in manual_codes


def test_equipe_inicial_6_frentistas_2_turnos_viavel():
    shifts = _default_shifts()
    team = [
        EmployeeConfig("E1", "Frentista 1", "M", "Manhã"),
        EmployeeConfig("E2", "Frentista 2", "M", "Tarde"),
        EmployeeConfig("E3", "Frentista 3", "M", "Manhã"),
        EmployeeConfig("E4", "Frentista 4", "M", "Tarde"),
        EmployeeConfig("E5", "Frentista 5", "M", "Manhã"),
        EmployeeConfig("E6", "Frentista 6", "M", "Tarde"),
    ]
    res = generate_schedule(team, shifts, date(2026, 12, 21), num_days=35)
    audited = audit_schedule_consistency(res, shifts, team)
    assert audited["consistency"]["status"] == "ok"
    assert audited["consistency"]["error_count"] == 0


def test_turno_fixo_vs_variavel_por_frentista_e_oj360():
    shifts = [
        ShiftConfig("Manhã", "06:00", "14:00", break_minutes=60, min_staff=1),
        ShiftConfig("Tarde", "14:00", "22:00", break_minutes=60, min_staff=1),
        ShiftConfig("Madrugada", "22:00", "30:00", break_minutes=60, min_staff=1),
    ]
    # Equipe mista: 2 fixos na Madrugada (noturno >6h), 2 fixos na Manhã, 1 fixo na Tarde, e 2 variáveis
    team = [
        EmployeeConfig("N1", "Noturno 1", "M", "Madrugada"),
        EmployeeConfig("N2", "Noturno 2", "M", "Madrugada"),
        EmployeeConfig("M1", "Manhã 1", "M", "Manhã"),
        EmployeeConfig("M2", "Manhã 2", "M", "Manhã"),
        EmployeeConfig("T1", "Tarde 1", "M", "Tarde"),
        EmployeeConfig("V1", "Variável 1", "M", None),
        EmployeeConfig("V2", "Variável 2", "M", None),
    ]

    # Sem CCT (allow_8h_revezamento_cct=False): fixos na Madrugada trabalham normalmente,
    # e variáveis (V1, V2) cobrem Manhã/Tarde sem violar OJ 360 (nunca entram na Madrugada >6h).
    res = generate_schedule(team, shifts, date(2026, 12, 21), num_days=30, allow_8h_revezamento_cct=False)
    for d in res["days"]:
        assert d["assignments"]["N1"] in ("Madrugada", "FOLGA")
        assert d["assignments"]["N2"] in ("Madrugada", "FOLGA")
        assert d["assignments"]["M1"] in ("Manhã", "FOLGA")
        assert d["assignments"]["T1"] in ("Tarde", "FOLGA")
        assert d["assignments"]["V1"] != "Madrugada"
        assert d["assignments"]["V2"] != "Madrugada"

    # Se manualmente alocarmos V1 na Madrugada + Manhã sem CCT, auditoria aponta OJ360_REVEZAMENTO
    override_days = [{"date": d["date"], "assignments": dict(d["assignments"])} for d in res["days"]]
    override_days[0]["assignments"]["V1"] = "Manhã"
    override_days[2]["assignments"]["V1"] = "Madrugada"
    audited = audit_schedule_consistency(res, shifts, team, override_days=override_days)
    codes = {iss["code"] for iss in audited["consistency"]["issues"]}
    assert "OJ360_REVEZAMENTO" in codes


def test_abatimento_clt_ferias_e_atestado_preserva_dsr_e_teto_semanal():
    team = _default_team()
    # E2: férias parciais na 2ª semana (2026-12-21..2026-12-30 = 10 dias -> 7d sem 1 + 3d sem 2)
    team[1].absences = [{"start": "2026-12-21", "end": "2026-12-30", "type": "ferias"}]
    # E8: atestado de 2 dias na semana 1 (2026-12-23..2026-12-24 -> máx 3 dias trabalhados + 2 folgas)
    team[7].absences = [{"start": "2026-12-23", "end": "2026-12-24", "type": "atestado"}]

    shifts = _default_shifts()
    res = generate_schedule(team, shifts, date(2026, 12, 21), num_days=35)
    audited = audit_schedule_consistency(res, shifts, team)
    assert audited["consistency"]["error_count"] == 0, audited["consistency"]["issues"]

    # Verifica semana 2 (dias 7..13) de E2: 3 dias de FÉRIAS -> máx 2 dias trabalhados + 2 dias de FOLGA
    sem2_e2 = [res["days"][i]["assignments"]["E2"] for i in range(7, 14)]
    assert sem2_e2.count("FÉRIAS") == 3
    assert sum(1 for v in sem2_e2 if v in ("Manhã", "Tarde")) <= 2
    assert sem2_e2.count("FOLGA") >= 2

    # Verifica semana 1 (dias 0..6) de E8: 2 dias de ATESTADO -> máx 3 dias trabalhados + 2 dias de FOLGA
    sem1_e8 = [res["days"][i]["assignments"]["E8"] for i in range(0, 7)]
    assert sem1_e8.count("ATESTADO") == 2
    assert sum(1 for v in sem1_e8 if v in ("Manhã", "Tarde")) <= 3
    assert sem1_e8.count("FOLGA") >= 2


def test_auditoria_detecta_violacoes_clt_com_ferias_e_atestado():
    team = _default_team()
    team[7].absences = [{"start": "2026-12-23", "end": "2026-12-24", "type": "atestado"}]
    shifts = _default_shifts()
    res = generate_schedule(team, shifts, date(2026, 12, 21), num_days=35)

    # 1) Escalar manualmente em dia com ATESTADO registrado -> ABSENCE_CONFLICT (error)
    override_conflict = [{"date": d["date"], "assignments": dict(d["assignments"])} for d in res["days"]]
    override_conflict[2]["assignments"]["E8"] = "Tarde"
    aud1 = audit_schedule_consistency(res, shifts, team, override_days=override_conflict)
    assert any(i["code"] == "ABSENCE_CONFLICT" and i["severity"] == "error" for i in aud1["consistency"]["issues"])

    # 2) Deixar 5 dias trabalhados + 2 dias de ATESTADO na mesma semana (0 dias de DSR) -> NO_WEEKLY_DSR (error)
    override_no_dsr = [{"date": d["date"], "assignments": dict(d["assignments"])} for d in res["days"]]
    for idx in range(7):
        override_no_dsr[idx]["assignments"]["E8"] = "ATESTADO" if idx in (2, 3) else "Tarde"
    aud2 = audit_schedule_consistency(res, shifts, team, override_days=override_no_dsr)
    assert any(i["code"] == "NO_WEEKLY_DSR" and i["severity"] == "error" for i in aud2["consistency"]["issues"])

    # 3) Deixar 4 dias trabalhados + 2 dias de FÉRIAS + 1 FOLGA na semana -> WEEKLY_5X2_ABATED (error)
    override_ferias = [{"date": d["date"], "assignments": dict(d["assignments"])} for d in res["days"]]
    for idx in range(7):
        if idx in (0, 1):
            override_ferias[idx]["assignments"]["E1"] = "FÉRIAS"
        elif idx == 6:
            override_ferias[idx]["assignments"]["E1"] = "FOLGA"
        else:
            override_ferias[idx]["assignments"]["E1"] = "Manhã"
    aud3 = audit_schedule_consistency(res, shifts, team, override_days=override_ferias)
    assert any(i["code"] == "WEEKLY_5X2_ABATED" and i["severity"] == "error" for i in aud3["consistency"]["issues"])


def test_laudo_tecnico_trabalhista_cobre_10_regras_e_reage_a_violacao():
    shifts = _default_shifts()
    team = _default_team()
    res = generate_schedule(team, shifts, date(2026, 12, 21), num_days=35)
    clean = audit_schedule_consistency(res, shifts, team)
    lr = clean["legal_report"]
    assert lr["rules_total"] == 10
    assert lr["rules_failed"] == 0
    assert lr["overall_status"] in ("conforme", "ressalvas")
    rule_ids = {r["id"] for r in lr["rules"]}
    assert {"weekly_5x2_cap", "max_consecutive_dsr", "sunday_rotation", "interjornada_11h", "sumula_110_dsr", "absences_and_vacations"}.issubset(rule_ids)

    # Força violação de interjornada 11h (Tarde -> Manhã) e 2 domingos seguidos para mulher (E3)
    override_days = [{"date": d["date"], "assignments": dict(d["assignments"])} for d in res["days"]]
    override_days[0]["assignments"]["E3"] = "Tarde"
    override_days[1]["assignments"]["E3"] = "Manhã"
    override_days[6]["assignments"]["E3"] = "Manhã"
    override_days[13]["assignments"]["E3"] = "Manhã"
    broken = audit_schedule_consistency(res, shifts, team, override_days=override_days)
    lr_bad = broken["legal_report"]
    assert lr_bad["overall_status"] == "inconsistente"
    assert lr_bad["rules_failed"] >= 2
    by_id = {r["id"]: r for r in lr_bad["rules"]}
    assert by_id["interjornada_11h"]["status"] == "error"
    assert by_id["sunday_rotation"]["status"] == "error"


def test_quebra_competencia_mensal_e_hash_sha256_deterministico():
    shifts = _default_shifts()
    team = _default_team()
    team[0].registration_code = "MAT-001"
    team[0].cpf = "52998224725"
    res = generate_schedule(team, shifts, date(2026, 12, 21), num_days=35, holidays=[date(2026, 12, 25), date(2027, 1, 1)])
    aud = audit_schedule_consistency(res, shifts, team)

    assert aud["competences"] == ["2026-12", "2027-01"]
    comps = {c["competence"]: c for c in aud["payroll_by_competence"]}
    assert comps["2026-12"]["days_in_period"] == 11
    assert comps["2027-01"]["days_in_period"] == 24

    # Soma dos dias trabalhados das duas competências deve bater exatamente com o total do período
    for emp_tot in aud["employee_summary"]:
        eid = emp_tot["id"]
        c_dec = next(e for e in comps["2026-12"]["employees"] if e["id"] == eid)
        c_jan = next(e for e in comps["2027-01"]["employees"] if e["id"] == eid)
        assert c_dec["days_worked"] + c_jan["days_worked"] == emp_tot["days_worked"]
        assert c_dec["days_off"] + c_jan["days_off"] == emp_tot["days_off"]
        assert c_dec["sundays_worked"] + c_jan["sundays_worked"] == emp_tot["sundays_worked"]
        assert c_dec["holidays_worked"] + c_jan["holidays_worked"] == emp_tot["holidays_worked"]

    e1_dec = next(e for e in comps["2026-12"]["employees"] if e["id"] == "E1")
    assert e1_dec["registration_code"] == "MAT-001"
    assert e1_dec["cpf"] == "52998224725"

    # Hash SHA-256 é determinístico e muda imediatamente se qualquer atribuição for alterada
    h1 = compute_schedule_legal_hash(1, aud)
    h2 = compute_schedule_legal_hash(1, aud)
    assert len(h1) == 64 and h1 == h2

    override_days = [{"date": d["date"], "assignments": dict(d["assignments"])} for d in res["days"]]
    override_days[0]["assignments"]["E1"] = "FOLGA" if override_days[0]["assignments"]["E1"] != "FOLGA" else "Manhã"
    aud_mod = audit_schedule_consistency(res, shifts, team, override_days=override_days)
    h_mod = compute_schedule_legal_hash(1, aud_mod)
    assert h_mod != h1


def test_escala_12x36_pura_dia_e_noite_36h_e_sumula_60_ii():
    from solver import compute_shift_metrics, detect_schedule_hash_schema

    shifts = [
        ShiftConfig("Dia 12x36", "07:00", "19:00", break_minutes=60, min_staff=1, regime="12x36", intrajornada_mode="granted"),
        ShiftConfig("Noite 12x36", "19:00", "31:00", break_minutes=60, min_staff=1, regime="12x36", intrajornada_mode="indemnified"),
    ]
    team = [
        EmployeeConfig("D1", "Carlos", "M", "Dia 12x36", work_regime="12x36"),
        EmployeeConfig("D2", "Ana", "F", "Dia 12x36", work_regime="12x36"),
        EmployeeConfig("N1", "Bruno", "M", "Noite 12x36", work_regime="12x36"),
        EmployeeConfig("N2", "Diana", "F", "Noite 12x36", work_regime="12x36"),
    ]

    # Súmula 60 II TST no noturno 19:00-31:00 indenizado: 7h noturnas (22h-05h), 2h prorrogação (05h-07h), 1h indenizada
    m_night = compute_shift_metrics(
        shifts[1].start_min,
        shifts[1].end_min,
        shifts[1].break_minutes,
        regime="12x36",
        intrajornada_mode="indemnified",
        apply_reduced_hour_on_prorogation=True,
    )
    assert m_night["night_min"] == 420
    assert m_night["night_prorogation_min"] == 120
    assert m_night["indemnified_break_min"] == 60
    assert round(m_night["night_ficta_extra_min"], 2) == round((420 + 120) / 7.0, 2)

    res = generate_schedule(
        team,
        shifts,
        date(2026, 11, 1),
        num_days=30,
        regime_12x36_legal_basis="acordo_individual",
    )
    assert res["has_12x36"] is True
    assert res["regime_12x36_legal_basis"] == "acordo_individual"
    aud = audit_schedule_consistency(res, shifts, team)
    assert aud["consistency"]["error_count"] == 0
    assert detect_schedule_hash_schema(aud) == "escala-legal-hash-v2"

    # Cada frentista 12x36 nunca trabalha 2 dias consecutivos e mulheres respeitam 1x1 nos domingos
    for emp in team:
        worked = [d["assignments"][emp.id] != "FOLGA" for d in aud["days"]]
        for i in range(len(worked) - 1):
            assert not (worked[i] and worked[i + 1])
        if emp.gender == "F":
            sun_w = [d["assignments"][emp.id] != "FOLGA" for d in aud["days"] if d["is_sunday"]]
            for i in range(len(sun_w) - 1):
                assert not (sun_w[i] and sun_w[i + 1])

    # Métricas noturnas pós-05h e intrajornada indenizada apuradas para os noturnos
    n1 = next(e for e in aud["employee_summary"] if e["id"] == "N1")
    assert n1["days_worked"] == 15
    assert n1["night_hours"] == 15 * 7.0
    assert n1["night_prorogation_hours"] == 15 * 2.0
    assert n1["indemnified_break_hours"] == 15 * 1.0

    # Laudo: 13 regras (5x2 marcadas como 'na' + 3 novas regras 12x36)
    lr = aud["legal_report"]
    assert lr["rules_total"] == 13
    by_id = {r["id"]: r for r in lr["rules"]}
    assert by_id["weekly_5x2_cap"]["status"] == "na"
    assert by_id["interjornada_11h"]["status"] == "na"
    assert by_id["regime_12x36_rest_36h"]["status"] == "ok"
    assert by_id["regime_12x36_holidays_and_health"]["status"] == "warning"
    assert "NR-16" in by_id["regime_12x36_holidays_and_health"]["summary"]
    assert "benzeno" in by_id["regime_12x36_holidays_and_health"]["summary"].lower()


def test_escala_mista_5x2_e_12x36_sem_cruzamento_de_regime():
    shifts = [
        ShiftConfig("Manhã", "06:00", "14:00", break_minutes=60, min_staff=1, regime="5x2"),
        ShiftConfig("Noite 12x36", "19:00", "31:00", break_minutes=60, min_staff=1, regime="12x36", intrajornada_mode="indemnified"),
    ]
    team = [
        EmployeeConfig("E1", "Pedro", "M", None, work_regime="5x2"),
        EmployeeConfig("E2", "Maria", "F", None, work_regime="5x2"),
        EmployeeConfig("N1", "Lucas", "M", None, work_regime="12x36"),
        EmployeeConfig("N2", "Carla", "F", None, work_regime="12x36"),
    ]
    res = generate_schedule(team, shifts, date(2026, 11, 2), num_days=30, regime_12x36_legal_basis="cct")
    aud = audit_schedule_consistency(res, shifts, team)
    assert aud["consistency"]["error_count"] == 0

    for d in aud["days"]:
        for eid in ("E1", "E2"):
            assert d["assignments"][eid] in ("Manhã", "FOLGA")
        for eid in ("N1", "N2"):
            assert d["assignments"][eid] in ("Noite 12x36", "FOLGA")

    by_id = {r["id"]: r for r in aud["legal_report"]["rules"]}
    assert by_id["weekly_5x2_cap"]["status"] == "ok"
    assert by_id["regime_12x36_rest_36h"]["status"] == "ok"


def test_12x36_feriados_compensados_vs_dobra_cct_e_limite_12h():
    shifts = [ShiftConfig("Dia 12x36", "07:00", "19:00", break_minutes=60, min_staff=1, regime="12x36")]
    team = [
        EmployeeConfig("D1", "Carlos", "M", "Dia 12x36", work_regime="12x36"),
        EmployeeConfig("D2", "Marcos", "M", "Dia 12x36", work_regime="12x36"),
    ]
    hols = [date(2026, 11, 2), date(2026, 11, 15)]

    # Exige declaração de instrumento jurídico Art. 59-A CLT
    with pytest.raises(ValueError, match="instrumento jurídico"):
        generate_schedule(team, shifts, date(2026, 11, 1), num_days=30)

    # Padrão Art. 59-A § único CLT: feriados compensados (dobra 100% = 0)
    res_comp = generate_schedule(
        team,
        shifts,
        date(2026, 11, 1),
        num_days=30,
        holidays=hols,
        regime_12x36_legal_basis="acordo_individual",
        pay_holidays_100_in_12x36_cct=False,
    )
    aud_comp = audit_schedule_consistency(res_comp, shifts, team)
    assert sum(e["holidays_worked_100"] for e in aud_comp["employee_summary"]) == 0
    assert sum(e["holidays_worked_compensated"] for e in aud_comp["employee_summary"]) == 2

    # Com CCT pagando dobra 100%
    res_cct = generate_schedule(
        team,
        shifts,
        date(2026, 11, 1),
        num_days=30,
        holidays=hols,
        regime_12x36_legal_basis="cct",
        pay_holidays_100_in_12x36_cct=True,
    )
    aud_cct = audit_schedule_consistency(res_cct, shifts, team)
    assert sum(e["holidays_worked_100"] for e in aud_cct["employee_summary"]) == 2
    assert sum(e["holidays_worked_compensated"] for e in aud_cct["employee_summary"]) == 0

    # Rejeita turno 12x36 acima do teto legal de 12h (720 min) e acima de max_12x36_shift_minutes
    bad_shift = [ShiftConfig("Longo", "07:00", "20:00", break_minutes=60, min_staff=1, regime="12x36")]
    with pytest.raises(ValueError, match="12x36"):
        generate_schedule(team, bad_shift, date(2026, 11, 1), num_days=30, regime_12x36_legal_basis="acordo_individual")

    with pytest.raises(ValueError, match="12x36"):
        generate_schedule(
            team,
            shifts,
            date(2026, 11, 1),
            num_days=30,
            regime_12x36_legal_basis="acordo_individual",
            max_12x36_shift_minutes=660,
        )


def test_12x36_auditoria_violacoes_e_hash_dual_v1_v2():
    from solver import detect_schedule_hash_schema, verify_schedule_legal_hash

    shifts = [
        ShiftConfig("Manhã", "06:00", "14:00", break_minutes=60, min_staff=1, regime="5x2"),
        ShiftConfig("Dia 12x36", "07:00", "19:00", break_minutes=60, min_staff=1, regime="12x36"),
        ShiftConfig("Noite 12x36", "19:00", "31:00", break_minutes=60, min_staff=1, regime="12x36", intrajornada_mode="indemnified"),
    ]
    team = [
        EmployeeConfig("E1", "Pedro", "M", "Manhã", work_regime="5x2"),
        EmployeeConfig("E2", "Maria", "F", "Manhã", work_regime="5x2"),
        EmployeeConfig("D1", "Carlos", "M", None, work_regime="12x36"),
        EmployeeConfig("D2", "Marcos", "M", None, work_regime="12x36"),
        EmployeeConfig("N1", "Lucas", "M", None, work_regime="12x36"),
        EmployeeConfig("N2", "Rafael", "M", None, work_regime="12x36"),
    ]
    res = generate_schedule(team, shifts, date(2026, 11, 2), num_days=30, regime_12x36_legal_basis="act")
    aud = audit_schedule_consistency(res, shifts, team)
    assert aud["consistency"]["error_count"] == 0
    assert detect_schedule_hash_schema(aud) == "escala-legal-hash-v2"

    h_v2 = compute_schedule_legal_hash(1, aud)
    h_v1 = compute_schedule_legal_hash(1, aud, schema_version="v1")
    assert h_v2 != h_v1
    assert verify_schedule_legal_hash(1, aud, h_v2) is True
    assert verify_schedule_legal_hash(1, aud, h_v1) is True  # fallback legado v1

    # Escala pura 5x2 preserva schema v1
    res_5 = generate_schedule(_default_team(), _default_shifts(), date(2026, 12, 21), num_days=30)
    aud_5 = audit_schedule_consistency(res_5, _default_shifts(), _default_team())
    assert detect_schedule_hash_schema(aud_5) == "escala-legal-hash-v1"
    h5 = compute_schedule_legal_hash(1, aud_5)
    assert h5 == compute_schedule_legal_hash(1, aud_5, schema_version="v1")
    assert verify_schedule_legal_hash(1, aud_5, h5) is True

    # Força violações manuais: cruzamento de regime, 2 dias seguidos 12x36 e descanso < 36h (Noite -> Dia em d+2 = 24h)
    override_days = [{"date": d["date"], "assignments": dict(d["assignments"])} for d in res["days"]]
    override_days[0]["assignments"]["E1"] = "Dia 12x36"
    override_days[0]["assignments"]["D1"] = "Dia 12x36"
    override_days[1]["assignments"]["D1"] = "Dia 12x36"
    override_days[4]["assignments"]["N1"] = "Noite 12x36"
    override_days[5]["assignments"]["N1"] = "FOLGA"
    override_days[6]["assignments"]["N1"] = "Dia 12x36"

    broken = audit_schedule_consistency(res, shifts, team, override_days=override_days)
    codes = {i["code"] for i in broken["consistency"]["issues"] if i["severity"] == "error"}
    assert "REGIME_MISMATCH" in codes
    assert "CONSECUTIVE_12X36" in codes
    assert "REST_36H_VIOLATION" in codes


def test_desired_staff_validacoes_e_retrocompatibilidade():
    # Sem desired_staff: comportamento 100% retrocompatível e has_desired_targets == False
    shifts = _default_shifts()
    team = _default_team()
    res = generate_schedule(team, shifts, date(2026, 12, 21), num_days=35)
    cs = res["coverage_summary"]
    assert cs["has_desired_targets"] is False
    assert cs["desired_target_periods"] == 0
    assert cs["below_min_periods"] == 0
    assert cs["min_met_periods"] == 35 * 2
    assert all(d["shift_coverage"]["Manhã"]["status"] == "min_met" for d in res["days"])

    # desired_staff < min_staff rejeitado
    with pytest.raises(ValueError, match="menor que o mínimo"):
        ShiftConfig("Manhã", "05:00", "13:00", break_minutes=60, min_staff=3, desired_staff=2)

    # desired_staff_by_weekday < min_staff do mesmo dia rejeitado
    with pytest.raises(ValueError, match="menor que o mínimo"):
        ShiftConfig(
            "Manhã", "05:00", "13:00", break_minutes=60, min_staff=2,
            min_staff_by_weekday={"sex": 3},
            desired_staff_by_weekday={"sex": 2},
        )

    # Dia da semana inválido rejeitado
    with pytest.raises(ValueError, match="Dia da semana inválido"):
        ShiftConfig(
            "Manhã", "05:00", "13:00", break_minutes=60, min_staff=2,
            desired_staff_by_weekday={"foo": 3},
        )


def test_desired_staff_reforco_atendido_e_fallback_gracioso_sem_infeasible():
    # Cenário A: equipe com capacidade de folga (4 fixos em Manhã -> 20 turnos/sem; min=2 -> 14/sem; 6 vagas extras/sem)
    # Desejado = 3 em sexta e sábado (+2 vagas extras/sem) -> deve atingir 100% do reforço!
    shifts_a = [
        ShiftConfig(
            "Manhã", "05:00", "13:00", break_minutes=60, min_staff=2,
            desired_staff_by_weekday={"sex": 3, "sab": 3},
        ),
    ]
    team_a = [
        EmployeeConfig("E1", "Carlos", "M", "Manhã"),
        EmployeeConfig("E2", "João", "M", "Manhã"),
        EmployeeConfig("E3", "Ana", "F", "Manhã"),
        EmployeeConfig("E4", "Mariana", "F", "Manhã"),
    ]
    res_a = generate_schedule(team_a, shifts_a, date(2026, 12, 21), num_days=35)
    aud_a = audit_schedule_consistency(res_a, shifts_a, team_a)
    assert aud_a["consistency"]["error_count"] == 0

    cs_a = aud_a["coverage_summary"]
    assert cs_a["has_desired_targets"] is True
    assert cs_a["desired_target_periods"] == 10  # 5 semanas x (sex + sab)
    assert cs_a["desired_met_periods"] == 10
    assert cs_a["desired_at_min_periods"] == 0
    assert cs_a["desired_fill_rate_pct"] == 100.0
    assert cs_a["unmet_desired_periods"] == []

    for d in aud_a["days"]:
        wd = date.fromisoformat(d["date"]).weekday()
        cov = d["shift_coverage"]["Manhã"]
        if wd in (4, 5):
            assert cov["desired"] == 3
            assert cov["allocated"] >= 3
            assert cov["status"] == "desired_met"
        else:
            assert cov["desired"] == 2
            assert cov["allocated"] >= 2

    # Equidade de domingos preservada (Mulheres 1x1, diff <= 1)
    women_suns = [e["sundays_worked"] for e in aud_a["employee_summary"] if e["gender"] == "F"]
    men_suns = [e["sundays_worked"] for e in aud_a["employee_summary"] if e["gender"] == "M"]
    assert max(women_suns) - min(women_suns) <= 1
    assert max(men_suns) - min(men_suns) <= 1

    # Cenário B: fallback gracioso ao mínimo quando equipe é enxuta (3 pessoas = 15 turnos/sem; min=2 -> 14/sem)
    # Mesmo pedindo desejado = 5 em todos os dias, NÃO pode ficar INFEASIBLE nem violar CLT!
    shifts_b = [
        ShiftConfig(
            "Manhã", "05:00", "13:00", break_minutes=60, min_staff=2,
            desired_staff=5,
        ),
    ]
    team_b = [
        EmployeeConfig("E1", "Carlos", "M", "Manhã"),
        EmployeeConfig("E2", "João", "M", "Manhã"),
        EmployeeConfig("E3", "Pedro", "M", "Manhã"),
    ]
    res_b = generate_schedule(team_b, shifts_b, date(2026, 12, 21), num_days=35)
    aud_b = audit_schedule_consistency(res_b, shifts_b, team_b)
    assert aud_b["consistency"]["error_count"] == 0
    cs_b = aud_b["coverage_summary"]
    assert cs_b["below_min_periods"] == 0
    assert cs_b["desired_target_periods"] == 35
    assert cs_b["desired_slots_filled"] == 5  # 1 vaga extra/semana x 5 semanas
    assert cs_b["desired_partial_periods"] == 5
    assert cs_b["desired_at_min_periods"] == 30
    assert len(cs_b["unmet_desired_periods"]) == 35


def test_desired_staff_diferenciado_por_turno_e_dia_da_semana_e_auditoria_min_variavel():
    # Manhã: mínimo 1 no domingo, 2 seg-sáb; reforço desejado 3 em seg/ter
    # Tarde: mínimo 2 todos os dias; reforço desejado 4 em sex/sáb
    shifts = [
        ShiftConfig(
            "Manhã", "05:00", "13:00", break_minutes=60, min_staff=2,
            min_staff_by_weekday={"dom": 1},
            desired_staff_by_weekday={"seg": 3, "ter": 3},
        ),
        ShiftConfig(
            "Tarde", "13:00", "22:00", break_minutes=60, min_staff=2,
            desired_staff_by_weekday={"sex": 4, "sab": 4},
        ),
    ]
    team = [
        EmployeeConfig("M1", "Carlos", "M", "Manhã"),
        EmployeeConfig("M2", "João", "M", "Manhã"),
        EmployeeConfig("M3", "Ana", "F", "Manhã"),
        EmployeeConfig("M4", "Mariana", "F", "Manhã"),
        EmployeeConfig("T1", "Pedro", "M", "Tarde"),
        EmployeeConfig("T2", "Lucas", "M", "Tarde"),
        EmployeeConfig("T3", "Rafael", "M", "Tarde"),
        EmployeeConfig("T4", "Juliana", "F", "Tarde"),
        EmployeeConfig("T5", "Beatriz", "F", "Tarde"),
    ]
    res = generate_schedule(team, shifts, date(2026, 12, 21), num_days=35)
    aud = audit_schedule_consistency(res, shifts, team)
    assert aud["consistency"]["error_count"] == 0

    for d in aud["days"]:
        wd = date.fromisoformat(d["date"]).weekday()
        cm = d["shift_coverage"]["Manhã"]
        ct = d["shift_coverage"]["Tarde"]
        if wd == 6:
            assert cm["min"] == 1
        else:
            assert cm["min"] == 2
        if wd in (0, 1):
            assert cm["desired"] == 3 and cm["allocated"] >= 3
        if wd in (4, 5):
            assert ct["desired"] == 4 and ct["allocated"] >= 4

    # Auditoria com edição manual abaixo do mínimo de sábado (2) -> gera MIN_STAFF;
    # no domingo (min=1), manter 1 pessoa em Manhã NÃO gera MIN_STAFF!
    sun_idx = next(i for i, d in enumerate(aud["days"]) if date.fromisoformat(d["date"]).weekday() == 6)
    override_days = [{"date": d["date"], "assignments": dict(d["assignments"])} for d in aud["days"]]
    override_days[sun_idx]["assignments"]["M1"] = "Manhã"
    override_days[sun_idx]["assignments"]["M2"] = "FOLGA"
    override_days[sun_idx]["assignments"]["M3"] = "FOLGA"
    override_days[sun_idx]["assignments"]["M4"] = "FOLGA"
    aud_edit = audit_schedule_consistency(res, shifts, team, override_days=override_days)
    min_err_sun = [
        i for i in aud_edit["consistency"]["issues"]
        if i["code"] == "MIN_STAFF" and i["date"] == aud["days"][sun_idx]["date"] and i["shift"] == "Manhã"
    ]
    assert min_err_sun == []


def test_desired_staff_em_12x36_e_modo_misto_com_fallback():
    # Modo misto: 5x2 + 12x36 com desejado em sexta/sábado
    shifts = [
        ShiftConfig(
            "Manhã 5x2", "06:00", "14:00", break_minutes=60, min_staff=1, regime="5x2",
            desired_staff_by_weekday={"sex": 2, "sab": 2},
        ),
        ShiftConfig(
            "Dia 12x36", "07:00", "19:00", break_minutes=60, min_staff=1, regime="12x36",
            desired_staff_by_weekday={"sex": 2, "sab": 2},
        ),
    ]
    # Com 4 frentistas 12x36 e 3 frentistas 5x2 -> atinge 100% do reforço nos dois regimes sem violar 36h nem cruzar regimes
    team_full = [
        EmployeeConfig("E1", "Pedro", "M", "Manhã 5x2", work_regime="5x2"),
        EmployeeConfig("E2", "Maria", "F", "Manhã 5x2", work_regime="5x2"),
        EmployeeConfig("E3", "Lucas", "M", "Manhã 5x2", work_regime="5x2"),
        EmployeeConfig("D1", "Carlos", "M", "Dia 12x36", work_regime="12x36"),
        EmployeeConfig("D2", "Marcos", "M", "Dia 12x36", work_regime="12x36"),
        EmployeeConfig("D3", "Ana", "F", "Dia 12x36", work_regime="12x36"),
        EmployeeConfig("D4", "Paula", "F", "Dia 12x36", work_regime="12x36"),
    ]
    res_full = generate_schedule(
        team_full, shifts, date(2026, 11, 2), num_days=35, regime_12x36_legal_basis="acordo_individual"
    )
    aud_full = audit_schedule_consistency(res_full, shifts, team_full)
    assert aud_full["consistency"]["error_count"] == 0
    assert aud_full["coverage_summary"]["desired_met_periods"] == aud_full["coverage_summary"]["desired_target_periods"]

    # Com apenas 2 frentistas 12x36 (mínimo estrito para 1/dia) -> fallback gracioso ao mínimo 1 sem erro nem INFEASIBLE!
    team_min = [
        EmployeeConfig("E1", "Pedro", "M", "Manhã 5x2", work_regime="5x2"),
        EmployeeConfig("E2", "Maria", "F", "Manhã 5x2", work_regime="5x2"),
        EmployeeConfig("D1", "Carlos", "M", "Dia 12x36", work_regime="12x36"),
        EmployeeConfig("D2", "Marcos", "M", "Dia 12x36", work_regime="12x36"),
    ]
    res_min = generate_schedule(
        team_min, shifts, date(2026, 11, 2), num_days=35, regime_12x36_legal_basis="acordo_individual"
    )
    aud_min = audit_schedule_consistency(res_min, shifts, team_min)
    assert aud_min["consistency"]["error_count"] == 0
    assert aud_min["coverage_summary"]["below_min_periods"] == 0
    sh12_stat = next(s for s in aud_min["coverage_summary"]["by_shift"] if s["shift"] == "Dia 12x36")
    assert sh12_stat["desired_at_min_days"] == sh12_stat["desired_target_days"]


def test_penalidade_soft_6_dias_consecutivos_equipe_confortavel_e_virada():
    shifts = _default_shifts()
    team = _default_team()
    # Simula carryover de fim de mês (4 e 5 dias seguidos) para validar também a fronteira inicial
    team[0].prev_consecutive_days = 5
    team[4].prev_consecutive_days = 4

    res = generate_schedule(team, shifts, date(2026, 12, 21), num_days=35)
    aud = audit_schedule_consistency(res, shifts, team)
    assert aud["consistency"]["status"] == "ok"
    assert aud["consistency"]["error_count"] == 0

    # Com folga na equipe, o solver evita qualquer bloco de 6 dias seguidos (inclusive na virada)
    for emp_sum in res["employee_summary"]:
        assert emp_sum["max_consecutive_days"] <= 5, (
            f"{emp_sum['name']} ficou com {emp_sum['max_consecutive_days']} dias consecutivos"
        )

    # Equidade de domingos e cobertura mínima seguem preservadas
    for gender in ("M", "F"):
        suns = [e["sundays_worked"] for e in res["employee_summary"] if e["gender"] == gender]
        assert max(suns) - min(suns) <= 1
    for d in res["days"]:
        assert d["shift_counts"]["Manhã"] >= 2
        assert d["shift_counts"]["Tarde"] >= 2


def test_penalidade_soft_6_dias_consecutivos_equipe_enxuta_mantem_viabilidade_e_clt():
    shifts = [ShiftConfig("Manhã", "05:00", "13:00", break_minutes=60, min_staff=2)]

    # Cenário A: 6 dias seguidos matematicamente inevitável no meio da escala (dias 3..8 para E1)
    # Semana 1 = 2026-12-21..2026-12-27 (dias 0..6); Semana 2 começa em 2026-12-28 (dia 7)
    team_mid = [
        EmployeeConfig("E1", "Carlos", "M", "Manhã"),
        EmployeeConfig(
            "E2", "João", "M", "Manhã",
            absences=[
                {"start": "2026-12-24", "end": "2026-12-25", "type": "folga"},  # dias 3..4
                {"start": "2026-12-28", "end": "2026-12-29", "type": "folga"},  # dias 7..8
            ],
        ),
        EmployeeConfig(
            "E3", "Pedro", "M", "Manhã",
            absences=[{"start": "2026-12-26", "end": "2026-12-27", "type": "folga"}],  # dias 5..6
        ),
    ]
    res_mid = generate_schedule(team_mid, shifts, date(2026, 12, 21), num_days=35)
    aud_mid = audit_schedule_consistency(res_mid, shifts, team_mid)
    assert aud_mid["consistency"]["status"] == "ok"
    assert aud_mid["consistency"]["error_count"] == 0
    e1_mid = next(e for e in res_mid["employee_summary"] if e["id"] == "E1")
    assert e1_mid["max_consecutive_days"] == 6
    assert all(e["max_consecutive_days"] <= 6 for e in res_mid["employee_summary"])

    # Cenário B: 6 dias seguidos matematicamente inevitável na fronteira da virada (prev_consecutive_days=5)
    team_boundary = [
        EmployeeConfig("E1", "Carlos", "M", "Manhã", prev_consecutive_days=5),
        EmployeeConfig(
            "E2", "João", "M", "Manhã",
            absences=[{"start": "2026-12-21", "end": "2026-12-21", "type": "atestado"}],
        ),
        EmployeeConfig("E3", "Pedro", "M", "Manhã"),
    ]
    res_bound = generate_schedule(team_boundary, shifts, date(2026, 12, 21), num_days=35)
    aud_bound = audit_schedule_consistency(res_bound, shifts, team_boundary)
    assert aud_bound["consistency"]["status"] == "ok"
    assert aud_bound["consistency"]["error_count"] == 0
    assert res_bound["days"][0]["assignments"]["E1"] == "Manhã"
    assert res_bound["days"][1]["assignments"]["E1"] == "FOLGA"  # OJ 410 impede 7º dia consecutivo
    e1_bound = next(e for e in res_bound["employee_summary"] if e["id"] == "E1")
    assert e1_bound["max_consecutive_days"] == 6
    assert all(e["max_consecutive_days"] <= 6 for e in res_bound["employee_summary"])


def test_reparo_penalidade_soft_6_dias_consecutivos_evita_quando_ha_folga_e_aceita_quando_necessario():
    from repair import plan_schedule_repair

    # Cenário A: equipe confortável em modo regenerate evita bloco de 6 dias seguidos na fronteira do cutoff
    shifts = [ShiftConfig("Manhã", "05:00", "13:00", break_minutes=60, min_staff=2)]
    team = [
        EmployeeConfig("E1", "Carlos", "M", "Manhã"),
        EmployeeConfig("E2", "João", "M", "Manhã"),
        EmployeeConfig("E3", "Ana", "F", "Manhã"),
        EmployeeConfig("E4", "Mariana", "F", "Manhã"),
    ]
    res = generate_schedule(team, shifts, date(2026, 12, 21), num_days=35)

    # Monta semana 1 determinística e 100% válida onde E1 trabalha dias 2..6 (5 seguidos antes do cutoff dia 7)
    # e o rascunho mantém E1 escalado no dia 7 (6º dia consecutivo evitável)
    draft_days = [{"date": d["date"], "assignments": dict(d["assignments"])} for d in res["days"]]
    for d_idx in range(7):
        draft_days[d_idx]["assignments"]["E1"] = "FOLGA" if d_idx in (0, 1) else "Manhã"
        draft_days[d_idx]["assignments"]["E2"] = "FOLGA" if d_idx in (2, 3) else "Manhã"
        draft_days[d_idx]["assignments"]["E3"] = "FOLGA" if d_idx in (4, 5) else "Manhã"
        draft_days[d_idx]["assignments"]["E4"] = "FOLGA" if d_idx in (5, 6) else "Manhã"
    draft_days[7]["assignments"]["E1"] = "Manhã"

    plan = plan_schedule_repair(draft_days, shifts, team, cutoff=date(2026, 12, 28), mode="regenerate")
    assert plan["feasible"] is True
    aud = audit_schedule_consistency(res, shifts, team, override_days=plan["days"])
    assert aud["consistency"]["error_count"] == 0
    # Na fronteira do cutoff (dias 2..6 fixos como trabalho), E1 folga no dia 7 evitando 6 dias seguidos
    assert plan["days"][7]["assignments"]["E1"] == "FOLGA"
    for emp_sum in aud["employee_summary"]:
        assert emp_sum["max_consecutive_days"] <= 5

    # Cenário B: equipe enxuta com atestado mid-month onde 6 dias seguidos é inevitável continua viável
    team_tight = [
        EmployeeConfig("E1", "Carlos", "M", "Manhã"),
        EmployeeConfig("E2", "João", "M", "Manhã"),
        EmployeeConfig("E3", "Pedro", "M", "Manhã"),
    ]
    res_tight = generate_schedule(team_tight, shifts, date(2026, 12, 21), num_days=35)
    # Monta semana 1 com E1 trabalhando dias 2..6 (5 dias seguidos antes do cutoff dia 7)
    tight_days = [{"date": d["date"], "assignments": dict(d["assignments"])} for d in res_tight["days"]]
    for d_idx in range(7):
        tight_days[d_idx]["assignments"]["E1"] = "FOLGA" if d_idx in (0, 1) else "Manhã"
        tight_days[d_idx]["assignments"]["E2"] = "FOLGA" if d_idx in (3, 4) else "Manhã"
        tight_days[d_idx]["assignments"]["E3"] = "FOLGA" if d_idx in (5, 6) else "Manhã"
    # E2 pega atestado no dia 7 (2026-12-28) -> E1 e E3 precisam trabalhar dia 7 (E1 faz 6 dias seguidos)
    team_tight_sick = [
        EmployeeConfig("E1", "Carlos", "M", "Manhã"),
        EmployeeConfig("E2", "João", "M", "Manhã", absences=[{"start": "2026-12-28", "end": "2026-12-28", "type": "atestado"}]),
        EmployeeConfig("E3", "Pedro", "M", "Manhã"),
    ]
    plan_tight = plan_schedule_repair(tight_days, shifts, team_tight_sick, cutoff=date(2026, 12, 28), mode="minimal")
    assert plan_tight["feasible"] is True
    assert plan_tight["days"][7]["assignments"]["E1"] == "Manhã"
    assert plan_tight["days"][8]["assignments"]["E1"] == "FOLGA"  # OJ 410 rígida impede 7º dia
    aud_tight = audit_schedule_consistency(res_tight, shifts, team_tight_sick, override_days=plan_tight["days"])
    assert aud_tight["consistency"]["error_count"] == 0
    e1_tight = next(e for e in aud_tight["employee_summary"] if e["id"] == "E1")
    assert e1_tight["max_consecutive_days"] == 6


def test_posto_fechado_5x2_multiplas_datas_ferias_e_auditoria_sem_min_staff():
    from solver import CLOSED_DAY_LABEL, compute_schedule_legal_hash, verify_schedule_legal_hash

    shifts = [
        ShiftConfig("Manhã", "05:00", "13:00", break_minutes=60, min_staff=2, desired_staff=3),
        ShiftConfig("Tarde", "13:00", "22:00", break_minutes=60, min_staff=2),
    ]
    team = [
        EmployeeConfig("E1", "Carlos", "M", "Manhã"),
        EmployeeConfig("E2", "João", "M", "Manhã"),
        EmployeeConfig("E3", "Ana", "F", "Manhã", prev_sundays_streak=1),
        EmployeeConfig(
            "E4", "Mariana", "F", "Manhã",
            absences=[{"start": "2026-12-23", "end": "2026-12-27", "type": "ferias"}],
        ),
        EmployeeConfig("E5", "Pedro", "M", "Tarde"),
        EmployeeConfig("E6", "Lucas", "M", "Tarde"),
        EmployeeConfig("E7", "Rafael", "M", "Tarde"),
        EmployeeConfig("E8", "Juliana", "F", "Tarde", prev_sundays_streak=1),
        EmployeeConfig("E9", "Beatriz", "F", "Tarde"),
    ]
    # 2 datas fechadas na mesma semana ISO (24/12 + 25/12), 1 feriado aberto (01/01) e 1 domingo comum fechado (10/01)
    closed_dts = [date(2026, 12, 24), date(2026, 12, 25), date(2027, 1, 10)]
    hol_dts = [date(2026, 12, 25), date(2027, 1, 1)]
    hol_names = {
        date(2026, 12, 24): "Véspera de Natal",
        date(2026, 12, 25): "Natal",
        date(2027, 1, 1): "Confraternização Universal",
        date(2027, 1, 10): "Manutenção programada",
    }

    res = generate_schedule(
        team,
        shifts,
        date(2026, 12, 21),
        num_days=35,
        holidays=hol_dts,
        holiday_names=hol_names,
        closed_dates=closed_dts,
    )
    aud = audit_schedule_consistency(res, shifts, team)
    assert aud["consistency"]["error_count"] == 0
    assert not any(i["code"] == "MIN_STAFF" for i in aud["consistency"]["issues"])
    assert aud["coverage_summary"]["below_min_periods"] == 0
    assert aud["coverage_summary"]["closed_days"] == 3
    assert aud["legal_report"]["closed_days_count"] == 3

    by_date = {d["date"]: d for d in aud["days"]}
    for iso in ("2026-12-24", "2026-12-25", "2027-01-10"):
        d = by_date[iso]
        assert d["is_closed"] is True
        assert d["shift_counts"] == {"Manhã": 0, "Tarde": 0}
        assert d["tight_lunch_shifts"] == []
        assert d["shift_coverage"]["Manhã"]["status"] == "closed"
        assert d["shift_coverage"]["Manhã"]["min"] == 0
        for eid, val in d["assignments"].items():
            if eid == "E4" and iso in ("2026-12-24", "2026-12-25"):
                assert val == "FÉRIAS"
            else:
                assert val == CLOSED_DAY_LABEL

    # Feriado aberto (01/01) opera normalmente com cobertura mínima exigida
    jan1 = by_date["2027-01-01"]
    assert jan1["is_holiday"] is True
    assert jan1["is_closed"] is False
    assert jan1["shift_counts"]["Manhã"] >= 2
    assert jan1["shift_counts"]["Tarde"] >= 2

    # Laudo Técnico-Trabalhista OK e menção às datas fechadas
    hol_rule = next(r for r in aud["legal_report"]["rules"] if r["id"] == "holidays_and_coverage")
    assert hol_rule["status"] == "ok"
    assert "3 data(s) com posto fechado" in hol_rule["summary"]

    # Assinatura criptográfica SHA-256 íntegra
    h = compute_schedule_legal_hash(1, aud)
    assert verify_schedule_legal_hash(1, aud, h) is True

    # Edição manual alocando turno em dia fechado deve disparar erro CLOSED_DAY_WORK
    bad_override = [{"date": "2026-12-25", "assignments": {**by_date["2026-12-25"]["assignments"], "E1": "Manhã"}}]
    aud_bad = audit_schedule_consistency(res, shifts, team, override_days=bad_override)
    assert aud_bad["consistency"]["error_count"] >= 1
    assert any(i["code"] == "CLOSED_DAY_WORK" and i["employee_id"] == "E1" for i in aud_bad["consistency"]["issues"])


def test_posto_fechado_12x36_respeita_interjornada_36h_e_auditoria_zero_erros():
    from solver import CLOSED_DAY_LABEL, compute_schedule_legal_hash, verify_schedule_legal_hash

    shifts = [
        ShiftConfig("Diurno 12x36", "07:00", "19:00", break_minutes=60, min_staff=1, regime="12x36"),
        ShiftConfig("Noturno 12x36", "19:00", "31:00", break_minutes=60, min_staff=1, regime="12x36", intrajornada_mode="indemnified"),
    ]
    team = [
        EmployeeConfig("D1", "Carlos", "M", "Diurno 12x36", work_regime="12x36"),
        EmployeeConfig("D2", "Ana", "F", "Diurno 12x36", work_regime="12x36"),
        EmployeeConfig("N1", "Marcos", "M", "Noturno 12x36", work_regime="12x36"),
        EmployeeConfig("N2", "Beatriz", "F", "Noturno 12x36", work_regime="12x36"),
    ]
    closed_dts = [date(2026, 12, 25), date(2027, 1, 1), date(2027, 1, 3)]
    res = generate_schedule(
        team,
        shifts,
        date(2026, 12, 21),
        num_days=30,
        holidays=[date(2026, 12, 25), date(2027, 1, 1)],
        holiday_names={date(2026, 12, 25): "Natal", date(2027, 1, 1): "Ano Novo"},
        closed_dates=closed_dts,
        regime_12x36_legal_basis="acordo_individual",
    )
    aud = audit_schedule_consistency(res, shifts, team)
    assert aud["consistency"]["error_count"] == 0
    assert not any(i["code"] == "MIN_STAFF" for i in aud["consistency"]["issues"])
    assert not any(i["code"] in ("CONSECUTIVE_12X36", "REST_36H_VIOLATION", "SUNDAY_STREAK") for i in aud["consistency"]["issues"])
    assert aud["coverage_summary"]["closed_days"] == 3
    assert aud["coverage_summary"]["below_min_periods"] == 0

    by_date = {d["date"]: d for d in aud["days"]}
    for iso in ("2026-12-25", "2027-01-01", "2027-01-03"):
        d = by_date[iso]
        assert d["is_closed"] is True
        assert d["shift_counts"] == {"Diurno 12x36": 0, "Noturno 12x36": 0}
        assert all(v == CLOSED_DAY_LABEL for v in d["assignments"].values())

    h = compute_schedule_legal_hash(1, aud)
    assert verify_schedule_legal_hash(1, aud, h) is True


def test_reparo_mid_month_respeita_data_fechada_sem_escalar_ninguem():
    from repair import coverage_candidates, plan_schedule_repair
    from solver import CLOSED_DAY_LABEL

    shifts = _default_shifts()
    team = _default_team()
    closed_dt = date(2027, 1, 8)
    res = generate_schedule(
        team,
        shifts,
        date(2026, 12, 21),
        num_days=35,
        holidays=[closed_dt],
        holiday_names={closed_dt: "Fechamento programado"},
        closed_dates=[closed_dt],
    )
    # Atestado para E1 (Manhã) e E5 (Tarde) cobrindo a semana que inclui o dia fechado (08/01)
    team_sick = [
        EmployeeConfig(
            e.id, e.name, e.gender, e.fixed_shift,
            absences=[{"start": "2027-01-05", "end": "2027-01-09", "type": "atestado"}] if e.id in ("E1", "E5") else [],
        )
        for e in team
    ]
    draft_days = [{"date": d["date"], "assignments": dict(d["assignments"])} for d in res["days"]]
    plan = plan_schedule_repair(
        draft_days,
        shifts,
        team_sick,
        cutoff=date(2027, 1, 4),
        mode="minimal",
        closed_dates={closed_dt},
    )
    assert plan["feasible"] is True
    day_closed = next(d for d in plan["days"] if d["date"] == "2027-01-08")
    for eid, val in day_closed["assignments"].items():
        if eid in ("E1", "E5"):
            assert val == "ATESTADO"
        else:
            assert val == CLOSED_DAY_LABEL

    aud = audit_schedule_consistency(res, shifts, team_sick, override_days=plan["days"])
    assert aud["consistency"]["error_count"] == 0
    assert not any(i["code"] == "MIN_STAFF" for i in aud["consistency"]["issues"])

    with pytest.raises(ValueError, match="Posto fechado"):
        coverage_candidates(res, plan["days"], shifts, team_sick, "2027-01-08", "Manhã")


def test_min_staff_zero_validacoes_faixa_0_50_e_turno_todo_zerado():
    from solver import normalize_weekday_staff_map

    # Faixa 0..50 aceita 0 e 50
    assert normalize_weekday_staff_map({"seg": 0, "dom": 50}) == {"seg": 0, "dom": 50}
    with pytest.raises(ValueError):
        normalize_weekday_staff_map({"dom": -1})
    with pytest.raises(ValueError):
        normalize_weekday_staff_map({"dom": 51})

    # ShiftConfig com min_staff=0 mas ao menos 1 dia >= 1 é válido
    s_weekend = ShiftConfig(
        "Reforço FDS", "09:00", "17:00", 60,
        min_staff=0,
        min_staff_by_weekday={"sab": 1, "dom": 1},
    )
    assert s_weekend.is_inactive_on_weekday(0) is True  # seg
    assert s_weekend.is_inactive_on_weekday(5) is False  # sab
    assert s_weekend.min_staff_for_weekday(0) == 0
    assert s_weekend.desired_staff_for_weekday(0) == 0
    assert s_weekend.min_staff_for_weekday(5) == 1

    # desired_staff global NÃO reativa dia explicitamente zerado em min_staff_by_weekday,
    # a menos que desired_staff_by_weekday também seja explícito (reforço opcional)
    s_dom_off = ShiftConfig(
        "Comercial", "08:00", "17:00", 60,
        min_staff=2,
        desired_staff=3,
        min_staff_by_weekday={"dom": 0},
    )
    assert s_dom_off.min_staff_for_weekday(6) == 0
    assert s_dom_off.desired_staff_for_weekday(6) == 0
    assert s_dom_off.is_inactive_on_weekday(6) is True
    assert s_dom_off.desired_staff_for_weekday(0) == 3

    s_dom_optional = ShiftConfig(
        "Comercial", "08:00", "17:00", 60,
        min_staff=2,
        min_staff_by_weekday={"dom": 0},
        desired_staff_by_weekday={"dom": 1},
    )
    assert s_dom_optional.min_staff_for_weekday(6) == 0
    assert s_dom_optional.desired_staff_for_weekday(6) == 1
    assert s_dom_optional.is_inactive_on_weekday(6) is False

    # Rejeições obrigatórias
    with pytest.raises(ValueError, match="mínimo 1 frentista"):
        ShiftConfig("Zerado", "08:00", "16:00", 60, min_staff=0)
    with pytest.raises(ValueError, match="mínimo 1 frentista"):
        ShiftConfig(
            "Zerado por mapa", "08:00", "16:00", 60,
            min_staff=2,
            min_staff_by_weekday={"seg": 0, "ter": 0, "qua": 0, "qui": 0, "sex": 0, "sab": 0, "dom": 0},
        )
    with pytest.raises(ValueError):
        ShiftConfig("Negativo", "08:00", "16:00", 60, min_staff=-1)
    with pytest.raises(ValueError):
        ShiftConfig("Acima de 50", "08:00", "16:00", 60, min_staff=51)
    with pytest.raises(ValueError):
        ShiftConfig(
            "Desired menor que min", "08:00", "16:00", 60,
            min_staff=2,
            min_staff_by_weekday={"seg": 2},
            desired_staff_by_weekday={"seg": 1},
        )


def test_loja_fechada_recorrente_domingos_5x2_mantem_5_dias_semana_e_zero_alocacoes_domingo():
    shifts = [
        ShiftConfig(
            "Manhã", "06:00", "14:20", 60,
            min_staff=2,
            desired_staff=3,
            min_staff_by_weekday={"dom": 0},
        ),
        ShiftConfig(
            "Tarde", "14:00", "22:20", 60,
            min_staff=2,
            desired_staff=3,
            min_staff_by_weekday={"dom": 0},
        ),
    ]
    team = [
        EmployeeConfig("M1", "Ana", "F", "Manhã"),
        EmployeeConfig("M2", "Bruno", "M", "Manhã"),
        EmployeeConfig("M3", "Carla", "F", "Manhã"),
        EmployeeConfig("T1", "Diego", "M", "Tarde"),
        EmployeeConfig("T2", "Elisa", "F", "Tarde"),
        EmployeeConfig("T3", "Fabio", "M", "Tarde"),
    ]
    # 5 semanas completas (segunda 2027-01-04 a domingo 2027-02-07)
    res = generate_schedule(team, shifts, date(2027, 1, 4), num_days=35)
    aud = audit_schedule_consistency(res, shifts, team)

    assert aud["consistency"]["error_count"] == 0
    assert not any(i["code"] == "MIN_STAFF" for i in aud["consistency"]["issues"])
    assert aud["coverage_summary"]["below_min_periods"] == 0
    assert aud["coverage_summary"]["closed_days"] == 0
    assert aud["coverage_summary"]["inactive_periods"] == 10  # 5 domingos * 2 turnos

    sundays = [d for d in aud["days"] if date.fromisoformat(d["date"]).weekday() == 6]
    assert len(sundays) == 5
    for d in sundays:
        assert d["is_closed"] is False
        assert d["shift_counts"] == {"Manhã": 0, "Tarde": 0}
        assert all(v == "FOLGA" for v in d["assignments"].values())
        for s_name in ("Manhã", "Tarde"):
            cov = d["shift_coverage"][s_name]
            assert cov == {"min": 0, "desired": 0, "allocated": 0, "status": "inactive"}
        # Turno inativo não gera falso alerta de almoço apertado
        assert d.get("tight_lunch_shifts", []) == []

    # Semântica 5x2: loja fechada todo domingo entra como 1 dos 2 DSRs — todo colaborador
    # continua trabalhando EXATAMENTE 5 dias por semana (nunca reduzido para 4 dias).
    weeks: dict[tuple[int, int], list[dict]] = {}
    for d in aud["days"]:
        iso = date.fromisoformat(d["date"]).isocalendar()
        weeks.setdefault((iso[0], iso[1]), []).append(d)
    assert len(weeks) == 5
    for wk_days in weeks.values():
        assert len(wk_days) == 7
        for emp in team:
            worked = sum(1 for d in wk_days if d["assignments"][emp.id] in ("Manhã", "Tarde"))
            assert worked == 5, f"{emp.id} trabalhou {worked} dias (esperado 5)"

    # Hash jurídico v1 preservado byte-a-byte para escala 5x2
    from solver import detect_schedule_hash_schema, verify_schedule_legal_hash

    assert detect_schedule_hash_schema(aud) == "escala-legal-hash-v1"
    h = compute_schedule_legal_hash(1, aud)
    assert h == compute_schedule_legal_hash(1, aud, schema_version="v1")
    assert verify_schedule_legal_hash(1, aud, h) is True


def test_turno_comercial_seg_sex_com_zero_fim_de_semana_e_reforco_opcional():
    shifts = [
        ShiftConfig(
            "Comercial", "08:00", "17:00", 60,
            min_staff=2,
            min_staff_by_weekday={"sab": 0, "dom": 0},
        ),
        ShiftConfig(
            "Plantão", "07:00", "15:20", 60,
            min_staff=1,
            min_staff_by_weekday={"seg": 1, "ter": 1, "qua": 1, "qui": 1, "sex": 1, "sab": 1, "dom": 1},
        ),
        ShiftConfig(
            "Pico FDS", "10:00", "18:00", 60,
            min_staff=0,
            min_staff_by_weekday={"sab": 1, "dom": 1},
            desired_staff_by_weekday={"sex": 1},  # reforço opcional na sexta (min=0, desired=1)
        ),
    ]
    team = [
        EmployeeConfig("C1", "Alice", "F", "Comercial"),
        EmployeeConfig("C2", "Beto", "M", "Comercial"),
        EmployeeConfig("P1", "Caio", "M", None),
        EmployeeConfig("P2", "Duda", "F", None),
        EmployeeConfig("P3", "Enzo", "M", None),
        EmployeeConfig("P4", "Flavia", "F", None),
    ]
    res = generate_schedule(team, shifts, date(2027, 1, 4), num_days=35)
    aud = audit_schedule_consistency(res, shifts, team)

    assert aud["consistency"]["error_count"] == 0
    assert aud["coverage_summary"]["below_min_periods"] == 0

    for d in aud["days"]:
        wd = date.fromisoformat(d["date"]).weekday()
        if wd in (5, 6):  # sáb/dom
            assert d["shift_counts"]["Comercial"] == 0
            assert d["shift_coverage"]["Comercial"]["status"] == "inactive"
            assert d["assignments"]["C1"] == "FOLGA"
            assert d["assignments"]["C2"] == "FOLGA"
            assert d["shift_counts"]["Pico FDS"] >= 1
        else:
            assert d["shift_counts"]["Comercial"] >= 2
            assert d["assignments"]["C1"] == "Comercial"
            assert d["assignments"]["C2"] == "Comercial"
            if wd in (0, 1, 2, 3):  # seg..qui inativo em Pico FDS
                assert d["shift_counts"]["Pico FDS"] == 0
                assert d["shift_coverage"]["Pico FDS"]["status"] == "inactive"
            elif wd == 4:  # sexta opcional (min=0, desired=1)
                assert d["shift_coverage"]["Pico FDS"]["min"] == 0
                assert d["shift_coverage"]["Pico FDS"]["desired"] == 1
                assert d["shift_coverage"]["Pico FDS"]["status"] != "below_min"


def test_regressao_closed_dates_pontual_combinado_com_domingo_recorrente_zero():
    from solver import CLOSED_DAY_LABEL

    shifts = [
        ShiftConfig("Manhã", "06:00", "14:20", 60, min_staff=2, min_staff_by_weekday={"dom": 0}),
        ShiftConfig("Tarde", "14:00", "22:20", 60, min_staff=2, min_staff_by_weekday={"dom": 0}),
    ]
    team = [
        EmployeeConfig("M1", "Ana", "F", "Manhã"),
        EmployeeConfig("M2", "Bruno", "M", "Manhã"),
        EmployeeConfig("M3", "Carla", "F", "Manhã"),
        EmployeeConfig("T1", "Diego", "M", "Tarde"),
        EmployeeConfig("T2", "Elisa", "F", "Tarde"),
        EmployeeConfig("T3", "Fabio", "M", "Tarde"),
    ]
    # Fechamento pontual na sexta-feira 2027-01-15 (semana 2), além de fechado recorrente todo domingo
    closed_fri = date(2027, 1, 15)
    res = generate_schedule(
        team,
        shifts,
        date(2027, 1, 4),
        num_days=35,
        holidays=[closed_fri],
        holiday_names={closed_fri: "Feriado Municipal"},
        closed_dates=[closed_fri],
    )
    aud = audit_schedule_consistency(res, shifts, team)
    assert aud["consistency"]["error_count"] == 0
    assert aud["coverage_summary"]["closed_days"] == 1
    assert aud["coverage_summary"]["below_min_periods"] == 0

    by_date = {d["date"]: d for d in aud["days"]}
    d_closed = by_date["2027-01-15"]
    assert d_closed["is_closed"] is True
    assert d_closed["shift_counts"] == {"Manhã": 0, "Tarde": 0}
    assert all(v == CLOSED_DAY_LABEL for v in d_closed["assignments"].values())
    assert d_closed["shift_coverage"]["Manhã"]["status"] == "closed"

    # Semana 1 (sem feriado fechado) mantém 5 dias trabalhados; semana 2 (com sexta fechada)
    # permite 4 ou 5 dias sem inviabilidade; semanas 3 e 4 mantêm 5 dias trabalhados.
    weeks: dict[tuple[int, int], list[dict]] = {}
    for d in aud["days"]:
        iso = date.fromisoformat(d["date"]).isocalendar()
        weeks.setdefault((iso[0], iso[1]), []).append(d)
    for (yr, wk), wk_days in sorted(weeks.items()):
        has_closed = any(d["date"] == "2027-01-15" for d in wk_days)
        for emp in team:
            worked = sum(1 for d in wk_days if d["assignments"][emp.id] in ("Manhã", "Tarde"))
            if has_closed:
                assert 4 <= worked <= 5
            else:
                assert worked == 5