# Matriz de Riscos

Escala de **Probabilidade (P)** e **Impacto (I)** de 1 (muito baixo) a 5 (muito alto). **Exposição = P × I**: 1–6 baixa · 8–12 média · 15–25 **alta**.
Revisão quinzenal (ver [Governança](GOVERNANCA.md) §4). Ao fechar um risco, mantenha a linha com status "Encerrado" e a data.

**Última revisão:** 13/12/2026 (após PR [#13](https://github.com/mrdanreal/escala-posto/pull/13), ativação da proteção da `main` e confirmação de ausência de backups no Railway).

---

## 1. Riscos Ativos

| ID | Categoria | Risco | P | I | Exp. | Dono | Resposta | Ação / Gatilho de acompanhamento |
| --- | --- | --- | :---: | :---: | :---: | --- | --- | --- |
| **R-01** | Pessoas | **Bus factor = 1:** PO, Mantenedor, Revisor e Suporte acumulados numa só pessoa. Ausência trava releases, incidentes e decisões. | 4 | 5 | **20** | PO | Mitigar | Papéis mantidos com MrDan por enquanto; **revisão agendada para ~1 mês após entrada em produção** (2º revisor, suporte N1, jurídico, LGPD). Ao designar 2º revisor, ativar 1 aprovação na `main`. |
| **R-03** | Jurídico | **Interpretação legal incorreta** (CLT, EC 141, Portarias, TST) gera escala "conforme" que não é, expondo cliente a autuação/processo. | 3 | 5 | **15** | PO | Mitigar + Transferir | Contratar consultoria jurídica; parecer antes de alterar `LEGAL_RULESET_VERSION`; manter disclaimer do laudo e aceite do Marco Legal. |
| **R-04** | Operação | **Sem ambiente de staging:** deploy da `main` vai direto para produção (mudanças de schema e PostgreSQL não são ensaiadas). | 4 | 4 | **16** | Mantenedor | Mitigar | Criar ambiente `staging` no Railway com banco próprio (ver [Releases e Ambientes](RELEASES-E-AMBIENTES.md)). |
| **R-05** | Continuidade | **Perda de dados — Railway sem backups automáticos** (confirmado em 13/12/2026); rotina R2 6h implementada, mas ainda pendente ativação dos secrets e 1º ensaio. | 3 | 5 | **15** | Mantenedor | Mitigar | **Antes de produção plena:** criar bucket privado no Cloudflare R2, cadastrar os 6 secrets no GitHub (ver [Runbook](../RUNBOOK.md) §3.1), rodar 1º backup e validar com `.github/workflows/backup-verify-restore.yml`. |
| **R-06** | Privacidade | **Incidente LGPD:** CPF, e-mail, IP e possíveis dados de saúde (observações de atestado) expostos ou retidos indefinidamente. | 2 | 5 | 10 | Encarregado LGPD | Mitigar | Inventário e retenção em [LGPD](LGPD.md); orientar a não registrar CID em observações; plano de resposta a incidente. |
| **R-07** | Técnico | **Integrações síncronas** (webhook 5s, e-mail 8–10s) dentro de `/publish`, `/retify`, `/signup` e `/forgot-password`: lentidão ou falha do terceiro afeta o usuário e não há reenvio. | 4 | 3 | 12 | Mantenedor | Mitigar | ADR-0007 (proposto): fila assíncrona com retry e log de entregas. |
| **R-08** | Técnico | **Escalabilidade do PostgreSQL sem pool** (uma conexão por requisição) e rate limit em memória impedindo múltiplas réplicas. | 3 | 3 | 9 | Mantenedor | Aceitar (curto prazo) | Monitorar `max_connections`; revisar ao ultrapassar ~50 organizações ativas. |
| **R-09** | Técnico | **Tradutor SQL dual** (SQLite → PostgreSQL por regex) falha num SQL novo não previsto, quebrando produção só no PostgreSQL. | 3 | 4 | 12 | Mantenedor | Mitigar | Rodar a suíte também contra PostgreSQL no CI (serviço `postgres`) antes de migrar produção; ver ADR-0003. |
| **R-10** | Técnico | **Desempenho do CP-SAT** (15s geração / 10s reparo) com várias organizações simultâneas na mesma instância. | 3 | 3 | 9 | Mantenedor | Aceitar + Monitorar | Medir tempo de geração (KPI); avaliar fila de jobs se p95 > 10s. |
| **R-11** | Segurança | **Vazamento de segredo** (`APP_SECRET`, `whsec_`, `el_`, credenciais SMTP/Resend, `DATABASE_URL`). | 2 | 5 | 10 | Mantenedor | Mitigar | Segredos só em variáveis do Railway; rotação documentada em [SECURITY](../../SECURITY.md); nunca em commits. |
| **R-12** | Negócio | **Gateway de pagamento não implementado:** `billing_status` é alterado manualmente; risco de receita não cobrada ou cliente bloqueado indevidamente. | 4 | 3 | 12 | PO | Mitigar | Fase 3: decidir Asaas vs. Stripe via ADR e automatizar `billing_status` por webhook do gateway. |
| **R-13** | Fornecedor | **Indisponibilidade do Railway** ou mudança de preço/limites do plano. | 2 | 4 | 8 | Mantenedor | Aceitar | Manter deploy reproduzível (`railway.json`, `requirements.txt`) e backups fora do Railway. |
| **R-14** | Jurídico | **Mudança legislativa abrupta** (nova Portaria/EC/decisão do STF) entre releases. | 3 | 4 | 12 | PO | Mitigar | Monitoramento mensal do DOU; arquitetura *tempus regit actum* já preserva escalas publicadas. |
| **R-15** | Produto | **Dependência de CDN** (Tailwind, Google Fonts) quebra o visual em redes corporativas restritas de postos. | 2 | 2 | 4 | Mantenedor | Aceitar | Avaliar build local do CSS se houver reclamação de cliente. |
| **R-16** | Operação | **Script destrutivo `popular_teste.py`** executado por engano em produção. | 1 | 5 | 5 | Mantenedor | Mitigar | Avisos no Runbook; considerar trava que impeça execução quando `DATABASE_URL` estiver definida. |

---

## 2. Riscos Encerrados

| ID | Risco | Encerrado em | Como |
| --- | --- | --- | --- |
| R-00a | Ausência de documentação técnica e Runbook para suporte em produção. | 13/12/2026 | PR [#12](https://github.com/mrdanreal/escala-posto/pull/12). |
| R-02 | Merge na `main` sem validação automática (sem CI e sem proteção de branch). | 13/12/2026 | CI adicionado no PR [#13](https://github.com/mrdanreal/escala-posto/pull/13) e proteção da `main` ativada no GitHub (PR obrigatório + check `testes` verde). Aprovação de 2ª pessoa permanece acompanhada em **R-01**. |

---

## 3. Como Registrar um Novo Risco

1. Use o próximo ID livre (`R-17`, `R-18`, …).
2. Preencha P, I, dono e resposta (**Evitar**, **Mitigar**, **Transferir** ou **Aceitar**).
3. Exposição ≥ 15 deve virar tarefa no tracker do Projeto na mesma semana.
4. Riscos que resultarem em decisão técnica estrutural devem referenciar o ADR correspondente.
