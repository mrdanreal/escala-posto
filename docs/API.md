# Referência da API REST e Integrações (`main.py`)

O servidor FastAPI expõe **69 rotas HTTP** (2 páginas HTML + 67 endpoints `/api/*`). A especificação OpenAPI interativa fica disponível em `/docs` (Swagger UI) e `/redoc`.

---

## 1. Convenções Gerais e Códigos de Erro

- **Autenticação Painel:** cookie `escala_session` (definido em `POST /api/login` ou `POST /api/signup`).
- **Autenticação App da Equipe:** header `X-Crew-Token: <token>`.
- **Autenticação API Pull Externa:** header `Authorization: Bearer <el_token>`.
- **Formato de erro:** `{"detail": "mensagem legível em português"}` (ou lista Pydantic em `422`).

| HTTP | Significado recorrente na API |
| --- | --- |
| `400` | Regra de negócio/CLT violada (férias < 5 dias ou 2 dias pré-feriado, CPF mod11 inválido, CPF/matrícula duplicado, escala inviável, publicação com `error_count > 0`, limite `max_stations` da organização atingido, token de reset expirado/inválido, motivo de retificação < 5 chars). |
| `401` | Cookie ausente/expirado, credenciais inválidas, `X-Crew-Token` inválido/revogado ou `Bearer` API Token inválido. |
| `402` | Gate comercial: (1) trava de vencimento/inadimplência — trial expirado (`status == 'trial'` com `trial_expired == True`), cortesia vencida (`complimentary_expired == True` / `billing_mode == 'complimentary_expired'`) ou assinatura pendente/cancelada (`status == 'past_due'` sem cortesia ativa) — bloqueando criação de postos (`POST /api/stations`), alteração de cadastro/equipe (`PUT /api/stations/{id}/config`), ausências (`POST`/`DELETE /api/stations/{id}/absences`), decisão de solicitações (`POST /api/crew-requests/{id}/decision`), geração/renovação de links `/equipe` (`POST /api/stations/{id}/crew/{emp}/link`), exclusão de escalas (`DELETE /api/schedules/{id}`), geração, edição manual, publicação, reabertura, reparo/retificação e exportações JSON/CSV/REP-P (nunca bloqueia `superadmin`, leitura/histórico `GET`, `/api/billing/*`, `/api/support/*`, `/api/beta-feedback/*` ou visualização `/equipe`); (2) limites durante o `trial` ativo: geração limitada a `num_days <= 35`, `start_date <= trial_ends_at + 7 dias`, no máximo 1 escala futura salva por posto, e bloqueio das exportações Folha/REP-P/JSON (mantendo prévia/mural e App da Equipe `/equipe` liberados); (3) integrações pagas (webhook, API Pull, rotação de segredos/tokens, `auto_send`) que exigem `stations.billing_status == 'active'`; (4) limites comerciais do plano (`max_stations` efetivo — incluindo postos excedentes e `billing_pending_plan`, `max_employees_per_station`, `max_shifts_per_station` e `max_distinct_employees_30d` persistido em `station_employee_usage` sobrevivendo a `DELETE` e `save_to_history=false` — `superadmin` isento). |
| `403` | RBAC, recurso de outra `organization_id`, organização com `status == 'suspended'`, cadastro público desabilitado, escrita por `usuario`, conta com `email_verified == false` tentando gerar/publicar/retificar escalas antes da confirmação via `/api/verify-email`, ou **troca de senha obrigatória pendente** (`must_change_password == true`, header `X-Password-Change-Required: 1`; só `GET /api/me`, `POST /api/change-password` e `POST /api/logout` ficam liberadas, inclusive para `superadmin`). |
| `404` | Organização, posto, escala, frentista, campanha, solicitação, notificação ou competência `YYYY-MM` não encontrada. |
| `409` | Conflito de estado/imutabilidade: `PUT` em escala `published`, alteração de dia `< cutoff_date` no reparo/retificação, `terms_version` desatualizada no signup/aceite legal, ou solicitação `pending` duplicada no `/equipe`. |
| `428` | `Precondition Required`: aceite do Marco Legal / Termos de Uso vigente (`app_settings.active_terms_version`) pendente para o usuário. |
| `429` | Rate limit em memória atingido, sempre com header `Retry-After` nos limites de login e do solver. **Login:** 5/5 min por `(IP, user)`, 15/5 min por `IP` e **10 falhas/15 min por conta** (username ou e-mail da mesma conta, independente do IP — bloqueia até senha correta durante o cooldown). **Solver** (`POST /api/stations/{id}/generate`, `POST /api/schedules/{id}/repair/plan`, `POST /api/schedules/{id}/retify`): 30 chamadas/10 min por organização (`SOLVER_RATE_LIMIT_PER_ORG`), 40/10 min por IP (`SOLVER_RATE_LIMIT_PER_IP`) e no máximo 2 execuções simultâneas por organização (`SOLVER_MAX_CONCURRENT_PER_ORG`). Signup, waitlist, suporte, feedback beta e forgot-password: por `IP` / `(user, IP)`. O IP do cliente vem de `CF-Connecting-IP` só quando a conexão chega por faixas oficiais da Cloudflare; atrás do proxy do Railway usa o hop público mais à direita de `X-Forwarded-For`. |

---

## 2. Catálogo Completo das 69 Rotas

### 2.1 Páginas Web, Sessão, Signup Público, Marco Legal e Recuperação de Senha (16 rotas)
| Método | Rota | Acesso | Descrição |
| --- | --- | --- | --- |
| `GET` | `/` | Público | Serve a Landing Page pública (`static/landing.html`) com proposta de valor, EC 141/2026, tabela de planos e FAQ. |
| `GET` | `/app` | Público | Serve a SPA de gestão (`static/index.html`) com suporte a `#signup`, `#login`, `#forgot` e `#reset-token=...`. |
| `GET` | `/reset-password` | Público | Redireciona (`302`) para `/app#reset` (ou `/app#reset-token=<token>` se `?token=` for informado). |
| `GET` | `/equipe` | Público | Serve o App mobile da equipe (`static/crew.html`). |
| `POST` | `/api/login` | Público (rate limit) | Autentica `{username, password}` e define cookie `escala_session` (7 dias). |
| `POST` | `/api/logout` | Público | Remove cookie `escala_session`. |
| `GET` | `/api/me` | Autenticado | Contexto completo do usuário (`role`, `organization`, `station_ids`, `legal_acceptance_required`, `active_terms_version`, `must_change_password`, `billing_expired_lock`, `trial_days_remaining`, `complimentary_days_remaining`, `beta_feedback_submitted`). Campos equivalentes também expostos em `POST /api/login` e `GET /api/billing/status`. |
| `POST` | `/api/change-password` | Autenticado | Troca a própria senha (`{current_password, new_password >= 8}`) e zera `must_change_password`. |
| `GET` | `/api/public/signup-config` | Público | Retorna `public_signup_enabled`, `public_signup_open`, `signup_limit_reached`, `signup_spots_limited`, `beta_invite_allowed`, `default_trial_days`, `default_max_stations_trial`, `active_terms_version`, `support_email`, `allowed_billing_types` (derivado de `BILLING_ALLOWED_METHODS`, padrão `["PIX"]`), `turnstile_site_key`, `turnstile_enabled`, `email_verification_required` e `legal_terms`. |
| `POST` | `/api/public/waitlist` | Público (rate limit) | Registra ou atualiza de forma idempotente (por `LOWER(email)` enquanto `status='pending'`) interesse na fila de espera (`{name, station_name, email, whatsapp?, source?, turnstile_token?}`) em `waitlist_leads` (validando Turnstile quando `TURNSTILE_SECRET_KEY` estiver configurada) e dispara e-mail *best-effort* para `support_email` e para o interessado. |
| `GET` | `/api/public/promo/{code}` | Público | Valida cupom promocional (ativo, não expirado, não esgotado) e retorna dias totais de trial e benefícios. |
| `POST` | `/api/signup` | Público (rate limit) | Cria organização em trial (ou Cortesia Beta se informado convite `beta_coupons` válido), 1º posto zerado (0 turnos e 0 frentistas), usuário `admin`, deduplicação por `canonical_email` (strip `+tag`, pontos em `gmail.com`/`googlemail.com`), verificação opcional de Cloudflare Turnstile (`turnstile_token`), grava `legal_acceptances`, autentica via cookie e dispara e-mail de boas-vindas (com link `/api/verify-email?token=...` quando e-mail transacional real ou `REQUIRE_EMAIL_VERIFICATION=true` estiver ativo). Respeita `signup_org_limit` (`app_settings` > `SIGNUP_ORG_LIMIT`, `0` = sem limite), retornando `403` com `support_email` ao atingir o teto sem convite beta válido. |
| `GET` / `POST` | `/api/verify-email` | Público | Confirma o e-mail da conta via `?token=...` (`GET` retorna HTML ou JSON conforme `Accept`) ou `{token}` (`POST`), marcando `users.email_verified = 1` e liberando geração/publicação de escalas. |
| `POST` | `/api/auth/resend-verification` | Autenticado (rate limit) | Reenvia link de confirmação de e-mail para contas ainda não verificadas. |
| `GET` | `/api/legal/terms` | Público | Retorna o documento estruturado dos Termos de Uso e Marco Legal para `active_terms_version`. |
| `GET` | `/api/legal/status` | Autenticado | Status de aceite do usuário logado (`active_terms_version`, `accepted_terms_version`, `legal_acceptance_required`). |
| `POST` | `/api/legal/accept` | Autenticado | Registra aceite auditável em `legal_acceptances` (`{accepted: true, terms_version?}`); retorna `409` se versão enviada divergir da vigente. |
| `POST` | `/api/auth/forgot-password` | Público (rate limit) | Recebe `{identifier}` (e-mail ou username), invalida tokens anteriores, gera token SHA-256 (60 min) e envia e-mail de reset (resposta genérica anti-enumeração). |
| `POST` | `/api/auth/reset-password` | Público | Valida `{token, new_password >= 8}`, atualiza senha (zerando `must_change_password`) e marca `used_at`. |

### 2.2 Postos, Configuração, Feriados, Carryover e Ausências (11 rotas)
| Método | Rota | Acesso | Descrição |
| --- | --- | --- | --- |
| `GET` | `/api/stations` | Operacional (`428`/`403`) | Lista postos acessíveis na organização do usuário com contadores e flags de integração. |
| `POST` | `/api/stations` | `admin` / `superadmin` | Cria posto `{name, code, shifts?}` na organização respeitando `organizations.max_stations` (inicia com 0 turnos e 0 frentistas quando `shifts` não é enviado explicitamente). |
| `PUT` | `/api/stations/{station_id}` | `admin` / `superadmin` | Renomeia posto/código (validando unicidade na organização). |
| `DELETE` | `/api/stations/{station_id}` | `admin` / `superadmin` | Exclui posto e cascateia dados (`400` se for o único posto da organização). |
| `GET` | `/api/stations/{station_id}/config` | Leitura posto | Retorna `holidays`, defaults, `billing_status`, `shifts` (incluindo `desired_staff`, `min_staff_by_weekday`, `desired_staff_by_weekday`), `employees`, últimos 20 de `history` e `latest_schedule_roster`. |
| `PUT` | `/api/stations/{station_id}/config` | Escrita posto | Substitui turnos e equipe; valida `desired >= min` (global e por dia da semana `seg`..`dom`, HTTP `422`), CPF mod11 e unicidade de CPF e matrícula por posto. |
| `GET` | `/api/stations/{station_id}/carryover` | Leitura posto | Query `?start_date=YYYY-MM-DD`. Calcula carryover da escala imediatamente anterior (`cpf` → `registration_code` → `ext_id` → `name`). |
| `PUT` | `/api/stations/{station_id}/holidays` | Escrita posto | Salva feriados `[{date, name}]` e opcionalmente `default_start_date` / `default_num_days` (30–90). |
| `POST` | `/api/stations/{station_id}/absences` | Escrita posto | Cadastra férias/atestado/folga com validação CLT Art. 134 §1º/§3º. Com `apply_to_schedules: true`, aplica em `draft` e reporta `skipped_published_schedules`. |
| `DELETE` | `/api/stations/{station_id}/absences` | Escrita posto | Remove ausência `{employee_id, start, end, type}` do cadastro do frentista. |
| `POST` | `/api/stations/{station_id}/generate` | Escrita posto | Salva config + feriados, executa `solver.generate_schedule` (30–90 dias), grava escala `draft` (se `save_to_history=true`) e retorna auditoria CLT + `coverage_summary` (`mínimo × desejado × alocado`) e `days[].shift_coverage`. |

### 2.3 Escalas, Edição Manual, Publicação, Reparo e Retificação (10 rotas)
| Método | Rota | Acesso | Descrição |
| --- | --- | --- | --- |
| `GET` | `/api/schedules/{schedule_id}` | Leitura posto | Retorna escala + auditoria (`published_snapshot` se publicada) + `legal_hash` + `integrity_valid` + versão. |
| `POST` | `/api/schedules/{schedule_id}/validate` | Escrita posto | Preview de edição manual (`{days}`) com reauditoria CLT sem persistir. |
| `PUT` | `/api/schedules/{schedule_id}` | Escrita posto | Persiste edição manual em escala `draft` (`409` se `published`). |
| `DELETE` | `/api/schedules/{schedule_id}` | Escrita posto | Exclui escala do histórico (cascateia versões e notificações). |
| `POST` | `/api/schedules/{schedule_id}/publish` | Escrita posto | Exige `error_count == 0`, congela snapshot, calcula SHA-256, notifica equipe e dispara webhook + e-mail `schedule.published` (se elegível). |
| `POST` | `/api/schedules/{schedule_id}/reopen` | Escrita posto | Arquiva versão publicada em `schedule_versions`, incrementa `version` e retorna escala para `draft`. |
| `POST` | `/api/schedules/{schedule_id}/coverage-candidates` | Escrita posto | `{days, date, shift}` — ranqueia quem pode cobrir o plantão sem novos erros CLT. |
| `POST` | `/api/schedules/{schedule_id}/repair/plan` | Escrita posto | `{days, cutoff_date?, mode}` (`auto` \| `minimal` \| `flex_fixed` \| `coverage_gap` \| `regenerate`). Valida passado imutável (`409`) e retorna proposta + `affected_employees` + `urgent_count`. |
| `POST` | `/api/schedules/{schedule_id}/retify` | Escrita posto | `{days, cutoff_date?, reason, source}`. Em `published`, exige `reason >= 5`, arquiva versão vigente, grava `v+1`, republica se sem erros (avisando afetados + webhook/e-mail `schedule.retified`) ou salva `v+1` em `draft`. |
| `GET` | `/api/schedules/{schedule_id}/versions` | Leitura posto | Versão atual + histórico `schedule_versions` + contagem de ciência (`team_ack`) e pendências. |

### 2.4 App da Equipe (`/equipe`) e Solicitações (11 rotas)
| Método | Rota | Acesso | Descrição |
| --- | --- | --- | --- |
| `GET` | `/api/stations/{station_id}/crew` | Escrita posto | Lista frentistas com status de link (`has_link`, `last_seen_at`), pendências de ciência e `pending_requests`. |
| `POST` | `/api/stations/{station_id}/crew/{employee_id}/link` | Escrita posto | Revoga link anterior e gera novo token `{token, path: "/equipe#t=..."}`. |
| `DELETE` | `/api/stations/{station_id}/crew/{employee_id}/link` | Escrita posto | Revoga link ativo (`revoked_at`). |
| `GET` | `/api/crew/me` | `X-Crew-Token` | Posto, frentista (`cpf_masked`), data local, turnos, até 3 escalas publicadas e `pending_acknowledgements`. |
| `GET` | `/api/crew/notifications` | `X-Crew-Token` | Últimas 50 notificações do frentista (marca `read_at`). |
| `POST` | `/api/crew/notifications/{notification_id}/ack` | `X-Crew-Token` | Registra ciência formal (`acknowledged_at`). |
| `GET` | `/api/crew/requests` | `X-Crew-Token` | Lista últimas 50 solicitações do frentista. |
| `POST` | `/api/crew/requests` | `X-Crew-Token` | Cria solicitação (`folga`, `ferias`, `troca_turno`, `atestado`, `outro`; máx. 31 dias; `409` se duplicada `pending`). |
| `POST` | `/api/crew/requests/{request_id}/cancel` | `X-Crew-Token` | Cancela solicitação própria ainda `pending`. |
| `GET` | `/api/stations/{station_id}/crew-requests` | Leitura posto | Lista solicitações do posto (`?status=pending\|approved\|rejected\|cancelled`, máx. 200). |
| `POST` | `/api/crew-requests/{request_id}/decision` | Escrita posto | `{decision: "approve"\|"reject", response_note}`. Aprovar `folga`/`ferias`/`atestado` cria ausência automaticamente (`apply_to_schedules=true`) e retorna `needs_retification`. |

### 2.5 Exportações e Integrações Pagas (7 rotas)
| Método | Rota | Acesso | Descrição |
| --- | --- | --- | --- |
| `GET` | `/api/schedules/{schedule_id}/export.json` | Leitura posto | Exportação JSON `schema_version: "1.2"` (`?competence=YYYY-MM`). |
| `GET` | `/api/schedules/{schedule_id}/export-payroll.csv` | Leitura posto | CSV Folha (`;` + BOM UTF-8, `?competence=YYYY-MM`). |
| `GET` | `/api/schedules/{schedule_id}/export-rep.csv` | Leitura posto | CSV Ponto REP-P (`;` + BOM UTF-8, `?competence=YYYY-MM`). |
| `GET` | `/api/stations/{station_id}/integrations` | `admin` / `superadmin` | Estado de billing, webhook, previews mascarados, `emails`, `auto_send`, `pull_endpoint`, `email_provider` e `integration_readiness`. |
| `PUT` | `/api/stations/{station_id}/integrations` | `admin` / `superadmin` | Atualiza integrações e rotaciona `el_...` / `whsec_...` (valores em claro retornados apenas no momento da geração). Gate `402` se `billing_status != 'active'`. |
| `POST` | `/api/stations/{station_id}/integrations/test-webhook` | `admin` / `superadmin` | Envia evento `integration.test` assinado HMAC-SHA256 e retorna `{ok, delivery}`. Gate `402`. |
| `GET` | `/api/integrations/stations/{station_id}/latest-export.json` | `Bearer el_...` | API Pull da última escala publicada (ou última geral se `published_only=false`, `?competence=YYYY-MM`). Gate `402`. |

### 2.6 Administração de Usuários da Organização (5 rotas)
| Método | Rota | Acesso | Descrição |
| --- | --- | --- | --- |
| `GET` | `/api/users` | `admin` / `superadmin` | Lista usuários da própria organização com `email`, `station_ids` e `station_names`. |
| `POST` | `/api/users` | `admin` / `superadmin` | Cria usuário (`admin`, `gerente` ou `usuario`) na organização e vincula `user_stations`. |
| `PUT` | `/api/users/{user_id}/stations` | `admin` / `superadmin` | Substitui os postos vinculados (`station_ids`) de `gerente` ou `usuario` da organização. |
| `POST` | `/api/users/{user_id}/reset-password` | `admin` / `superadmin` | Redefine senha (`{new_password >= 8}`) de usuário da organização e zera `must_change_password`. |
| `DELETE` | `/api/users/{user_id}` | `admin` / `superadmin` | Exclui usuário da organização (`400` para o próprio usuário). |

### 2.7 Painel Global do Superadmin (11 rotas)
| Método | Rota | Acesso | Descrição |
| --- | --- | --- | --- |
| `GET` | `/api/superadmin/settings` | `superadmin` | Retorna parâmetros globais (`default_trial_days`, `public_signup_enabled`, `active_terms_version`, `default_max_stations_trial`, `support_email`, `signup_org_limit`, `signup_org_limit_source`, `signup_org_limit_env`, `signup_org_count`, `signup_org_remaining`, `signup_limit_reached`, `db_backend`, `email_provider`). |
| `PUT` | `/api/superadmin/settings` | `superadmin` | Atualiza parâmetros globais em `app_settings` (incluindo `signup_org_limit` >= 0 sem precisar reiniciar; alterar `active_terms_version` dispara gate `428` para todos os usuários não-superadmin até novo aceite). |
| `GET` | `/api/superadmin/campaigns` | `superadmin` | Lista todas as campanhas promocionais com flags `expired` e `exhausted`. |
| `POST` | `/api/superadmin/campaigns` | `superadmin` | Cria campanha promocional `{code, description, extra_trial_days, grant_plan, grant_max_stations, discount_percent, max_uses, valid_until, active}`. |
| `PUT` | `/api/superadmin/campaigns/{campaign_id}` | `superadmin` | Edita parâmetros ou ativa/pausa campanha existente. |
| `DELETE` | `/api/superadmin/campaigns/{campaign_id}` | `superadmin` | Exclui campanha promocional. |
| `GET` | `/api/superadmin/organizations` | `superadmin` | Lista todas as organizações com contadores (`station_count`, `user_count`, `legal_accepted_count`), admins e status de trial/suspensão. |
| `PUT` | `/api/superadmin/organizations/{org_id}` | `superadmin` | Edita `name`, `plan`, `status`, `max_stations`, `trial_ends_at`, `extend_trial_days` e `billing_customer_id`. |
| `POST` | `/api/superadmin/organizations/{org_id}/suspend` | `superadmin` | Suspende organização imediatamente (`status='suspended'`, `{reason}`); bloqueia a organização do próprio superadmin (`400`). |
| `POST` | `/api/superadmin/organizations/{org_id}/reactivate` | `superadmin` | Reativa organização (`status` opcional + `extend_trial_days`), limpando `suspended_reason` e `suspended_at`. |
| `POST` | `/api/superadmin/organizations/{org_id}/reset-billing` | `superadmin` | Reset administrativo de cobrança (recusa conta técnica da plataforma com `400`): cancela eventual assinatura externa em modo *best-effort* (tolerando `404` e falhas externas), limpa todos os campos `billing_*` da organização, retorna `plan`/`status` para `trial`, `max_stations` para o padrão do trial, renova `trial_ends_at` se expirado/solicitado (`renew_trial`), desativa cortesia se `reset_complimentary=true` (padrão) e atualiza `stations.billing_status = 'trial'` sem apagar postos/escalas. |
| `POST` | `/api/superadmin/organizations/{org_id}/delete` | `superadmin` | Exclusão permanente de organização (contas de teste/fictícias, liberação de vaga em `signup_org_limit` e atendimento a solicitações LGPD). Exige `{confirm_name}` igual ao nome da organização (`casefold`, `400` se divergir), recusa a conta técnica da plataforma ou qualquer organização com usuário `superadmin` (`400`) e `404` se inexistente. Cancela eventual `billing_subscription_id` no provedor em modo *best-effort* (tolerando `404` e falhas externas, sem expor o nome do provedor) e remove atomicamente em cascata todos os registros dependentes (postos, turnos, frentistas/ausências, uso 30d `station_employee_usage`, escalas, versões, acessos/notificações/pedidos da equipe, usuários, vínculos `user_stations`, tokens de verificação de e-mail e reset, aceites legais, chamados de suporte, feedback beta e eventos de webhook `billing_webhook_events`) dentro de uma única transação compatível com SQLite (`PRAGMA foreign_keys = ON`) e PostgreSQL. Retorna `{deleted, org_id, org_name, deleted_counts, subscription_cancel_status, subscription_canceled, subscription_cancel_note, previous_subscription_id}`. |
| `GET` | `/api/superadmin/legal-acceptances` | `superadmin` | Trilha de auditoria dos aceites do Marco Legal (filtros opcionais `?organization_id=&terms_version=`, máx. 200). |
| `GET` | `/api/superadmin/waitlist` | `superadmin` | Lista leads da fila de espera (`waitlist_leads`, mais recentes primeiro), com `pending_count`, `total_count`, `counts_by_status` e filtro opcional `?status=`. |
| `PUT` | `/api/superadmin/waitlist/{lead_id}` | `superadmin` | Atualiza `status` (`pending`, `contacted`, `invited`, `archived`) e/ou `notes` de um lead da fila de espera. |
| `DELETE` | `/api/superadmin/waitlist/{lead_id}` | `superadmin` | Remove um lead (teste/spam) de `waitlist_leads`. |
| `GET` | `/api/superadmin/launch-overview` | `superadmin` | Painel de andamento do lançamento (exclui a organização técnica da plataforma): `summary` (clientes totais, cota do lote, setup vs. ativados, buckets comerciais, fila de espera, suporte, `/equipe`, taxa de ciência, `beta_feedback_count` e `beta_feedback_avg_rating`), `setup_funnel` (6 etapas mutuamente exclusivas) e `clients` ordenados por `needs_attention` / chamados abertos / cadastro (com `has_beta_feedback`, `beta_feedback_rating` e `feedback_email_sent_at`). |
| `GET` | `/api/superadmin/support-requests` | `superadmin` | Lista chamados de suporte (`?status=&category=&q=&organization_id=`) com contadores (`total`, `open`, `in_progress`, `resolved`, `last_7d`, `last_30d`), organização, posto e `admin_notes`. |
| `POST` | `/api/superadmin/support-requests` | `superadmin` | Registro manual de atendimento externo (WhatsApp/e-mail), opcionalmente vinculado a `organization_id`/`station_id`, retornando `201`. |
| `PUT` | `/api/superadmin/support-requests/{request_id}` | `superadmin` | Atualiza `status` (preenchendo/limpando `resolved_at`), `priority` (`normal`/`high`) e `admin_notes`. |
| `DELETE` | `/api/superadmin/support-requests/{request_id}` | `superadmin` | Remove chamado de `support_requests`. |
| `GET` | `/api/superadmin/beta-feedback` | `superadmin` | Lista avaliações do beta (`?would_subscribe=&q=&organization_id=`) com contadores (`total`, `avg_rating`, `sim`, `talvez`, `nao`, `orgs_responded`, `orgs_pending`), dados da organização/posto e `admin_notes`. |
| `PUT` | `/api/superadmin/beta-feedback/{feedback_id}` | `superadmin` | Atualiza `admin_notes` (uso interno) de um feedback do beta. |
| `DELETE` | `/api/superadmin/beta-feedback/{feedback_id}` | `superadmin` | Remove registro de `beta_feedback`. |
| `POST` | `/api/superadmin/organizations/{org_id}/send-feedback-email` | `superadmin` | Envia e-mail cordial de pedido de feedback via `mailer.py` para o(s) administrador(es) da organização com link direto `{APP_BASE_URL}/app#feedback` e grava `organizations.feedback_email_sent_at`. |

### 2.8 Suporte In-App e Coleta de Feedback do Beta para Clientes (4 rotas)
| Método | Rota | Acesso | Descrição |
| --- | --- | --- | --- |
| `POST` | `/api/support/requests` | Autenticado (rate limit) | Abre chamado de suporte (`category`, `subject`, `message`, `requester_phone?`, `station_id?`, `context_view?`) com validação de pertencimento do posto à organização, envio *best-effort* de e-mail para `support_email` e retorno `201` (sem `admin_notes`). |
| `GET` | `/api/support/requests/mine` | Autenticado | Lista os últimos 50 chamados da organização do usuário (sem expor `admin_notes`) e o `support_email` vigente. |
| `POST` | `/api/beta-feedback` | Autenticado (rate limit `MAX_FEEDBACK_PER_IP`) | Registra avaliação rápida do beta (`rating` 1–5, `would_subscribe` `sim`/`talvez`/`nao`, `best_part`, `improvement_or_blocker`, `trigger_context`, `station_id?` validado na org), dispara e-mail *best-effort* para `support_email` e retorna `201` (sem `admin_notes`). Nunca bloqueado pela trava `402`. |
| `GET` | `/api/beta-feedback/mine` | Autenticado | Indica se a organização já enviou feedback (`submitted`, `count`) e lista os envios da própria organização (sem `admin_notes`). |

### 2.9 Cobrança Recorrente, Pix Nativo e Assinaturas (6 rotas)
| Método | Rota | Acesso | Descrição |
| --- | --- | --- | --- |
| `GET` | `/api/billing/status` | Operacional (`428`/`403`) | Retorna estado comercial da organização (`billing_mode`, `billing_label`, `billing_expired_lock`, `plan_limits` com `max_stations`, `max_employees_per_station`, `max_shifts_per_station` e `max_distinct_employees_30d`, `trial_days_remaining`, `complimentary_days_remaining`, `payment_pending`, `pending_billing_type`, `billing_type`, `allowed_billing_types`, `can_manage_billing`, `is_superadmin`, `station_limit_exempt`, `show_subscribe_cta`, `complimentary`, `asaas`, `plans`, `stations`). Leve (sem chamadas externas ao provedor), adequado para o polling de 5s. `allowed_billing_types` reflete `BILLING_ALLOWED_METHODS` em ordem canônica (`["PIX"]` por padrão). |
| `GET` | `/api/billing/pix-qrcode` | `admin` / `gerente` da org | Consulta sob demanda a cobrança Pix pendente da assinatura atual da organização e retorna `{pix_qr: {payment_id, encoded_image, payload, expiration_date, value, due_date} \| null, billing_type, plan?, plan_name?, cycle?, invoice_url?}`. Para `superadmin`, organização sem cobrança pendente ou cobrança `BOLETO`/`CREDIT_CARD`, retorna `{pix_qr: null}`. Usuários somente leitura (`usuario`) recebem `403`. |
| `POST` | `/api/billing/subscribe` | `admin` / `superadmin` | Inicia assinatura recorrente (`{plan, cycle, billing_type, cpf_cnpj, payer_name?, payer_email?, phone?}`). Exige `cpf_cnpj` válido (11 dígitos para CPF ou 14 dígitos para CNPJ; retorna `400` se ausente ou inválido), valida `billing_type` contra `BILLING_ALLOWED_METHODS` (`PIX` por padrão; retorna `400` com mensagem amigável sem expor o provedor caso o método não esteja habilitado) e recusa com `HTTP 400` caso a organização possua mais postos cadastrados do que o `max_stations` do plano escolhido (impedindo downgrade com postos excedentes). Isola clientes do provedor por `externalReference` / `organization_id` (impedindo reuso cross-tenant), sincroniza automaticamente `cpfCnpj` via `PUT /customers/{id}` e mantém auto-recuperação se `create_subscription` falhar por cliente inexistente. Para `billing_type == "PIX"`, obtém `pix_qr` em modo *best-effort* via `GET /payments/{id}/pixQrCode` (sem body) mantendo `invoice_url` como fallback. |
| `POST` | `/api/billing/asaas/subscribe` | `admin` / `superadmin` | Alias retrocompatível de `POST /api/billing/subscribe` (mesmo contrato e retorno). |
| `POST` | `/api/billing/asaas/cancel` | `admin` / `superadmin` | Cancela a assinatura recorrente vinculada à organização e limpa os metadados de cobrança pendente. Utiliza o marcador persistente `organizations.first_paid_at` (além de `billing_last_event`) e exige `trial_ends_at` válido para retornar a `status='trial'`; se a organização já teve pagamento confirmado ou não possui prazo de trial (ex.: beta sem cortesia ativa), marca `status='past_due'` (disparando `HTTP 402`), `stations.billing_status='suspended'` e rebaixa `max_stations` ao padrão do trial sem apagar postos existentes. |
| `POST` | `/api/billing/asaas/webhook` | Webhook (`asaas-access-token`) | Recebe eventos de pagamento/assinatura validando `asaas-access-token` com `hmac.compare_digest` contra `ASAAS_WEBHOOK_TOKEN` (`403` se não configurado, `401` se inválido), deduplica entregas repetidas em `billing_webhook_events` (por `event_id` ou chave determinística), ignora eventos de assinaturas antigas (`stale_subscription`) e divergências de `externalReference` (`org_mismatch`), persiste `first_paid_at`, aplica o `max_stations` real do plano pago (sem `max(postos_atuais, limite_plano)`) e sincroniza `organizations` + `stations.billing_status` (rebaixando `max_stations` ao padrão do trial em `SUBSCRIPTION_DELETED` e `PAYMENT_REFUNDED` sem cortesia ativa, sem apagar postos existentes). |

---

## 3. Contratos de Exportação e Webhooks

### 3.1 Chave de Integração (`integration_key`)
Prioridade resolvida por `_resolve_integration_key`:
1. `cpf:<11 dígitos>` (`key_source = "cpf"`) — padrão eSocial.
2. `mat:<matricula>` (`key_source = "registration_code"`).
3. `local:<station_id>:<ext_id>` (`key_source = "local_id"`).

### 3.2 Colunas dos CSVs (delimitador `;`, UTF-8 com BOM `\ufeff`)
- **Folha (`export-payroll.csv`):** `posto;competencia;chave_integracao;matricula;cpf;nome;genero;turno_padrao;dias_trabalhados;folgas_dsr;ferias_dias;atestado_dias;folga_solic_dias;domingos_trab;feriados_100;horas_noturnas_52m30s;max_horas_semana;trocas_turno;conforme_clt;status_escala;hash_laudo_sha256;regime_jornada;feriados_12x36_compensados;horas_prorrogacao_pos_05h;horas_fictas_noturnas;intrajornada_indenizada_h`
- **Ponto REP-P (`export-rep.csv`):** `data;dia_semana;chave_integracao;matricula;cpf;nome;tipo_dia;turno;entrada;saida;intervalo_min;eh_feriado;feriado_nome;status_escala;regime_jornada;intrajornada_modo;feriado_compensado_12x36`

### 3.3 Eventos e Verificação de Assinatura de Webhooks
- **Eventos (`X-EscalaLegal-Event`):** `schedule.published`, `schedule.retified`, `integration.test`.
- **Headers enviados:** `Content-Type: application/json; charset=utf-8`, `User-Agent: EscalaLegal-Webhook/1.0`, `X-EscalaLegal-Event`, `X-EscalaLegal-Signature: sha256=<hex_hmac>`.
- **Validação no receptor (Python):**
  ```python
  import hashlib, hmac

  def verify_webhook(raw_body: bytes, signature_header: str, secret: str) -> bool:
      expected = "sha256=" + hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
      return hmac.compare_digest(expected, signature_header or "")
  ```
