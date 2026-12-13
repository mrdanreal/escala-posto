# Releases, Ambientes, Deploy, Rollback e Continuidade

---

## 1. Versionamento

- O projeto adota **Versionamento Semântico** (`MAJOR.MINOR.PATCH`):
  - **MAJOR:** quebra de contrato externo (formato da API Pull, colunas dos CSVs, `schema_version` do JSON, esquema do hash `escala-legal-hash-v1`).
  - **MINOR:** nova funcionalidade compatível.
  - **PATCH:** correção sem mudança de comportamento esperado.
- Enquanto a cobrança recorrente (Fase 3) não estiver em produção, o produto permanece em **`0.x`**.
- **Versões independentes que também precisam ser registradas no [CHANGELOG](../../CHANGELOG.md):**
  - `LEGAL_RULESET_VERSION` em `solver.py` (regras trabalhistas, hoje `CLT-EC141-2026.1`).
  - `DEFAULT_TERMS_VERSION` em `legal.py` / `app_settings.active_terms_version` (Marco Legal, hoje `2026.1`).
  - `schema_version` do JSON de exportação (hoje `1.1`).

## 2. Ambientes

| Ambiente | Finalidade | Banco | Origem do código | Situação |
| --- | --- | --- | --- | --- |
| **Local** | Desenvolvimento e testes | SQLite (`DATA_DIR=.`) | Branch de trabalho | Existe |
| **CI** | Validação automática de cada PR e push na `main` | SQLite temporário dos testes | Branch do PR | Ativo (`.github/workflows/ci.yml`) |
| **Staging (Homologação)** | Ensaiar migrações, PostgreSQL, e-mail e integrações antes de produção | PostgreSQL próprio (nunca o de produção) | Branch `main` antes do deploy de produção, ou branch de release | **A criar** no Railway (novo *environment* no mesmo projeto) |
| **Produção** | Clientes reais | PostgreSQL (recomendado) ou SQLite em Volume `/data` | `main` | Existe |

**Regras dos ambientes:**
1. Staging usa segredos próprios (`APP_SECRET`, `ADMIN_INITIAL_PASSWORD`, chaves de e-mail de teste) — nunca reutilize os de produção.
2. Dados de produção só vão para staging **anonimizados** (CPF, nomes, e-mails) — ver [LGPD](LGPD.md).
3. `popular_teste.py` pode rodar em local e staging, **nunca** em produção.

## 3. Processo de Release

1. **Fechar o escopo:** PRs da release mergeados na `main` com o CI verde.
2. **Atualizar o [CHANGELOG](../../CHANGELOG.md):** mover itens de "Não lançado" para a nova versão, com data e links dos PRs. Destacar em seção própria qualquer **Atualização Legal** ou mudança de Termos.
3. **Ensaiar em staging** (quando existir): deploy, `init_db()` sem erro nos logs, smoke test (§4) e, se houver migração de schema, conferir dados após o boot.
4. **Criar a tag e o GitHub Release** a partir da `main` (`vX.Y.Z`), colando a seção do CHANGELOG nas notas.
5. **Deploy em produção** (automático pelo Railway ao atualizar a `main`, ou manual se o deploy automático for desativado).
6. **Smoke test em produção** (§4) e registro do resultado na tarefa da release.
7. **Comunicar** clientes quando houver mudança visível, legal ou de Termos (o aceite novo é exigido pelo gate `428`).

## 4. Smoke Test Pós-Deploy (mínimo)

- [ ] `GET /` e `GET /equipe` respondem `200`.
- [ ] `GET /api/public/signup-config` responde com `active_terms_version` esperado.
- [ ] Login do `superadmin` funciona e o cookie vem com `HttpOnly` e `Secure`.
- [ ] Uma escala de teste é gerada num posto de teste e a auditoria retorna sem erro.
- [ ] Logs do Railway sem exceções no boot (`init_db()`) e sem `[MAILER FALLBACK]` se o e-mail deveria estar configurado.

## 5. Rollback e Continuidade (Backup / DR)

### 5.1 Objetivos de continuidade (aprovados pelo PO em 13/12/2026)

| Métrica | Meta aprovada | Como será atingida |
| --- | --- | --- |
| **RPO** (perda máxima de dados aceitável) | **6 horas** | Backup criptografado automatizado a cada **6 horas** (`.github/workflows/backup.yml` + `scripts/backup_r2.py`) enviado para bucket privado no **Cloudflare R2** (fora do Railway), com retenção de 30 dias (mín. 8 snapshots). |
| **RTO** (tempo máximo para restabelecer o serviço) | **6 horas** | Restauração via `scripts/backup_r2.py restore` (ou fallback `openssl` + `pg_restore`) no [Runbook](../RUNBOOK.md) §3.1, ensaiada trimestralmente com `.github/workflows/backup-verify-restore.yml`. |

> **Confirmado em 13/12/2026:** o plano atual do Railway **não possui backups automáticos**. A rotina externa a cada 6 horas está implementada em `scripts/backup_r2.py` e `.github/workflows/backup.yml`; falta apenas criar o bucket privado no Cloudflare R2, cadastrar os 6 secrets no GitHub e validar o primeiro ensaio de restauração (risco **R-05**).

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
