# Banco de Dados, Camada Dual SQLite/PostgreSQL e Invariantes (`database.py`)

O sistema suporta dois backends relacionais através da mesma interface em `database.py`:

| Backend | Ativação | Uso recomendado |
| --- | --- | --- |
| **PostgreSQL** (`psycopg2-binary`) | `DATABASE_URL` começando com `postgres://` ou `postgresql://` | **Produção SaaS multi-tenant** (Railway Postgres). |
| **SQLite3** nativo (`<DATA_DIR>/escala.db`) | `DATABASE_URL` vazia (padrão) | Desenvolvimento local, testes (`pytest`) e instâncias single-replica com volume `/data`. |

### Como funciona o Wrapper Dual (`_PostgresConnectionWrapper`)
- O código de aplicação (`main.py`, `database.py`) escreve SQL no dialeto SQLite (`?`, `INTEGER PRIMARY KEY AUTOINCREMENT`, `INSERT OR IGNORE`).
- Quando `DATABASE_URL` aponta para PostgreSQL, `_translate_sql_for_postgres()` adapta automaticamente:
  - `?` → `%s` (e escapa `%` literal para `%%` fora de strings entre aspas simples).
  - `INTEGER PRIMARY KEY AUTOINCREMENT` → `SERIAL PRIMARY KEY`.
  - `INSERT OR IGNORE INTO ...` → `INSERT INTO ... ON CONFLICT DO NOTHING`.
  - `INSERT INTO <tabela_com_id> ...` → adiciona `RETURNING id` para preencher `cursor.lastrowid` (para tabelas em `_PG_ID_TABLES`).
  - `RealDictCursor` permite acesso por nome de coluna (`row["col"]`), compatível com `sqlite3.Row`.
- Em SQLite, `get_conn()` ativa `sqlite3.Row` e `PRAGMA foreign_keys = ON`.
- `init_db()` roda no import de `main.py`, sendo idempotente em ambos os backends.

---

## 1. Schema das 19 Tabelas

### 1.1 `organizations` — Tenants (empresas/redes clientes)
| Coluna | Tipo / Restrição | Padrão | Descrição |
| --- | --- | --- | --- |
| `id` | `INTEGER PK AUTOINCREMENT` | — | ID da organização (tenant). |
| `name` | `TEXT NOT NULL` | — | Nome da empresa/rede. |
| `plan` | `TEXT NOT NULL` | `'trial'` | Plano (`trial`, `posto_unico`, `rede`, `corporativo`, etc.). |
| `status` | `TEXT NOT NULL` | `'trial'` | `CHECK(status IN ('trial', 'active', 'past_due', 'suspended'))`. `suspended` bloqueia toda a org com `HTTP 403`. |
| `trial_ends_at` | `TEXT` | `NULL` | Data/hora limite do trial (ISO-8601 UTC). |
| `max_stations` | `INTEGER NOT NULL` | `1` | Limite de postos permitidos na organização. |
| `promo_code` | `TEXT NOT NULL` | `''` | Cupom aplicado no signup (se houver). |
| `billing_customer_id` | `TEXT NOT NULL` | `''` | Referência externa de cobrança (gateway). |
| `complimentary_active`, `complimentary_until`, `complimentary_reason`, `complimentary_granted_by`, `complimentary_granted_at` | `INTEGER` / `TEXT` | `0` / `NULL` / `''` | Controle de Cortesia Beta com expiração automática (`_sync_expired_complimentary_if_needed`). |
| `feedback_email_sent_at` | `TEXT` | `NULL` | Timestamp ISO-8601 UTC do último pedido de feedback do beta enviado por e-mail pelo `superadmin`. |
| `suspended_reason`, `suspended_at` | `TEXT` | `''` / `NULL` | Motivo e timestamp de suspensão manual pelo `superadmin`. |
| `created_at` | `TEXT NOT NULL` | — | Timestamp ISO-8601 UTC. |

### 1.2 `app_settings` — Parâmetros globais da plataforma
| Coluna | Tipo / Restrição | Descrição |
| --- | --- | --- |
| `key` | `TEXT PRIMARY KEY` | Chaves padrão (`DEFAULT_APP_SETTINGS`): `default_trial_days` (`14`), `public_signup_enabled` (`true`), `active_terms_version` (`2026.2`), `default_max_stations_trial` (`1`), `support_email` (`suporte@escalalegal.com.br`). Chave opcional gravada via painel Superadmin: `signup_org_limit` (inteiro `>= 0`; prevalece sobre a env var `SIGNUP_ORG_LIMIT`, sendo `0` = sem limite). |
| `value` | `TEXT NOT NULL` | Valor serializado em texto. |
| `updated_at`, `updated_by` | `TEXT NOT NULL` | Auditoria da última alteração pelo `superadmin`. |

### 1.3 `promo_campaigns` — Campanhas promocionais e cupons de signup
| Coluna | Tipo / Restrição | Padrão | Descrição |
| --- | --- | --- | --- |
| `id` | `INTEGER PK AUTOINCREMENT` | — | ID da campanha. |
| `code` | `TEXT NOT NULL UNIQUE` | — | Código promocional normalizado em maiúsculas (sem espaços). |
| `description` | `TEXT NOT NULL` | `''` | Descrição comercial exibida no preview do cupom. |
| `extra_trial_days` | `INTEGER NOT NULL` | `0` | Dias extras somados ao `default_trial_days`. |
| `grant_plan` | `TEXT NOT NULL` | `''` | Plano concedido no signup (opcional). |
| `grant_max_stations` | `INTEGER` | `NULL` | Override de limite de postos (opcional). |
| `discount_percent` | `INTEGER NOT NULL` | `0` | Percentual promocional informativo (0–100). |
| `max_uses`, `uses_count` | `INTEGER` | `NULL` / `0` | Limite total de resgates e contador atual. |
| `valid_until` | `TEXT` | `NULL` | Data de expiração (`YYYY-MM-DD`). |
| `active` | `INTEGER NOT NULL` | `1` | `1` ativa, `0` pausada. |
| `created_by`, `created_at` | `TEXT NOT NULL` | — | Auditoria de criação. |

### 1.4 `stations` — Postos de combustíveis e configuração de integrações
| Coluna | Tipo / Restrição | Padrão | Descrição |
| --- | --- | --- | --- |
| `id` | `INTEGER PK AUTOINCREMENT` | — | ID do posto. |
| `organization_id` | `INTEGER FK -> organizations(id) ON DELETE CASCADE` | — | Tenant dono do posto (`UNIQUE(organization_id, name)`). |
| `name` | `TEXT NOT NULL` | — | Nome do posto (único dentro da organização). |
| `code` | `TEXT` | `''` | Código curto (ex.: `P01`). |
| `holidays_json` | `TEXT NOT NULL` | `'[]'` | JSON `[{"date": "YYYY-MM-DD", "name": "..."}]`. |
| `default_start_date` | `TEXT NOT NULL` | `'2026-12-21'` | Data inicial padrão sugerida no wizard. |
| `default_num_days` | `INTEGER NOT NULL` | `35` | Duração padrão sugerida (30–90). |
| `billing_status` | `TEXT NOT NULL` | `'trial'` | `'trial' \| 'active' \| 'past_due' \| 'suspended'`. Gate `402` de integrações pagas. |
| `integration_webhook_url` | `TEXT NOT NULL` | `''` | URL do webhook do posto. |
| `integration_webhook_secret` | `TEXT NOT NULL` | `''` | Segredo HMAC-SHA256 (`whsec_...`) em texto claro para assinatura de saída. |
| `integration_api_token` | `TEXT NOT NULL` | `''` | Bearer token (`el_...`) para API Pull externa. |
| `integration_emails_json` | `TEXT NOT NULL` | `'[]'` | Lista JSON de e-mails notificados automaticamente via `mailer.py` ao publicar/retificar. |
| `integration_auto_send` | `INTEGER NOT NULL` | `0` | `1` dispara webhook + e-mails ao publicar/retificar (exige `billing_status='active'`). |
| `created_at` | `TEXT NOT NULL` | — | Timestamp ISO-8601 UTC. |

- **Índice:** `idx_stations_org (organization_id)`.

### 1.5 `users` — Contas do painel de gestão
| Coluna | Tipo / Restrição | Padrão | Descrição |
| --- | --- | --- | --- |
| `id` | `INTEGER PK AUTOINCREMENT` | — | ID do usuário. |
| `username` | `TEXT NOT NULL UNIQUE` | — | Login único na plataforma. |
| `email` | `TEXT NOT NULL` | `''` | E-mail do usuário (usado em boas-vindas e recuperação de senha). |
| `password_hash` | `TEXT NOT NULL` | — | Formato `<salt_hex_32>$<pbkdf2_sha256_hex>` (120.000 iterações). |
| `role` | `TEXT NOT NULL` | — | `CHECK(role IN ('superadmin', 'admin', 'gerente', 'usuario'))`. |
| `organization_id` | `INTEGER FK -> organizations(id) ON DELETE CASCADE` | — | Organização à qual o usuário pertence. |
| `station_id` | `INTEGER FK -> stations(id) ON DELETE SET NULL` | `NULL` | Campo legado / posto primário (fonte canônica multi-posto: `user_stations`). |
| `must_change_password` | `INTEGER NOT NULL` | `0` | `1` alerta troca na UI e habilita promoção por `ADMIN_INITIAL_PASSWORD`. |
| `last_login_at` | `TEXT` | `NULL` | Timestamp ISO-8601 UTC do último login bem-sucedido em `POST /api/login`. |
| `created_at` | `TEXT NOT NULL` | — | Timestamp ISO-8601 UTC. |

- **Índices:** `idx_users_org (organization_id)`, `idx_users_email (email)`.

### 1.6 `legal_acceptances` — Registro auditável de aceite do Marco Legal
| Coluna | Tipo / Restrição | Descrição |
| --- | --- | --- |
| `id` | `INTEGER PK AUTOINCREMENT` | ID do registro de aceite. |
| `user_id` | `INTEGER NOT NULL FK -> users(id) ON DELETE CASCADE` | Usuário que aceitou. |
| `organization_id` | `INTEGER NOT NULL FK -> organizations(id) ON DELETE CASCADE` | Organização no momento do aceite. |
| `terms_version` | `TEXT NOT NULL` | Versão aceita (ex.: `"2026.1"`). |
| `accepted_at` | `TEXT NOT NULL` | Timestamp ISO-8601 UTC. |
| `ip_address`, `user_agent` | `TEXT NOT NULL DEFAULT ''` | Metadados de trilha de auditoria. |

- **Índices:** `idx_legal_acceptances_user (user_id, terms_version)`, `idx_legal_acceptances_org (organization_id, terms_version)`.

### 1.7 `password_reset_tokens` — Tokens temporários de recuperação de senha
| Coluna | Tipo / Restrição | Descrição |
| --- | --- | --- |
| `id` | `INTEGER PK AUTOINCREMENT` | ID do token. |
| `user_id` | `INTEGER NOT NULL FK -> users(id) ON DELETE CASCADE` | Usuário solicitante. |
| `token_hash` | `TEXT NOT NULL UNIQUE` | `SHA-256` hex do token aleatório (`secrets.token_urlsafe(32)`). |
| `expires_at` | `TEXT NOT NULL` | Validade (`60 min` a partir da criação, ISO-8601 UTC). |
| `used_at` | `TEXT` | `NULL` enquanto válido; preenchido ao usar ou ao gerar novo token. |
| `created_at`, `request_ip` | `TEXT NOT NULL` | Auditoria da solicitação. |

- **Índice:** `idx_password_reset_user (user_id)`.

### 1.8 `user_stations` — Vínculo N:N de acesso a postos
| Coluna | Tipo / Restrição | Descrição |
| --- | --- | --- |
| `user_id` | `INTEGER NOT NULL FK -> users(id) ON DELETE CASCADE` | PK composta `(user_id, station_id)`. |
| `station_id` | `INTEGER NOT NULL FK -> stations(id) ON DELETE CASCADE` | Posto acessível pelo `gerente` ou `usuario` (sempre filtrado por `organization_id`). |

### 1.9 `shifts` — Turnos configurados por posto
| Coluna | Tipo / Restrição | Padrão | Descrição |
| --- | --- | --- | --- |
| `id` | `INTEGER PK AUTOINCREMENT` | — | **Reconstruído a cada `PUT /config`** (não referenciar por FK). |
| `station_id` | `INTEGER NOT NULL FK -> stations(id) ON DELETE CASCADE` | — | Posto dono do turno. |
| `name`, `start_hhmm`, `end_hhmm` | `TEXT NOT NULL` | — | Nome e horários (`>= 24:00` após meia-noite). |
| `break_minutes`, `min_staff` | `INTEGER NOT NULL` | `60` / `2` | Intervalo intrajornada (0–240 min) e cobertura mínima padrão (0–50; ao menos 1 dia da semana deve ter demanda `>= 1`). |
| `desired_staff` | `INTEGER` | `NULL` | Meta de reforço desejada padrão (0–50, `>= min_staff`); `NULL` equivale a usar somente o mínimo. |
| `min_staff_by_weekday_json` | `TEXT NOT NULL` | `'{}'` | JSON opcional de mínimo por dia da semana (`{"seg": 2, ..., "dom": 0}`, valores 0–50; `0` com desejado `0` marca turno inativo naquele dia). |
| `desired_staff_by_weekday_json` | `TEXT NOT NULL` | `'{}'` | JSON opcional de reforço desejado por dia da semana (`{"sex": 3, "sab": 3}`, valores 0–50, sempre `>= mínimo` do dia). |
| `regime` | `TEXT NOT NULL` | `'5x2'` | Regime do turno (`'5x2'` ou `'12x36'`). |
| `intrajornada_mode` | `TEXT NOT NULL` | `'granted'` | Modo de intrajornada na 12x36 (`'granted'` ou `'indemnified'` +50%). |

### 1.10 `employees` — Equipe de frentistas por posto
| Coluna | Tipo / Restrição | Padrão | Descrição |
| --- | --- | --- | --- |
| `id` | `INTEGER PK AUTOINCREMENT` | — | **Reconstruído a cada `PUT /config`** (ver Invariante 3.1). |
| `station_id` | `INTEGER NOT NULL FK -> stations(id) ON DELETE CASCADE` | — | Posto vinculado. |
| `ext_id` | `TEXT NOT NULL` | — | Identificador estável do frentista dentro do posto (ex.: `E1`). |
| `name` | `TEXT NOT NULL` | — | Nome de exibição. |
| `gender` | `TEXT NOT NULL` | — | `CHECK(gender IN ('M', 'F'))` (`2x1` vs `1x1` nos domingos). |
| `fixed_shift` | `TEXT` | `NULL` | Nome do turno fixo ou `NULL` para variável. |
| `work_regime` | `TEXT NOT NULL` | `'5x2'` | Regime contratual do frentista (`'5x2'` ou `'12x36'`). |
| `prev_sundays_streak`, `prev_consecutive_days` | `INTEGER NOT NULL` | `0` / `0` | Carryover da escala anterior (`0–2` e `0–6`). |
| `prev_last_shift_end_offset_min` | `INTEGER` | `NULL` | Minuto de término do último plantão 12x36 relativo a `start_date 00:00` (suporta plantões noturnos encerrando às `07:00`). |
| `absences_json` | `TEXT NOT NULL` | `'[]'` | `[{"start":"YYYY-MM-DD","end":"YYYY-MM-DD","type":"ferias\|atestado\|folga","note":"..."}]`. |
| `registration_code`, `cpf` | `TEXT NOT NULL` | `''` / `''` | Matrícula (única case-insensitive/posto) e CPF 11 dígitos mod11 (único/posto). |

### 1.11 `schedules` — Escalas geradas e estado atual
| Coluna | Tipo / Restrição | Padrão | Descrição |
| --- | --- | --- | --- |
| `id` | `INTEGER PK AUTOINCREMENT` | — | ID da escala. |
| `station_id` | `INTEGER NOT NULL FK -> stations(id) ON DELETE CASCADE` | — | Posto. |
| `start_date`, `num_days` | `TEXT` / `INTEGER NOT NULL` | — | Início `YYYY-MM-DD` e duração (30–90). |
| `holidays_json`, `result_json` | `TEXT NOT NULL` | — | Snapshot de feriados e payload completo da escala (Seção 2). |
| `status` | `TEXT NOT NULL` | `'draft'` | `'draft'` ou `'published'`. |
| `published_at`, `published_by` | `TEXT` | `NULL` | Auditoria da publicação. |
| `legal_hash` | `TEXT NOT NULL` | `''` | Assinatura SHA-256 hex (64 chars). |
| `version` | `INTEGER NOT NULL` | `1` | Incrementada em `reopen` e `retify` de escala publicada. |
| `effective_from`, `retification_reason` | `TEXT` | `NULL` / `''` | Data de corte e motivo da última retificação. |
| `created_by`, `created_at` | `TEXT NOT NULL` | — | Criador e timestamp UTC. |

### 1.12 `schedule_versions` — Arquivo imutável de versões anteriores
Armazena cópias integrais de versões publicadas arquivadas por `/reopen` ou `/retify` (`id`, `schedule_id`, `version`, `status`, `result_json`, `legal_hash`, `published_at`, `published_by`, `effective_from`, `reason`, `archived_reason`, `archived_by`, `archived_at`). `ON DELETE CASCADE` a partir de `schedules(id)`.

### 1.13 `crew_access` — Links pessoais do App da Equipe (`/equipe`)
`id`, `station_id` (`FK CASCADE`), `employee_ext_id`, `token_hash` (`UNIQUE`, SHA-256 do token), `created_by`, `created_at`, `last_seen_at`, `revoked_at`.

### 1.14 `crew_notifications` — Avisos e registro de ciência da equipe
`id`, `station_id` (`FK CASCADE`), `employee_ext_id`, `schedule_id` (`FK CASCADE`), `schedule_version`, `kind` (`schedule_published` \| `schedule_changed` \| `request_decision`), `title`, `message`, `payload_json`, `urgent`, `created_at`, `read_at`, `acknowledged_at`. Índice: `idx_crew_notifications_emp (station_id, employee_ext_id)`.

### 1.15 `crew_requests` — Solicitações enviadas pelos frentistas
`id`, `station_id` (`FK CASCADE`), `employee_ext_id`, `employee_name`, `type` (`folga` \| `ferias` \| `troca_turno` \| `atestado` \| `outro`), `start_date`, `end_date`, `desired_shift`, `note`, `status` (`pending` \| `approved` \| `rejected` \| `cancelled`), `response_note`, `decided_by`, `decided_at`, `created_at`. Índice: `idx_crew_requests_station (station_id, status)`.

### 1.16 `waitlist_leads` — Fila de espera pública (`signup_org_limit`)
`id` (`INTEGER PK AUTOINCREMENT` / `SERIAL PRIMARY KEY`), `name`, `station_name`, `email`, `whatsapp`, `notes`, `status` (`CHECK(status IN ('pending', 'contacted', 'invited', 'archived'))`, padrão `'pending'`), `source` (padrão `'signup_limit'`), `created_at`, `updated_at`. Índices: `idx_waitlist_leads_email (email)` e `idx_waitlist_leads_status (status)`. Reenvios públicos com o mesmo `email` (case-insensitive) enquanto `status = 'pending'` atualizam o registro existente em vez de duplicar.

### 1.17 `beta_coupons` — Convites e cupons de Cortesia Beta
`id`, `code` (`UNIQUE`), `description`, `plan`, `max_stations`, `max_uses`, `used_count`, `valid_until` (obrigatória), `complimentary_days`, `active`, `created_by`, `created_at`. Índice: `idx_beta_coupons_code (code)`.

### 1.18 `support_requests` — Chamados de suporte in-app e registros externos
`id` (`INTEGER PK AUTOINCREMENT` / `SERIAL PRIMARY KEY`), `organization_id` (`FK -> organizations(id) ON DELETE SET NULL`, nullable), `station_id` (`FK -> stations(id) ON DELETE SET NULL`, nullable), `user_id` (`FK -> users(id) ON DELETE SET NULL`, nullable), `requester_name`, `requester_email`, `requester_phone`, `category` (`CHECK(category IN ('setup', 'escala', 'cobranca', 'bug', 'duvida'))`, padrão `'duvida'`), `subject`, `message`, `context_view`, `status` (`CHECK(status IN ('open', 'in_progress', 'resolved'))`, padrão `'open'`), `priority` (`CHECK(priority IN ('normal', 'high'))`, padrão `'normal'`), `admin_notes` (uso interno exclusivo do `superadmin`), `created_at`, `updated_at`, `resolved_at` (preenchido ao resolver e limpo ao reabrir). Índices: `idx_support_requests_org (organization_id)`, `idx_support_requests_status (status)` e `idx_support_requests_created (created_at)`.

### 1.19 `beta_feedback` — Avaliações e coleta de feedback do Beta
`id` (`INTEGER PK AUTOINCREMENT` / `SERIAL PRIMARY KEY`, incluída em `_PG_ID_TABLES`), `organization_id` (`FK -> organizations(id) ON DELETE SET NULL`, nullable), `station_id` (`FK -> stations(id) ON DELETE SET NULL`, nullable), `user_id` (`FK -> users(id) ON DELETE SET NULL`, nullable), `respondent_name` (`TEXT NOT NULL DEFAULT ''`), `respondent_email` (`TEXT NOT NULL DEFAULT ''`), `rating` (`INTEGER NOT NULL CHECK(rating BETWEEN 1 AND 5)`), `would_subscribe` (`TEXT NOT NULL DEFAULT 'talvez' CHECK(would_subscribe IN ('sim', 'talvez', 'nao'))`), `best_part` (`TEXT NOT NULL DEFAULT ''`), `improvement_or_blocker` (`TEXT NOT NULL DEFAULT ''`), `trigger_context` (`TEXT NOT NULL DEFAULT 'manual' CHECK(trigger_context IN ('first_publish', 'trial_ending', 'trial_expired', 'manual', 'email_link'))`), `admin_notes` (`TEXT NOT NULL DEFAULT ''`, uso interno exclusivo do `superadmin`), `created_at` (`TEXT NOT NULL`). Índices: `idx_beta_feedback_org (organization_id)` e `idx_beta_feedback_created (created_at)`.

---

## 2. Estrutura de `schedules.result_json`

- **Rascunho (`draft`):** guarda retorno do `generate_schedule` (ou edição manual sem `consistency`, que é recalculada ao vivo contra o cadastro atual do posto).
- **Publicada (`published`):** `_freeze_payload()` embute `published_snapshot` contendo a auditoria completa (`days`, `employee_summary`, `payroll_by_competence`, `competences`, `legal_report`, `consistency`, `legal_ruleset_version`). Na leitura (`_resolve_audited_schedule`), se `status == 'published'` e houver `published_snapshot`, ele é retornado intacto sem re-auditoria (*tempus regit actum*).

---

## 3. Invariantes Críticos para Manutenção

### 3.1 Regravação destrutiva de `shifts` e `employees`
`PUT /api/stations/{station_id}/config` (e `POST /generate`) executa `DELETE` + `INSERT` em `shifts` e `employees`, recriando os `id`s autoincrementais.
- **Regra obrigatória:** nenhuma tabela pode referenciar `employees.id` ou `shifts.id` por FK; use sempre `(station_id, employee_ext_id)` (e no carryover a prioridade é `cpf` → `registration_code` → `ext_id` → `name`).

### 3.2 Assinatura criptográfica `legal_hash` (`escala-legal-hash-v1`)
Calculada em `solver.compute_schedule_legal_hash()` sobre JSON canônico (`sort_keys=True`, `separators=(",", ":")`, `ensure_ascii=False`) com `schema: "escala-legal-hash-v1"`, `station_id`, `num_days`, `days`, `employee_summary` e `legal_report`. Nunca altere os campos desse payload sem versionar `"schema"`, sob pena de marcar escalas históricas como `integrity_valid: false`.

### 3.3 Migrações Inline e Compatibilidade SQLite ↔ PostgreSQL
- `init_db()` inspeciona colunas via `get_table_columns()` (`information_schema.columns` no Postgres; `PRAGMA table_info` no SQLite) e aplica `ALTER TABLE ... ADD COLUMN` aditivos.
- Para bancos SQLite legados com `CHECK(role IN ('admin','gerente','usuario'))`, `_migrate_sqlite_users_role_check_if_needed()` recria a tabela `users` em transação preservando todos os dados para incluir `'superadmin'`.
- Todo SQL novo adicionado a `main.py` ou `database.py` precisa ser compatível com `_translate_sql_for_postgres()` (evite sintaxes exclusivas de um dos bancos sem tratamento explícito, e inclua novas tabelas com `SERIAL PRIMARY KEY` em `_PG_ID_TABLES`).
- **Isolamento Multi-Tenant:** toda query em `stations`, `users`, `schedules` e recursos derivados deve filtrar ou validar `organization_id == user["organization_id"]` (exceto endpoints `/api/superadmin/*`).
