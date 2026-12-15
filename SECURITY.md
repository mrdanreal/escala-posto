# Política de Segurança

## Como Reportar uma Vulnerabilidade

**Não abra issue pública** para vulnerabilidades.

1. Use o **Private vulnerability reporting** do GitHub (aba *Security* → *Report a vulnerability*) neste repositório. Se a opção não aparecer, ela ainda precisa ser ativada pelo administrador (ver [`docs/gestao/RELEASES-E-AMBIENTES.md`](docs/gestao/RELEASES-E-AMBIENTES.md) §6).
2. Alternativamente, contate o Mantenedor ([@mrdanreal](https://github.com/mrdanreal)) por canal privado.
3. Inclua: componente afetado, passos para reproduzir, impacto e, se possível, sugestão de correção. Não inclua dados pessoais reais.

**Metas de resposta:** confirmação em até 2 dias úteis; vulnerabilidades críticas tratadas como incidente **P1** ([`docs/gestao/SUPORTE-E-SLA.md`](docs/gestao/SUPORTE-E-SLA.md)).

## Versões Suportadas

Somente a versão em produção (branch `main`) recebe correções de segurança.

## Segredos e Rotação

Segredos ficam **apenas** nas variáveis do Railway e nos *Secrets* do GitHub Actions (nunca no repositório). Inventário completo em [`.env.example`](.env.example) e [`docs/RUNBOOK.md`](docs/RUNBOOK.md) §§2–3.

| Segredo | Quando rotacionar | Efeito da rotação |
| --- | --- | --- |
| `APP_SECRET` | Suspeita de vazamento ou saída de pessoa com acesso | Invalida **todas** as sessões (todos precisam logar de novo). |
| Senha do `superadmin` | Suspeita de vazamento; saída de pessoa com acesso | Alterar pela UI. `ADMIN_INITIAL_PASSWORD` **não** sobrescreve senha já trocada pela UI; em lockout, seguir [`docs/RUNBOOK.md`](docs/RUNBOOK.md) §5.5. |
| `DATABASE_URL` / `BACKUP_DATABASE_URL` (senha do PostgreSQL) | Suspeita de vazamento; saída de pessoa com acesso | Regenerar credencial no Railway, redeploy e atualizar `BACKUP_DATABASE_URL` nos Secrets do GitHub. |
| `BACKUP_ENCRYPTION_KEY` e credenciais `R2_*` (GitHub Actions) | Suspeita de vazamento; saída de pessoa com acesso | Revogar token R2 na Cloudflare e criar novo; ao trocar `BACKUP_ENCRYPTION_KEY`, manter a chave antiga no cofre até expirar a janela de retenção dos backups anteriores e disparar novo backup imediatamente. |
| `RESEND_API_KEY` / `SMTP_PASSWORD` | Suspeita de vazamento; troca de provedor | Revogar no provedor, atualizar variável e redeploy. |
| `ASAAS_API_KEY` / `ASAAS_WEBHOOK_TOKEN` | Suspeita de vazamento; troca de ambiente (`sandbox` → `production`) | Revogar chave no painel Asaas, atualizar variáveis no Railway, redeploy e atualizar o token no cadastro do webhook do Asaas (`POST /api/billing/asaas/webhook`). |
| Segredo de webhook (`whsec_…`) e token de API Pull (`el_…`) por posto | A pedido do cliente ou em vazamento | Regenerar no painel do posto; o sistema externo precisa ser atualizado. |
| Links do App da Equipe (`/equipe`) | Link vazado ou frentista desligado | Regenerar o link do frentista (token antigo deixa de valer). |

## Resposta a Incidente de Segurança

1. **Conter:** rotacionar o segredo afetado, suspender organização ou revogar tokens.
2. **Avaliar:** escopo, dados expostos, período.
3. **Se houver dado pessoal envolvido:** seguir [`docs/gestao/LGPD.md`](docs/gestao/LGPD.md) §6.
4. **Corrigir** com PR e teste de regressão.
5. **Revisão pós-incidente** em até 5 dias úteis.
