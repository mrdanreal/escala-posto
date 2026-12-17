# Indicadores (KPIs) e Metas

Indicadores para acompanhar o sucesso do produto, a saúde da engenharia e a operação. Revisão mensal (ver [Governança](GOVERNANCA.md) §4). As **metas são propostas iniciais** e devem ser confirmadas pelo PO após o primeiro mês de medição.

---

## 1. Produto e Negócio

| KPI | Definição | Meta proposta | Fonte |
| --- | --- | --- | --- |
| **Cadastros (signups)** | Organizações clientes criadas no mês (acompanhar origem via Landing Page `/` entregue no PR [#23](https://github.com/mrdanreal/escala-posto/pull/23), Convites Beta `?convite=CODIGO` do PR [#25](https://github.com/mrdanreal/escala-posto/pull/25) — com bypass do teto —, campanha Google Ads isolada de `escalaposto.com.br` e ocupação do lote de soft-launch `signup_org_count` / `signup_org_limit` entregue no PR [#34](https://github.com/mrdanreal/escala-posto/pull/34)) | Linha de base no 1º mês (e ocupação controlada por lote no soft-launch) | `organizations.created_at`, `organizations.beta_coupon_code`, `app_settings.signup_org_limit` |
| **Ativação** | % de organizações novas que publicaram ≥ 1 escala em até 7 dias (acompanhável ao vivo na aba **Lançamento** do Painel Superadmin via `GET /api/superadmin/launch-overview` e funil de 6 etapas `sem_turnos` → `equipe_conectada`; desde o PR [#27](https://github.com/mrdanreal/escala-posto/pull/27) o posto nasce com 0 turnos e 0 frentistas; desde o PR [#32](https://github.com/mrdanreal/escala-posto/pull/32) rascunho não conclui mais o checklist *Configuração Inicial do Posto*; desde o PR [#36](https://github.com/mrdanreal/escala-posto/pull/36) o Caminho B facilita a virada externa) | ≥ 50% | Aba **Lançamento** (`GET /api/superadmin/launch-overview`) / `organizations` + `shifts` + `employees` + `schedules.published_at` |
| **Conversão trial / beta → pago** | % de organizações cujo trial ou **Cortesia Beta** terminou e que migraram para assinatura paga ativa via **Asaas v3** (`billing_provider = 'asaas'`, `stations.billing_status = 'active'`, PR [#25](https://github.com/mrdanreal/escala-posto/pull/25)) | ≥ 15% | `organizations.status`, `trial_ends_at`, `complimentary_until`, `stations.billing_status` |
| **Churn mensal** | % de organizações pagantes que foram para `past_due`/`suspended` ou cancelaram | ≤ 3% | `organizations.status` |
| **Postos por organização** | Média de postos nas organizações ativas | Acompanhar (upsell Rede) | `stations` |
| **Ciência da equipe** | % de avisos com `acknowledged_at` em até 48h (apoiado pela abertura automática do modal de envio de links ao publicar e pelas correções mobile `16px`/`>= 44px`/`min-h-dvh` em `/equipe` no PR [#32](https://github.com/mrdanreal/escala-posto/pull/32)) | ≥ 80% | `crew_notifications` |
| **Uso de cupons / Convites Beta** | Resgates por campanha promocional e por convite beta (com validade obrigatória) | Acompanhar | `promo_campaigns.uses_count`, `beta_coupons.used_count` |
| **Fila de espera (demanda reprimida)** | Leads únicos capturados em `waitlist_leads` quando `signup_org_limit` é atingido e taxa de progressão (`pending` → `contacted` → `invited`, PR [#41](https://github.com/mrdanreal/escala-posto/pull/41)) | Acompanhar (sinal para ampliar lote ou abrir próxima onda) | `waitlist_leads.status`, `waitlist_leads.created_at` |
| **Demanda de suporte (in-app e externo)** | Chamados abertos pelos clientes via **Ajuda / Suporte** (`POST /api/support/requests`) + atendimentos externos registrados pelo Superadmin (`support_requests`), acompanhados nas abas **Lançamento** e **Suporte** (abertos, resolvidos e volume 7d/30d) | Acompanhar por categoria (`setup`, `escala`, `cobranca`, `bug`, `duvida`) | `support_requests.status`, `support_requests.category`, `support_requests.created_at`, `support_requests.resolved_at` |
| **Satisfação e intenção no Beta (Feedback Beta)** | Nota média (`1–5`), intenção de assinatura (`sim` / `talvez` / `nao`) e cobertura de organizações respondentes coletados in-app (`POST /api/beta-feedback`, pós-1ª publicação, contagem regressiva, fim do teste/cortesia ou deep-link `/app#feedback` enviado por e-mail) | Nota média ≥ 4,2/5 e taxa de resposta ≥ 40% das contas ativadas | `beta_feedback.rating`, `beta_feedback.would_subscribe`, `organizations.feedback_email_sent_at`, `GET /api/superadmin/launch-overview` |

## 2. Qualidade e Engenharia

| KPI | Definição | Meta proposta | Fonte |
| --- | --- | --- | --- |
| **CI verde na `main`** | % de execuções do CI bem-sucedidas na `main` | ≥ 95% | GitHub Actions |
| **Frequência de deploy** | Releases em produção por mês | ≥ 2 | GitHub Releases / Railway |
| **Taxa de falha de mudança** | % de releases que exigiram *revert* ou hotfix | ≤ 15% | CHANGELOG + PRs de correção |
| **Tempo de restauração (MTTR)** | Tempo médio para mitigar P1/P2 | ≤ 6h (alinhado ao RTO) | Revisões pós-incidente |
| **Cobertura de regras CLT por teste** | % das regras do laudo com teste de violação dedicado (10 regras `5x2` + 3 regras `12x36` entregues no PR [#17](https://github.com/mrdanreal/escala-posto/pull/17), [ADR-0009](../adr/0009-escala-12x36-hibrida-e-hash-dual.md); suíte atual de **152 testes** em **16 arquivos** cobrindo solver/soft constraints, trava `HTTP 402` de vencimento de trial/cortesia + Landing Page dinâmica + coleta de Feedback Beta (`tests/test_beta_trial_lock_and_feedback.py`), Painel de Lançamento + suporte in-app (`tests/test_launch_dashboard_and_support.py`), fronteira CLT 5x2/12x36 + semana ISO parcial + `carryover_snapshot` + virada externa Caminho B (PR [#36](https://github.com/mrdanreal/escala-posto/pull/36)), isenção `superadmin` vs. `HTTP 402` (PR [#38](https://github.com/mrdanreal/escala-posto/pull/38)), `GET/HEAD /health` + trava `DATABASE_URL` em `popular_teste.py` (PR [#39](https://github.com/mrdanreal/escala-posto/pull/39)), fila de espera real `waitlist_leads` (PR [#41](https://github.com/mrdanreal/escala-posto/pull/41)), posto fechado (`CLOSED_DAY_WORK`), reparo, onboarding de posto zerado, condução UX (PR [#32](https://github.com/mrdanreal/escala-posto/pull/32)), soft-launch (PR [#34](https://github.com/mrdanreal/escala-posto/pull/34)), CTAs da SPA, Landing/roteamento `/app`, cobrança Asaas/Beta e `payment_pending`) | 100% | `tests/test_solver.py` + suíte `tests/` |

## 3. Operação

| KPI | Definição | Meta proposta | Fonte |
| --- | --- | --- | --- |
| **Disponibilidade** | % do tempo com `GET/HEAD https://escalaposto.com.br/health` (validando `SELECT 1` no banco, PR [#39](https://github.com/mrdanreal/escala-posto/pull/39)), `GET https://escalaposto.com.br/` e `GET https://escalaposto.com.br/app` respondendo `200` | ≥ 99,5% mensal | Monitor externo apontando para `GET/HEAD /health` (endpoint pronto na `main`; ativação na fila de go-live) |
| **Tempo de geração de escala (p95)** | Duração de `POST /generate` | ≤ 10s | Logs/métricas (a implantar) |
| **Entregas de webhook bem-sucedidas** | % de `webhook_result.sent = true` | ≥ 98% | Registro de entregas (a implantar, ADR-0007) |
| **Backups testados** | Testes de restauração com sucesso no trimestre via `.github/workflows/backup-verify-restore.yml` (PR [#15](https://github.com/mrdanreal/escala-posto/pull/15), PR [#20](https://github.com/mrdanreal/escala-posto/pull/20); rotina 6h ativa e 1º ensaio ponta a ponta validado **verde** em 15/12/2026 no bucket `escalaposto` / R2 EU) | 1 por trimestre | GitHub Actions / evidência na tarefa |
| **Atendimento no prazo** | % de chamados com primeira resposta dentro do SLA | ≥ 90% | Aba **Suporte** (`support_requests`) / e-mail / tracker |

## 4. Consultas de Apoio (executar no banco de produção, somente leitura)

```sql
-- Organizações criadas por mês
SELECT substr(created_at, 1, 7) AS mes, COUNT(*) AS organizacoes
FROM organizations GROUP BY 1 ORDER BY 1;

-- Ativação: organizações com ao menos 1 escala publicada
SELECT o.id, o.name, o.status, MIN(sc.published_at) AS primeira_publicacao
FROM organizations o
JOIN stations s ON s.organization_id = o.id
LEFT JOIN schedules sc ON sc.station_id = s.id AND sc.status = 'published'
GROUP BY o.id, o.name, o.status;

-- Distribuição de status das organizações (conversão / churn)
SELECT status, COUNT(*) FROM organizations GROUP BY status;

-- Ciência da equipe
SELECT COUNT(*) AS avisos,
       SUM(CASE WHEN acknowledged_at IS NOT NULL THEN 1 ELSE 0 END) AS com_ciencia
FROM crew_notifications;

-- Cortesia Beta e assinaturas Asaas (agregado)
SELECT billing_provider, complimentary_active, status, COUNT(*) AS organizacoes
FROM organizations
GROUP BY billing_provider, complimentary_active, status;

-- Resgates de Convites Beta
SELECT code, plan, used_count, max_uses, valid_until, complimentary_days, active
FROM beta_coupons
ORDER BY created_at DESC;

-- Ocupação do lote de soft-launch (organizações clientes, excluindo conta técnica superadmin)
SELECT COUNT(*) AS orgs_clientes
FROM organizations o
WHERE NOT EXISTS (
  SELECT 1 FROM users u WHERE u.organization_id = o.id AND u.role = 'superadmin'
);

-- Fila de espera por status (agregado, sem exportar dados pessoais)
SELECT status, COUNT(*) AS leads
FROM waitlist_leads
GROUP BY status
ORDER BY status;
```

> As consultas funcionam em SQLite e PostgreSQL (datas são texto ISO-8601). Exporte apenas números agregados; não copie dados pessoais para planilhas.
