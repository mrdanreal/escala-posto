# Privacidade e LGPD: Inventário de Dados, Retenção e Direitos dos Titulares

> Documento técnico de apoio. Não substitui parecer jurídico. A política de privacidade pública e as bases legais finais devem ser validadas pelo Jurídico e pelo Encarregado (ver [Governança](GOVERNANCA.md)).

---

## 1. Papéis no Tratamento

| Papel LGPD | Quem | Justificativa |
| --- | --- | --- |
| **Controlador** dos dados dos frentistas | O **empregador** (organização cliente) | Decide cadastrar a equipe e para quê (escala, folha, ponto). |
| **Operador** dos dados dos frentistas | Escala Legal (plataforma) | Trata os dados por conta e conforme instruções do cliente. |
| **Controlador** dos dados de conta e fila de espera | Escala Legal | Usuários do painel (`admin`, `gerente`, `usuario`), aceites legais, logs de acesso e leads cadastrados voluntariamente na fila de espera (`waitlist_leads`). |

## 2. Inventário de Dados Pessoais

| Dado | Titular | Onde fica | Finalidade | Base legal provável (a validar) |
| --- | --- | --- | --- | --- |
| Nome, gênero, turno, matrícula | Frentista | `employees`; cópias em `schedules.result_json`, `schedule_versions.result_json`, `crew_requests.employee_name` | Montar escala conforme CLT (gênero define rodízio de domingos 1x1/2x1) | Cumprimento de obrigação legal / execução de contrato de trabalho (pelo controlador) |
| **CPF** (opcional) | Frentista | `employees.cpf`; `employee_summary` dentro de escalas publicadas; exportações CSV/JSON/API Pull (completo) | Chave de integração com folha/eSocial/REP-P | Cumprimento de obrigação legal |
| Férias, atestados, folgas e **observações** | Frentista | `employees.absences_json`, `crew_requests.note` | Bloquear dias e abater jornada | Obrigação legal; **atestado pode configurar dado de saúde (dado sensível)** |
| Escala, ciência de avisos, último acesso ao app | Frentista | `crew_notifications`, `crew_access.last_seen_at` | Comprovar comunicação da escala | Obrigação legal / legítimo interesse |
| Usuário, e-mail, hash de senha | Usuário do painel | `users` | Autenticação e recuperação de senha | Execução de contrato |
| IP e User-Agent | Usuário do painel | `legal_acceptances`, `password_reset_tokens.request_ip` | Prova do aceite dos Termos e segurança | Legítimo interesse / exercício regular de direitos |
| Nome da organização, plano, cobrança e CPF/CNPJ de faturamento | Cliente (PJ, com dados de contato PF) | `organizations` (`billing_customer_id`, `billing_subscription_id`, `complimentary_*`, `beta_coupon_code`); enviado ao **Asaas** na assinatura | Gestão comercial do SaaS, Cortesia Beta e cobrança recorrente | Execução de contrato |
| **Nome, nome do posto/rede, e-mail, WhatsApp (opcional) e notas internas** | Interessado / potencial cliente (lead) | `waitlist_leads` (`POST /api/public/waitlist`, PR [#41](https://github.com/mrdanreal/escala-posto/pull/41)) | Registrar interesse quando o lote público (`signup_org_limit`) estiver preenchido e contatar/enviar convite beta quando abrir vaga | Procedimentos preliminares relacionados a contrato a pedido do titular / consentimento (a validar) |

## 3. Controles Já Implementados

- CPF validado (mod11), **mascarado** no mural e no App da Equipe (`•••.XXX.XXX-••`).
- Senhas com PBKDF2-HMAC-SHA256; resposta JSON de `POST /api/login` sanitizada por allowlist estrita sem expor `password_hash` (PR [#18](https://github.com/mrdanreal/escala-posto/pull/18)); tokens de `/equipe` e de reset de senha guardados apenas como hash SHA-256.
- Isolamento multi-tenant por `organization_id` em todas as rotas operacionais.
- Segredos de integração exibidos mascarados; valores em claro só no momento da geração; webhook de cobrança Asaas (`POST /api/billing/asaas/webhook`) protegido por validação `hmac.compare_digest` do header `asaas-access-token` contra `ASAAS_WEBHOOK_TOKEN` (`401`/`403` se ausente ou inválido, PR [#25](https://github.com/mrdanreal/escala-posto/pull/25)).
- Resposta genérica no "esqueci minha senha" (evita enumeração de contas).
- Aceite versionado e auditável dos Termos/Marco Legal com data, IP e navegador (`2026.2` vigente desde o PR [#17](https://github.com/mrdanreal/escala-posto/pull/17), com re-aceite obrigatório `HTTP 428`).
- Fila de espera (`waitlist_leads`, PR [#41](https://github.com/mrdanreal/escala-posto/pull/41)) protegida por rate limit por IP (`MAX_WAITLIST_PER_IP`), idempotência case-insensitive por `email` enquanto `pending` (evitando duplicação de registros), acesso administrativo restrito exclusivamente ao perfil `superadmin`, confirmação transparente enviada ao e-mail do interessado via `suporte@escalaposto.com.br` e exclusão direta por registro (`DELETE /api/superadmin/waitlist/{lead_id}`).
- Backups do PostgreSQL fora do Railway criptografados na origem (AES-256-CBC + HMAC-SHA256) antes do envio ao bucket privado Cloudflare R2, sem uso de artifacts públicos no GitHub Actions — ativos e validados ponta a ponta em produção desde 15/12/2026 com PostgreSQL no Railway (`airy-hope`) e bucket `escalaposto` em jurisdição EU (`<ACCOUNT_ID>.eu.r2.cloudflarestorage.com`) (PR [#15](https://github.com/mrdanreal/escala-posto/pull/15), PR [#20](https://github.com/mrdanreal/escala-posto/pull/20)).

## 4. Lacunas e Ações

| # | Lacuna | Ação proposta | Prioridade |
| --- | --- | --- | --- |
| L-1 | **Observações livres de atestado** podem conter CID ou diagnóstico (dado sensível). | Texto de orientação no campo ("não informe CID/diagnóstico") e revisão jurídica da necessidade do campo. | Alta |
| L-2 | **Sem política de retenção**: dados de frentistas desligados, tokens de reset usados, `last_seen_at`, IPs e leads arquivados/antigos em `waitlist_leads` ficam para sempre. | Definir prazos com o Jurídico (ex.: escalas e laudos pelo prazo prescricional trabalhista; tokens expirados e leads antigos/arquivados de `waitlist_leads` expurgados periodicamente). | Alta |
| L-3 | **Conflito entre imutabilidade e exclusão**: escalas publicadas guardam nome e CPF dentro do snapshot assinado (SHA-256). | Documentar que a retenção se apoia em obrigação legal/defesa em processo; para pedidos de eliminação após o prazo, anonimizar mantendo o hash histórico registrado à parte (requer ADR). | Média |
| L-4 | **Sem fluxo para pedidos de titulares** (acesso, correção, eliminação, portabilidade). | Canal publicado + procedimento no §5; como operador, encaminhar pedidos de frentistas ao empregador (controlador). | Alta |
| L-5 | **Sem plano de resposta a incidente de dados**. | Seguir §6; incidentes de dados são sempre **P1** em [Suporte e SLA](SUPORTE-E-SLA.md). | Alta |
| L-6 | **Contrato de operador (DPA)** com clientes e com sub-operadores (Railway, Cloudflare DNS/R2, provedor de e-mail e **Asaas**, integrado no PR [#25](https://github.com/mrdanreal/escala-posto/pull/25)) não formalizado. | Incluir cláusulas de tratamento nos Termos e listar sub-operadores. | Média |
| L-7 | Exclusão de organização não existe na API (apenas suspensão). | Definir procedimento de encerramento de conta com exportação e eliminação/anonimização após prazo. | Média |
| L-8 | *(Backlog pós-beta)* Futuro **cadastro de WhatsApp do frentista** para envio do link `/equipe` introduzirá novo dado pessoal de contato em `employees`. | Definir finalidade restrita à comunicação da escala, mascaramento/opt-out quando aplicável e incluir no inventário (§2) no PR que implementar o recurso. | Média (pré-implementação) |

## 5. Atendimento a Pedidos de Titulares

1. Receber pelo canal publicado e registrar a data (prazo de referência: resposta simplificada imediata; completa em até 15 dias, conforme Art. 19 da LGPD).
2. Confirmar a identidade do solicitante.
3. Se o titular for **frentista**, encaminhar ao **empregador** (controlador) e apoiá-lo tecnicamente.
4. Se for **usuário do painel** ou **lead da fila de espera (`waitlist_leads`)**, executar diretamente: exportar dados, corrigir ou excluir/anonimizar conforme a base legal (para leads da fila de espera, há exclusão direta via `DELETE /api/superadmin/waitlist/{lead_id}`).
5. Registrar a resposta e o que foi feito.

## 6. Resposta a Incidente de Dados

1. Conter (revogar tokens, rotacionar segredos, bloquear acesso) — ver [SECURITY](../../SECURITY.md).
2. Avaliar escopo: quais organizações, titulares e dados.
3. Encarregado + Jurídico avaliam a necessidade de comunicar a ANPD e os titulares (Art. 48 da LGPD e regulamentação da ANPD sobre prazos).
4. Comunicar os clientes controladores afetados.
5. Revisão pós-incidente e atualização da [Matriz de Riscos](RISCOS.md) (R-06).
