# Changelog

Todas as mudanças relevantes do Escala Legal 5x2 são registradas aqui.
Formato baseado em [Keep a Changelog](https://keepachangelog.com/pt-BR/1.1.0/) e [Versionamento Semântico](https://semver.org/lang/pt-BR/) — regras em [`docs/gestao/RELEASES-E-AMBIENTES.md`](docs/gestao/RELEASES-E-AMBIENTES.md).

Categorias: **Adicionado**, **Alterado**, **Corrigido**, **Removido**, **Segurança** e **Atualização Legal** (mudança de `LEGAL_RULESET_VERSION` ou da versão dos Termos/Marco Legal).

> As versões de `0.1.0` a `0.6.1` foram atribuídas retroativamente a partir do histórico de PRs; as tags `v0.1.0` a `v0.6.1` foram criadas sobre os commits indicados.

---

## [Não lançado]

### Adicionado
- Governança do projeto: atores, matriz RACI, cadência, matriz de riscos, releases e ambientes, suporte e SLA, LGPD e KPIs (`docs/gestao/`) ([#13](https://github.com/mrdanreal/escala-posto/pull/13)).
- Registro de decisões de arquitetura (ADRs 0001–0007 em `docs/adr/`) ([#13](https://github.com/mrdanreal/escala-posto/pull/13)).
- CI no GitHub Actions (`pytest` + checagem de sintaxe do frontend), template de PR com Definition of Done, templates de issue, `CODEOWNERS`, `CONTRIBUTING.md`, `SECURITY.md` e este `CHANGELOG.md` ([#13](https://github.com/mrdanreal/escala-posto/pull/13)).
- Tags retroativas `v0.1.0` a `v0.6.1` criadas no repositório.
- Rotina automatizada de backup criptografado do PostgreSQL para Cloudflare R2 a cada 6h (`scripts/backup_r2.py`, `.github/workflows/backup.yml`) e workflow de ensaio de restauração (`.github/workflows/backup-verify-restore.yml`), atendendo RPO/RTO de 6h/6h ([#15](https://github.com/mrdanreal/escala-posto/pull/15)).
- ADRs [0008](docs/adr/0008-backup-criptografado-postgres-cloudflare-r2.md) (backup criptografado PostgreSQL → Cloudflare R2) e [0009](docs/adr/0009-escala-12x36-hibrida-e-hash-dual.md) (Escala 12x36 híbrida Art. 59-A CLT e hash dual `v1`/`v2`).

### Alterado
- Calibração dos documentos de gestão com as decisões do PO: proteção da `main` ativada (exigindo PR + check `testes`), RPO/RTO definidos em 6h/6h, SLA aprovado, ausência de backups nativos no Railway registrada, e-mail provisório de suporte documentado e marcos de revisão agendados (antes de produção plena e ~1 mês após produção) ([#14](https://github.com/mrdanreal/escala-posto/pull/14)).
- Atualização dos documentos de gestão (`docs/gestao/`) com status de produção no domínio `https://escalaposto.com.br/` (HTTPS Railway + DNS Cloudflare), progresso da ativação de PostgreSQL + Backup R2 (R-05), plano aprovado da frente Escala 12x36 (R-17) e próxima onda planejada (Fase 3: Landing Page `/` separada de `/app` + cobrança recorrente Asaas/Stripe).

---

## [0.6.1] — 2026-12-13 · commit `e3a2bee`

### Adicionado
- Documentação técnica para manutenção e suporte: `README.md`, `.env.example`, `docs/RUNBOOK.md`, `docs/ARCHITECTURE.md`, `docs/DATABASE.md`, `docs/API.md`, `docs/SOLVER.md` ([#12](https://github.com/mrdanreal/escala-posto/pull/12)).

### Removido
- `CONTINUAR.md` (conteúdo obsoleto, substituído pelo README e pelo Runbook).

## [0.6.0] — 2026-12-13 · commit `714090b`

### Adicionado
- SaaS Fase 2 multi-tenant: organizações, painel `superadmin`, campanhas promocionais, cadastro público (`/api/signup`), suspensão de contas, recuperação de senha por e-mail (Resend/SMTP) e suporte a PostgreSQL via `DATABASE_URL` ([#11](https://github.com/mrdanreal/escala-posto/pull/11)).

### Atualização Legal
- Marco Legal e Termos de Uso versionados (`DEFAULT_TERMS_VERSION = 2026.1`) com aceite obrigatório (gate `HTTP 428`) e registro de IP/User-Agent.

## [0.5.0] — 2026-12-12 · commit `aeaef72`

### Adicionado
- Reparo de escala em andamento, retificação versionada (`schedule_versions`) e App da Equipe (`/equipe`) com ciência de avisos e solicitações ([#10](https://github.com/mrdanreal/escala-posto/pull/10)).

## [0.4.0] — 2026-12-12 · commit `c272a38`

### Adicionado
- Férias e quadro anual, gerente multi-posto (N:N), laudo técnico CLT com hash SHA-256, exportações CSV Folha / REP-P / JSON e integrações pagas (webhook e API Pull) ([#9](https://github.com/mrdanreal/escala-posto/pull/9)).

### Atualização Legal
- Laudo com 10 regras auditadas e `LEGAL_RULESET_VERSION = CLT-EC141-2026.1`.

## [0.3.0] — 2026-12-11 · commit `5423f19`

### Adicionado
- Etapa de turnos e equipe no assistente, auditoria de consistência e edição manual da escala ([#4](https://github.com/mrdanreal/escala-posto/pull/4)).
- Equipe recomendada no onboarding, turno fixo/variável por frentista e layout HD compacto ([#5](https://github.com/mrdanreal/escala-posto/pull/5)).
- Edição direta por clique na célula e tela inicial operacional ([#7](https://github.com/mrdanreal/escala-posto/pull/7)).
- Separação entre férias futuras e atestados vigentes com aplicação estrita da CLT ([#8](https://github.com/mrdanreal/escala-posto/pull/8)).

### Corrigido
- Cálculo de capacidade do assistente, validações de turno e reset de anomalias ([#6](https://github.com/mrdanreal/escala-posto/pull/6)).

## [0.2.0] — 2026-12-09 · commit `525d3c4`

### Alterado
- Redesenho do fluxo de UX e da interface corporativa ([#3](https://github.com/mrdanreal/escala-posto/pull/3)).

## [0.1.1] — 2026-12-09 · commit `0a9a203`

### Segurança
- Cabeçalhos de proxy do Railway, rate limit por IP e datas em UTC ([#1](https://github.com/mrdanreal/escala-posto/pull/1)).

### Corrigido
- Promoção de `ADMIN_INITIAL_PASSWORD` no admin padrão existente e cookie de sessão sem aspas ([#2](https://github.com/mrdanreal/escala-posto/pull/2)).

## [0.1.0] — 2026-12-09 · commit `c6de42e`

### Adicionado
- Versão inicial: geração de escala 5x2 com OR-Tools CP-SAT, regras CLT e interface web.
