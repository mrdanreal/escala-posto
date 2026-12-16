# Arquitetura, Multi-Tenancy, Segurança e Ciclo de Vida

## 1. Visão Geral da Arquitetura

O **Escala Legal 5x2** é um monolito SaaS multi-tenant servido por um processo **FastAPI + Uvicorn** (sem build step de frontend e sem fila assíncrona externa):

```
                      ┌───────────────────────────────────────────────┐
   Gestor / Superadmin│ GET /  +  /static/app.js, styles.css          │
   Cookie HMAC-SHA256 └──────────────────────┬────────────────────────┘
                                             │
                      ┌──────────────────────▼────────────────────────┐
   Celular (Equipe)   │ GET /equipe  +  /static/crew.js               │
   X-Crew-Token       └──────────────────────┬────────────────────────┘
                                             │
                      ┌──────────────────────▼────────────────────────┐
   ERP / Folha / BI   │ Bearer el_... (Pull JSON)                     │
   Webhook / E-mail   │ ◄── POST HMAC-SHA256 (5s) + Resend/SMTP       │
                      └──────────────────────┬────────────────────────┘
                                             │
                  ┌──────────────────────────▼──────────────────────────┐
                  │             main.py (FastAPI — 69 rotas)            │
                  │ • Middleware headers + Cache-Control                │
                  │ • Rate limit em memória (login / signup / reset)    │
                  │ • Multi-tenant (organization_id) + Gate 428 Legal   │
                  │ • Painel Superadmin + Exportações + Webhooks        │
                  ├────────────────┬─────────────────┬──────────────────┤
                  │ solver.py      │ repair.py       │ legal.py         │
                  │ (CP-SAT + CLT) │ (CP-SAT repair) │ mailer.py        │
                  ├────────────────┴─────────────────┴──────────────────┤
                  │ database.py — Dual Backend (15 tabelas)             │
                  │ PostgreSQL (DATABASE_URL)  OU  SQLite (DATA_DIR)    │
                  └─────────────────────────────────────────────────────┘
```

- **Fuso horário de negócio:** `LOCAL_TZ = ZoneInfo("America/Sao_Paulo")` (fallback UTC-3) usado em `_today_local()`, `cutoff_date` e janela de urgência (`MIN_NOTICE_HOURS = 48`). Timestamps gravados no banco são sempre **UTC ISO-8601**.

---

## 2. Multi-Tenancy, Onboarding Self-Service e Marco Legal

1. **Isolamento por `organization_id`:**
   - Cada empresa/rede cliente possui uma linha em `organizations` (`plan`, `status`, `trial_ends_at`, `max_stations`, `promo_code`, `suspended_reason`).
   - `stations` e `users` pertencem a uma única `organization_id`. `check_station_access()` e todos os endpoints de administração validam que o recurso pertence à `organization_id` do usuário autenticado.
   - Organizações criadas no seed/migração de bancos legados recebem `"Organização Principal"` (`plan = 'corporativo'`, `status = 'active'`, `max_stations = 999`) e o usuário `admin` legado é promovido a `superadmin`.
2. **Signup Público (`POST /api/signup`):**
   - Controlado por `app_settings.public_signup_enabled`.
   - Exige aceite explícito da `active_terms_version` vigente (`accepted_terms = true`), cria organização em `trial` (`default_trial_days` + `extra_trial_days` do cupom promocional, se válido), 1º posto zerado (0 turnos e 0 frentistas), usuário `admin`, registra `legal_acceptances`, autentica via cookie e envia e-mail de boas-vindas (`mailer.send_welcome_email`).
3. **Gate de Suspensão (`403`) e Marco Legal (`428`):**
   - Toda rota operacional (`get_operational_user`, `require_admin`, `check_station_access`) executa duas travas (isentando `superadmin`):
     1. `_assert_org_not_suspended()` → `HTTP 403` imediato se `organization.status == 'suspended'`.
     2. `_assert_legal_accepted()` → `HTTP 428 Precondition Required` se o usuário ainda não tiver registro em `legal_acceptances` para `app_settings.active_terms_version`.
   - Rotas de leitura de sessão/termos (`/api/me`, `/api/legal/terms`, `/api/legal/status`, `/api/legal/accept`, `/api/logout`) permanecem liberadas para que a UI exiba o modal de aceite ou aviso de suspensão.

---

## 3. Ciclo de Vida Completo de uma Escala

1. **Cadastro & Carryover:** o gestor configura turnos, equipe (`ext_id`, gênero, turno fixo/variável, CPF mod11, matrícula), feriados e férias/folgas futuras. `GET /api/stations/{id}/carryover` busca a escala encerrada em `start_date - 1` casando por `cpf` → `registration_code` → `ext_id` → `name`.
2. **Geração (`POST /api/stations/{id}/generate`):** salva config/feriados, executa `solver.generate_schedule()` (CP-SAT, `15s`), grava escala `draft` (`version = 1`) e retorna auditoria CLT.
3. **Edição manual em rascunho:** `POST /validate` (preview) e `PUT /api/schedules/{id}` (persiste). Atestados com `apply_to_schedules = true` atualizam escalas `draft` e sinalizam escalas `published` em `skipped_published_schedules`.
4. **Publicação e Congelamento (`POST /api/schedules/{id}/publish`):**
   - Exige `error_count == 0` (`HTTP 400` caso contrário).
   - Calcula `legal_hash` SHA-256 e congela `published_snapshot` sob `LEGAL_RULESET_VERSION` (*tempus regit actum*).
   - Notifica a equipe em `crew_notifications` (1ª publicação avisa todos; republicação avisa apenas afetados).
   - Se `stations.billing_status == 'active'` e `integration_auto_send == 1`: dispara **webhook síncrono (`schedule.published`)** e envia **e-mail automático** via `mailer.send_schedule_published_email()` para `integration_emails_json`.
5. **Reparo Mid-Month & Retificação Versionada:**
   - Escalas `published` rejeitam `PUT` (`409`).
   - `POST /coverage-candidates` sugere substituições pontuais sem novos erros CLT; `POST /repair/plan` executa a escada `minimal` → `flex_fixed` → `coverage_gap` (ou `regenerate`) mantendo dias `< cutoff_date` imutáveis.
   - `POST /retify` valida passado imutável (`409`), arquiva versão vigente com hash intacto em `schedule_versions`, grava `version + 1` com `effective_from` e `retification_reason`, republica se `error_count == 0` (notificando apenas afetados com flag `urgent` se `< 48h`, mais webhook/e-mail `schedule.retified`) ou salva `v+1` em `draft` (enquanto `/equipe` continua servindo a última versão publicada).
6. **Reabertura (`POST /reopen`):** arquiva a versão publicada em `schedule_versions`, incrementa `version` e devolve a escala para `draft`.
7. **Consumo pela Equipe (`/equipe`) & Exportações:** frentistas veem até 3 escalas oficiais publicadas, registram ciência (`acknowledged_at`) e enviam solicitações (`crew_requests`). Folha/REP-P/ERP consomem `export.json`, `export-payroll.csv`, `export-rep.csv` e API Pull por `?competence=YYYY-MM`.

---

## 4. Segurança, Autenticação e RBAC

### 4.1 Os 4 Modelos de Autenticação

| Canal | Mecanismo | Armazenamento / Validação | Validade / Revogação |
| --- | --- | --- | --- |
| **Painel Web (`/api/*`)** | Cookie `escala_session` (`<b64>.<hmac_sha256>`) | Assinado com `APP_SECRET` (ou `<DATA_DIR>/.secret_key`); `HttpOnly`, `SameSite=Lax`, `Secure` automático em HTTPS / `X-Forwarded-Proto: https`. | 7 dias; invalidado ao rotacionar `APP_SECRET` ou excluir usuário. |
| **App da Equipe (`/equipe`, `/api/crew/*`)** | Link `/equipe#t=<token>` → `localStorage["escala_crew_token"]` → header `X-Crew-Token` | Token `secrets.token_urlsafe(32)`; apenas o `SHA-256` fica em `crew_access.token_hash`. Fragmento `#` evita vazamento em logs/Referer e `crew.js` limpa a barra de endereço. | Sem expiração automática; revogado manualmente ou ao emitir novo link. |
| **API Pull Externa** | Header `Authorization: Bearer el_...` | `hmac.compare_digest` contra `stations.integration_api_token` + gate `billing_status == 'active'` (`402`). | Até rotação (`rotate_api_token: true`). |
| **Webhooks de Saída** | Header `X-EscalaLegal-Signature: sha256=<hex>` | `HMAC-SHA256` do corpo JSON bruto com `stations.integration_webhook_secret` (`whsec_...`). | Até rotação (`rotate_webhook_secret: true`). |

### 4.2 Matriz RBAC

| Recurso / Ação | `superadmin` | `admin` (da org) | `gerente` (postos vinculados) | `usuario` (postos vinculados) |
| --- | :---: | :---: | :---: | :---: |
| Painel Global (`/api/superadmin/*`: settings, campanhas, orgs, suspender/reativar, aceites legais) | **Sim** | `403` | `403` | `403` |
| Postos da própria org: listar | Todos da org | Todos da org | Apenas `user_stations` | Apenas `user_stations` |
| Postos da própria org: criar (respeitando `max_stations`), editar, excluir | Sim | Sim | `403` | `403` |
| Usuários e Integrações (billing/webhook/API token) da própria org | Sim | Sim | `403` | `403` |
| Config, feriados, equipe, ausências, geração, edição, publicação, reparo, retificação, `/equipe` links e decisões | Sim (na org) | Sim (na org) | Sim (nos postos) | `403` (somente leitura) |
| Visualizar escala, versões, exportações (JSON/CSV) e pedidos da equipe | Sim (na org) | Sim (na org) | Sim (nos postos) | Sim (nos postos) |
| Recursos de outra `organization_id` | `403` nas rotas operacionais (gestão global via `/api/superadmin/*`) | `403` | `403` | `403` |

*(Usuários `gerente` ou `usuario` sem postos em `user_stations` recebem `[]` em `/api/stations` e `403` em qualquer posto.)*

### 4.3 Controles Defensivos
- **Senhas:** `PBKDF2-HMAC-SHA256` (salt 16 bytes, 120.000 iterações) + `hmac.compare_digest`. Reset de senha com token `SHA-256`, validade de `60 min`, uso único e resposta anti-enumeração.
- **Rate limiting em memória:** login (5 falhas/5 min por `(IP, user)` e 15 por `IP`), signup (10/5 min por `IP`) e forgot-password (10/5 min por `IP`). `_get_client_ip()` só aceita `X-Forwarded-For` de `_TRUSTED_PROXY_NETWORKS` (lido da direita para a esquerda).
- **Headers HTTP:** `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: strict-origin-when-cross-origin`, `Cache-Control: no-store` em `/api/*`, `no-cache` em `/` e `/static/*`.
- **Proteção SSRF em Webhooks:** bloqueio de esquemas não-HTTP(S), `localhost`/`.local` e resolução DNS prévia rejeitando IPs privados/loopback/link-local/reservados.

---

## 5. Mapa do Frontend (`static/`)

- **Painel Web (`/`, `static/index.html` + `static/app.js` + `static/styles.css`):**
  - Telas públicas: Login, Cadastro Self-Service (`signup` com preview de cupom e leitura/aceite do Marco Legal), Esqueci minha senha e Redefinição de senha (`/#reset-token=...`).
  - Trava modal de Marco Legal (`428`) antes de liberar a navegação operacional.
  - Views operacionais: Início, Wizard Nova Escala (5 etapas), Escala & Mural (edição por clique, auditoria, `@media print`, exportações), Equipe & Turnos, Férias & Atestados, Histórico, Reparo/Retificação/Equipe, Administração (postos, usuários multi-posto, integrações) e Painel Superadmin (parâmetros globais, campanhas, organizações e aceites legais).
- **App da Equipe (`/equipe`, `static/crew.html` + `static/crew.js`):** 3 abas (`Escala`, `Avisos`, `Solicitar`), token via `#t=` limpo da URL via `history.replaceState`.

### Convenções Obrigatórias no Frontend
1. **Datas locais sem UTC shift:** nunca usar `new Date("YYYY-MM-DD")`; usar `parseISODateLocal()` / `toISODateLocal()` em `static/app.js`.
2. **Cache-busting manual:** `index.html` referencia `/static/styles.css?v=8` e `/static/app.js?v=11`; `crew.html` referencia `/static/styles.css?v=8` e `/static/crew.js?v=1`. Incremente `?v=` ao editar esses ativos.
3. **Escape HTML:** passar todo dado dinâmico por `esc(...)` antes de inserir em `innerHTML`.
