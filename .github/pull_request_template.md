## Resumo

<!-- O que muda e por quê. Link da tarefa do tracker ou da issue. -->

## Tipo de mudança

- [ ] Funcionalidade
- [ ] Correção
- [ ] Atualização legal (regra trabalhista ou Termos/Marco Legal)
- [ ] Documentação / processo
- [ ] Infraestrutura / CI

## Como foi testado

<!-- Testes automatizados novos/alterados e verificações manuais. -->

## Definition of Done ([CONTRIBUTING.md](../CONTRIBUTING.md#3-definition-of-done-dod--o-pr-pode-ser-mergeado-quando))

- [ ] CI verde e testes cobrindo o comportamento (bug corrigido tem teste de regressão)
- [ ] Migrações aditivas/idempotentes, válidas em SQLite **e** PostgreSQL
- [ ] Escalas publicadas, `legal_hash` e contratos de exportação/API preservados (ou ADR + versão MAJOR)
- [ ] Regra trabalhista alterada → `LEGAL_RULESET_VERSION` atualizado e Jurídico consultado
- [ ] Termos/Marco Legal alterados → versão dos Termos atualizada
- [ ] Rotas novas validam papel e `organization_id`
- [ ] Sem segredos, `escala.db`, `.secret_key`, `.env` ou dados pessoais reais
- [ ] Docs afetadas atualizadas (`docs/`, `.env.example`, ADR quando estrutural)
- [ ] `CHANGELOG.md` atualizado em "Não lançado"

## Riscos e rollback

<!-- Impacto em produção, plano de rollback, riscos novos para docs/gestao/RISCOS.md. -->
