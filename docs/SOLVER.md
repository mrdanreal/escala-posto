# Motor Trabalhista CLT (`solver.py`) e Reparo Mid-Month (`repair.py`)

O núcleo matemático do sistema usa **Google OR-Tools CP-SAT** (`cp_model`) com versão de regras rastreada em `solver.LEGAL_RULESET_VERSION = "CLT-EC141-2026.2"` (suporte a jornadas **5x2**, **12x36** e **mista 5x2 + 12x36** sem cruzamento de regime).

---

## 1. Fundamentos Trabalhistas e Aritmética Exata (`solver.py`)

### 1.1 Hora Noturna Reduzida em Aritmética Inteira (`7/8`)
Entre `22:00` (`1320 min`) e `05:00` (`300 min`), cada hora de relógio equivale a `52m30s` (Art. 73 §1º CLT), ou seja, fator `60 / 52.5 = 8/7`.

Para evitar erro de ponto flutuante no CP-SAT, `compute_shift_metrics()` itera minuto a minuto (pulando a janela central de intervalo `_break_window`) somando **unidades inteiras**:
- **Minuto diurno (`05:00`–`22:00`):** `+7` unidades.
- **Minuto noturno (`22:00`–`05:00`):** `+8` unidades.
- **Minutos computados:** `units / 7.0`.
- **Conversão de teto:** um teto de `H` horas equivale exatamente a `int(H * 60 * 7)` unidades inteiras.

### 1.2 Teto Semanal Escalonado (`legal_weekly_hours_for_date`)
- `< 2026-12-16`: **44h/semana** (teto diário `8h` = `480 min`).
- `2026-12-16` até `2027-12-15`: **42h/semana** (permite até `8h24min/dia` = `504 min` quando `allow_8h24_transition=True`).
- `>= 2027-12-16`: **40h/semana** (teto diário `8h` = `480 min`).

### 1.3 Janela Móvel de 24h (`overlap_units_in_24h`)
Ao trocar de turno entre dia `d` (`s1`) e dia `d+1` (`s2`) quando `s2.start_min < s1.start_min`, calcula as unidades computadas de `s2` que caem dentro de `[s1.start_min, s1.start_min + 1440)`. Se `units(s1) + overlap > max_daily_units`, a transição `s1 -> s2` é proibida (evitando hora extra oculta na janela de 24h).

### 1.4 OJ 360 TST (Turnos Ininterruptos de Revezamento)
Aplicada **por frentista em turno variável** (`ignore_fixed_shift=True` ou `fixed_shift is None`): se o posto possui 2+ turnos com pelo menos 1 turno noturno (`night_min > 0`) e `allow_8h_revezamento_cct=False`, turnos noturnos com `computed_min > 360` (`> 6h`) ficam bloqueados para frentistas variáveis (sem bloquear quem tem turno fixo).

---

## 2. Modelo CP-SAT de Geração (`generate_schedule`)

- **Variáveis:** `work[e, d, s] ∈ {0, 1}` (frentista `e` no dia `d` no turno `s`) e `worked_day[e, d] = sum_s work[e, d, s] ≤ 1`.
- **Timeout:** `15.0s` (`solver.parameters.max_time_in_seconds = 15.0`).
- **Restrições rígidas:**
  1. **Cobertura mínima (por turno e dia da semana):** `sum_e work[e, d, s] >= s.min_staff_for_weekday(dates[d].weekday())` para todo `(d, s)`. Suporta tanto `min_staff` uniforme quanto overrides individualizados `min_staff_by_weekday` (`seg`..`dom`) no intervalo `0..50` (exigindo ao menos 1 dia da semana `>= 1` por turno). Quando `min == 0` e `desired == 0` em `(d, s)`, o turno fica inativo naquele dia (`work[e, d, s] == 0` para toda a equipe).
  2. **Ausências (`absences_json`):** bloqueiam `worked_day[e, d] == 0`. `FÉRIAS` e `ATESTADO` abatem proporcionalmente o teto semanal de dias (`max_work = min(op_avail, max(0, 5 - u_af))`) e de horas (`eff_cap = cap_units * max(0, 5 - u_af) // 5`), preservando o DSR. `FOLGA SOLIC.` consome folga semanal normalmente.
  3. **Regime 5x2 + Teto Semanal EC 141 (incluindo semana ISO parcial na fronteira):** por semana ISO (`isocalendar`), respeita `max_work`, piso semanal e teto de horas computadas. **Semântica de dia recorrente sem operação vs. `closed_dates`:** fechamentos pontuais (`closed_dates`) em dias operacionais abatem `min_work` semanal (`5 - u_unavail`) para evitar inviabilidade; já dias recorrentes sem operação na semana (`min == 0` e `desired == 0` em todos os turnos elegíveis, ex.: fechado todo domingo) contam como folga/DSR normal da `5x2` sem reduzir a semana para 4 dias (em operação Seg–Sáb o colaborador segue trabalhando 5 dias e folgando domingo + 1 dia). Quando `start_date` cai no meio de uma semana ISO (`week_days[0] == 0` e `< 7` dias), desconta `prev_iso_week_days_worked` e `prev_iso_week_units_worked` do teto da 1ª semana parcial (PR [#36](https://github.com/mrdanreal/escala-posto/pull/36)). Com `compensate_holidays_in_scale=True`, trabalho em feriado reduz proporcionalmente os dias devidos na semana.
  4. **Máximo 6 dias consecutivos (OJ 410):** qualquer janela de 7 dias soma `≤ 6`, considerando `prev_consecutive_days` (0–6) na borda inicial.
  5. **Rodízio de domingos:** `F` (`1x1`: janela de 2 domingos `≤ 1`) e `M` (`2x1`: janela de 3 domingos `≤ 2`), respeitando `prev_sundays_streak` (0–2).
  6. **Interjornada, Súmula 110 e Janela 24h (incluindo fronteira inicial via `resolve_5x2_prev_boundary`):**
     - `11h` (`660 min`) entre dias consecutivos (`d` → `d+1` e fronteira `day -1` → `day 0`).
     - `35h` (`2100 min`) com 1 dia de folga (`d` → `d+2` e fronteira `day -1`/`-2` → `day 0`/`1`).
     - `59h` (`3540 min`) com 2 dias de folga (`d` → `d+3` e fronteira `day -1`/`-2`/`-3` → `day 0`/`1`/`2`).
     - Janela móvel de 24h quando `prevent_24h_window_overtime=True` (também validada na transição do último turno anterior para `day 0`, PR [#36](https://github.com/mrdanreal/escala-posto/pull/36)).
- **Função Objetivo (minimização de penalidades):**
  - **Equidade de domingos por gênero (`peso 20`):** minimiza `max_sundays - min_sundays` dentro de `M` e dentro de `F` (por regime).
  - **Equidade de plantões na 12x36 (`peso 15`):** minimiza `max_worked - min_worked` entre frentistas 12x36 do mesmo grupo sem ausências.
  - **Reforço desejado por turno e dia da semana (`WEIGHT_DESIRED_DEFICIT = 10`, desempate côncavo `WEIGHT_DESIRED_ZERO_REINF = 2`):** quando `desired_staff_for_weekday(wd) > min_staff_for_weekday(wd)`, cria `deficit ∈ [0, extra_needed]` com `sum(work) + deficit >= desired` (`peso 10` por vaga extra não atendida). Quando `extra_needed >= 2`, adiciona indicador binário `no_reinf` (`peso 2`) se `sum(work) == min_req`, preferindo distribuir reforço parcial em mais dias de pico em vez de concentrar tudo em um só dia. Como meta `soft`, nunca torna a escala inviável nem relaxa regras CLT; acima do backup de almoço (`3`), da cadência 12x36 (`2`) e da troca única de turno (`6`), e abaixo da equidade de domingos (`20`) e de plantões 12x36 (`15`).
  - **Estabilidade em rodízio (`peso 6`):** penaliza cada troca de turno entre dias consecutivos (`s1 != s2`) para frentistas variáveis.
  - **Evitar blocos de 6 dias consecutivos na 5x2 (`WEIGHT_CONSECUTIVE_6_DAYS = 4`):** para cada frentista 5x2 e cada janela deslizante de 6 dias (incluindo a fronteira com `prev_consecutive_days` na virada entre escalas), cria variável booleana `run6 >= sum(6 dias) - 5` penalizada com `peso 4`. Mantém intacta a restrição rígida OJ 410 (`<= 6` dias consecutivos; `>= 7` proibido) e, por ter peso calibrado abaixo de equidade de domingos (`20`) e reforço desejado (`10`), evita sequências de 6 dias seguidos sempre que houver folga na equipe sem comprometer viabilidade, cobertura ou equidade.
  - **Backup de almoço (`peso 3`):** quando `prefer_lunch_backup=True`, `break_minutes > 0` e `min_staff_for_weekday <= 2` (5x2) ou `== 1` (12x36 concedido), adiciona folga soft preferindo cobertura confortável para rendição de intervalo.
  - **Cadência par/ímpar 12x36 (`peso 2`):** penaliza quebras no padrão alternado `d` ↔ `d+2`.

### 2.1 Resumo de Cobertura (`coverage_summary` e `days[].shift_coverage`)
Tanto `generate_schedule()` quanto `audit_schedule_consistency()` expõem:
- `days[i].shift_coverage[turno]`: `{min, desired, allocated, status}` onde `status ∈ {"below_min", "desired_met", "partial", "at_min", "min_met", "inactive", "closed"}`.
- `coverage_summary`: consolida `has_desired_targets`, `closed_days`, `inactive_periods`, `total_periods`, `below_min_periods`, `min_met_periods`, `desired_target_periods`, `desired_met_periods`, `desired_partial_periods`, `desired_at_min_periods`, `desired_slots_requested`, `desired_slots_filled`, `desired_fill_rate_pct`, detalhamento `by_shift` e lista `unmet_desired_periods`.
- **Preservação do Hash Legal e Publicação:** déficit abaixo do `desired` é métrica operacional (não gera `error`/`warning` no `consistency.issues` nem altera `legal_report.rules`), preservando 100% os schemas `escala-legal-hash-v1` e `escala-legal-hash-v2`.

---

## 3. Regime 12x36 (Art. 59-A CLT / STF ADI 5994)

O sistema suporta postos **100% 5x2**, **100% 12x36** ou **mistos (5x2 + 12x36)** com isolamento estrito entre regimes:
- **Isolamento de regime (`shifts.regime` × `employees.work_regime`):** frentista `5x2` nunca é alocado em turno `12x36` e vice-versa — tanto na geração (`solver.py`) quanto em todos os modos de reparo (`repair.py`, inclusive `flex_fixed` e `coverage_gap`), no popover de edição manual e nas trocas do `/equipe`.
- **Duração do plantão (`max_12x36_shift_minutes`):** configurável entre `600` e `720 min` (padrão `720 min` = `12h00`, teto legal rígido para preservar 36h de descanso em ciclos de 48h).
- **Descanso ininterrupto de 36h (`REST_12X36_MIN = 2160`):**
  - Nunca trabalha 2 dias consecutivos (`worked_day[e, d] + worked_day[e, d+1] <= 1`).
  - Transições `d -> d+2` respeitam `(2880 + s2.start_min) - s1.end_min >= 2160` (bloqueando saltos noturno→diurno com apenas 24h de descanso).
  - Virada de mês usa `prev_last_shift_end_offset_min` relativo a `start_date 00:00` (ex.: noturno `19:00–07:00` no último dia do mês anterior produz offset `+420 min`, e no anteontem produz `-1020 min`, bloqueando turno diurno `07:00–19:00` no dia 0 por `< 36h` tanto no solver quanto na auditoria via `carryover_snapshot`, PR [#36](https://github.com/mrdanreal/escala-posto/pull/36)).
- **Domingos na 12x36:** mulheres (`F`) têm restrição rígida `1x1` (Art. 386 CLT); homens seguem a alternância natural da 12x36.
- **Intrajornada (`intrajornada_mode`):** suporta `granted` (concedido) e `indemnified` (indenizado +50%, Art. 59-A / Art. 71 §4º CLT, apurado em `indemnified_break_hours`).
- **Prorrogação noturna pós-05h (Súmula 60 II TST / Art. 73 §5º CLT):** turnos noturnos que atravessam `05:00` (ex.: `19:00–07:00`) apuram separadamente `night_hours` (`22h–05h`), `night_prorogation_hours` (`05h–07h`) e `night_ficta_extra_hours` (configurável via `apply_reduced_hour_on_prorogation=True`).
- **Feriados na 12x36:** compensados por padrão (Art. 59-A § único CLT → `holidays_worked_compensated`), com opção `pay_holidays_100_in_12x36_cct=True` quando a CCT exigir dobra 100% (`holidays_worked_100`).
- **Laudo e Hash SHA-256 Dual:** escalas puramente `5x2` mantêm exatamente **10 regras** e `escala-legal-hash-v1` inalterados byte-a-byte; escalas com `12x36` adicionam **3 regras específicas** (`regime_12x36_rest_36h`, `regime_12x36_intrajornada_night`, `regime_12x36_holidays_and_health`, total **13 regras**, marcando regras exclusivas de 5x2 como `"na"` quando não há 5x2 ativo) e emitem `escala-legal-hash-v2`.

---

## 4. Auditoria CLT (`audit_schedule_consistency`) e Laudo de 10/13 Regras

A auditoria valida escalas geradas ou editadas manualmente, gerando `consistency.issues` (com `severity: "error" | "warning"`), `payroll_by_competence` (`YYYY-MM`) e `legal_report` (`overall_status: "conforme" | "ressalvas" | "inconsistente"`):

| Regra no Laudo (`id`) | Códigos de Issue monitorados | Base Legal |
| --- | --- | --- |
| `weekly_5x2_cap` | `WEEKLY_5X2`, `WEEKLY_HOURS_CAP` | EC 141/2026, Portaria MTE 2.041/2026 |
| `max_consecutive_dsr` | `MAX_CONSECUTIVE`, `NO_WEEKLY_DSR` | Art. 67 CLT, Lei 605/1949, OJ 410 TST |
| `sunday_rotation` | `SUNDAY_STREAK` | Art. 386 CLT (`F 1x1`), Lei 10.101/2000 (`M 2x1`) |
| `interjornada_11h` | `INTERJORNADA_11H` | Art. 66 CLT |
| `sumula_110_dsr` | `SUMULA_110` | Súmula 110 TST, Portaria 2.041 Art. 4º |
| `rolling_24h_window` | `WINDOW_24H` | Art. 58 e 59 CLT |
| `intrajornada_break` | `lunch_alerts > 0` (`warning`) | Art. 71 CLT, Art. 611-A III CLT |
| `night_and_oj360` | `OJ360_REVEZAMENTO` | Art. 73 §1º CLT, OJ 360 TST |
| `absences_and_vacations` | `ABSENCE_CONFLICT`, `WEEKLY_5X2_ABATED`, `NO_WEEKLY_DSR` | Art. 134 §1º/§3º CLT, Lei 605/1949 |
| `holidays_and_coverage` | `MIN_STAFF`, `MISSING_EMPLOYEE`, `UNKNOWN_SHIFT` | Súmula 146 TST, Portaria MTE 1.316/2026 |

Issues adicionais fora do laudo legal: `FIXED_SHIFT_VIOLATION` e `EMPLOYEE_OFFBOARDED` (frentista presente na escala mas removido do cadastro atual).

### 4.1 Continuidade de Fronteira e `carryover_snapshot` (PR [#36](https://github.com/mrdanreal/escala-posto/pull/36))
Ao gerar uma escala (`POST /api/stations/{id}/generate`), `build_carryover_snapshot()` grava em `schedules.result_json["carryover_snapshot"]` um snapshot imutável com `source` (`"internal_schedule"` | `"external_manual"` | `"none"`), metadados da escala de origem e `by_employee` (`prev_sundays_streak`, `prev_consecutive_days`, `prev_last_shift_end_offset_min`, `prev_iso_week_days_worked`, `prev_iso_week_units_worked`).
- **Auditoria consciente da fronteira:** quando `carryover_snapshot` está presente, `audit_schedule_consistency()` (e, por extensão, `coverage_candidates()`) valida a continuidade nos primeiros dias: dias seguidos (OJ 410), domingos seguidos (`5x2` e mulheres `12x36`), interjornada `11h` / janela `24h` / Súmula 110 (`35h`/`59h`) na `5x2`, `CONSECUTIVE_12X36` / `REST_36H_VIOLATION` na `12x36` e semana ISO parcial (`WEEKLY_5X2` / `WEEKLY_HOURS_CAP`).
- **Retrocompatibilidade:** escalas antigas sem `carryover_snapshot` mantêm a auditoria original e preservam 100% os hashes `escala-legal-hash-v1` / `escala-legal-hash-v2`.

---

## 4. Reparo Mid-Month e Cobertura (`repair.py`)

Projetado para absorver imprevistos (atestado, demissão, falta) sem reescrever o passado nem bagunçar a escala já comunicada à equipe.

### 4.1 Escada de Modos (`REPAIR_LADDER` e `REPAIR_MODES`)
Quando a API recebe `mode: "auto"`, testa sequencialmente a `REPAIR_LADDER` até o primeiro plano viável:
1. **`minimal`:** CLT rígida, turnos fixos rígidos, cobertura mínima rígida (por dia da semana); minimiza células alteradas (`peso 100`) e número de pessoas impactadas (`peso 300`), usando o déficit do desejado (`peso 10`, desempate `2`) e a penalidade soft de 6 dias consecutivos na 5x2 (`WEIGHT_CONSECUTIVE_6_DAYS = 4`) apenas como critérios de desempate entre reparos igualmente mínimos sem gerar perturbação extra.
2. **`flex_fixed` (Plano B):** permite desviar frentistas de turno fixo pontualmente (`peso 400` por desvio; nunca viola turno noturno > 6h sem CCT).
3. **`coverage_gap` (Plano B):** mantém CLT 100% intacta e adiciona folga `shortfall_vars` na cobertura mínima (`peso 10.000` por vaga descoberta), reportando `coverage_shortfall` para reforço externo.
4. **`regenerate` (sob demanda):** regenera todo o período `>= cutoff`, preservando passado e células fixadas pelo gerente (`pinned`), com pesos suaves (`change_weight = 1`, `touched_weight = 0`, troca de turno `peso 6`, blocos de 6 dias seguidos na 5x2 `WEIGHT_CONSECUTIVE_6_DAYS = 4`) e busca ativa pelo reforço desejado (`peso 10`, desempate `2`).

### 4.2 Detalhes Críticos de Implementação do Reparo
- **Passado imutável + exceção de fato documentado:** dias `< cutoff` viram constantes no modelo, exceto ausências registradas em `employees.absences_json` (ex.: atestado retroativo), que prevalecem até no passado.
- **Isolamento de carryover no reparo (`carryover_snapshot`, PR [#36](https://github.com/mrdanreal/escala-posto/pull/36)):** antes de rodar `plan_schedule_repair()`, o endpoint aplica `apply_carryover_snapshot_to_employees()` a partir de `schedule_data["carryover_snapshot"]`, garantindo que o reparo de uma escala anterior não seja contaminado por atualizações posteriores em `employees.prev_*` no banco. Quando `cut_idx <= 2`, o reparo aplica as mesmas travas de fronteira inicial 5x2 (`resolve_5x2_prev_boundary`: 11h, janela 24h e Súmula 110 35h/59h) e o abatimento da semana ISO parcial (`prev_iso_week_days_worked`/`prev_iso_week_units_worked`).
- **Tolerância a violações passadas (`add_le` / `add_ge`):** se o passado já violou uma restrição, o futuro absorve apenas o limite restante em vez de tornar o modelo inviável; o piso semanal de dias trabalhados vira variável soft (`underwork_vars`, `peso 250`) para não travar a busca.
- **Parâmetros CP-SAT:** `max_time_in_seconds = 10.0`, `num_search_workers = 8`.
- **Assistente pontual (`coverage_candidates`):** simula trocar cada frentista ativo para `(target_iso, target_shift)`, roda `audit_schedule_consistency` e compara o conjunto de issues antes × depois, ordenando quem entra sem gerar novos erros (`folga_para_turno` antes de `troca_de_turno`, menor `days_worked`).
- **Diff e urgência (`diff_schedules` + `MIN_NOTICE_HOURS = 48`):** agrupa mudanças `before → after` por funcionário para compor a lista *"quem precisa ser avisado"* e marca `urgent: true` quando a data alterada começa em menos de 48h.

---

## 5. Como Evoluir Regras Trabalhistas com Segurança

1. **Preserve o congelamento histórico (*tempus regit actum*):** escalas já publicadas carregam `published_snapshot` com o `ruleset_version` da época. Ao mudar uma regra legal relevante, incremente `LEGAL_RULESET_VERSION` (ex.: `"CLT-EC141-2026.2"`) — a UI e a API sinalizarão `ruleset_superseded: true` nas escalas antigas sem reescrever o passado.
2. **Mantenha paridade entre `generate_schedule`, `plan_schedule_repair` e `audit_schedule_consistency`:** toda nova restrição rígida no gerador precisa ser espelhada tanto no reparo (`repair.py`) quanto na auditoria (`solver.py`), acompanhada de testes em `tests/test_solver.py` e `tests/test_repair_flow.py`.
3. **Não quebre `compute_schedule_legal_hash`:** se precisar alterar o payload canônico da assinatura SHA-256, versione a chave `"schema"` (`escala-legal-hash-v2`) mantendo suporte de verificação para `escala-legal-hash-v1`.
