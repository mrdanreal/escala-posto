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