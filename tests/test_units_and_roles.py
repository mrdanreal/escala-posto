import hashlib
import importlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
from datetime import date, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from repair import coverage_candidates, plan_schedule_repair
from solver import (
    EmployeeConfig,
    ShiftConfig,
    audit_schedule_consistency,
    compute_schedule_legal_hash,
    generate_schedule,
    is_employee_eligible_for_shift,
    is_role_eligible_for_tag,
    verify_schedule_legal_hash,
)


def _load_app_with_tmp_db(tmp_path: Path):
    os.environ["DATA_DIR"] = str(tmp_path)
    os.environ["ADMIN_INITIAL_PASSWORD"] = "SenhaForte123"
    for mod in ("main", "database"):
        if mod in sys.modules:
            del sys.modules[mod]
    import database
    import main

    importlib.reload(database)
    importlib.reload(main)
    return database, main, TestClient(main.app)


def test_migracao_aditiva_banco_legado_unidades_e_cargos(tmp_path: Path):
    db_file = tmp_path / "escala.db"
    conn = sqlite3.connect(db_file)
    conn.executescript(
        """
        CREATE TABLE stations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            code TEXT DEFAULT ''
        );
        CREATE TABLE shifts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            station_id INTEGER NOT NULL,
            name TEXT NOT NULL,
            start_hhmm TEXT NOT NULL,
            end_hhmm TEXT NOT NULL,
            break_minutes INTEGER NOT NULL DEFAULT 60,
            min_staff INTEGER NOT NULL DEFAULT 1,
            sort_order INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE employees (
            id TEXT NOT NULL,
            station_id INTEGER NOT NULL,
            name TEXT NOT NULL,
            gender TEXT NOT NULL DEFAULT 'M',
            fixed_shift TEXT,
            PRIMARY KEY (station_id, id)
        );
        INSERT INTO stations (id, name, code) VALUES (1, 'Posto Legado', 'PL');
        INSERT INTO shifts (station_id, name, start_hhmm, end_hhmm, min_staff, sort_order)
        VALUES (1, 'Manhã', '06:00', '14:00', 1, 0);
        INSERT INTO employees (id, station_id, name, gender, fixed_shift)
        VALUES ('E1', 1, 'Carlos', 'M', 'Manhã');
        """
    )
    conn.commit()
    conn.close()

    database, _, _ = _load_app_with_tmp_db(tmp_path)
    # Idempotência: chamar init_db novamente não falha
    database.init_db()

    with database.get_conn() as c:
        st = c.execute("SELECT unit_type, parent_station_id FROM stations WHERE id = 1").fetchone()
        assert st["unit_type"] == "posto_pista"
        assert st["parent_station_id"] is None

        sh = c.execute("SELECT role_tag FROM shifts WHERE station_id = 1").fetchone()
        assert sh["role_tag"] == ""

        emp = c.execute(
            "SELECT primary_role, allowed_roles_json FROM employees WHERE station_id = 1 AND id = 'E1'"
        ).fetchone()
        assert emp["primary_role"] == ""
        assert emp["allowed_roles_json"] == "[]"


def test_unidades_vinculadas_api_validacoes_ciclos_tenant_e_exclusao(tmp_path: Path):
    database, _, client = _load_app_with_tmp_db(tmp_path)
    assert client.post("/api/login", json={"username": "admin", "password": "SenhaForte123"}).status_code == 200

    # Cria posto principal padrão
    r_main = client.post("/api/stations", json={"name": "Posto Matriz", "code": "PM"})
    assert r_main.status_code == 200
    main_id = r_main.json()["id"]
    assert r_main.json()["unit_type"] == "posto_pista"
    assert r_main.json()["parent_station_id"] is None

    # Cria loja de conveniência vinculada ao posto principal
    r_conv = client.post(
        "/api/stations",
        json={
            "name": "Posto Matriz — Conveniência",
            "code": "PMC",
            "unit_type": "conveniencia",
            "parent_station_id": main_id,
        },
    )
    assert r_conv.status_code == 200
    conv_id = r_conv.json()["id"]
    assert r_conv.json()["unit_type"] == "conveniencia"
    assert r_conv.json()["parent_station_id"] == main_id

    # Rejeita tipo de unidade inválido
    r_bad_type = client.post(
        "/api/stations",
        json={"name": "Unidade Inválida", "unit_type": "aeroporto"},
    )
    assert r_bad_type.status_code == 422

    # Rejeita auto-referência
    r_self = client.put(
        f"/api/stations/{main_id}",
        json={"name": "Posto Matriz", "parent_station_id": main_id},
    )
    assert r_self.status_code == 400

    # Rejeita ciclo (Posto Matriz -> Conveniência -> Posto Matriz)
    r_cycle = client.put(
        f"/api/stations/{main_id}",
        json={"name": "Posto Matriz", "parent_station_id": conv_id},
    )
    assert r_cycle.status_code == 400
    assert "circular" in r_cycle.json()["detail"].lower()

    # Rejeita vínculo cross-tenant (posto de outra organização)
    with database.get_conn() as conn:
        cur = conn.execute(
            "INSERT INTO organizations (name, created_at) VALUES ('Outra Rede', '2026-01-01T00:00:00Z')"
        )
        other_org_id = cur.lastrowid
        cur2 = conn.execute(
            "INSERT INTO stations (name, code, organization_id, created_at) VALUES ('Posto Externo', 'PE', ?, '2026-01-01T00:00:00Z')",
            (other_org_id,),
        )
        other_station_id = cur2.lastrowid
    r_cross = client.put(
        f"/api/stations/{conv_id}",
        json={"name": "Posto Matriz — Conveniência", "parent_station_id": other_station_id},
    )
    assert r_cross.status_code == 400

    # Omitir unit_type e parent_station_id no PUT preserva valores existentes
    r_preserve = client.put(
        f"/api/stations/{conv_id}",
        json={"name": "Conveniência Renomeada", "code": "PMC2"},
    )
    assert r_preserve.status_code == 200
    assert r_preserve.json()["unit_type"] == "conveniencia"
    assert r_preserve.json()["parent_station_id"] == main_id

    # Passar parent_station_id=None desvincula explicitamente
    r_unlink = client.put(
        f"/api/stations/{conv_id}",
        json={"name": "Conveniência Independente", "parent_station_id": None},
    )
    assert r_unlink.status_code == 200
    assert r_unlink.json()["parent_station_id"] is None

    # Vincula novamente e deleta o posto principal -> conveniência permanece viva e desvinculada
    assert (
        client.put(
            f"/api/stations/{conv_id}",
            json={"name": "Conveniência Vinculada", "parent_station_id": main_id},
        ).status_code
        == 200
    )
    r_del = client.delete(f"/api/stations/{main_id}")
    assert r_del.status_code == 200
    stations_after = client.get("/api/stations").json()
    conv_after = next(s for s in stations_after if s["id"] == conv_id)
    assert conv_after["parent_station_id"] is None

    # delete_organization_cascade com unidades vinculadas e FK ativada funciona sem erro
    with database.get_conn() as conn:
        conn.execute("PRAGMA foreign_keys = ON")
        c1 = conn.execute(
            "INSERT INTO stations (name, code, organization_id, unit_type, created_at) VALUES ('Pai', 'P1', ?, 'posto_pista', '2026-01-01T00:00:00Z')",
            (other_org_id,),
        ).lastrowid
        conn.execute(
            "INSERT INTO stations (name, code, organization_id, unit_type, parent_station_id, created_at) VALUES ('Filha', 'F1', ?, 'conveniencia', ?, '2026-01-01T00:00:00Z')",
            (other_org_id, c1),
        )
        counts = database.delete_organization_cascade(conn, other_org_id)
        assert counts["stations"] == 3
        assert counts["organizations"] == 1


def test_solver_isolamento_rigido_de_cargos_e_polivalencia():
    assert is_role_eligible_for_tag("Caixa", [], "") is True
    assert is_role_eligible_for_tag("  caixa ", [], "Caixa") is True
    assert is_role_eligible_for_tag("Caixa", ["cozinha"], "Cozinha") is True
    assert is_role_eligible_for_tag("Caixa", [], "Cozinha") is False
    assert is_role_eligible_for_tag("", [], "Cozinha") is False

    shifts = [
        ShiftConfig(name="Caixa Manhã", start_hhmm="07:00", end_hhmm="15:00", break_minutes=60, min_staff=1, role_tag="Caixa"),
        ShiftConfig(name="Cozinha Manhã", start_hhmm="07:00", end_hhmm="15:00", break_minutes=60, min_staff=1, role_tag="Cozinha"),
    ]
    employees = [
        EmployeeConfig(id="CX1", name="Ana Caixa", gender="F", primary_role="Caixa"),
        EmployeeConfig(id="CX2", name="Bia Caixa", gender="F", primary_role="caixa "),
        EmployeeConfig(id="CZ1", name="Carlos Cozinha", gender="M", primary_role="Cozinha"),
        EmployeeConfig(id="POL1", name="Diego Polivalente", gender="M", primary_role="Caixa", allowed_roles=["Cozinha"]),
    ]

    result = generate_schedule(
        start_date=date(2026, 7, 1),
        num_days=30,
        shifts=shifts,
        employees=employees,
    )
    audited = audit_schedule_consistency(result, shifts, employees)
    assert audited["consistency"]["error_count"] == 0

    for day in result["days"]:
        assigns = day["assignments"]
        # CX1 e CX2 só podem trabalhar em Caixa Manhã (nunca em Cozinha Manhã)
        assert assigns["CX1"] in ("FOLGA", "Caixa Manhã")
        assert assigns["CX2"] in ("FOLGA", "Caixa Manhã")
        # CZ1 só pode trabalhar em Cozinha Manhã (nunca em Caixa Manhã)
        assert assigns["CZ1"] in ("FOLGA", "Cozinha Manhã")
        # POL1 pode cobrir ambos
        assert assigns["POL1"] in ("FOLGA", "Caixa Manhã", "Cozinha Manhã")

    # fixed_shift incompatível com cargo do colaborador deve ser rejeitado
    bad_emps = [
        EmployeeConfig(id="CX1", name="Ana Caixa", gender="F", fixed_shift="Cozinha Manhã", primary_role="Caixa"),
        EmployeeConfig(id="CX2", name="Bia Caixa", gender="F", primary_role="Caixa"),
        EmployeeConfig(id="CZ1", name="Carlos Cozinha", gender="M", primary_role="Cozinha"),
        EmployeeConfig(id="CZ2", name="Eva Cozinha", gender="F", primary_role="Cozinha"),
    ]
    with pytest.raises(ValueError, match="cargo"):
        generate_schedule(
            start_date=date(2026, 7, 1),
            num_days=30,
            shifts=shifts,
            employees=bad_emps,
        )

    # Sem gente elegível suficiente para um cargo específico emite erro claro
    no_kitchen = [
        EmployeeConfig(id="CX1", name="Ana", gender="F", primary_role="Caixa"),
        EmployeeConfig(id="CX2", name="Bia", gender="F", primary_role="Caixa"),
        EmployeeConfig(id="CX3", name="Caio", gender="M", primary_role="Caixa"),
    ]
    with pytest.raises(ValueError, match="Cozinha"):
        generate_schedule(
            start_date=date(2026, 7, 1),
            num_days=30,
            shifts=shifts,
            employees=no_kitchen,
        )


def test_solver_12x36_e_turno_sem_role_tag_compatibilidade():
    shifts = [
        ShiftConfig(name="Dia Caixa 12x36", start_hhmm="07:00", end_hhmm="19:00", break_minutes=60, min_staff=1, regime="12x36", role_tag="Caixa"),
        ShiftConfig(name="Apoio Geral", start_hhmm="08:00", end_hhmm="16:00", break_minutes=60, min_staff=1, regime="5x2", role_tag=""),
    ]
    employees = [
        EmployeeConfig(id="C1", name="Carla 12x36", gender="F", work_regime="12x36", primary_role="Caixa"),
        EmployeeConfig(id="C2", name="Bruno 12x36", gender="M", work_regime="12x36", primary_role="Caixa"),
        EmployeeConfig(id="X1", name="Lucas Cozinha", gender="M", work_regime="12x36", primary_role="Cozinha"),
        EmployeeConfig(id="G1", name="Paulo Geral", gender="M", work_regime="5x2", primary_role=""),
        EmployeeConfig(id="G2", name="Maria Geral", gender="F", work_regime="5x2", primary_role="Atendente"),
    ]
    res = generate_schedule(
        start_date=date(2026, 7, 1),
        num_days=30,
        shifts=shifts,
        employees=employees,
        regime_12x36_legal_basis="acordo_individual",
    )
    audited = audit_schedule_consistency(res, shifts, employees)
    assert audited["consistency"]["error_count"] == 0
    for day in res["days"]:
        assert day["assignments"]["X1"] == "FOLGA"
        assert day["assignments"]["G1"] in ("FOLGA", "Apoio Geral")
        assert day["assignments"]["G2"] in ("FOLGA", "Apoio Geral")


def test_repair_e_coverage_candidates_respeitam_isolamento_de_cargos():
    shifts = [
        ShiftConfig(name="Caixa", start_hhmm="07:00", end_hhmm="15:00", break_minutes=60, min_staff=1, role_tag="Caixa"),
        ShiftConfig(name="Cozinha", start_hhmm="07:00", end_hhmm="15:00", break_minutes=60, min_staff=1, role_tag="Cozinha"),
    ]
    employees = [
        EmployeeConfig(id="CX1", name="Ana Caixa", gender="F", primary_role="Caixa"),
        EmployeeConfig(id="CX2", name="Bia Caixa", gender="F", primary_role="Caixa"),
        EmployeeConfig(id="CZ1", name="Carlos Cozinha", gender="M", primary_role="Cozinha"),
        EmployeeConfig(id="CZ2", name="Davi Cozinha", gender="M", primary_role="Cozinha"),
        EmployeeConfig(id="POL1", name="Eva Polivalente", gender="F", primary_role="Caixa", allowed_roles=["Cozinha"]),
    ]
    base = generate_schedule(
        start_date=date(2026, 7, 1),
        num_days=30,
        shifts=shifts,
        employees=employees,
    )

    # Dia 5: quem está em Cozinha pega atestado
    target_date = base["days"][5]["date"]
    working_kitchen = [eid for eid, sh in base["days"][5]["assignments"].items() if sh == "Cozinha"]
    assert working_kitchen
    absent_id = working_kitchen[0]

    emps_with_med = []
    for e in employees:
        abs_list = [{"start": target_date, "end": target_date, "type": "atestado"}] if e.id == absent_id else []
        emps_with_med.append(
            EmployeeConfig(
                id=e.id,
                name=e.name,
                gender=e.gender,
                fixed_shift=e.fixed_shift,
                absences=abs_list,
                primary_role=e.primary_role,
                allowed_roles=list(e.allowed_roles),
            )
        )

    # 1) coverage_candidates para Cozinha NÃO pode sugerir CX1 nem CX2 (somente Cozinha ou POL1)
    draft_days = json.loads(json.dumps(base["days"]))
    draft_days[5]["assignments"][absent_id] = "ATESTADO"
    cands = coverage_candidates(
        schedule_data=base,
        draft_days=draft_days,
        shifts=shifts,
        employees=emps_with_med,
        target_iso=target_date,
        target_shift="Cozinha",
    )
    cand_ids = {c["employee_id"] for c in cands["candidates"]}
    assert "CX1" not in cand_ids
    assert "CX2" not in cand_ids
    for c in cands["candidates"]:
        emp_obj = next(e for e in emps_with_med if e.id == c["employee_id"])
        assert is_employee_eligible_for_shift(emp_obj, shifts[1]) is True

    # 2) plan_schedule_repair em flex_fixed e minimal NUNCA aloca incompatíveis
    for mode in ("minimal", "flex_fixed"):
        repaired = plan_schedule_repair(
            days=draft_days,
            shifts=shifts,
            employees=emps_with_med,
            cutoff=date.fromisoformat(target_date),
            mode=mode,
        )
        assert repaired["feasible"] is True
        audited_rep = audit_schedule_consistency(base, shifts, emps_with_med, override_days=repaired["days"])
        assert audited_rep["consistency"]["error_count"] == 0
        for d in repaired["days"]:
            for eid, sh_name in d["assignments"].items():
                if sh_name in ("FOLGA", "ATESTADO", "FERIAS", "AFASTAMENTO", "FECHADO"):
                    continue
                sh_obj = next(s for s in shifts if s.name == sh_name)
                emp_obj = next(e for e in emps_with_med if e.id == eid)
                assert is_employee_eligible_for_shift(emp_obj, sh_obj) is True


def test_auditoria_emite_role_mismatch_em_edicao_manual_e_preserva_hash_sem_cargos():
    # Parte A: auditoria detecta ROLE_MISMATCH
    shifts_roles = [
        ShiftConfig(name="Caixa", start_hhmm="07:00", end_hhmm="15:00", break_minutes=60, min_staff=1, role_tag="Caixa"),
        ShiftConfig(name="Cozinha", start_hhmm="07:00", end_hhmm="15:00", break_minutes=60, min_staff=1, role_tag="Cozinha"),
    ]
    emps_roles = [
        EmployeeConfig(id="CX1", name="Ana Caixa", gender="F", primary_role="Caixa"),
        EmployeeConfig(id="CX2", name="Bia Caixa", gender="F", primary_role="Caixa"),
        EmployeeConfig(id="CZ1", name="Carlos Cozinha", gender="M", primary_role="Cozinha"),
        EmployeeConfig(id="CZ2", name="Davi Cozinha", gender="M", primary_role="Cozinha"),
    ]
    res = generate_schedule(
        start_date=date(2026, 7, 1),
        num_days=30,
        shifts=shifts_roles,
        employees=emps_roles,
    )
    assert audit_schedule_consistency(res, shifts_roles, emps_roles)["consistency"]["error_count"] == 0

    # Força edição manual colocando CX1 (Caixa) na Cozinha no dia 0
    tampered = json.loads(json.dumps(res))
    tampered["days"][0]["assignments"]["CX1"] = "Cozinha"
    audited = audit_schedule_consistency(tampered, shifts_roles, emps_roles)
    role_issues = [i for i in audited["consistency"]["issues"] if i["code"] == "ROLE_MISMATCH"]
    assert len(role_issues) == 1
    assert role_issues[0]["severity"] == "error"
    assert role_issues[0]["employee_id"] == "CX1"

    # Parte B: preservação byte-a-byte do hash v1 e v2 quando não há cargos configurados
    shifts_plain = [
        ShiftConfig(name="Manhã", start_hhmm="06:00", end_hhmm="14:00", break_minutes=60, min_staff=1),
        ShiftConfig(name="Tarde", start_hhmm="14:00", end_hhmm="22:00", break_minutes=60, min_staff=1),
    ]
    emps_plain = [
        EmployeeConfig(id="E1", name="João", gender="M", fixed_shift="Manhã"),
        EmployeeConfig(id="E2", name="Maria", gender="F", fixed_shift="Manhã"),
        EmployeeConfig(id="E3", name="Pedro", gender="M", fixed_shift="Tarde"),
        EmployeeConfig(id="E4", name="Ana", gender="F", fixed_shift="Tarde"),
    ]
    res_plain = generate_schedule(
        start_date=date(2026, 7, 1),
        num_days=30,
        shifts=shifts_plain,
        employees=emps_plain,
    )
    # Remove os novos campos opcionais para simular snapshot legado pré-PR
    legacy_result = json.loads(json.dumps(res_plain))
    for s in legacy_result.get("shifts_snapshot", []):
        s.pop("role_tag", None)
    for e in legacy_result.get("roster", []):
        e.pop("primary_role", None)
        e.pop("allowed_roles", None)
    for e in legacy_result.get("emp_summary", []):
        e.pop("primary_role", None)
        e.pop("allowed_roles", None)

    for version in ("escala-legal-hash-v1", "escala-legal-hash-v2"):
        h_new = compute_schedule_legal_hash(1, res_plain, schema_version=version)
        h_old = compute_schedule_legal_hash(1, legacy_result, schema_version=version)
        assert h_new == h_old
        assert len(h_new) == 64
    assert verify_schedule_legal_hash(1, res_plain, compute_schedule_legal_hash(1, legacy_result)) is True


def test_api_config_validate_e_crew_isolamento_de_cargos(tmp_path: Path):
    _, _, client = _load_app_with_tmp_db(tmp_path)
    assert client.post("/api/login", json={"username": "admin", "password": "SenhaForte123"}).status_code == 200

    st_res = client.post(
        "/api/stations",
        json={"name": "Conveniência Central", "code": "CC", "unit_type": "conveniencia"},
    )
    assert st_res.status_code == 200
    st_id = st_res.json()["id"]

    shifts_payload = [
        {"name": "Caixa", "start_hhmm": "07:00", "end_hhmm": "15:00", "break_minutes": 60, "min_staff": 1, "role_tag": "Caixa"},
        {"name": "Cozinha", "start_hhmm": "07:00", "end_hhmm": "15:00", "break_minutes": 60, "min_staff": 1, "role_tag": "Cozinha"},
    ]
    emps_payload = [
        {"id": "CX1", "name": "Ana Caixa", "gender": "F", "primary_role": "Caixa", "allowed_roles": []},
        {"id": "CX2", "name": "Bia Caixa", "gender": "F", "primary_role": "Caixa", "allowed_roles": []},
        {"id": "CZ1", "name": "Carlos Cozinha", "gender": "M", "primary_role": "Cozinha", "allowed_roles": []},
        {"id": "CZ2", "name": "Davi Cozinha", "gender": "M", "primary_role": "Cozinha", "allowed_roles": []},
    ]

    r_cfg = client.put(f"/api/stations/{st_id}/config", json={"shifts": shifts_payload, "employees": emps_payload})
    assert r_cfg.status_code == 200

    cfg_get = client.get(f"/api/stations/{st_id}/config").json()
    assert cfg_get["unit_type"] == "conveniencia"
    assert cfg_get["shifts"][0]["role_tag"] == "Caixa"
    assert cfg_get["employees"][0]["primary_role"] == "Caixa"

    r_gen = client.post(
        f"/api/stations/{st_id}/generate",
        json={
            "start_date": "2026-07-01",
            "num_days": 30,
            "holidays": [],
            "shifts": shifts_payload,
            "employees": emps_payload,
            "save_to_history": True,
        },
    )
    assert r_gen.status_code == 200
    sched = r_gen.json()
    sched_id = sched["schedule_id"]
    assert sched["consistency"]["error_count"] == 0

    # Validação manual detecta ROLE_MISMATCH via /validate
    bad_days = json.loads(json.dumps(sched["days"]))
    bad_days[0]["assignments"]["CX1"] = "Cozinha"
    r_val = client.post(f"/api/schedules/{sched_id}/validate", json={"days": bad_days})
    assert r_val.status_code == 200
    val_issues = r_val.json()["consistency"]["issues"]
    assert any(i["code"] == "ROLE_MISMATCH" and i["employee_id"] == "CX1" for i in val_issues)

    # /api/crew/me expõe unit_type e /api/crew/requests bloqueia troca para cargo incompatível
    link = client.post(f"/api/stations/{st_id}/crew/CX1/link").json()
    hdr = {"X-Crew-Token": link["token"]}
    me = client.get("/api/crew/me", headers=hdr).json()
    assert me["station"]["unit_type"] == "conveniencia"
    assert me["employee"]["primary_role"] == "Caixa"
    assert any(s["name"] == "Cozinha" and s["role_tag"] == "Cozinha" for s in me["shifts"])

    future_day = (date.today() + timedelta(days=3)).isoformat()
    r_bad_swap = client.post(
        "/api/crew/requests",
        headers=hdr,
        json={"type": "troca_turno", "start": future_day, "desired_shift": "Cozinha"},
    )
    assert r_bad_swap.status_code == 400
    assert "cargo" in r_bad_swap.json()["detail"].lower()

    r_ok_swap = client.post(
        "/api/crew/requests",
        headers=hdr,
        json={"type": "troca_turno", "start": future_day, "desired_shift": "Caixa"},
    )
    assert r_ok_swap.status_code == 200


def test_intersecao_cargos_e_min_staff_by_weekday_zero():
    """Interseção PR #55 (min_staff_by_weekday=0) + PR #56 (isolamento rígido de cargos).

    Cenário: Caixa opera 7 dias/semana; Cozinha opera apenas Seg–Sex (sab=0, dom=0).
    - Cozinheiros em turno variável não podem herdar disponibilidade de Caixa no fim de semana
      (_emp_has_active_shift_on_weekday precisa filtrar por elegibilidade de cargo).
    - Feriado/fechamento pontual num sábado não pode abater a semana 5x2 de quem só é elegível
      para Cozinha (que já não opera aos sábados).
    - Reparo (minimal/flex_fixed) e coverage_candidates respeitam ambas as regras simultaneamente.
    """
    shifts = [
        ShiftConfig(
            name="Caixa",
            start_hhmm="07:00",
            end_hhmm="15:00",
            break_minutes=60,
            min_staff=1,
            role_tag="Caixa",
        ),
        ShiftConfig(
            name="Cozinha",
            start_hhmm="07:00",
            end_hhmm="15:00",
            break_minutes=60,
            min_staff=1,
            min_staff_by_weekday={"sab": 0, "dom": 0},
            role_tag="Cozinha",
        ),
    ]
    employees = [
        EmployeeConfig(id="CX1", name="Ana Caixa", gender="F", primary_role="Caixa"),
        EmployeeConfig(id="CX2", name="Bia Caixa", gender="F", primary_role="Caixa"),
        EmployeeConfig(id="CZ1", name="Carlos Cozinha", gender="M", primary_role="Cozinha"),
        EmployeeConfig(id="CZ2", name="Davi Cozinha", gender="M", primary_role="Cozinha"),
    ]

    # 2026-07-06 é segunda-feira; sábado da 1ª semana é 2026-07-11 (fechado pontualmente)
    start = date(2026, 7, 6)
    closed_sat = date(2026, 7, 11)
    res = generate_schedule(
        start_date=start,
        num_days=30,
        shifts=shifts,
        employees=employees,
        closed_dates=[closed_sat],
    )
    audited = audit_schedule_consistency(res, shifts, employees)
    assert audited["consistency"]["error_count"] == 0
    assert audited["coverage_summary"]["inactive_periods"] > 0

    for d in audited["days"]:
        dt = date.fromisoformat(d["date"])
        wd = dt.weekday()
        assigns = d["assignments"]
        # Isolamento de cargos inviolável em todos os dias
        assert assigns["CX1"] in ("FOLGA", "FECHADO", "Caixa")
        assert assigns["CX2"] in ("FOLGA", "FECHADO", "Caixa")
        assert assigns["CZ1"] in ("FOLGA", "FECHADO", "Cozinha")
        assert assigns["CZ2"] in ("FOLGA", "FECHADO", "Cozinha")
        if wd in (5, 6) and dt != closed_sat:
            # Sáb/Dom não fechados: Cozinha fica inativa (0 alocados, status == "inactive")
            assert d["shift_coverage"]["Cozinha"]["status"] == "inactive"
            assert d["shift_coverage"]["Cozinha"]["allocated"] == 0
            assert assigns["CZ1"] == "FOLGA"
            assert assigns["CZ2"] == "FOLGA"

    # Semana 1 (Seg 06/07 a Dom 12/07): fechamento pontual no sábado (dia já inativo da Cozinha)
    # NÃO deve reduzir a semana 5x2 dos cozinheiros para 4 dias — ambos trabalham os 5 dias úteis (Seg–Sex).
    week1_days = audited["days"][:7]
    for cz_id in ("CZ1", "CZ2"):
        worked_w1 = sum(1 for d in week1_days if d["assignments"][cz_id] == "Cozinha")
        assert worked_w1 == 5

    # coverage_candidates: domingo na Cozinha rejeita por turno inativo (min=0)
    sun_iso = audited["days"][6]["date"]
    assert date.fromisoformat(sun_iso).weekday() == 6
    with pytest.raises(ValueError, match="mínimo 0"):
        coverage_candidates(
            schedule_data=audited,
            draft_days=audited["days"],
            shifts=shifts,
            employees=employees,
            target_iso=sun_iso,
            target_shift="Cozinha",
        )

    # Atestado num dia útil (quarta da semana 2 = índice 9):
    # coverage_candidates para Cozinha só sugere elegíveis de Cozinha (nunca Caixa),
    # e plan_schedule_repair mantém isolamento de cargos e Cozinha inativa no fim de semana.
    wed_iso = audited["days"][9]["date"]
    assert date.fromisoformat(wed_iso).weekday() == 2
    emps_med = [
        EmployeeConfig(
            id=e.id,
            name=e.name,
            gender=e.gender,
            primary_role=e.primary_role,
            allowed_roles=list(e.allowed_roles),
            absences=[{"start": wed_iso, "end": wed_iso, "type": "atestado"}] if e.id == "CZ1" else [],
        )
        for e in employees
    ]
    draft_days = json.loads(json.dumps(audited["days"]))
    draft_days[9]["assignments"]["CZ1"] = "ATESTADO"
    draft_days[9]["assignments"]["CZ2"] = "FOLGA"

    cands = coverage_candidates(
        schedule_data=audited,
        draft_days=draft_days,
        shifts=shifts,
        employees=emps_med,
        target_iso=wed_iso,
        target_shift="Cozinha",
    )
    cand_ids = {c["employee_id"] for c in cands["candidates"]}
    assert "CX1" not in cand_ids
    assert "CX2" not in cand_ids
    assert "CZ2" in cand_ids

    for mode in ("minimal", "flex_fixed"):
        repaired = plan_schedule_repair(
            days=draft_days,
            shifts=shifts,
            employees=emps_med,
            cutoff=date.fromisoformat(wed_iso),
            mode=mode,
            closed_dates=[closed_sat],
        )
        assert repaired["feasible"] is True
        aud_rep = audit_schedule_consistency(audited, shifts, emps_med, override_days=repaired["days"])
        assert aud_rep["consistency"]["error_count"] == 0
        for d in repaired["days"]:
            dt = date.fromisoformat(d["date"])
            if dt.weekday() in (5, 6):
                assert d["assignments"]["CZ1"] in ("FOLGA", "FECHADO")
                assert d["assignments"]["CZ2"] in ("FOLGA", "FECHADO")
            assert d["assignments"]["CX1"] in ("FOLGA", "FECHADO", "Caixa")
            assert d["assignments"]["CX2"] in ("FOLGA", "FECHADO", "Caixa")


def test_frontend_progressive_disclosure_e_crew_copy():
    node_bin = shutil.which("node")
    if not node_bin:
        pytest.skip("Node.js indisponível")

    harness = r"""
const fs = require("fs");
const vm = require("vm");

function makeClassList(initial = []) {
  const set = new Set(initial.filter(Boolean));
  return {
    add: (...cls) => cls.forEach((c) => set.add(c)),
    remove: (...cls) => cls.forEach((c) => set.delete(c)),
    toggle: (c, force) => (force === undefined ? (set.has(c) ? set.delete(c) : set.add(c)) : force ? set.add(c) : set.delete(c)),
    contains: (c) => set.has(c),
  };
}

function makeEl(id = "") {
  return {
    id,
    innerHTML: "",
    textContent: "",
    value: "",
    open: false,
    classList: makeClassList(),
    dataset: {},
    setAttribute(k, v) { this[k] = v; },
    addEventListener() {},
    querySelectorAll() { return []; },
    querySelector() { return null; },
  };
}

const elements = {};
for (const id of [
  "shiftsContainer", "employeesBody", "wizShiftsContainer", "wizEmployeesBody",
  "wizRoleColHeader", "teamRoleColHeader", "roleSuggestionsList",
  "wizRolesToggleBtn", "teamRolesToggleBtn", "shiftsRolesToggleBtn",
  "wizTeamCapacitySummary", "teamCapacitySummary", "wiz12x36SummaryBanner", "team12x36SummaryBanner",
]) {
  elements[id] = makeEl(id);
}

const sandbox = {
  console,
  Math,
  Date,
  Map,
  Set,
  Number,
  String,
  Boolean,
  Array,
  Object,
  JSON,
  URLSearchParams,
  setTimeout: () => 0,
  clearTimeout: () => {},
  document: {
    documentElement: makeEl("html"),
    body: makeEl("body"),
    getElementById: (id) => (elements[id] ||= makeEl(id)),
    querySelector: () => null,
    querySelectorAll: () => [],
    addEventListener: () => {},
    createElement: () => makeEl(),
  },
  window: {
    location: { pathname: "/", search: "", hash: "", origin: "http://localhost:8000" },
    addEventListener: () => {},
  },
  location: { pathname: "/", search: "", hash: "", origin: "http://localhost:8000" },
  localStorage: { getItem: () => null, setItem: () => {}, removeItem: () => {} },
  sessionStorage: { getItem: () => null, setItem: () => {}, removeItem: () => {} },
  fetch: async () => ({ ok: false, status: 401, json: async () => ({}) }),
};
sandbox.window.document = sandbox.document;
vm.createContext(sandbox);

const appSrc = fs.readFileSync("static/app.js", "utf8");
vm.runInContext(appSrc, sandbox);

// 1) Posto padrão (posto_pista, sem cargos): progressive disclosure mantém UI idêntica à produção
vm.runInContext(`
  currentUser = { role: "admin" };
  stations = [{ id: 1, name: "Posto Padrão", code: "PP", unit_type: "posto_pista", parent_station_id: null }];
  currentStationId = 1;
  rolesModeEnabled = false;
  shifts = [
    normalizeShiftObj({ name: "Manhã", start_hhmm: "06:00", end_hhmm: "14:00", break_minutes: 60, min_staff: 1 }),
    normalizeShiftObj({ name: "Tarde", start_hhmm: "14:00", end_hhmm: "22:00", break_minutes: 60, min_staff: 1 }),
  ];
  employees = [
    { id: "E1", name: "João", gender: "M", fixed_shift: "Manhã", work_regime: "5x2", absences: [], primary_role: "", allowed_roles: [] },
    { id: "E2", name: "Maria", gender: "F", fixed_shift: "Tarde", work_regime: "5x2", absences: [], primary_role: "", allowed_roles: [] },
  ];
  renderShifts();
  renderEmployees();
`, sandbox);

const defaultShiftHtml = elements.shiftsContainer.innerHTML;
const defaultEmpHtml = elements.employeesBody.innerHTML;
if (sandbox.isRolesUiActive()) throw new Error("isRolesUiActive deveria ser false em posto padrão sem cargos");
if (defaultShiftHtml.includes("shift-role-tag")) throw new Error("Input de cargo vazou para card de turno em posto padrão");
if (defaultEmpHtml.includes("emp-primary-role") || defaultEmpHtml.includes("emp-allowed-roles")) {
  throw new Error("Coluna de cargo vazou para tabela de equipe em posto padrão");
}
if (!elements.wizRoleColHeader.classList.contains("hidden") || !elements.teamRoleColHeader.classList.contains("hidden")) {
  throw new Error("Cabeçalho de coluna de cargo deveria ficar oculto em posto padrão");
}

// 2) Ativar modo opt-in de cargos exibe os controles discretamente
vm.runInContext(`toggleRolesMode();`, sandbox);
if (!sandbox.isRolesUiActive()) throw new Error("toggleRolesMode deveria ativar UI de cargos");
if (!elements.shiftsContainer.innerHTML.includes("shift-role-tag")) throw new Error("Input de cargo não apareceu ao ativar modo de cargos");
if (!elements.employeesBody.innerHTML.includes("emp-primary-role")) throw new Error("Coluna de cargo não apareceu ao ativar modo de cargos");
if (elements.teamRoleColHeader.classList.contains("hidden")) throw new Error("Cabeçalho de coluna de cargo deveria aparecer quando ativo");

// 3) Recalibração de isHighDemandAnomaly para multi-cargo + min_staff_by_weekday=0
const anomalyMultiRole = vm.runInContext(`
  (() => {
    shifts = [
      normalizeShiftObj({ name: "Caixa Manhã", start_hhmm: "07:00", end_hhmm: "15:00", break_minutes: 60, min_staff: 1, role_tag: "Caixa" }),
      normalizeShiftObj({ name: "Cozinha Manhã", start_hhmm: "07:00", end_hhmm: "15:00", break_minutes: 60, min_staff: 1, role_tag: "Cozinha" }),
    ];
    employees = [
      { id: "1", name: "A", gender: "M", work_regime: "5x2", primary_role: "Caixa", allowed_roles: [] },
      { id: "2", name: "B", gender: "F", work_regime: "5x2", primary_role: "Cozinha", allowed_roles: [] },
    ];
    return computeTeamCapacityAnalysis().isHighDemandAnomaly;
  })()
`, sandbox);
if (anomalyMultiRole !== false) {
  throw new Error("isHighDemandAnomaly deu falso positivo em conveniência com 2 cargos distintos");
}

const anomalyRolesAndZeroDays = vm.runInContext(`
  (() => {
    shifts = [
      normalizeShiftObj({ name: "Caixa Semanal 1", start_hhmm: "07:00", end_hhmm: "15:00", break_minutes: 60, min_staff: 1, min_staff_by_weekday: { sab: 0, dom: 0 }, role_tag: "Caixa" }),
      normalizeShiftObj({ name: "Caixa Semanal 2", start_hhmm: "15:00", end_hhmm: "23:00", break_minutes: 60, min_staff: 1, min_staff_by_weekday: { sab: 0, dom: 0 }, role_tag: "Caixa" }),
      normalizeShiftObj({ name: "Caixa FDS 1", start_hhmm: "08:00", end_hhmm: "16:00", break_minutes: 60, min_staff: 0, min_staff_by_weekday: { seg: 0, ter: 0, qua: 0, qui: 0, sex: 0, sab: 1, dom: 1 }, role_tag: "Caixa" }),
      normalizeShiftObj({ name: "Caixa FDS 2", start_hhmm: "16:00", end_hhmm: "24:00", break_minutes: 60, min_staff: 0, min_staff_by_weekday: { seg: 0, ter: 0, qua: 0, qui: 0, sex: 0, sab: 1, dom: 1 }, role_tag: "Caixa" }),
      normalizeShiftObj({ name: "Cozinha Seg-Sex", start_hhmm: "07:00", end_hhmm: "15:00", break_minutes: 60, min_staff: 1, min_staff_by_weekday: { sab: 0, dom: 0 }, role_tag: "Cozinha" }),
    ];
    return computeTeamCapacityAnalysis().isHighDemandAnomaly;
  })()
`, sandbox);
if (anomalyRolesAndZeroDays !== false) {
  throw new Error("isHighDemandAnomaly deu falso positivo na interseção de cargos + dias zerados");
}

// 4) static/crew.js: copy adaptada por unit_type mantendo "Posto fechado" para posto_pista
const crewSandbox = {
  console,
  Date,
  Map,
  Set,
  Number,
  String,
  Boolean,
  Array,
  Object,
  JSON,
  URLSearchParams,
  document: {
    getElementById: () => makeEl(),
    querySelector: () => null,
    querySelectorAll: () => [],
    addEventListener: () => {},
  },
  window: {
    location: { pathname: "/equipe", search: "", hash: "" },
    addEventListener: () => {},
  },
  localStorage: { getItem: () => null, setItem: () => {}, removeItem: () => {} },
  fetch: async () => ({ ok: false, status: 401, json: async () => ({}) }),
};
vm.createContext(crewSandbox);
const crewSrc = fs.readFileSync("static/crew.js", "utf8");
vm.runInContext(crewSrc, crewSandbox);

const crewChecks = vm.runInContext(`
  (() => {
    crewData = { station: { unit_type: "posto_pista" }, employee: { primary_role: "Caixa", allowed_roles: [] } };
    const lblPosto = closedUnitLabel();
    crewData.station.unit_type = "conveniencia";
    const lblConv = closedUnitLabel();
    crewData.station.unit_type = "comercio";
    const lblCom = closedUnitLabel();
    const okSame = isCrewEligibleForShift({ name: "Caixa", role_tag: "caixa" });
    const badOther = isCrewEligibleForShift({ name: "Cozinha", role_tag: "Cozinha" });
    const okOpen = isCrewEligibleForShift({ name: "Geral", role_tag: "" });
    return { lblPosto, lblConv, lblCom, okSame, badOther, okOpen };
  })()
`, crewSandbox);

if (crewChecks.lblPosto !== "Posto fechado") throw new Error("Copy padrão mudou: " + crewChecks.lblPosto);
if (crewChecks.lblConv !== "Loja fechada") throw new Error("Copy conveniência inesperada: " + crewChecks.lblConv);
if (crewChecks.lblCom !== "Fechado") throw new Error("Copy comércio inesperada: " + crewChecks.lblCom);
if (!crewChecks.okSame || crewChecks.badOther || !crewChecks.okOpen) {
  throw new Error("isCrewEligibleForShift falhou: " + JSON.stringify(crewChecks));
}

console.log("OK_FRONTEND_PROGRESSIVE_DISCLOSURE");
"""
    proc = subprocess.run(
        [node_bin, "-e", harness],
        cwd=str(Path(__file__).resolve().parent.parent),
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"Falha no teste JS:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    assert "OK_FRONTEND_PROGRESSIVE_DISCLOSURE" in proc.stdout


def test_html_e_api_seletor_tipo_unidade_e_permissoes(tmp_path: Path):
    _, _, client = _load_app_with_tmp_db(tmp_path)

    html = client.get("/app").text
    css = client.get("/static/styles.css").text

    # 1) Cadastro de unidade: seletor Tipo de unidade diretamente visível (fora de <details>)
    assert 'id="newStationAdvancedDetails"' not in html
    assert 'id="newStationUnitType"' in html
    assert 'data-change-action="new-station-unit-type"' in html
    assert "Posto de Combustível (Pista)" in html
    assert "Loja de Conveniência" in html
    assert "Comércio em geral" in html
    assert 'id="newStationParentWrap" class="hidden"' in html
    assert "Vinculada ao posto (opcional)" in html

    # 2) Equipe & Turnos: seletor discreto no topo sem handlers inline (CSP estrita)
    assert 'id="teamUnitTypeControl"' in html
    assert 'id="teamUnitTypeBtn-posto_pista"' in html
    assert 'id="teamUnitTypeBtn-conveniencia"' in html
    assert 'id="teamUnitTypeBtn-comercio"' in html
    assert 'data-click-action="set-station-unit-type"' in html
    assert "Separar por cargos/funções (opcional)" in html
    assert 'id="teamMainGrid"' in html
    assert 'id="teamEmployeesTable"' in html
    assert "#teamMainGrid.roles-active" in css

    # 3) Permissões PUT /api/stations/{id}: admin/superadmin pode alternar unit_type preservando parent_station_id; gerente recebe 403
    assert client.post("/api/login", json={"username": "admin", "password": "SenhaForte123"}).status_code == 200
    r_parent = client.post("/api/stations", json={"name": "Posto Matriz UX", "code": "PMU"})
    assert r_parent.status_code == 200
    parent_id = r_parent.json()["id"]

    r_child = client.post(
        "/api/stations",
        json={
            "name": "Loja Matriz UX",
            "code": "LMU",
            "unit_type": "conveniencia",
            "parent_station_id": parent_id,
        },
    )
    assert r_child.status_code == 200
    child_id = r_child.json()["id"]

    # Alternar apenas unit_type (omitindo parent_station_id) preserva o vínculo existente
    r_put = client.put(
        f"/api/stations/{child_id}",
        json={"name": "Loja Matriz UX", "code": "LMU", "unit_type": "comercio"},
    )
    assert r_put.status_code == 200
    assert r_put.json()["unit_type"] == "comercio"
    assert r_put.json()["parent_station_id"] == parent_id

    # Cria gerente vinculado à unidade e confirma que PUT /api/stations/{id} é bloqueado (403)
    r_usr = client.post(
        "/api/users",
        json={
            "username": "gerente_ux",
            "password": "SenhaGerente123",
            "role": "gerente",
            "station_ids": [child_id],
        },
    )
    assert r_usr.status_code == 200
    client.post("/api/logout")
    assert client.post("/api/login", json={"username": "gerente_ux", "password": "SenhaGerente123"}).status_code == 200
    r_forbidden = client.put(
        f"/api/stations/{child_id}",
        json={"name": "Loja Matriz UX", "code": "LMU", "unit_type": "posto_pista"},
    )
    assert r_forbidden.status_code == 403


def test_frontend_seletor_tipo_unidade_auto_cargos_rotulos_e_preservacao_posto():
    node_bin = shutil.which("node")
    if not node_bin:
        pytest.skip("Node.js indisponível")

    harness = r"""
const fs = require("fs");
const vm = require("vm");

function makeClassList(initial = []) {
  const set = new Set(initial.filter(Boolean));
  return {
    add: (...cls) => cls.forEach((c) => c && set.add(c)),
    remove: (...cls) => cls.forEach((c) => set.delete(c)),
    toggle: (c, force) => (force === undefined ? (set.has(c) ? (set.delete(c), false) : (set.add(c), true)) : force ? (set.add(c), true) : (set.delete(c), false)),
    contains: (c) => set.has(c),
  };
}

function makeEl(id = "", initialClasses = []) {
  const attrs = {};
  return {
    id,
    innerHTML: "",
    textContent: "",
    value: "",
    placeholder: "",
    title: "",
    disabled: false,
    open: false,
    classList: makeClassList(initialClasses),
    dataset: {},
    setAttribute(k, v) { attrs[k] = String(v); },
    getAttribute(k) { return attrs[k] ?? null; },
    addEventListener() {},
    appendChild() {},
    remove() {},
    focus() {},
    querySelectorAll() { return []; },
    querySelector() { return makeEl("child"); },
  };
}

const elements = {
  newStationParentWrap: makeEl("newStationParentWrap", ["hidden"]),
  teamRoleColHeader: makeEl("teamRoleColHeader", ["hidden"]),
  wizRoleColHeader: makeEl("wizRoleColHeader", ["hidden"]),
};

const putCalls = [];
const sandbox = {
  console,
  Math,
  Date,
  Map,
  Set,
  Number,
  String,
  Boolean,
  Array,
  Object,
  JSON,
  Promise,
  URLSearchParams,
  setTimeout,
  clearTimeout,
  document: {
    documentElement: makeEl("html"),
    body: makeEl("body"),
    getElementById: (id) => (elements[id] ||= makeEl(id)),
    querySelector: () => null,
    querySelectorAll: () => [],
    addEventListener: () => {},
    createElement: () => makeEl(),
  },
  window: {
    innerWidth: 1440,
    innerHeight: 900,
    location: { pathname: "/app", search: "", hash: "", origin: "http://localhost:8000" },
    addEventListener: () => {},
  },
  location: { pathname: "/app", search: "", hash: "", origin: "http://localhost:8000" },
  localStorage: { getItem: () => null, setItem: () => {}, removeItem: () => {} },
  sessionStorage: { getItem: () => null, setItem: () => {}, removeItem: () => {} },
  fetch: async (url, opts = {}) => {
    if (String(url).startsWith("/api/stations/") && opts.method === "PUT") {
      const body = JSON.parse(opts.body);
      putCalls.push({ url, body });
      return {
        ok: true,
        status: 200,
        json: async () => ({ ok: true, unit_type: body.unit_type, parent_station_id: 99 }),
      };
    }
    return { ok: false, status: 401, json: async () => ({}) };
  },
};
sandbox.window.document = sandbox.document;
sandbox.globalThis = sandbox;
vm.createContext(sandbox);

const appSrc = fs.readFileSync("static/app.js", "utf8");
vm.runInContext(appSrc, sandbox);

(async () => {
  await new Promise((r) => setTimeout(r, 10));
  // 1) Estado inicial em posto_pista: 100% preservado
  vm.runInContext(`
    currentUser = { username: "admin", role: "admin" };
    currentView = "team";
    stations = [
      { id: 1, name: "Posto Matriz", code: "PM", unit_type: "posto_pista", parent_station_id: null },
      { id: 2, name: "Loja Conveniência", code: "LC", unit_type: "conveniencia", parent_station_id: 1 },
    ];
    currentStationId = 1;
    rolesModeEnabled = false;
    shifts = [normalizeShiftObj({ name: "Manhã", start_hhmm: "06:00", end_hhmm: "14:00", break_minutes: 60, min_staff: 2 })];
    employees = [
      { id: "E1", name: "João Editado", gender: "M", fixed_shift: "Manhã", work_regime: "5x2", absences: [], primary_role: "", allowed_roles: [] },
    ];
    teamDirty = true;
    navigateTo("team");
  `, sandbox);

  if (sandbox.isRolesUiActive()) throw new Error("posto_pista não deveria ativar cargos automaticamente");
  if (elements.pageSubtitle.textContent !== "Cadastro estrutural de turnos e frentistas • Posto Matriz") {
    throw new Error("Subtítulo de posto_pista mudou: " + elements.pageSubtitle.textContent);
  }
  if (elements.teamShiftsCardTitle.textContent !== "Turnos do Posto") throw new Error("Título turnos posto_pista mudou");
  if (elements.teamMembersCardTitleText.textContent !== "Frentistas") throw new Error("Título equipe posto_pista mudou");
  if (elements.teamAddEmployeeBtn.textContent !== "+ Frentista") throw new Error("Botão adicionar posto_pista mudou");
  if (!elements.teamStatsLine.textContent.includes("frentista(s)")) throw new Error("Stats line posto_pista mudou");
  if (elements.teamRolesToggleBtn.textContent !== "Separar por cargos/funções (opcional)") {
    throw new Error("Toggle rodapé posto_pista mudou: " + elements.teamRolesToggleBtn.textContent);
  }
  if (!elements.teamRoleColHeader.classList.contains("hidden")) throw new Error("Cargo deveria ficar oculto em posto_pista");
  if (elements.teamMainGrid.classList.contains("roles-active")) throw new Error("roles-active não deve estar ativo em posto_pista sem cargos");
  if (elements["teamUnitTypeBtn-posto_pista"].getAttribute("aria-pressed") !== "true") throw new Error("Botão Posto deveria estar ativo");
  if (elements["teamUnitTypeBtn-conveniencia"].disabled) throw new Error("Admin deve poder clicar no seletor de tipo");

  // 2) Admin alterna para Conveniência no topo de Equipe & Turnos: persiste via PUT preservando edições locais não salvas
  await vm.runInContext(`setCurrentStationUnitType("conveniencia")`, sandbox);
  if (putCalls.length !== 1) throw new Error("Esperava 1 PUT ao trocar para conveniencia, obteve " + putCalls.length);
  if (putCalls[0].url !== "/api/stations/1") throw new Error("URL PUT inesperada: " + putCalls[0].url);
  if (putCalls[0].body.unit_type !== "conveniencia" || putCalls[0].body.name !== "Posto Matriz" || "parent_station_id" in putCalls[0].body) {
    throw new Error("Payload PUT inesperado: " + JSON.stringify(putCalls[0].body));
  }
  const dirtyPreserved = vm.runInContext(`teamDirty === true && employees[0].name === "João Editado"`, sandbox);
  if (!dirtyPreserved) throw new Error("Edições locais não salvas foram perdidas ao trocar unit_type");
  if (!sandbox.isRolesUiActive()) throw new Error("Conveniência deveria ativar cargos automaticamente");
  if (elements.teamRoleColHeader.classList.contains("hidden")) throw new Error("Coluna Cargo deveria aparecer automaticamente em Conveniência");
  if (!elements.shiftsContainer.innerHTML.includes("shift-role-tag")) throw new Error("role_tag deveria aparecer nos turnos em Conveniência");
  if (!elements.employeesBody.innerHTML.includes("emp-primary-role")) throw new Error("Cargo principal deveria aparecer na equipe em Conveniência");
  if (!elements.teamMainGrid.classList.contains("roles-active") || !elements.teamEmployeesTable.classList.contains("roles-active")) {
    throw new Error("Classe roles-active não aplicada ao grid/tabela em Conveniência");
  }
  if (elements.pageSubtitle.textContent !== "Cadastro estrutural de turnos e colaboradores • Posto Matriz") {
    throw new Error("Subtítulo de conveniencia incorreto: " + elements.pageSubtitle.textContent);
  }
  if (elements.teamShiftsCardTitle.textContent !== "Turnos da Loja") throw new Error("Título turnos conveniencia incorreto: " + elements.teamShiftsCardTitle.textContent);
  if (elements.teamMembersCardTitleText.textContent !== "Colaboradores") throw new Error("Título equipe conveniencia incorreto");
  if (elements.teamAddEmployeeBtn.textContent !== "+ Colaborador") throw new Error("Botão adicionar conveniencia incorreto");
  if (!elements.teamStatsLine.textContent.includes("colaborador(es)")) throw new Error("Stats line conveniencia incorreta");

  // 3) Admin alterna para Comércio: Turnos da Unidade + Colaboradores + cargos ativos
  await vm.runInContext(`setCurrentStationUnitType("comercio")`, sandbox);
  if (putCalls.length !== 2 || putCalls[1].body.unit_type !== "comercio") throw new Error("PUT para comercio não enviado");
  if (!sandbox.isRolesUiActive()) throw new Error("Comércio deveria manter cargos ativos");
  if (elements.teamShiftsCardTitle.textContent !== "Turnos da Unidade") throw new Error("Título turnos comercio incorreto: " + elements.teamShiftsCardTitle.textContent);
  if (elements.teamMembersCardTitleText.textContent !== "Colaboradores") throw new Error("Título equipe comercio incorreto");
  if (elements.teamAddEmployeeBtn.textContent !== "+ Colaborador") throw new Error("Botão adicionar comercio incorreto");

  // 4) Voltar para Posto (sem cargos preenchidos) restaura 100% da UI de Posto e oculta Cargo
  await vm.runInContext(`setCurrentStationUnitType("posto_pista")`, sandbox);
  if (sandbox.isRolesUiActive()) throw new Error("Voltar para posto_pista sem cargos deveria desativar coluna Cargo");
  if (!elements.teamRoleColHeader.classList.contains("hidden")) throw new Error("Coluna Cargo deveria voltar a ficar oculta em posto_pista");
  if (elements.teamShiftsCardTitle.textContent !== "Turnos do Posto") throw new Error("Turnos do Posto não restaurado");
  if (elements.teamMembersCardTitleText.textContent !== "Frentistas") throw new Error("Frentistas não restaurado");
  if (elements.teamAddEmployeeBtn.textContent !== "+ Frentista") throw new Error("+ Frentista não restaurado");

  // 5) Gerente (sem permissão em PUT /api/stations/{id}): seletor informativo desabilitado e não faz PUT
  vm.runInContext(`
    currentUser = { username: "ger", role: "gerente" };
    syncUnitTypeUI();
  `, sandbox);
  if (!elements["teamUnitTypeBtn-posto_pista"].disabled || !elements["teamUnitTypeBtn-conveniencia"].disabled) {
    throw new Error("Seletor de tipo deveria ficar disabled para gerente");
  }
  await vm.runInContext(`setCurrentStationUnitType("conveniencia")`, sandbox);
  if (putCalls.length !== 3) throw new Error("Gerente não deveria disparar PUT /api/stations/{id}");

  // 6) Cadastro e edição de unidade em Postos & Usuários: Vinculada ao posto condicional + modal fora de <details>
  vm.runInContext(`
    currentUser = { username: "admin", role: "admin" };
    document.getElementById("newStationUnitType").value = "posto_pista";
    syncNewStationUnitTypeUI();
  `, sandbox);
  if (!elements.newStationParentWrap.classList.contains("hidden")) throw new Error("newStationParentWrap deve ficar oculto em posto_pista");

  vm.runInContext(`
    document.getElementById("newStationUnitType").value = "conveniencia";
    syncNewStationUnitTypeUI();
  `, sandbox);
  if (elements.newStationParentWrap.classList.contains("hidden")) throw new Error("newStationParentWrap deve ficar visível em conveniencia");

  vm.runInContext(`
    document.getElementById("newStationUnitType").value = "comercio";
    syncNewStationUnitTypeUI();
  `, sandbox);
  if (elements.newStationParentWrap.classList.contains("hidden")) throw new Error("newStationParentWrap deve ficar visível em comercio");

  vm.runInContext(`abrirModalEditarPosto(1);`, sandbox);
  const modalHtmlPosto = elements.genericModalBody.innerHTML;
  if (modalHtmlPosto.includes("<details")) throw new Error("Modal editar unidade ainda usa <details>");
  if (!modalHtmlPosto.includes("Posto de Combustível (Pista)") || !modalHtmlPosto.includes("Loja de Conveniência") || !modalHtmlPosto.includes("Comércio em geral")) {
    throw new Error("Modal editar unidade sem os 3 rótulos de tipo de unidade");
  }
  if (!modalHtmlPosto.includes('id="modStParentWrap" class="hidden"')) {
    throw new Error("Vínculo no modal de edição deveria começar oculto em posto_pista independente");
  }

  vm.runInContext(`abrirModalEditarPosto(2);`, sandbox);
  const modalHtmlConv = elements.genericModalBody.innerHTML;
  if (!modalHtmlConv.includes('id="modStParentWrap" class=""')) {
    throw new Error("Vínculo no modal de edição deveria aparecer em conveniencia");
  }

  console.log("OK_UNIT_TYPE_UX_SELECTOR");
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""
    proc = subprocess.run(
        [node_bin, "-e", harness],
        cwd=str(Path(__file__).resolve().parent.parent),
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"Falha no teste JS do seletor UX:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    assert "OK_UNIT_TYPE_UX_SELECTOR" in proc.stdout
