# Releases, Ambientes, Deploy, Rollback e Continuidade

---

## 1. Versionamento

- O projeto adota **Versionamento Semântico** (`MAJOR.MINOR.PATCH`):
  - **MAJOR:** quebra de contrato externo (formato da API Pull, colunas dos CSVs, remoção/quebra de `schema_version` do JSON ou quebra retroativa do hash). *Nota:* a frente 12x36 ([ADR-0009](../adr/0009-escala-12x36-hibrida-e-hash-dual.md)) adota **hash dual** (`escala-legal-hash-v1` preservado para escalas 5x2; `escala-legal-hash-v2` para escalas com 12x36) e extensões puramente aditivas nos CSVs/JSON, evitando quebra retroativa.
  - **MINOR:** nova funcionalidade compatível.
  - **PATCH:** correção sem mudança de comportamento esperado.
- A **Fase 3** (Landing Page `/` separada de `/app` no PR [#23](https://github.com/mrdanreal/escala-posto/pull/23) + cobrança recorrente **Asaas v3** com Cortesia/Convites Beta integrada ao `billing_status` no PR [#25](https://github.com/mrdanreal/escala-posto/pull/25) + teto configurável de organizações para soft-launch via `SIGNUP_ORG_LIMIT` / `app_settings.signup_org_limit` no PR [#34](https://github.com/mrdanreal/escala-posto/pull/34) + fila de espera real `waitlist_leads` no PR [#41](https://github.com/mrdanreal/escala-posto/pull/41)) já está entregue na `main`; o produto permanece em **`0.x`** durante a validação beta/soft-launch e até a ativação das credenciais Asaas em produção e corte da release **`1.0.0`**.
- **Versões independentes que também precisam ser registradas no [CHANGELOG](../../CHANGELOG.md):**
  - `LEGAL_RULESET_VERSION` em `solver.py` (regras trabalhistas: **`CLT-EC141-2026.2`**, atualizada no PR [#17](https://github.com/mrdanreal/escala-posto/pull/17) com suporte à escala `12x36`).
  - `DEFAULT_TERMS_VERSION` em `legal.py` / `app_settings.active_terms_version` (Marco Legal: **`2026.2`**, atualizada no PR [#17](https://github.com/mrdanreal/escala-posto/pull/17), exigindo re-aceite via `HTTP 428`).
  - `schema_version` do JSON de exportação (**`1.2`**, extensão aditiva no PR [#17](https://github.com/mrdanreal/escala-posto/pull/17); `coverage_summary` / `days[].shift_coverage` adicionados no PR [#19](https://github.com/mrdanreal/escala-posto/pull/19) sem alterar o contrato nem o `legal_hash`; `days[].is_closed` e o tipo de dia `POSTO_FECHADO` no CSV REP-P adicionados no PR [#28](https://github.com/mrdanreal/escala-posto/pull/28) como extensão aditiva, com `is_closed` entrando no hash canônico só em dias fechados — [ADR-0011](../adr/0011-posto-fechado-em-datas-especificas.md); `carryover_snapshot` adicionado em `schedules.result_json` no PR [#36](https://github.com/mrdanreal/escala-posto/pull/36) para isolar auditoria e reparo de fronteira sem quebrar hashes `v1`/`v2` legados).

## 2. Ambientes

| Ambiente | Finalidade | Banco | Origem do código | Situação |
| --- | --- | --- | --- | --- |
| **Local** | Desenvolvimento e testes | SQLite (`DATA_DIR=.`) | Branch de trabalho | Existe |
| **CI** | Validação automática de cada PR e push na `main` | SQLite temporário dos testes | Branch do PR | Ativo (`.github/workflows/ci.yml`) |
| **Staging (Homologação)** | Ensaiar migrações, PostgreSQL, novas funcionalidades, correções, e-mail e integrações sem perturbar a produção | PostgreSQL próprio (nunca o de produção) | Branch `main` antes do deploy de produção, ou branch de release | **Planejado pós-período inicial em produção** — decisão explícita do PO (MrDan, 17/12/2026) de manter a fila atual de go-live e criar este ambiente de testes em paralelo no Railway (novo *environment* no mesmo projeto) após um período inicial em produção |
| **Produção** | Clientes reais — **`https://escalaposto.com.br/`** (HTTPS no Railway, DNS na Cloudflare) | **PostgreSQL ativo** no Railway (projeto `airy-hope`) com backup criptografado a cada 6h no Cloudflare R2 (bucket `escalaposto`, jurisdição EU) | `main` | Ativo (`https://escalaposto.com.br/`) |

**Regras dos ambientes:**
1. Staging usa segredos próprios (`APP_SECRET`, `ADMIN_INITIAL_PASSWORD`, chaves de e-mail de teste) — nunca reutilize os de produção.
2. Dados de produção só vão para staging **anonimizados** (CPF, nomes, e-mails) — ver [LGPD](LGPD.md).
3. `popular_teste.py` pode rodar em local e staging, **nunca** em produção. Desde o PR [#39](https://github.com/mrdanreal/escala-posto/pull/39), o script bloqueia execução automaticamente (exit code `1`, antes de importar/conectar ao banco) sempre que `DATABASE_URL` estiver definida no ambiente; uso intencional em desenvolvimento/homologação com `DATABASE_URL` exige dupla confirmação explícita (`ALLOW_DESTRUCTIVE_SEED=I_UNDERSTAND python popular_teste.py --allow-database-url`).
4. Em produção, manter `APP_BASE_URL=https://escalaposto.com.br`; o e-mail dedicado **`suporte@escalaposto.com.br`** foi **100% validado ponta a ponta em produção (17/12/2026)** (Cloudflare Email Routing + Gmail "Enviar como" + Resend transacional "Esqueci minha senha" + `app_settings.support_email` no Superadmin).

## 3. Processo de Release

1. **Fechar o escopo:** PRs da release mergeados na `main` com o CI verde.
2. **Atualizar o [CHANGELOG](../../CHANGELOG.md):** mover itens de "Não lançado" para a nova versão, com data e links dos PRs. Destacar em seção própria qualquer **Atualização Legal** ou mudança de Termos.
3. **Ensaiar em staging** (quando existir): deploy, `init_db()` sem erro nos logs, smoke test (§4) e, se houver migração de schema, conferir dados após o boot.
4. **Criar a tag e o GitHub Release** a partir da `main` (`vX.Y.Z`), colando a seção do CHANGELOG nas notas.
5. **Deploy em produção** (automático pelo Railway ao atualizar a `main`, ou manual se o deploy automático for desativado).
6. **Smoke test em produção** (§4) e registro do resultado na tarefa da release.
7. **Comunicar** clientes quando houver mudança visível, legal ou de Termos (o aceite novo é exigido pelo gate `428`).

## 4. Smoke Test Pós-Deploy (mínimo)

- [ ] `GET https://escalaposto.com.br/health` e `HEAD https://escalaposto.com.br/health` retornam `200` com `Cache-Control: no-store` (no `GET`, `{"status": "ok", "database": "ok"}`, validando `SELECT 1` no PostgreSQL — PR [#39](https://github.com/mrdanreal/escala-posto/pull/39)), sem autenticação e sem rate limit; confirmar que o monitor externo (quando ativado) aponta para `/health`.
- [ ] `GET https://escalaposto.com.br/` (Landing Page), `GET https://escalaposto.com.br/app` (SPA autenticada) e `GET https://escalaposto.com.br/equipe` (App da Equipe) respondem `200` com HTTPS válido; `GET /reset-password` responde `302` para `/app#reset`. No `/equipe` em viewport mobile (`<= 640px`), confirmar campos em `16px` (sem zoom automático no iOS), abas/botões `>= 44px`, altura `min-h-dvh` e datas da solicitação iniciando vazias (PR [#32](https://github.com/mrdanreal/escala-posto/pull/32)).
- [ ] `GET /api/public/signup-config` responde com `active_terms_version` esperado e estado de vagas compatível com o lote vigente (`public_signup_open`, `signup_limit_reached`, `signup_spots_limited`, `beta_invite_allowed`, PR [#34](https://github.com/mrdanreal/escala-posto/pull/34)); se `signup_limit_reached: true`, confirmar formulário de **Fila de Espera** (`POST /api/public/waitlist` → `waitlist_leads`) em `/app#signup`, alternância para *"Já tenho um código de convite beta"* (`?convite=`), aba **Fila de Espera** no Painel Superadmin e coerência dos CTAs na Landing Page (PR [#41](https://github.com/mrdanreal/escala-posto/pull/41)).
- [ ] Login do `superadmin` em `/app` funciona e o cookie vem com `HttpOnly` e `Secure`; confirmar `station_limit_exempt: true` em `/api/me` e `/api/billing/status`, badge `ilimitado (Superadmin)` sem CTAs de contratação (PR [#38](https://github.com/mrdanreal/escala-posto/pull/38)), e validar separadamente em aba anônima como conta cliente (`role="admin"`) que o limite de postos (`HTTP 402`) e os CTAs de assinatura seguem ativos.
- [ ] `GET /api/billing/status` (autenticado) retorna plano/estado esperado (Trial, Cortesia Beta ou Asaas); se `ASAAS_API_KEY`/`ASAAS_WEBHOOK_TOKEN` estiverem ativos em produção, confirmar `configured: true` e `webhook_configured: true`; após pagar, a tela *Plano & Assinatura* deve liberar sozinha (sem F5) quando `payment_pending` voltar a `false` (PR [#30](https://github.com/mrdanreal/escala-posto/pull/30)).
- [ ] Uma escala de teste é gerada num posto de teste e a auditoria retorna sem erro (posto criado após o PR [#27](https://github.com/mrdanreal/escala-posto/pull/27) nasce sem turnos e sem frentistas: cadastre ao menos 1 de cada antes de gerar; confirmar a barra fixa *"Próximo passo"*, escolha de continuidade na Etapa 1 e bloco condicional *"Continuidade da escala anterior"* na Etapa 2 quando houver escala externa rodando — PR [#36](https://github.com/mrdanreal/escala-posto/pull/36) —, feriados nacionais pré-marcados na Etapa 3, blocos `<details>` de *"Base legal"* recolhidos e que rascunho mantém o setup pendente até *"Publicar para a equipe"*, PR [#32](https://github.com/mrdanreal/escala-posto/pull/32)).
- [ ] Logs do Railway sem exceções no boot (`init_db()`) e sem `[MAILER FALLBACK]` se o e-mail deveria estar configurado.

## 5. Rollback e Continuidade (Backup / DR)

### 5.1 Objetivos de continuidade (aprovados pelo PO em 13/12/2026)

| Métrica | Meta aprovada | Como será atingida |
| --- | --- | --- |
| **RPO** (perda máxima de dados aceitável) | **6 horas** | Backup criptografado automatizado a cada **6 horas** (`.github/workflows/backup.yml` + `scripts/backup_r2.py`, PR [#15](https://github.com/mrdanreal/escala-posto/pull/15)) enviado para bucket privado no **Cloudflare R2** (fora do Railway), com retenção de 30 dias (mín. 8 snapshots). |
| **RTO** (tempo máximo para restabelecer o serviço) | **6 horas** | Restauração via `scripts/backup_r2.py restore` (ou fallback `openssl` + `pg_restore`) no [Runbook](../RUNBOOK.md) §3.1, ensaiada trimestralmente com `.github/workflows/backup-verify-restore.yml`. |

> **Status em 15/12/2026 (risco R-05 mitigado / [ADR-0008](../adr/0008-backup-criptografado-postgres-cloudflare-r2.md)):**
> - **Ativo e validado ponta a ponta em produção (15/12/2026):** workflow `Backup PostgreSQL -> Cloudflare R2 (6h)` (`.github/workflows/backup.yml`) e workflow `Ensaio de Restauração (Backup R2)` (`.github/workflows/backup-verify-restore.yml`) executados com sucesso (**verdes**), validando backup + descriptografia + restauração ponta a ponta usando PostgreSQL no Railway (`airy-hope`) e bucket privado `escalaposto` no Cloudflare R2 com jurisdição EU (`<ACCOUNT_ID>.eu.r2.cloudflarestorage.com`, via `R2_ACCOUNT_ID = <ACCOUNT_ID>.eu`).
> - **Diagnóstico e resiliência:** PR [#20](https://github.com/mrdanreal/escala-posto/pull/20) adicionou `User-Agent` explícito (`escala-posto-backup/1.0`) e extração segura de códigos de erro S3/R2 ou bloqueio Cloudflare/WAF em `scripts/backup_r2.py`.
> - **Cadência contínua:** manter monitoramento de falhas do workflow agendado e repetir trimestralmente o ensaio de restauração via `.github/workflows/backup-verify-restore.yml` (§5.3).

### 5.2 Tipos de rollback

| Situação | Ação |
| --- | --- |
| Código com defeito, **sem** migração de schema | Reverter o PR (novo PR de *revert*) ou fazer *redeploy* do deploy anterior no Railway. |
| Código com defeito **com** migração aditiva (nova coluna/tabela) | *Redeploy* da versão anterior é seguro: as migrações de `init_db()` são apenas aditivas e o código antigo ignora colunas novas. |
| Dados corrompidos ou apagados | Restaurar backup (Runbook §3) e registrar o intervalo de dados perdido para comunicar clientes afetados. |
| Regra trabalhista incorreta já publicada | Nunca alterar escalas publicadas no banco. Corrigir a regra, subir `LEGAL_RULESET_VERSION` e orientar clientes a retificar (`/retify`) as escalas futuras afetadas. |

### 5.3 Teste trimestral de restauração (evidência obrigatória)
1. Executar o workflow **Ensaio de Restauração (Backup R2)** (`.github/workflows/backup-verify-restore.yml`) — ou restaurar manualmente em staging (`scripts/backup_r2.py restore --confirm-restore` + `verify-db`).
2. Confirmar que o banco efêmero/staging subiu sem erro e todas as tabelas essenciais foram restauradas.
3. Confirmar `0` divergências de hash SHA-256 (`integrity_valid: true`) nas escalas publicadas.
4. Registrar data, duração (RTO medido) e eventuais problemas na tarefa do tracker.

## 6. Proteção da Branch `main` (configuração no GitHub)

**Ativada em 13/12/2026** (Settings → Branches → regra para `main`):
- [x] Exigir Pull Request antes do merge (sem exigência de aprovação enquanto houver apenas 1 mantenedor — o GitHub não permite que o autor aprove o próprio PR, e os PRs dos agentes saem em nome do mantenedor).
- [x] Exigir o status check **`testes`** (job do workflow `CI`) verde e branch atualizada com a base.
- [x] Bloquear *force push* e exclusão da `main`.

Pendências condicionais / de segurança:
- [ ] Exigir **1 aprovação** e revisão do *Code Owner* (arquivo [`.github/CODEOWNERS`](../../.github/CODEOWNERS)) — **ativar assim que um 2º revisor for designado** (revisão prevista ~1 mês após entrada em produção).
- [ ] Ativar **Private vulnerability reporting** (Settings → Security) para o canal descrito em [SECURITY](../../SECURITY.md), caso ainda não esteja habilitado.
