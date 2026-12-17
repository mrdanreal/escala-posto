import argparse
import json
import os
import random
import sys
from datetime import date, datetime, timezone
from typing import Mapping, Optional, Sequence

OVERRIDE_ENV_VAR = "ALLOW_DESTRUCTIVE_SEED"
OVERRIDE_ENV_VALUE = "I_UNDERSTAND"


def check_database_url_safety(
    *,
    allow_database_url: bool = False,
    env: Optional[Mapping[str, str]] = None,
) -> None:
    """Bloqueia execução quando DATABASE_URL está definida, salvo override explícito de dev/homologação."""
    src = os.environ if env is None else env
    database_url = (src.get("DATABASE_URL") or "").strip()
    if not database_url:
        return
    override_val = (src.get(OVERRIDE_ENV_VAR) or "").strip()
    if allow_database_url and override_val == OVERRIDE_ENV_VALUE:
        return
    raise RuntimeError(
        "Execução bloqueada por segurança: a variável de ambiente DATABASE_URL está definida.\n"
        "O script popular_teste.py é destrutivo (apaga escalas, funcionários, turnos, usuários "
        "e postos) e foi feito apenas para bancos locais de teste em SQLite.\n"
        "Nunca execute este script contra o banco de produção.\n"
        "Para uso consciente exclusivamente em ambiente de desenvolvimento ou homologação, "
        f"informe simultaneamente {OVERRIDE_ENV_VAR}={OVERRIDE_ENV_VALUE} e a flag --allow-database-url."
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Popula banco local de testes com 4 postos fictícios e escalas de demonstração. "
            "Bloqueado por padrão quando DATABASE_URL está definida."
        )
    )
    parser.add_argument(
        "--allow-database-url",
        action="store_true",
        help=(
            "Permite execução mesmo com DATABASE_URL definida (apenas dev/homologação; "
            f"exige também {OVERRIDE_ENV_VAR}={OVERRIDE_ENV_VALUE})."
        ),
    )
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        check_database_url_safety(allow_database_url=args.allow_database_url)
    except RuntimeError as exc:
        print(f"[ERRO] {exc}", file=sys.stderr)
        return 1

    from database import get_conn, hash_password, init_db
    from solver import EmployeeConfig, ShiftConfig, generate_schedule

    init_db()
    now = datetime.now(timezone.utc).isoformat()

    postos_def = [
        ("Posto 1 - Centro", "P01", "gerente1", "Aniversário do Bairro"),
        ("Posto 2 - Rodovia", "P02", "gerente2", "Padroeiro Local"),
        ("Posto 3 - Bairro Sul", "P03", "gerente3", "Emancipação Municipal"),
        ("Posto 4 - Aeroporto", "P04", "gerente4", "Dia do Padroeiro"),
    ]

    # Nomes fictícios para variar entre os 4 postos (4 na Manhã [2M+2F], 5 na Tarde [3M+2F])
    nomes_m = [
        "Carlos", "João", "Pedro", "Lucas", "Rafael", "Bruno", "Marcos", "Thiago",
        "Felipe", "Gustavo", "André", "Diego", "Mateus", "Rodrigo", "Vitor", "Eduardo",
        "Henrique", "Caio", "Danilo", "Renato",
    ]
    nomes_f = [
        "Ana", "Mariana", "Juliana", "Beatriz", "Camila", "Fernanda", "Larissa", "Patrícia",
        "Aline", "Vanessa", "Renata", "Tatiane", "Priscila", "Bianca", "Amanda", "Sabrina",
    ]

    # Dias possíveis em Jan/2027 para sortear feriados locais aleatórios (além de 01/01)
    dias_sorteio = [date(2027, 1, d) for d in range(2, 32)]
    nomes_feriados_locais = [
        "Feriado Municipal",
        "Dia de São Sebastião",
        "Aniversário da Cidade",
        "Festa do Padroeiro",
        "Feriado Regional",
    ]

    shifts_cfg = [
        ShiftConfig("Manhã", "05:00", "13:00", break_minutes=60, min_staff=2),
        ShiftConfig("Tarde", "13:00", "22:00", break_minutes=60, min_staff=2),
    ]

    with get_conn() as conn:
        # Limpa dados de teste anteriores preservando o admin (se já existir)
        conn.execute("DELETE FROM schedules")
        conn.execute("DELETE FROM employees")
        conn.execute("DELETE FROM shifts")
        conn.execute("DELETE FROM users WHERE role != 'admin'")
        conn.execute("DELETE FROM stations")

        # Garante que exista ao menos um admin
        if conn.execute("SELECT COUNT(*) AS c FROM users WHERE role = 'admin'").fetchone()["c"] == 0:
            conn.execute(
                "INSERT INTO users (username, password_hash, role, station_id, must_change_password, created_at) VALUES (?, ?, 'admin', NULL, 1, ?)",
                ("admin", hash_password("admin123"), now),
            )

        idx_m = 0
        idx_f = 0
        resumo_criado = []

        for st_num, (st_name, st_code, gerente_user, _) in enumerate(postos_def, start=1):
            # Sorteia 1 ou 2 feriados locais aleatórios em jan/2027 + Confraternização Universal (01/01)
            extras = random.sample(dias_sorteio, k=random.choice([1, 2]))
            hol_dict = {date(2027, 1, 1): "Confraternização Universal"}
            for dt in sorted(extras):
                hol_dict[dt] = random.choice(nomes_feriados_locais)

            holidays_json = json.dumps(
                [{"date": d.isoformat(), "name": hol_dict[d]} for d in sorted(hol_dict.keys())]
            )

            cur = conn.execute(
                """
                INSERT INTO stations (name, code, holidays_json, default_start_date, default_num_days, created_at)
                VALUES (?, ?, ?, '2027-01-01', 31, ?)
                """,
                (st_name, st_code, holidays_json, now),
            )
            st_id = cur.lastrowid

            conn.executemany(
                "INSERT INTO shifts (station_id, name, start_hhmm, end_hhmm, break_minutes, min_staff) VALUES (?, ?, ?, ?, ?, ?)",
                [(st_id, s.name, s.start_hhmm, s.end_hhmm, s.break_minutes, s.min_staff) for s in shifts_cfg],
            )

            # Cria gerente exclusivo do posto (senha: senha123)
            conn.execute(
                "INSERT INTO users (username, password_hash, role, station_id, must_change_password, created_at) VALUES (?, ?, 'gerente', ?, 0, ?)",
                (gerente_user, hash_password("senha123"), st_id, now),
            )
            # No Posto 1, cria também um usuário comum (somente leitura) para testes
            if st_num == 1:
                conn.execute(
                    "INSERT INTO users (username, password_hash, role, station_id, must_change_password, created_at) VALUES (?, ?, 'usuario', ?, 0, ?)",
                    ("usuario1", hash_password("senha123"), st_id, now),
                )

            # Monta 4 na Manhã (2M + 2F) e 5 na Tarde (3M + 2F)
            equipe: list[EmployeeConfig] = []

            # Manhã: 2 Homens + 2 Mulheres
            for n in range(2):
                equipe.append(EmployeeConfig(f"P{st_num}_M{n+1}", nomes_m[idx_m % len(nomes_m)], "M", "Manhã"))
                idx_m += 1
            for n in range(2):
                equipe.append(EmployeeConfig(f"P{st_num}_MF{n+1}", nomes_f[idx_f % len(nomes_f)], "F", "Manhã"))
                idx_f += 1

            # Tarde: 3 Homens + 2 Mulheres
            for n in range(3):
                emp = EmployeeConfig(f"P{st_num}_T{n+1}", nomes_m[idx_m % len(nomes_m)], "M", "Tarde")
                # Exemplo de ausência realista no Posto 2 (férias) e Posto 3 (atestado)
                if st_num == 2 and n == 0:
                    emp.absences = [{"start": "2027-01-11", "end": "2027-01-17", "type": "ferias", "note": "Férias teste"}]
                if st_num == 3 and n == 0:
                    emp.absences = [{"start": "2027-01-14", "end": "2027-01-15", "type": "atestado", "note": "Atestado teste"}]
                equipe.append(emp)
                idx_m += 1
            for n in range(2):
                equipe.append(EmployeeConfig(f"P{st_num}_TF{n+1}", nomes_f[idx_f % len(nomes_f)], "F", "Tarde"))
                idx_f += 1

            conn.executemany(
                """
                INSERT INTO employees (station_id, ext_id, name, gender, fixed_shift, prev_sundays_streak, prev_consecutive_days, absences_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        st_id, e.id, e.name, e.gender, e.fixed_shift,
                        e.prev_sundays_streak, e.prev_consecutive_days, json.dumps(e.absences),
                    )
                    for e in equipe
                ],
            )

            # Gera escala de 01/01/2027 a 31/01/2027 (31 dias) e salva no histórico
            result = generate_schedule(
                employees=equipe,
                shifts=shifts_cfg,
                start_date=date(2027, 1, 1),
                num_days=31,
                holidays=list(hol_dict.keys()),
                holiday_names=hol_dict,
                prefer_lunch_backup=True,
            )

            conn.execute(
                """
                INSERT INTO schedules (station_id, start_date, num_days, holidays_json, result_json, created_by, created_at)
                VALUES (?, '2027-01-01', 31, ?, ?, 'script_teste', ?)
                """,
                (st_id, holidays_json, json.dumps(result), now),
            )

            hol_txt = ", ".join(f"{d.strftime('%d/%m')} ({hol_dict[d]})" for d in sorted(hol_dict.keys()))
            resumo_criado.append((st_name, gerente_user, hol_txt, result["lunch_alert_days"]))

    print("=== BANCO POPULADO E ESCALAS GERADAS (01/01/2027 a 31/01/2027) ===\n")
    for st_name, ger, hol_txt, alertas in resumo_criado:
        print(f"- {st_name}")
        print(f"  Gerente: {ger} (senha: senha123) | Equipe: 4 Manha (2M/2F) + 5 Tarde (3M/2F)")
        print(f"  Feriados: {hol_txt}")
        print(f"  Dias com apenas 2 no turno (alerta almoco): {alertas} dias\n")
    print("Usuario extra leitura (Posto 1): usuario1 (senha: senha123)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())