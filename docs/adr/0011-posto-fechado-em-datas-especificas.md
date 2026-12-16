# ADR-0011: Posto Fechado em Datas Específicas (`closed` em `holidays_json`) com Cobertura Zerada e Hash Retrocompatível

- **Status:** Aceito (entregue no PR [#28](https://github.com/mrdanreal/escala-posto/pull/28))
- **Data:** 2026-12-16
- **Decisores:** PO, Mantenedor

## Contexto
Até o PR [#27](https://github.com/mrdanreal/escala-posto/pull/27), toda data do período era tratada como dia de operação: feriados (`holidays_json`) só mudavam a apuração (dobra/compensação), mas o motor CP-SAT ([ADR-0002](0002-motor-cp-sat-or-tools.md)), o reparo mid-month e a auditoria continuavam exigindo `min_staff` em todos os turnos. Postos que **não abrem** em determinadas datas (ex.: Natal, Confraternização Universal ou datas comuns sem expediente) eram forçados a escalar frentistas ou a conviver com alertas falsos de cobertura. A solução precisava preservar escalas já publicadas e assinadas ([ADR-0004](0004-tempus-regit-actum-hash-sha256.md), [ADR-0009](0009-escala-12x36-hibrida-e-hash-dual.md)) e o formato das exportações.

## Decisão
1. **Modelo de dados aditivo:** atributo opcional `closed: bool = False` em cada item de `stations.holidays_json` (normalizado de forma idempotente em bancos legados SQLite/PostgreSQL) e campo opcional `closed_dates` em `PUT /api/stations/{id}/holidays` e `POST /api/stations/{id}/generate`. Uma data fechada não precisa ser feriado (pode ter `name` vazio).
2. **Motor, reparo e auditoria:** em datas `closed`, `worked_day[e, d] == 0` para todos (rótulo `"FECHADO"`, preservando `FÉRIAS`/`ATESTADO` lançados), `min_staff`, reforço desejado e alertas de almoço são dispensados; na `5x2`, `min_work`/`max_work` da semana ISO descontam os dias fechados (sem gerar `INFEASIBLE`); na `12x36`, o descanso ininterrupto `>= 36h` é preservado. Edição manual que escale alguém em dia fechado gera o erro de auditoria `CLOSED_DAY_WORK`; `coverage_candidates` recusa buscar cobertura em data fechada.
3. **Hash retrocompatível:** o esquema canônico do `legal_hash` inclui `"is_closed": true` **somente** nos dias fechados; dias abertos mantêm exatamente a estrutura anterior, de modo que escalas publicadas antes do PR #28 (e escalas novas sem datas fechadas) recomputam o mesmo hash `v1`/`v2`.
4. **Exibição e exportação:** badge `FECHADO` no mural e no App da Equipe (`/equipe`), `days[].is_closed` no JSON de exportação e tipo de dia `POSTO_FECHADO` no CSV REP-P.

## Alternativas consideradas
- **Tabela própria `station_closed_dates`:** mais normalizada, mas exigiria nova migração dual (risco **R-09**) para um dado que já vive no mesmo ciclo de vida dos feriados (calendário do posto na Etapa 3 do assistente).
- **Zerar `min_staff` manualmente por turno/dia da semana:** não representa datas pontuais, não registra a intenção no laudo e deixaria os frentistas como `FOLGA` (confundindo DSR com fechamento na folha/REP-P).
- **Incluir `is_closed` em todos os dias do hash:** mudaria o hash de todas as escalas históricas, quebrando `integrity_valid` (ver [Runbook](../RUNBOOK.md) §5.12).

## Consequências
- (+) Postos com fechamento em feriados/datas geram, reparam e publicam escalas com 0 erros de cobertura, sem alertas falsos e sem afetar o histórico assinado.
- (+) Folha/REP-P distinguem fechamento do posto (`POSTO_FECHADO`) de DSR/folga (`DSR_FOLGA`).
- (−) A redução da jornada semanal em semanas com dias fechados é uma decisão do empregador com efeito remuneratório (salário mensal garantido, banco de horas/CCT): o sistema não compensa nem desconta horas automaticamente — risco **R-18** em [`docs/gestao/RISCOS.md`](../gestao/RISCOS.md).
- (−) Nova regra de auditoria (`CLOSED_DAY_WORK`) e novo tipo de dia na exportação REP-P precisam ser comunicados a integradores que consomem os CSVs (extensão aditiva, sem quebra de colunas).
