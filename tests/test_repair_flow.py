from datetime import date

from test_api import _load_app_with_tmp_db


def _login_and_publish(client):
    assert client.post("/api/login", json={"username": "admin", "password": "SenhaForte123"}).status_code == 200
    cfg = client.get("/api/stations/1/config").json()
    gen = client.post("/api/stations/1/generate", json={
        "start_date": "2026-12-21",
        "num_days": 35,
        "holidays": cfg["holidays"],
        "shifts": cfg["shifts"],
        "employees": cfg["employees"],
    })
    assert gen.status_code == 200, gen.text
    sid = gen.json()["schedule_id"]
    pub = client.post(f"/api/schedules/{sid}/publish")
    assert pub.status_code == 200, pub.text
    return sid, pub.json()


def test_reparo_meio_do_mes_retificacao_versionada_e_quem_avisar(tmp_path):
    _, main_mod, client = _load_app_with_tmp_db(tmp_path)
    sid, pub = _login_and_publish(client)
    assert len(pub["team_notified"]) == 9
    v1_hash = pub["legal_hash"]
    main_mod._today_local = lambda: date(2027, 1, 3)

    for emp in ("E1", "E2"):
        r = client.post("/api/stations/1/absences", json={
            "employee_id": emp, "start": "2027-01-04", "end": "2027-01-08", "type": "atestado", "apply_to_schedules": True,
        })
        assert r.status_code == 200
        assert r.json()["skipped_published_schedules"][0]["schedule_id"] == sid

    before = client.get(f"/api/schedules/{sid}").json()
    before_by_date = {d["date"]: d["assignments"] for d in before["days"]}

    plan = client.post(f"/api/schedules/{sid}/repair/plan", json={"days": [], "mode": "auto"}).json()
    assert plan["feasible"] is True
    assert plan["cutoff_date"] == "2027-01-03"
    assert plan["audit"]["error_count"] == 0
    assert plan["is_published"] is True
    for d in plan["days"]:
        if d["date"] < "2027-01-03":
            assert d["assignments"] == before_by_date[d["date"]]
    affected_ids = {a["employee_id"] for a in plan["affected_employees"]}
    assert {"E1", "E2"} <= affected_ids
    assert all(c["date"] >= "2027-01-03" for a in plan["affected_employees"] for c in a["changes"])
    e1 = next(a for a in plan["affected_employees"] if a["employee_id"] == "E1")
    sick_days = {c["date"]: c["after"] for c in e1["changes"] if "2027-01-04" <= c["date"] <= "2027-01-08"}
    assert sick_days and set(sick_days.values()) == {"ATESTADO"}
    assert e1["urgent"] is True

    tampered = [{"date": "2027-01-02", "assignments": {"E5": "FOLGA" if before_by_date["2027-01-02"]["E5"] != "FOLGA" else "Tarde"}}]
    r_past = client.post(f"/api/schedules/{sid}/retify", json={"days": tampered, "reason": "tentativa no passado"})
    assert r_past.status_code == 409

    r_noreason = client.post(f"/api/schedules/{sid}/retify", json={"days": plan["days"], "reason": ""})
    assert r_noreason.status_code == 400

    ret = client.post(f"/api/schedules/{sid}/retify", json={
        "days": plan["days"], "cutoff_date": plan["cutoff_date"], "reason": "Atestado de Carlos e João", "source": "repair:minimal",
    })
    assert ret.status_code == 200, ret.text
    body = ret.json()
    assert body["retification"]["republished"] is True
    assert body["schedule_status"] == "published"
    assert body["version"] == 2
    assert body["effective_from"] == "2027-01-03"
    assert body["integrity_valid"] is True
    assert body["legal_hash"] != v1_hash
    notified_ids = {n["employee_id"] for n in body["retification"]["team_notified"]}
    assert notified_ids == affected_ids & {"E1", "E2", "E3", "E4", "E5", "E6", "E7", "E8", "E9"}

    versions = client.get(f"/api/schedules/{sid}/versions").json()
    assert [v["version"] for v in versions["versions"]] == [2, 1]
    assert versions["versions"][1]["legal_hash"] == v1_hash
    assert versions["versions"][0]["reason"] == "Atestado de Carlos e João"
    assert {p["employee_id"] for p in versions["pending_acknowledgements"]} == notified_ids


def test_assistente_de_cobertura_e_plano_b_com_furo_sinalizado(tmp_path):
    _, main_mod, client = _load_app_with_tmp_db(tmp_path)
    sid, _ = _login_and_publish(client)
    main_mod._today_local = lambda: date(2027, 1, 3)
    sched = client.get(f"/api/schedules/{sid}").json()
    day = next(d for d in sched["days"] if d["date"] == "2027-01-06")
    morning = [eid for eid, v in day["assignments"].items() if v == "Manhã"]
    draft = [{"date": "2027-01-06", "assignments": {morning[0]: "FOLGA"}}]

    cov = client.post(f"/api/schedules/{sid}/coverage-candidates", json={"days": draft, "date": "2027-01-06", "shift": "Manhã"})
    assert cov.status_code == 200
    cands = cov.json()["candidates"]
    assert cands and all(c["employee_id"] != morning[1] for c in cands)
    assert [c["ok"] for c in cands] == sorted([c["ok"] for c in cands], reverse=True)

    for emp in ("E1", "E2", "E3"):
        client.post("/api/stations/1/absences", json={
            "employee_id": emp, "start": "2027-01-04", "end": "2027-01-08", "type": "atestado", "apply_to_schedules": True,
        })
    plan_b = client.post(f"/api/schedules/{sid}/repair/plan", json={"mode": "auto"}).json()
    # A escala inicial do gerador varia entre execuções; os dois desfechos de Plano B são válidos.
    assert plan_b["attempts"][0] == {"mode": "minimal", "label": "Reparo mínimo", "feasible": False, "timed_out": False}
    assert plan_b["mode"] in ("flex_fixed", "coverage_gap")
    if plan_b["mode"] == "flex_fixed":
        assert plan_b["fixed_shift_deviations"] and plan_b["audit"]["error_count"] == 0
    else:
        assert plan_b["coverage_shortfall"]

    for emp in ("E4", "E5", "E6", "E7"):
        client.post("/api/stations/1/absences", json={
            "employee_id": emp, "start": "2027-01-04", "end": "2027-01-08", "type": "atestado", "apply_to_schedules": True,
        })
    plan = client.post(f"/api/schedules/{sid}/repair/plan", json={"mode": "auto"}).json()
    assert plan["feasible"] is True
    assert [a["feasible"] for a in plan["attempts"]] == [False, False, True]
    assert plan["mode"] == "coverage_gap"
    assert plan["coverage_shortfall"]
    assert {i["code"] for i in plan["audit"]["issues"] if i["severity"] == "error"} == {"MIN_STAFF"}

    ret = client.post(f"/api/schedules/{sid}/retify", json={"days": plan["days"], "reason": "Três atestados simultâneos"})
    assert ret.status_code == 200
    body = ret.json()
    assert body["retification"]["kept_as_draft"] is True
    assert body["schedule_status"] == "draft"
    assert body["retification"]["team_notified"] == []


def test_app_do_frentista_link_avisos_ciencia_e_solicitacoes(tmp_path):
    _, main_mod, client = _load_app_with_tmp_db(tmp_path)
    sid, _ = _login_and_publish(client)
    main_mod._today_local = lambda: date(2027, 1, 3)

    assert client.get("/api/crew/me").status_code == 401
    link = client.post("/api/stations/1/crew/E3/link").json()
    assert link["path"].startswith("/equipe#t=")
    hdr = {"X-Crew-Token": link["token"]}

    me = client.get("/api/crew/me", headers=hdr).json()
    assert me["employee"]["id"] == "E3"
    assert me["schedules"][0]["schedule_id"] == sid
    assert len(me["schedules"][0]["days"]) == 35
    assert "assignments" not in me["schedules"][0]["days"][0]

    notes = client.get("/api/crew/notifications", headers=hdr).json()
    assert notes[0]["kind"] == "schedule_published"
    assert client.post(f"/api/crew/notifications/{notes[0]['id']}/ack", headers=hdr).json()["ok"] is True
    assert client.get("/api/crew/me", headers=hdr).json()["pending_acknowledgements"] == 0

    assert client.post("/api/crew/requests", headers=hdr, json={"type": "folga", "start": "2027-01-02"}).status_code == 400
    assert client.post("/api/crew/requests", headers=hdr, json={"type": "ferias", "start": "2027-01-10", "end": "2027-01-12"}).status_code == 400
    req = client.post("/api/crew/requests", headers=hdr, json={"type": "folga", "start": "2027-01-20", "note": "Consulta"})
    assert req.status_code == 200
    rid = req.json()["id"]
    assert client.post("/api/crew/requests", headers=hdr, json={"type": "folga", "start": "2027-01-20"}).status_code == 409

    inbox = client.get("/api/stations/1/crew-requests?status=pending").json()
    assert [r["id"] for r in inbox] == [rid]
    dec = client.post(f"/api/crew-requests/{rid}/decision", json={"decision": "approve", "response_note": "Ok"})
    assert dec.status_code == 200
    assert dec.json()["needs_retification"][0]["schedule_id"] == sid
    cfg = client.get("/api/stations/1/config").json()
    e3 = next(e for e in cfg["employees"] if e["id"] == "E3")
    assert any(a["start"] == "2027-01-20" and a["type"] == "folga" for a in e3["absences"])
    assert client.post(f"/api/crew-requests/{rid}/decision", json={"decision": "reject"}).status_code == 400
    notes = client.get("/api/crew/notifications", headers=hdr).json()
    assert notes[0]["kind"] == "request_decision" and "aprovada" in notes[0]["message"]

    # Reabrir não some com o que a equipe recebeu: o app segue mostrando a última versão publicada.
    assert client.post(f"/api/schedules/{sid}/reopen").status_code == 200
    me = client.get("/api/crew/me", headers=hdr).json()
    assert me["schedules"][0]["version"] == 1
    versions = client.get(f"/api/schedules/{sid}/versions").json()["versions"]
    assert [v["status"] for v in versions] == ["draft", "published"]

    other = client.post("/api/stations/1/crew/E4/link").json()
    assert client.post(f"/api/crew/notifications/{notes[0]['id']}/ack", headers={"X-Crew-Token": other["token"]}).status_code == 404

    client.post("/api/stations/1/crew/E3/link")
    assert client.get("/api/crew/me", headers=hdr).status_code == 401


def test_usuario_sem_posto_vinculado_nao_acessa_nenhum_posto(tmp_path):
    _, _, client = _load_app_with_tmp_db(tmp_path)
    assert client.post("/api/login", json={"username": "admin", "password": "SenhaForte123"}).status_code == 200
    assert client.post("/api/users", json={"username": "gerente_solto", "password": "Password123", "role": "gerente"}).status_code == 200
    client.post("/api/logout")
    assert client.post("/api/login", json={"username": "gerente_solto", "password": "Password123"}).status_code == 200
    assert client.post("/api/legal/accept", json={"accepted": True}).status_code == 200
    assert client.get("/api/stations").json() == []
    assert client.get("/api/stations/1/config").status_code == 403


def test_reparo_12x36_com_folguista_e_sem_folguista_sem_cruzar_5x2():
    from datetime import date
    from repair import plan_schedule_repair
    from solver import EmployeeConfig, ShiftConfig, audit_schedule_consistency, generate_schedule

    shifts = [
        ShiftConfig("Manhã", "06:00", "14:00", break_minutes=60, min_staff=1, regime="5x2"),
        ShiftConfig("Dia 12x36", "07:00", "19:00", break_minutes=60, min_staff=1, regime="12x36"),
    ]

    # Cenário A: 12x36 com folguista (3 frentistas p/ 1/dia) + equipe 5x2 -> reparo mínimo cobre sem cruzar regime
    team_with_backup = [
        EmployeeConfig("E1", "Pedro", "M", "Manhã", work_regime="5x2"),
        EmployeeConfig("E2", "Maria", "F", "Manhã", work_regime="5x2"),
        EmployeeConfig("D1", "Carlos", "M", "Dia 12x36", work_regime="12x36"),
        EmployeeConfig("D2", "Marcos", "M", "Dia 12x36", work_regime="12x36"),
        EmployeeConfig("D3", "Lucas", "M", "Dia 12x36", work_regime="12x36"),
    ]
    res = generate_schedule(team_with_backup, shifts, date(2026, 11, 2), num_days=30, regime_12x36_legal_basis="acordo_individual")
    # Atestado de 4 dias em um frentista 12x36 garantindo que ao menos 1 colega 12x36 estava de FOLGA na véspera (descanso 36h)
    day_before = next(d for d in res["days"] if d["date"] == "2026-11-13")["assignments"]
    pool_12 = ("D1", "D2", "D3")
    rested_12 = [eid for eid in pool_12 if day_before.get(eid) == "FOLGA"]
    sick_id = next((eid for eid in pool_12 if any(o != eid for o in rested_12)), "D1")
    team_sick = [
        EmployeeConfig(
            e.id,
            e.name,
            e.gender,
            e.fixed_shift,
            work_regime=e.work_regime,
            absences=[{"start": "2026-11-14", "end": "2026-11-17", "type": "atestado"}] if e.id == sick_id else [],
        )
        for e in team_with_backup
    ]
    plan = plan_schedule_repair(res["days"], shifts, team_sick, cutoff=date(2026, 11, 14), mode="minimal")
    assert plan["feasible"] is True
    aud = audit_schedule_consistency(res, shifts, team_sick, override_days=plan["days"])
    assert aud["consistency"]["error_count"] == 0
    for d in aud["days"]:
        assert d["assignments"]["E1"] in ("Manhã", "FOLGA")
        assert d["assignments"]["E2"] in ("Manhã", "FOLGA")

    # Cenário B: 12x36 SEM folguista (exatamente 2 frentistas p/ 1/dia) + equipe 5x2 -> coverage_gap NUNCA puxa 5x2
    team_tight = [
        EmployeeConfig("E1", "Pedro", "M", "Manhã", work_regime="5x2"),
        EmployeeConfig("E2", "Maria", "F", "Manhã", work_regime="5x2"),
        EmployeeConfig("D1", "Carlos", "M", "Dia 12x36", work_regime="12x36"),
        EmployeeConfig("D2", "Marcos", "M", "Dia 12x36", work_regime="12x36"),
    ]
    res_tight = generate_schedule(team_tight, shifts, date(2026, 11, 2), num_days=30, regime_12x36_legal_basis="acordo_individual")
    team_tight_sick = [
        EmployeeConfig(
            e.id,
            e.name,
            e.gender,
            e.fixed_shift,
            work_regime=e.work_regime,
            absences=[{"start": "2026-11-14", "end": "2026-11-17", "type": "atestado"}] if e.id == "D1" else [],
        )
        for e in team_tight
    ]
    plan_min = plan_schedule_repair(res_tight["days"], shifts, team_tight_sick, cutoff=date(2026, 11, 14), mode="minimal")
    assert plan_min["feasible"] is False

    plan_gap = plan_schedule_repair(res_tight["days"], shifts, team_tight_sick, cutoff=date(2026, 11, 14), mode="coverage_gap")
    assert plan_gap["feasible"] is True
    assert len(plan_gap["coverage_shortfall"]) >= 1
    assert all(sf["shift"] == "Dia 12x36" for sf in plan_gap["coverage_shortfall"])
    for d in plan_gap["days"]:
        assert d["assignments"]["E1"] != "Dia 12x36"
        assert d["assignments"]["E2"] != "Dia 12x36"


def test_reparo_com_desejado_por_dia_e_modo_misto_5x2_12x36():
    from datetime import date
    from repair import plan_schedule_repair
    from solver import EmployeeConfig, ShiftConfig, audit_schedule_consistency, generate_schedule

    shifts = [
        ShiftConfig(
            "Manhã", "06:00", "14:00", break_minutes=60, min_staff=2, regime="5x2",
            desired_staff_by_weekday={"sex": 4, "sab": 4},
        ),
        ShiftConfig(
            "Dia 12x36", "07:00", "19:00", break_minutes=60, min_staff=1, regime="12x36",
            desired_staff_by_weekday={"sex": 2, "sab": 2},
        ),
    ]
    team = [
        EmployeeConfig("M1", "Carlos", "M", "Manhã", work_regime="5x2"),
        EmployeeConfig("M2", "João", "M", "Manhã", work_regime="5x2"),
        EmployeeConfig("M3", "Ana", "F", "Manhã", work_regime="5x2"),
        EmployeeConfig("M4", "Mariana", "F", "Manhã", work_regime="5x2"),
        EmployeeConfig("D1", "Lucas", "M", "Dia 12x36", work_regime="12x36"),
        EmployeeConfig("D2", "Rafael", "M", "Dia 12x36", work_regime="12x36"),
        EmployeeConfig("D3", "Paula", "F", "Dia 12x36", work_regime="12x36"),
        EmployeeConfig("D4", "Beatriz", "F", "Dia 12x36", work_regime="12x36"),
    ]
    res = generate_schedule(team, shifts, date(2026, 11, 2), num_days=35, regime_12x36_legal_basis="acordo_individual")

    # Atestado em M1 durante uma semana (incluindo sexta e sábado com desired=4, extra_needed=2):
    # Com 3 pessoas disponíveis naquela semana, desired=4 é impossível, mas mínimo=2 continua plenamente viável!
    team_sick = [
        EmployeeConfig(
            e.id, e.name, e.gender, e.fixed_shift, work_regime=e.work_regime,
            absences=[{"start": "2026-11-16", "end": "2026-11-22", "type": "atestado"}] if e.id == "M1" else [],
        )
        for e in team
    ]
    plan_min = plan_schedule_repair(res["days"], shifts, team_sick, cutoff=date(2026, 11, 16), mode="minimal")
    assert plan_min["feasible"] is True
    aud_min = audit_schedule_consistency(res, shifts, team_sick, override_days=plan_min["days"])
    assert aud_min["consistency"]["error_count"] == 0
    assert aud_min["coverage_summary"]["below_min_periods"] == 0

    # Modo regenerate no período futuro busca reforço desejado sem alterar o passado
    plan_regen = plan_schedule_repair(res["days"], shifts, team_sick, cutoff=date(2026, 11, 16), mode="regenerate")
    assert plan_regen["feasible"] is True
    aud_regen = audit_schedule_consistency(res, shifts, team_sick, override_days=plan_regen["days"])
    assert aud_regen["consistency"]["error_count"] == 0
    # Passado preservado intacto
    for d_orig, d_new in zip(res["days"], plan_regen["days"]):
        if d_orig["date"] < "2026-11-16":
            assert d_new["assignments"] == d_orig["assignments"]
    # Nas semanas após o atestado (>= 2026-11-23), o reforço em sextas/sábados da Manhã e 12x36 é atingido
    post_peaks = [
        d for d in aud_regen["days"]
        if d["date"] >= "2026-11-23" and date.fromisoformat(d["date"]).weekday() in (4, 5)
    ]
    assert len(post_peaks) >= 2
    assert all(d["shift_coverage"]["Manhã"]["allocated"] >= 3 for d in post_peaks)
    assert all(d["shift_coverage"]["Dia 12x36"]["allocated"] >= 2 for d in post_peaks)

    # Modo coverage_gap com falta extrema (3 de 4 em Manhã de atestado, onde extra_needed=2) NÃO trava nem fica INFEASIBLE
    team_extreme = [
        EmployeeConfig(
            e.id, e.name, e.gender, e.fixed_shift, work_regime=e.work_regime,
            absences=[{"start": "2026-11-16", "end": "2026-11-20", "type": "atestado"}] if e.id in ("M1", "M2", "M3") else [],
        )
        for e in team
    ]
    plan_gap = plan_schedule_repair(res["days"], shifts, team_extreme, cutoff=date(2026, 11, 16), mode="coverage_gap")
    assert plan_gap["feasible"] is True
    assert len(plan_gap["coverage_shortfall"]) >= 1


def test_repair_respeita_min_zero_e_desired_zero_sem_alocar_dia_inativo():
    import pytest
    from repair import coverage_candidates, plan_schedule_repair
    from solver import EmployeeConfig, ShiftConfig, audit_schedule_consistency, generate_schedule

    shifts = [
        ShiftConfig(
            "Manhã", "06:00", "14:20", 60,
            min_staff=2,
            desired_staff=3,
            min_staff_by_weekday={"dom": 0},
        ),
        ShiftConfig(
            "Comercial", "08:00", "17:00", 60,
            min_staff=1,
            min_staff_by_weekday={"sab": 0, "dom": 0},
        ),
    ]
    team = [
        EmployeeConfig("M1", "Ana", "F", "Manhã"),
        EmployeeConfig("M2", "Bruno", "M", "Manhã"),
        EmployeeConfig("M3", "Carla", "F", "Manhã"),
        EmployeeConfig("C1", "Diego", "M", "Comercial"),
        EmployeeConfig("C2", "Elisa", "F", "Comercial"),
    ]
    res = generate_schedule(team, shifts, date(2027, 1, 4), num_days=35)

    # Atestado mid-month de 2 dias em M1 na semana 2 (M1 faz 3d + M2 5d + M3 5d = 13 >= 12 -> minimal viável)
    team_sick = [
        EmployeeConfig(
            e.id, e.name, e.gender, e.fixed_shift,
            absences=[{"start": "2027-01-12", "end": "2027-01-13", "type": "atestado"}] if e.id == "M1" else [],
        )
        for e in team
    ]
    for mode in ("minimal", "flex_fixed", "regenerate"):
        plan = plan_schedule_repair(res["days"], shifts, team_sick, cutoff=date(2027, 1, 11), mode=mode)
        assert plan["feasible"] is True, f"mode={mode} inviável"
        aud = audit_schedule_consistency(res, shifts, team_sick, override_days=plan["days"])
        assert aud["consistency"]["error_count"] == 0, f"mode={mode} erros={aud['consistency']['issues']}"
        for d in aud["days"]:
            wd = date.fromisoformat(d["date"]).weekday()
            if wd == 6:  # domingo inativo em ambos os turnos
                assert d["shift_counts"]["Manhã"] == 0
                assert d["shift_counts"]["Comercial"] == 0
                assert d["shift_coverage"]["Manhã"]["status"] == "inactive"
                assert d["shift_coverage"]["Comercial"]["status"] == "inactive"
            if wd == 5:  # sábado inativo em Comercial
                assert d["shift_counts"]["Comercial"] == 0
                assert d["shift_coverage"]["Comercial"]["status"] == "inactive"

    # coverage_gap sob falta extrema (M1 e M2 de atestado) ainda mantém domingo com 0 alocações e sem déficit no domingo
    team_extreme = [
        EmployeeConfig(
            e.id, e.name, e.gender, e.fixed_shift,
            absences=[{"start": "2027-01-12", "end": "2027-01-16", "type": "atestado"}] if e.id in ("M1", "M2") else [],
        )
        for e in team
    ]
    plan_gap = plan_schedule_repair(res["days"], shifts, team_extreme, cutoff=date(2027, 1, 11), mode="coverage_gap")
    assert plan_gap["feasible"] is True
    for d in plan_gap["days"]:
        wd = date.fromisoformat(d["date"]).weekday()
        if wd == 6:
            assert all(v not in ("Manhã", "Comercial") for v in d["assignments"].values())
        if wd == 5:
            assert all(v != "Comercial" for v in d["assignments"].values())
    assert not any(date.fromisoformat(sf["date"]).weekday() == 6 for sf in plan_gap["coverage_shortfall"])

    # coverage_candidates rejeita turno inativo naquele dia da semana
    with pytest.raises(ValueError, match="não opera neste dia da semana"):
        coverage_candidates(res, res["days"], shifts, team_sick, "2027-01-17", "Manhã")
    with pytest.raises(ValueError, match="não opera neste dia da semana"):
        coverage_candidates(res, res["days"], shifts, team_sick, "2027-01-16", "Comercial")
