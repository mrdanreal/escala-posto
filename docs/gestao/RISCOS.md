# Matriz de Riscos

Escala de **Probabilidade (P)** e **Impacto (I)** de 1 (muito baixo) a 5 (muito alto). **Exposição = P × I**: 1–6 baixa · 8–12 média · 15–25 **alta**.
Revisão quinzenal (ver [Governança](GOVERNANCA.md) §4). Ao fechar um risco, mantenha a linha com status "Encerrado" e a data.

**Última revisão:** 15/12/2026 (após merge dos PRs [#23](https://github.com/mrdanreal/escala-posto/pull/23)–[#25](https://github.com/mrdanreal/escala-posto/pull/25) — Landing Page `/` + SPA `/app`, penalidade soft `WEIGHT_CONSECUTIVE_6_DAYS = 4` na `5x2`, integração Asaas v3 + Cortesia Beta + Convites Beta sem cupons perpétuos; 86/86 testes verdes).

---

## 1. Riscos Ativos

| ID | Categoria | Risco | P | I | Exp. | Dono | Resposta | Ação / Gatilho de acompanhamento |
| --- | --- | --- | :---: | :---: | :---: | --- | --- | --- |
| **R-01** | Pessoas | **Bus factor = 1:** PO, Mantenedor, Revisor e Suporte acumulados numa só pessoa. Ausência trava releases, incidentes e decisões. | 4 | 5 | **20** | PO | Mitigar | Papéis mantidos com MrDan por enquanto; **revisão agendada para ~1 mês após entrada em produção** (2º revisor, suporte N1, jurídico, LGPD). Ao designar 2º revisor, ativar 1 aprovação na `main`. |
| **R-03** | Jurídico | **Interpretação legal incorreta** (CLT, EC 141, Portarias, TST — incluindo Art. 59-A / Súmula 60 II entregues na escala `12x36`) gera escala "conforme" que não é, expondo cliente a autuação/processo. | 3 | 5 | **15** | PO | Mitigar + Transferir | Contratar consultoria jurídica; parecer antes de alterar `LEGAL_RULESET_VERSION` (`CLT-EC141-2026.2` entregue no PR [#17](https://github.com/mrdanreal/escala-posto/pull/17), [ADR-0009](../adr/0009-escala-12x36-hibrida-e-hash-dual.md)); manter disclaimer do laudo e aceite do Marco Legal (`2026.2`). |
| **R-04** | Operação | **Sem ambiente de staging:** deploy da `main` vai direto para produção (`https://escalaposto.com.br/`), sem ensaio prévio de mudanças de schema e PostgreSQL. | 4 | 4 | **16** | Mantenedor | Mitigar | Criar ambiente `staging` no Railway com banco próprio (ver [Releases e Ambientes](RELEASES-E-AMBIENTES.md)). |
| **R-05** | Continuidade | **Perda de dados / DR (mitigado — backup R2 e restore validados ponta a ponta em 15/12/2026):** Railway não oferece backups automáticos. Rotina criptografada a cada 6h (`.github/workflows/backup.yml`) e `Ensaio de Restauração (Backup R2)` (`.github/workflows/backup-verify-restore.yml`) executados **verdes** em 15/12/2026 (PR [#15](https://github.com/mrdanreal/escala-posto/pull/15), PR [#20](https://github.com/mrdanreal/escala-posto/pull/20), [ADR-0008](../adr/0008-backup-criptografado-postgres-cloudflare-r2.md)), validando backup + descriptografia + restauração ponta a ponta com PostgreSQL no Railway (`airy-hope`) e bucket privado `escalaposto` no Cloudflare R2 com jurisdição EU (`<ACCOUNT_ID>.eu.r2.cloudflarestorage.com`). | 1 | 5 | 5 | Mantenedor | Mitigado (monitorar) | Rotina 6h ativa e ciclo completo de restore validado em 15/12/2026 (RPO/RTO = 6h/6h; ver [Runbook](../RUNBOOK.md) §3.1). Manter monitoramento de falhas do workflow agendado e repetir o ensaio trimestral via `backup-verify-restore.yml`. |
| **R-06** | Privacidade | **Incidente LGPD:** CPF, e-mail, IP e possíveis dados de saúde (observações de atestado) expostos ou retidos indefinidamente. | 2 | 5 | 10 | Encarregado LGPD | Mitigar | Inventário e retenção em [LGPD](LGPD.md); orientar a não registrar CID em observações; backups no R2 criptografados antes do envio; `password_hash` removido de `POST /api/login` (PR [#18](https://github.com/mrdanreal/escala-posto/pull/18)); plano de resposta a incidente. |
| **R-07** | Técnico | **Integrações síncronas** (webhook 5s, e-mail 8–10s) dentro de `/publish`, `/retify`, `/signup` e `/forgot-password`: lentidão ou falha do terceiro afeta o usuário e não há reenvio. | 4 | 3 | 12 | Mantenedor | Mitigar | [ADR-0007](../adr/0007-fila-assincrona-para-integracoes.md) (proposto): fila assíncrona com retry e log de entregas. |
| **R-08** | Técnico | **Escalabilidade do PostgreSQL sem pool** (uma conexão por requisição) e rate limit em memória impedindo múltiplas réplicas. | 3 | 3 | 9 | Mantenedor | Aceitar (curto prazo) | Monitorar `max_connections` em produção (PostgreSQL Railway `airy-hope`); revisar ao ultrapassar ~50 organizações ativas. |
| **R-09** | Técnico | **Tradutor SQL dual** (SQLite → PostgreSQL por regex) falha num SQL novo não previsto (novas migrações/queries, como `beta_coupons` e colunas de billing/cortesia em `organizations`), quebrando produção só no PostgreSQL. | 3 | 4 | 12 | Mantenedor | Mitigar | Rodar a suíte também contra PostgreSQL no CI (serviço `postgres`); ver [ADR-0003](../adr/0003-camada-sql-dual-sqlite-postgres.md). |
| **R-10** | Técnico | **Desempenho do CP-SAT** (15s geração / 10s reparo) com várias organizações simultâneas na mesma instância. | 3 | 3 | 9 | Mantenedor | Aceitar + Monitorar | Medir tempo de geração (KPI); pools `5x2` e `12x36` desacoplam-se no solver (ADR-0009); avaliar fila de jobs se p95 > 10s. |
| **R-11** | Segurança | **Vazamento ou perda de segredo** (`APP_SECRET`, `whsec_`, `el_`, credenciais SMTP/Resend, `DATABASE_URL`, `BACKUP_ENCRYPTION_KEY`, credenciais `R2_*`, `ASAAS_API_KEY` e `ASAAS_WEBHOOK_TOKEN`). | 2 | 5 | 10 | Mantenedor | Mitigar | Segredos só em variáveis do Railway / GitHub Actions Secrets; guardar `BACKUP_ENCRYPTION_KEY` em cofre de senhas (perda inviabiliza restore do R2); `password_hash` removido de `POST /api/login` (PR [#18](https://github.com/mrdanreal/escala-posto/pull/18)); webhook Asaas validado via `hmac.compare_digest` (PR [#25](https://github.com/mrdanreal/escala-posto/pull/25)); rotação documentada em [SECURITY](../../SECURITY.md). |
| **R-12** | Negócio | **Cobrança recorrente em produção pendente de ativação de credenciais (código entregue no PR [#25](https://github.com/mrdanreal/escala-posto/pull/25)):** integração **Asaas v3**, webhook → `stations.billing_status` + gate `HTTP 402`, Cortesia Beta com expiração automática e Convites Beta com validade obrigatória já estão na `main` ([ADR-0010](../adr/0010-cobranca-asaas-v3-cortesia-e-convites-beta.md)). Risco residual: deixar produção sem `ASAAS_API_KEY`/`ASAAS_WEBHOOK_TOKEN` configurados ao encerrar o ciclo beta. | 2 | 3 | 6 | PO | Mitigado no código (ativar em prod) | Configurar `ASAAS_API_KEY`, `ASAAS_ENV=production` e `ASAAS_WEBHOOK_TOKEN` no Railway + cadastrar o webhook no painel Asaas antes da abertura de cobrança plena; validar fluxo ponta a ponta em `sandbox` antes de virar para `production`. |
| **R-13** | Fornecedor | **Indisponibilidade do Railway ou Cloudflare** (hospedagem/PostgreSQL no Railway `airy-hope`; DNS de `escalaposto.com.br` e bucket R2 `escalaposto` na Cloudflare) ou mudança de preço/limites. | 2 | 4 | 8 | Mantenedor | Aceitar | Manter deploy reproduzível (`railway.json`, `requirements.txt`) e backups criptografados fora do Railway (R2 EU). |
| **R-14** | Jurídico | **Mudança legislativa abrupta** (nova Portaria/EC/decisão do STF) entre releases. | 3 | 4 | 12 | PO | Mitigar | Monitoramento mensal do DOU; arquitetura *tempus regit actum* e hash dual `v1`/`v2` preservam escalas publicadas. |
| **R-15** | Produto | **Dependência de CDN** (Tailwind, Google Fonts) quebra o visual em redes corporativas restritas de postos. | 2 | 2 | 4 | Mantenedor | Aceitar | Avaliar build local do CSS se houver reclamação de cliente. |
| **R-16** | Operação | **Script destrutivo `popular_teste.py`** executado por engano em produção. | 1 | 5 | 5 | Mantenedor | Mitigar | Avisos no Runbook; considerar trava que impeça execução quando `DATABASE_URL` estiver definida. |
| **R-17** | Jurídico / Produto | **Uso indevido da Escala 12x36 em postos** sem respaldo em CCT/ACT (ex.: vedações do SINPOSPETRO) ou em atividades insalubres/benzeno (Art. 60 CLT / NR-15) sem PGR/PCMSO/LTCAT. | 3 | 4 | 12 | PO | Mitigar + Transferir | Entregue no PR [#17](https://github.com/mrdanreal/escala-posto/pull/17) ([ADR-0009](../adr/0009-escala-12x36-hibrida-e-hash-dual.md)): declaração do instrumento jurídico (Art. 59-A) na geração, alertas explícitos de periculosidade vs. insalubridade no Wizard/Laudo e Marco Legal `2026.2` (re-aceite obrigatório `428`). Submeter à consultoria jurídica quando contratada. |

---

## 2. Riscos Encerrados

| ID | Risco | Encerrado em | Como |
| --- | --- | --- | --- |
| R-00a | Ausência de documentação técnica e Runbook para suporte em produção. | 13/12/2026 | PR [#12](https://github.com/mrdanreal/escala-posto/pull/12). |
| R-02 | Merge na `main` sem validação automática (sem CI e sem proteção de branch). | 13/12/2026 | CI adicionado no PR [#13](https://github.com/mrdanreal/escala-posto/pull/13) e proteção da `main` ativada no GitHub (PR obrigatório + check `testes` verde). Aprovação de 2ª pessoa permanece acompanhada em **R-01**. |

---

## 3. Como Registrar um Novo Risco

1. Use o próximo ID livre (`R-18`, `R-19`, …).
2. Preencha P, I, dono e resposta (**Evitar**, **Mitigar**, **Transferir** ou **Aceitar**).
3. Exposição ≥ 15 deve virar tarefa no tracker do Projeto na mesma semana.
4. Riscos que resultarem em decisão técnica estrutural devem referenciar o ADR correspondente.
