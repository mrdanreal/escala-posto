# Indicadores (KPIs) e Metas

Indicadores para acompanhar o sucesso do produto, a saúde da engenharia e a operação. Revisão mensal (ver [Governança](GOVERNANCA.md) §4). As **metas são propostas iniciais** e devem ser confirmadas pelo PO após o primeiro mês de medição.

---

## 1. Produto e Negócio

| KPI | Definição | Meta proposta | Fonte |
| --- | --- | --- | --- |
| **Cadastros (signups)** | Organizações criadas no mês (acompanhar origem pós-Landing Page `/` na Fase 3 e campanha Google Ads isolada de `escalaposto.com.br`) | Linha de base no 1º mês | `organizations.created_at` |
| **Ativação** | % de organizações novas que publicaram ≥ 1 escala em até 7 dias | ≥ 50% | `organizations` + `schedules.published_at` |
| **Conversão trial → pago** | % de organizações cujo trial terminou e que estão `active` (automatizado via gateway Asaas/Stripe + `billing_status` na Fase 3) | ≥ 15% | `organizations.status`, `trial_ends_at`, `stations.billing_status` |
| **Churn mensal** | % de organizações pagantes que foram para `past_due`/`suspended` ou cancelaram | ≤ 3% | `organizations.status` |
| **Postos por organização** | Média de postos nas organizações ativas | Acompanhar (upsell Rede) | `stations` |
| **Ciência da equipe** | % de avisos com `acknowledged_at` em até 48h | ≥ 80% | `crew_notifications` |
| **Uso de cupons** | Resgates por campanha | Acompanhar | `promo_campaigns.uses_count` |

## 2. Qualidade e Engenharia

| KPI | Definição | Meta proposta | Fonte |
| --- | --- | --- | --- |
| **CI verde na `main`** | % de execuções do CI bem-sucedidas na `main` | ≥ 95% | GitHub Actions |
| **Frequência de deploy** | Releases em produção por mês | ≥ 2 | GitHub Releases / Railway |
| **Taxa de falha de mudança** | % de releases que exigiram *revert* ou hotfix | ≤ 15% | CHANGELOG + PRs de correção |
| **Tempo de restauração (MTTR)** | Tempo médio para mitigar P1/P2 | ≤ 6h (alinhado ao RTO) | Revisões pós-incidente |
| **Cobertura de regras CLT por teste** | % das regras do laudo com teste de violação dedicado (10 regras `5x2` + 3 regras `12x36` entregues no PR [#17](https://github.com/mrdanreal/escala-posto/pull/17), [ADR-0009](../adr/0009-escala-12x36-hibrida-e-hash-dual.md); suíte atual de 71 testes) | 100% | `tests/test_solver.py` |

## 3. Operação

| KPI | Definição | Meta proposta | Fonte |
| --- | --- | --- | --- |
| **Disponibilidade** | % do tempo com `GET https://escalaposto.com.br/` respondendo `200` | ≥ 99,5% mensal | Monitor externo (a implantar) |
| **Tempo de geração de escala (p95)** | Duração de `POST /generate` | ≤ 10s | Logs/métricas (a implantar) |
| **Entregas de webhook bem-sucedidas** | % de `webhook_result.sent = true` | ≥ 98% | Registro de entregas (a implantar, ADR-0007) |
| **Backups testados** | Testes de restauração com sucesso no trimestre via `.github/workflows/backup-verify-restore.yml` (PR [#15](https://github.com/mrdanreal/escala-posto/pull/15), PR [#20](https://github.com/mrdanreal/escala-posto/pull/20); rotina 6h ativa e 1º ensaio ponta a ponta validado **verde** em 15/12/2026 no bucket `escalaposto` / R2 EU) | 1 por trimestre | GitHub Actions / evidência na tarefa |
| **Atendimento no prazo** | % de chamados com primeira resposta dentro do SLA | ≥ 90% | Tracker / suporte |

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
```

> As consultas funcionam em SQLite e PostgreSQL (datas são texto ISO-8601). Exporte apenas números agregados; não copie dados pessoais para planilhas.
