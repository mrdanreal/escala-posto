# Como Contribuir

Vale para pessoas e para agentes (Cursor Cloud Agents). Papéis e aprovações estão em [`docs/gestao/GOVERNANCA.md`](docs/gestao/GOVERNANCA.md).

---

## 1. Fluxo de Trabalho

1. **Toda mudança nasce de uma tarefa** no tracker do Projeto (ou de uma issue técnica) que atenda à *Definition of Ready* (§2).
2. Crie uma branch a partir da `main` atualizada:
   - Pessoas: `feat/<descricao>`, `fix/<descricao>`, `docs/<descricao>`.
   - Agentes: `cursor/<descricao>-<sufixo>`.
3. Faça commits pequenos e descritivos (§4).
4. Abra um Pull Request para a `main` preenchendo o template (ele contém a *Definition of Done*).
5. O **CI** (`.github/workflows/ci.yml`) precisa estar verde.
6. Revisão e merge pelo Mantenedor (ou 2º revisor nos PRs críticos — §5). **Agentes nunca fazem merge.**
7. Atualize o [`CHANGELOG.md`](CHANGELOG.md) na seção "Não lançado" no próprio PR.

## 2. Definition of Ready (DoR) — a tarefa pode começar quando

- [ ] O problema ou objetivo está descrito, com quem é afetado (perfil: `admin`, `gerente`, frentista, etc.).
- [ ] Os critérios de aceite são verificáveis.
- [ ] Se envolve regra trabalhista: o dispositivo legal (CLT, EC, Portaria, Súmula, OJ, CCT) está citado e o Jurídico foi consultado ou a pendência está registrada.
- [ ] Se envolve dados pessoais novos: finalidade e base legal estão indicadas (ver [`docs/gestao/LGPD.md`](docs/gestao/LGPD.md)).
- [ ] Dependências e riscos conhecidos estão anotados.

## 3. Definition of Done (DoD) — o PR pode ser mergeado quando

**Qualidade**
- [ ] CI verde (`pytest` e checagem de sintaxe do frontend).
- [ ] Testes novos ou atualizados cobrindo o comportamento; todo bug corrigido ganha teste de regressão.
- [ ] Mudanças no motor (`solver.py`, `repair.py`) mantêm o laudo de 10 regras verde e incluem teste de violação quando surgir regra nova.

**Compatibilidade e dados**
- [ ] Migrações de schema são **aditivas** e idempotentes em `init_db()`, funcionando em SQLite e PostgreSQL (tradutor SQL em `database.py`).
- [ ] Nada altera escalas publicadas, `legal_hash` ou o formato `escala-legal-hash-v1` sem ADR e versão MAJOR.
- [ ] Contratos externos (CSV Folha, REP-P, JSON `schema_version`, API Pull, webhook) preservados ou versionados.

**Legal e segurança**
- [ ] Mudança de regra trabalhista sobe `LEGAL_RULESET_VERSION` e entra em "Atualização Legal" no CHANGELOG.
- [ ] Mudança no texto do Marco Legal/Termos sobe a versão dos Termos (aceite novo via `HTTP 428`).
- [ ] Novas rotas validam papel e `organization_id` (isolamento multi-tenant).
- [ ] Nenhum segredo, `escala.db`, `.secret_key` ou `.env` commitado; nenhum dado pessoal real em testes, logs ou issues.

**Documentação**
- [ ] `docs/API.md`, `docs/DATABASE.md`, `docs/ARCHITECTURE.md`, `docs/SOLVER.md`, `docs/RUNBOOK.md` e `.env.example` atualizados quando afetados.
- [ ] ADR criado em `docs/adr/` para decisão técnica estrutural.
- [ ] `CHANGELOG.md` atualizado.

## 4. Convenção de Commits

Formato inspirado em [Conventional Commits](https://www.conventionalcommits.org/pt-br/), em português ou inglês:

```
<tipo>(<escopo opcional>): <resumo no imperativo>
```

Tipos: `feat`, `fix`, `docs`, `test`, `refactor`, `perf`, `chore`, `ci`, `legal` (mudança de regra trabalhista ou Termos).

Exemplos: `fix(solver): respeita intervalo de 11h na virada de mês` · `legal: atualiza RulePack para CLT-EC141-2027.1`.

## 5. Revisão de Código

- **PRs críticos** exigem revisão com atenção redobrada e, quando houver 2º revisor designado, a aprovação dele:
  - Motor CLT (`solver.py`, `repair.py`) e `LEGAL_RULESET_VERSION`.
  - Autenticação, sessões, tokens, rate limit e isolamento multi-tenant (`main.py`).
  - Schema e tradutor SQL (`database.py`).
  - Marco Legal e Termos (`legal.py`).
  - Billing (gate `402`, `billing_status`) e integrações.
- O revisor confere a DoD, roda os testes localmente quando o CI não cobre o caso (ex.: PostgreSQL) e verifica se a [Matriz de Riscos](docs/gestao/RISCOS.md) precisa de atualização.

## 6. Ambiente Local

Instalação, variáveis e execução dos testes estão no [`README.md`](README.md). Resumo:

```bash
pip install -r requirements.txt
python -m pytest
uvicorn main:app --reload
```

**Nunca** rode `popular_teste.py` contra produção.
