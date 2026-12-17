# Suporte, Severidades e SLA

Define como pedidos de clientes e incidentes são recebidos, classificados, atendidos e encerrados. Os prazos abaixo são **metas internas aprovadas pelo PO em 13/12/2026** (valem até que um SLA contratual seja publicado nos planos comerciais).

---

## 1. Canais de Entrada

| Canal | Quem usa | Observação |
| --- | --- | --- |
| **Suporte in-app (`Ajuda / Suporte` no `/app`)** | Clientes autenticados (`admin`, `gerente`, `usuario`) | Botão **Ajuda / Suporte** na sidebar abre modal com categoria (`setup`, `escala`, `cobranca`, `bug`, `duvida`), assunto, descrição, WhatsApp opcional e contexto da tela (`context_view`). Grava em `support_requests` (`POST /api/support/requests`), exibe histórico da organização sem expor notas internas (`GET /api/support/requests/mine`) e dispara e-mail *best-effort* para `app_settings.support_email`. Acompanhado e gerido pelo `superadmin` nas abas **Lançamento** e **Suporte** (incluindo registro manual de atendimentos externos recebidos por WhatsApp ou e-mail). |
| E-mail de suporte (`app_settings.support_email`) | Clientes (`admin`, `gerente`) e leads da fila de espera | Exibido na UI, nas mensagens de conta suspensa e nos avisos da fila de espera (`waitlist_leads`). Domínio próprio `https://escalaposto.com.br/` ativo com HTTPS (Railway) e DNS (Cloudflare). **Canal oficial `suporte@escalaposto.com.br` 100% validado ponta a ponta em produção (17/12/2026):** Cloudflare Email Routing ativo (recebimento), Gmail "Enviar como" configurado (resposta oficial), Resend transacional validado em produção (incluindo "Esqueci minha senha" e notificações *best-effort* da fila de espera) e `app_settings.support_email` atualizado no painel Superadmin (encerrando o canal provisório `criaescalafacil@gmail.com`). |
| WhatsApp prioritário | Clientes do plano Rede/Corporativo | Previsto nos planos comerciais; **a implantar**. |
| Issues do GitHub (templates em `.github/ISSUE_TEMPLATE/`) | Equipe interna | Registro técnico de bugs e melhorias; **nunca** colar dados pessoais de clientes. |
| Monitoramento / logs do Railway | Mantenedor | Fonte de detecção de incidentes (ver §5). |

## 2. Severidades

| Nível | Definição | Exemplos |
| --- | --- | --- |
| **P1 — Crítico** | Serviço indisponível para todos, perda/corrupção de dados, incidente de segurança ou de dados pessoais. | Aplicação fora do ar; banco inacessível; vazamento de segredo; escala publicada alterada sem rastro. |
| **P2 — Alto** | Função essencial indisponível para uma ou mais organizações, sem contorno. | Não é possível gerar/publicar escala; login falha para todos de uma organização; e-mail de reset não chega para ninguém. |
| **P3 — Médio** | Função secundária com defeito, ou essencial com contorno disponível. | Webhook falhando para um posto; exportação CSV com coluna errada; erro em `/equipe` para um frentista. |
| **P4 — Baixo** | Dúvida de uso, ajuste visual, melhoria. | Texto confuso, sugestão de funcionalidade. |

> Qualquer suspeita de **regra trabalhista calculada errado** em escala já publicada é tratada no mínimo como **P2**, pois afeta a responsabilidade legal do cliente.

## 3. Metas de Atendimento (aprovadas pelo PO em 13/12/2026)

| Nível | Primeira resposta | Contorno / mitigação | Correção definitiva | Comunicação ao cliente |
| --- | --- | --- | --- | --- |
| **P1** | 1 hora | 6 horas (alinhado ao RTO) | 2 dias úteis | A cada 2 horas até mitigar |
| **P2** | 4 horas úteis | 1 dia útil | 5 dias úteis | Diária |
| **P3** | 1 dia útil | 5 dias úteis | Próxima release | Ao concluir |
| **P4** | 2 dias úteis | — | Backlog priorizado pelo PO | Ao concluir |

Horário de suporte padrão aprovado: dias úteis, 08h–18h (horário de Brasília). P1 é atendido fora desse horário em regime de melhor esforço enquanto não houver escala de plantão.

## 4. Fluxo de Atendimento

1. **Registrar:** abrir tarefa no tracker (ou issue técnica sem dados pessoais) com organização, posto, horário (Brasília), mensagem de erro e passos.
2. **Classificar:** definir P1–P4 com a tabela do §2.
3. **Diagnosticar:** seguir os playbooks do [Runbook](../RUNBOOK.md) §5.
4. **Mitigar e comunicar:** aplicar contorno e avisar o cliente no prazo do §3.
5. **Corrigir:** PR com teste de regressão cobrindo o defeito (ver [CONTRIBUTING](../../CONTRIBUTING.md)).
6. **Encerrar:** confirmar com o cliente; para P1/P2, fazer **revisão pós-incidente** (§6).

## 5. Detecção Proativa

| Item | Situação | Proposta / Controle |
| --- | --- | --- |
| Endpoint de saúde que valide o banco | **Entregue na `main` (PR [#39](https://github.com/mrdanreal/escala-posto/pull/39))** | `GET /health` e `HEAD /health` executando `SELECT 1` via `database.check_db_connection()` (SQLite e PostgreSQL), sem autenticação nem rate limit e com `Cache-Control: no-store`, retornando `200` (`{"status": "ok", "database": "ok"}`) ou `503` (`{"status": "error", "database": "unavailable"}`) sem expor credenciais/DSN/stack traces. |
| Monitor de disponibilidade externo | Na fila operacional de go-live | Apontar monitor HTTP (ex.: UptimeRobot, Better Stack, Healthchecks) a cada 1–5 min para `GET/HEAD https://escalaposto.com.br/health` (e opcionalmente `/` e `/app`) com alerta por e-mail/WhatsApp. |
| Alerta de erros 5xx e falhas de billing/webhook Asaas | Não existe | Rastreamento de exceções (ex.: Sentry) ou alerta sobre logs do Railway (incluindo `401`/`403` ou erros de sincronização em `POST /api/billing/asaas/webhook`). |
| Registro de entregas de webhook/e-mail | Não persistido | Tabela de entregas com status e reenvio (ver ADR-0007). |

## 6. Revisão Pós-Incidente (P1/P2)

Registrar em até 5 dias úteis, sem buscar culpados:
- Linha do tempo (detecção, mitigação, resolução — horário de Brasília).
- Impacto (organizações, usuários, dados, duração).
- Causa raiz e fatores contribuintes.
- Ações corretivas com dono e prazo (viram tarefas no tracker).
- Atualizações necessárias no Runbook, nos testes e na [Matriz de Riscos](RISCOS.md).
