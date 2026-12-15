# ADR-0009: Escala 12x36 Híbrida (Art. 59-A CLT) e Hash Dual `v1`/`v2`

- **Status:** Aceito (entregue no PR [#17](https://github.com/mrdanreal/escala-posto/pull/17))
- **Data:** 2026-12-14
- **Decisores:** PO, Mantenedor

## Contexto
Postos de combustíveis 24h frequentemente combinam jornadas `5x2` (ex.: pista diurna ou conveniência) com jornadas `12x36` (ex.: vigias ou pista noturna) na mesma unidade. O motor atual (`solver.py`, `repair.py`, [ADR-0002](0002-motor-cp-sat-or-tools.md)) suporta apenas o regime `5x2` e assina escalas publicadas sob `escala-legal-hash-v1` ([ADR-0004](0004-tempus-regit-actum-hash-sha256.md)). Introduzir `12x36` altera regras trabalhistas, o modelo CP-SAT, as exportações Folha/REP-P e o contrato de integridade — exigindo decisão arquitetural sem quebrar escalas históricas já publicadas.

## Decisão
Adotar suporte nativo à escala **12x36** nos 5 pontos aprovados pelo PO em 14/12/2026:

1. **Granularidade híbrida com convivência mista (`5x2` + `12x36`):** adicionar `shifts.regime` (`'5x2' | '12x36'`), `shifts.intrajornada_mode` (`'granted' | 'indemnified'`) e `employees.work_regime` (`'5x2' | '12x36'`), todos aditivos com default `'5x2'` / `'granted'`. Funcionários `5x2` e `12x36` convivem no mesmo posto e mural, mas nunca cruzam de regime no solver, no reparo (`flex_fixed` / `coverage_gap`) nem na auditoria (`REGIME_MISMATCH`).
2. **Instrumento jurídico (Art. 59-A CLT / ADI 5994 STF) no nível da escala:** exigir na geração/Wizard a declaração do instrumento jurídico (`acordo_individual`, `cct` ou `act`) quando houver `12x36`, congelando-a no Laudo Técnico-Trabalhista e no hash (sem travar o cadastro individual por frentista).
3. **Duração parametrizável e 36h ininterruptas invioláveis:** parâmetro `max_12x36_shift_minutes` (`600–720 min`, default e **teto legal rígido de `720 min`** = 12h de relógio). Proibir 2 dias consecutivos e exigir intervalo real `>= 2160 min` (36h) entre plantões — inclusive na virada de mês (`employees.prev_last_shift_end_offset_min` calculado sobre os últimos dias da escala anterior).
4. **Hora noturna (Súmula 60 II TST), intrajornada e feriados:**
   - Apurar em colunas separadas `horas_noturnas_22_05`, `horas_prorrogacao_pos_05h` e `horas_fictas_noturnas`, aplicando hora noturna reduzida de `52m30s` (`7/8`) também na prorrogação pós-05h por padrão (`apply_reduced_hour_on_prorogation = True`, configurável).
   - Suportar intrajornada `granted` (dentro das 12h) e `indemnified` (+50%, Art. 71 §4º CLT, rubrica própria).
   - Considerar feriados na 12x36 já compensados por padrão (Art. 59-A § único), com flag opcional `pay_holidays_100_in_12x36_cct` para CCTs que assegurem dobra (100%).
5. **Domingos `F`, Marco Legal `2026.2`, REP-P e Hash Dual `v1`/`v2`:**
   - Manter trava rígida `1x1` de domingos para mulheres (`F`, Art. 386 CLT) também na 12x36.
   - Evoluir `LEGAL_RULESET_VERSION` para `CLT-EC141-2026.2` e o Marco Legal (`DEFAULT_TERMS_VERSION`) para **`2026.2`** (acionando re-aceite obrigatório via `HTTP 428`), incluindo alertas explícitos sobre periculosidade (Art. 193 CLT) vs. insalubridade/benzeno (Art. 60 CLT / NR-15) e CCTs do SINPOSPETRO.
   - Exportações aditivas: JSON `schema_version: "1.2"`, CSV Folha com novas colunas ao final e CSV REP-P mantendo `DSR_FOLGA` + `regime_jornada` (compatível com importadores existentes).
   - **Hash dual (estendendo [ADR-0004](0004-tempus-regit-actum-hash-sha256.md)):** manter `escala-legal-hash-v1` inalterado para escalas puramente `5x2` e introduzir `escala-legal-hash-v2` para escalas com `12x36`, com verificação retroativa simultânea de `v1` e `v2`.

## Alternativas consideradas
- **Regime único por posto:** descartado por impedir o cenário real de postos 24h com pista diurna `5x2` e turno noturno/vigia `12x36`.
- **Registrar instrumento jurídico (Art. 59-A) individualmente por frentista:** acrescenta atrito no cadastro sem substituir o arquivo físico/digital exigido no RH do empregador.
- **Migrar todas as escalas para `escala-legal-hash-v2`:** quebraria a verificação ou exigiria migração desnecessária das escalas puramente `5x2`.

## Consequências
- (+) Convivência mista nativa com 100% de retrocompatibilidade nas escalas `5x2` publicadas e no hash `v1`.
- (+) Pools `5x2` e `12x36` desacoplados no CP-SAT preservam a performance do solver.
- (−) Exige atualização do Marco Legal (`2026.2`, re-aceite `428`), novas migrações aditivas SQLite/PostgreSQL (risco **R-09**) e revisão por consultoria jurídica trabalhista quando contratada (riscos **R-03** e **R-17**).
