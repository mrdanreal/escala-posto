# Gestão do Projeto

Documentos de gestão, governança e operação do Escala Legal (`https://escalaposto.com.br/` — Landing Page pública em `/`, SPA autenticada em `/app` com condução guiada *"Próximo passo"*, virada condicional de escala externa com `carryover_snapshot`, feriados nacionais pré-marcados e linguagem simples, App da Equipe responsivo em `/equipe`, endpoint público de saúde `GET/HEAD /health`, escalas `5x2`, `12x36`, convivência mista, reforço desejado por turno/dia da semana, posto fechado em feriados/datas específicas, cobrança recorrente via Asaas v3 + Cortesia/Convites Beta e lançamento controlado com limite configurável de organizações e fila de espera real `waitlist_leads`). A documentação técnica fica em [`docs/`](../) e as decisões de arquitetura em [`docs/adr/`](../adr/README.md).

| Documento | Conteúdo |
| --- | --- |
| [`GOVERNANCA.md`](GOVERNANCA.md) | Atores, papéis, matriz RACI, processo de decisão, cadência de ritos e mapa de artefatos. |
| [`RISCOS.md`](RISCOS.md) | Matriz de riscos com probabilidade, impacto, dono e plano de resposta. |
| [`RELEASES-E-AMBIENTES.md`](RELEASES-E-AMBIENTES.md) | Versionamento, ambientes (local, CI, staging, produção), processo de release, smoke test, rollback, RPO/RTO e proteção da `main`. |
| [`SUPORTE-E-SLA.md`](SUPORTE-E-SLA.md) | Canais, severidades P1–P4, metas de atendimento, fluxo de chamados e revisão pós-incidente. |
| [`LGPD.md`](LGPD.md) | Papéis LGPD, inventário de dados pessoais, lacunas, pedidos de titulares e resposta a incidentes de dados. |
| [`KPIS.md`](KPIS.md) | Indicadores de produto, engenharia e operação, com metas propostas e consultas SQL de apoio. |

Documentos de processo na raiz do repositório:
- [`CONTRIBUTING.md`](../../CONTRIBUTING.md) — fluxo de trabalho, Definition of Ready e Definition of Done.
- [`CHANGELOG.md`](../../CHANGELOG.md) — histórico de versões, incluindo atualizações legais.
- [`SECURITY.md`](../../SECURITY.md) — reporte de vulnerabilidades e rotação de segredos.
