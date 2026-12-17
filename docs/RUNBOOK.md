# Runbook de Produção, Suporte e Troubleshooting

Este runbook cobre operação, backup/restore (PostgreSQL e SQLite), e-mail transacional, limitações conhecidas e resposta a incidentes do **Escala Legal** em produção no **Railway**.

---

## 1. Topologia de Produção (Railway)

Configuração definida em `railway.json` e `.python-version` (`3.12`):

- **Builder:** `RAILPACK`
- **Start command:**
  ```bash
  python -m uvicorn main:app --host 0.0.0.0 --port $PORT \
    --proxy-headers \
    --forwarded-allow-ips=127.0.0.1,::1,10.0.0.0/8,100.64.0.0/10,172.16.0.0/12,192.168.0.0/16,fc00::/7,fe80::/10
  ```
- **Healthcheck e monitoramento externo:**
  - `railway.json` mantém `healthcheckPath: "/"` (serve `static/landing.html`).
  - A aplicação expõe o endpoint público leve **`GET /health`** (com suporte a **`HEAD /health`**) que testa conectividade real com o banco (`SELECT 1`, compatível com SQLite e PostgreSQL), sem autenticação, sem rate limit e com `Cache-Control: no-store`: retorna `200` (`{"status": "ok", "database": "ok"}`) quando saudável e `503` (`{"status": "error", "database": "unavailable"}`) se o banco falhar, sem expor credenciais, DSN ou stack traces.
  - Para monitores externos gratuitos (ex.: UptimeRobot, Better Stack, Healthchecks), aponte probes periódicos (`GET` ou `HEAD` a cada 1–5 min) para `https://<seu-dominio-publico>/health`.
- **Restart policy:** `ON_FAILURE`
- **Réplicas / Workers:**
  - **Com SQLite (`DATABASE_URL` vazia):** **OBRIGATÓRIO manter exatamente 1 réplica / 1 worker** (SQLite em volume local `/data/escala.db`).
  - **Com PostgreSQL (`DATABASE_URL` definida):** o banco suporta concorrência, mas o rate limiting (`_login_failures`, `_public_rate_limits`) continua **em memória por processo** — se escalar para >1 réplica no futuro, considerar migrar rate limit para Redis/DB.

### Checklist Obrigatório de Provisionamento / Re-deploy

1. **Persistência:**
   - **Modo SaaS recomendado:** anexar serviço **PostgreSQL** no Railway e definir `DATABASE_URL=${{Postgres.DATABASE_URL}}`.
   - **Modo SQLite (legado/single-instance):** criar e montar Volume persistente em `/data` e definir `DATA_DIR=/data`.
2. **Variáveis obrigatórias:**
   - `APP_SECRET=<64 chars hex aleatórios>`
   - `ADMIN_INITIAL_PASSWORD=<senha forte != admin123>`
   - `APP_BASE_URL=https://<seu-dominio-publico>` (para links de reset de senha corretos)
3. **E-mail transacional (opcional, mas obrigatório para reset de senha e e-mail automático de escala em produção):**
   - Definir `RESEND_API_KEY` + `MAIL_FROM` **ou** `SMTP_HOST` + `SMTP_PORT` + `SMTP_USER` + `SMTP_PASSWORD`. Sem nenhum dos dois, `mailer.py` opera em `log_fallback` (não entrega e-mails externos).
4. **Validação pós-deploy:**
   - `GET /health` e `HEAD /health` retornam `200 OK` (no `GET`, `{"status": "ok", "database": "ok"}` com `Cache-Control: no-store`).
   - `GET /`, `GET /app` e `GET /equipe` retornam `200 OK`.
   - `GET /api/public/signup-config` retorna JSON com `active_terms_version` e `public_signup_enabled`.
   - Login como `admin` (`superadmin`) via HTTPS gera cookie `escala_session` com `HttpOnly`, `SameSite=Lax` e `Secure`.
   - Confirmar persistência dos dados após restart do container.

> **PERIGO — `popular_teste.py`:** **NUNCA** executar `python popular_teste.py` contra o banco de produção. O script executa `DELETE` em `schedules`, `employees`, `shifts`, `users` (não-admin) e `stations` (disparando `ON DELETE CASCADE` em versões, tokens `/equipe`, avisos e solicitações) e cria contas fictícias com senha `senha123`.
>
> **Trava de segurança ativa:** ao iniciar, `popular_teste.py` recusa a execução (exit code `1`, antes de importar/conectar ao banco) sempre que `DATABASE_URL` estiver definida no ambiente. Uso intencional exclusivamente em **desenvolvimento/homologação** com `DATABASE_URL` exige dupla confirmação explícita: `ALLOW_DESTRUCTIVE_SEED=I_UNDERSTAND python popular_teste.py --allow-database-url`.

---

## 2. Gestão de Segredos e Variáveis de Ambiente

- **`APP_SECRET`:** se ausente, `database.get_app_secret()` gera e grava `<DATA_DIR>/.secret_key`. Em produção (especialmente com PostgreSQL sem volume `/data`), defina sempre via variável de ambiente. **Rotacionar `APP_SECRET` invalida imediatamente todos os cookies `escala_session` ativos** (tokens `/equipe`, tokens de reset e API Tokens `Bearer` não são afetados).
- **`ADMIN_INITIAL_PASSWORD`:**
  - Banco novo: cria `admin` com `role = 'superadmin'` e `must_change_password = 0`.
  - Banco existente que subiu anteriormente com `admin123` + `must_change_password = 1`: promove a senha automaticamente no próximo boot e zera `must_change_password`.
  - Após o `admin` alterar a senha pela UI (`must_change_password = 0`): a variável não sobrescreve a senha escolhida.
  - Em bancos legados que ainda tinham `admin` com `role = 'admin'` (e nenhum `superadmin`), `init_db()` promove automaticamente o usuário `admin` a `superadmin`.
- **Cobrança recorrente Asaas v3 (`billing.py`, PR [#25](https://github.com/mrdanreal/escala-posto/pull/25)):**
  - `ASAAS_API_KEY`: chave da API v3 do Asaas (sandbox ou produção). Se vazia, a UI informa que a cobrança online ainda não está ativa (Cortesia Beta e Convites Beta continuam funcionando).
  - `ASAAS_ENV`: `sandbox` (padrão) ou `production`.
  - `ASAAS_WEBHOOK_TOKEN`: segredo configurado no webhook do Asaas e enviado no header `asaas-access-token` para `POST /api/billing/asaas/webhook` (retorna `403` se ausente no servidor e `401` se divergente).
  - `ASAAS_EMIT_NFSE`: `false` por padrão (não aciona emissão automática de NFS-e).
  - Desde o PR [#30](https://github.com/mrdanreal/escala-posto/pull/30), a UI e as mensagens de erro da API ao cliente não citam o provedor ("provedor de pagamento", "Assinatura Ativa"); para diagnóstico, procure `Asaas API error` nos logs do Railway. Após o pagamento, `GET /api/billing/status` traz `payment_pending` e a SPA revalida o status a cada 5s (e ao voltar o foco para a aba) até liberar sozinha, sem F5; se não liberar, conferir a chegada do webhook (§5.8).
- **Lançamento controlado / Soft-Launch (`SIGNUP_ORG_LIMIT`, PR [#34](https://github.com/mrdanreal/escala-posto/pull/34)):**
  - `SIGNUP_ORG_LIMIT`: inteiro `>= 0` que define o teto máximo de organizações **clientes** aceitas no cadastro público (`POST /api/signup`; padrão `0` = sem limite). A contagem exclui a organização técnica da plataforma vinculada a usuários `superadmin`.
  - **Precedência:** um valor salvo pelo painel Superadmin em *Parâmetros & Termos* (`app_settings.signup_org_limit` via `PUT /api/superadmin/settings`) **prevalece** sobre a env var `SIGNUP_ORG_LIMIT` em tempo real, sem exigir restart/redeploy (`0` no painel libera sem limite mesmo que a env var esteja configurada).
  - Convites beta nominais válidos (`beta_coupons`) fazem bypass do teto mesmo quando `signup_limit_reached: true`.

---

## 3. Backup e Restore

### 3.1 PostgreSQL (`DATABASE_URL` configurada)

#### Rotina automatizada a cada 6 horas (Cloudflare R2 + GitHub Actions)

Para atender **RPO = 6h** e **RTO = 6h** com cópia fora do Railway e conformidade LGPD (o repositório é público, portanto **nenhum** backup é salvo como artifact do GitHub):

- **Agendamento:** `.github/workflows/backup.yml` executa a cada 6 horas (`00h, 06h, 12h, 18h UTC` = `21h, 03h, 09h, 15h` Brasília) e também aceita disparo manual (*Run workflow*).
- **Fluxo:** detecta a versão principal do PostgreSQL no Railway → instala `pg_dump` compatível → valida o dump com `pg_restore --list` → criptografa com **AES-256-CBC (PBKDF2 200k iterações) + HMAC-SHA256** (`scripts/backup_r2.py`) → envia `.dump.enc` e `.meta.json` para bucket **privado** no Cloudflare R2 → aplica retenção de **30 dias** mantendo no mínimo os **8 backups mais recentes**.
- **Ensaio trimestral de restauração (1 clique):** `.github/workflows/backup-verify-restore.yml` baixa o backup mais recente do R2, valida HMAC/SHA-256, sobe um PostgreSQL efêmero da mesma versão, executa `pg_restore` e valida tabelas essenciais + `integrity_valid` SHA-256 das escalas publicadas — **sem imprimir dados pessoais nos logs**.

- **Status em produção (15/12/2026):** **ativo e validado ponta a ponta** com PostgreSQL no Railway (`airy-hope`) e bucket privado `escalaposto` no Cloudflare R2 (jurisdição **EU**, endpoint `https://<ACCOUNT_ID>.eu.r2.cloudflarestorage.com`). Ambos os workflows (`Backup PostgreSQL -> Cloudflare R2 (6h)` e `Ensaio de Restauração (Backup R2)`) foram executados com sucesso (**verdes**). O script `scripts/backup_r2.py` envia `User-Agent` explícito (`escala-posto-backup/1.0`) e extrai de forma segura o `<Code>` de erro S3/R2 ou bloqueio Cloudflare/WAF (PR [#20](https://github.com/mrdanreal/escala-posto/pull/20)).

**Configuração única (Cloudflare R2 + GitHub Secrets):**
1. No painel da **Cloudflare → R2**, crie um bucket **privado** (em produção: `escalaposto`, sem domínio público).
2. Em **R2 → Manage R2 API Tokens**, crie um token com permissão **Object Read & Write** restrito apenas a esse bucket. Anote `Account ID`, `Access Key ID` e `Secret Access Key`.
3. No **Railway → serviço Postgres → Connect / Variables**, copie a **URL pública** (`DATABASE_PUBLIC_URL`, host `*.proxy.rlwy.net:PORTA`) — **não** use `postgres.railway.internal`, que só funciona dentro da rede interna do Railway.
4. Gere uma chave forte de criptografia e **salve no seu cofre de senhas** (sem ela o backup é irrecuperável):
   ```bash
   python -c "import secrets; print(secrets.token_hex(32))"
   ```
5. No **GitHub → Settings → Secrets and variables → Actions → Repository secrets**, cadastre os 6 secrets:
   - `BACKUP_DATABASE_URL` (URL pública do Postgres no Railway)
   - `BACKUP_ENCRYPTION_KEY` (chave gerada no passo 4)
   - `R2_ACCOUNT_ID` — **atenção à jurisdição do bucket:** para buckets na jurisdição padrão informe `<ACCOUNT_ID>` (gera `https://<ACCOUNT_ID>.r2.cloudflarestorage.com`); **para buckets na jurisdição EU (como `escalaposto` em produção), informe `<ACCOUNT_ID>.eu`** para que `scripts/backup_r2.py` monte `https://<ACCOUNT_ID>.eu.r2.cloudflarestorage.com` (alternativamente, informe a URL completa via `R2_ENDPOINT`)
   - `R2_BUCKET` (em produção: `escalaposto`)
   - `R2_ACCESS_KEY_ID`
   - `R2_SECRET_ACCESS_KEY`
6. Em **GitHub → Actions → Backup PostgreSQL -> Cloudflare R2 (6h)**, clique em **Run workflow** e confirme que finalizou verde. Em seguida, rode **Ensaio de Restauração (Backup R2)** para validar o ciclo completo (validado verde em produção em 15/12/2026).

#### Restauração de emergência a partir do Cloudflare R2

Interrompa o serviço web no Railway antes de restaurar produção. Com as variáveis `R2_*`, `BACKUP_ENCRYPTION_KEY` e `TARGET_DATABASE_URL` exportadas:

```bash
# 1. Listar backups disponíveis no R2
python scripts/backup_r2.py list

# 2. Restaurar o mais recente (ou informe --key backups/postgres/escala-pg-....dump.enc)
python scripts/backup_r2.py restore --confirm-restore

# 3. Validar tabelas essenciais e integridade SHA-256 das escalas publicadas
python scripts/backup_r2.py verify-db
```

**Fallback manual (apenas `openssl` + `pg_restore`, sem o script Python):**
```bash
# Descriptografar .dump.enc baixado do painel do Cloudflare R2
export BACKUP_ENCRYPTION_KEY="<chave-do-cofre>"
openssl enc -d -aes-256-cbc -pbkdf2 -iter 200000 \
  -in escala-pg-YYYYMMDD-HHMMSSZ.dump.enc \
  -out escala-pg-YYYYMMDD-HHMMSSZ.dump \
  -pass env:BACKUP_ENCRYPTION_KEY

# Restaurar no banco destino
pg_restore --dbname="$DATABASE_URL" --clean --if-exists --no-owner --no-privileges \
  escala-pg-YYYYMMDD-HHMMSSZ.dump
```

#### Backup lógico manual (`pg_dump` direto)

```bash
pg_dump "$DATABASE_URL" --format=custom --no-owner --no-privileges \
  --file="escala-pg-$(date -u +%Y%m%d-%H%M%S).dump"
```
Após restaurar, reinicie o serviço web (`init_db()` é idempotente) e verifique `GET /api/superadmin/organizations` e `integrity_valid: true` nas escalas publicadas.

### 3.2 SQLite (`/data/escala.db`)

**Backup seguro (online):** não copie com `cp` durante escritas ativas; use a API de backup do SQLite via Python do próprio container:
```bash
python - <<'PY'
import sqlite3, datetime
ts = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%d-%H%M%S")
dst_path = f"/data/escala-backup-{ts}.db"
with sqlite3.connect("/data/escala.db") as src, sqlite3.connect(dst_path) as dst:
    src.backup(dst)
print("Backup concluído:", dst_path)
PY
```

Verifique integridade:
```bash
python -c "import sqlite3; c=sqlite3.connect('/data/escala-backup-YYYYMMDD-HHMMSS.db'); print(c.execute('PRAGMA integrity_check').fetchall())"
# Esperado: [('ok',)]
```

**Restore (SQLite):**
1. Pare o serviço web no Railway para fechar todas as conexões ao arquivo.
2. Renomeie o arquivo atual (`mv /data/escala.db /data/escala.db.broken-...`) e remova eventuais `-wal`/`-shm`.
3. Copie o backup validado para `/data/escala.db` e reinicie o serviço.
4. Guarde cópias dos backups **fora** do volume `/data` (falha do volume apaga banco e backups locais juntos).

---

## 4. Limitações Conhecidas em Produção (Importante para Suporte)

1. **SQLite sem `WAL` e sem `busy_timeout`:** quando rodando em SQLite, `database.get_conn()` ativa `PRAGMA foreign_keys = ON`, mas usa `journal_mode = DELETE` e timeout padrão (`5s`). Cada acesso ao `/equipe` atualiza `crew_access.last_seen_at`, podendo gerar `database is locked` sob escritas simultâneas — para múltiplos tenants simultâneos, **migre para PostgreSQL (`DATABASE_URL`)**.
2. **Sem pool de conexões PostgreSQL:** `database.get_conn()` abre uma nova conexão `psycopg2.connect(...)` por bloco `with get_conn()` e fecha no `__exit__`. Sob picos de tráfego elevados no PostgreSQL, monitore o limite `max_connections` do plano Railway.
3. **Webhooks e e-mails síncronos, sem fila e sem retry:** `_dispatch_webhook()` (`timeout=5s`) e `mailer.send_email()` (`Resend 8s`, `SMTP 10s`) rodam sincronamente dentro de `/signup`, `/forgot-password`, `/publish` e `/retify`. Se o provedor externo falhar, o resultado volta no JSON (ou log warning em `escala.mailer`) e não há reenvio automático.
4. **E-mail em `log_fallback` se sem credenciais:** sem `RESEND_API_KEY` nem `SMTP_HOST`, `mailer.py` retorna `{"sent": True, "provider": "log_fallback"}` e grava apenas no log e em `_dev_outbox` em memória — usuários não receberão o link de reset de senha na caixa de entrada.
5. **Rate limiting em memória:** `_login_failures` e `_public_rate_limits` ficam na RAM do processo e zeram a cada restart/deploy.
6. **Cache HTTP:** `security_headers_middleware` aplica `Cache-Control: no-cache` em `/`, `/app`, `/app/`, `/equipe` e `/static/*`, e `no-store` em `/api/*` e `/health`.
7. **Dependências externas no navegador:** `landing.html`, `index.html` e `crew.html` carregam Tailwind CSS CDN (`https://cdn.tailwindcss.com`) e Google Fonts.
8. **CPU do OR-Tools CP-SAT:** `generate_schedule` (`15s`) e `plan_schedule_repair` (`10s`, `8` workers) competem por CPU se várias organizações gerarem escalas simultaneamente na mesma instância.

---

## 5. Playbooks de Troubleshooting

### 5.1 `HTTP 429` no `/api/login`, `/api/signup` ou `/api/auth/forgot-password`
- **Causa:**
  - Login: 5 falhas em 5 min por `(IP, username)` ou 15 falhas em 5 min por `IP`.
  - Signup / Forgot-password: 10 tentativas em 5 min por `IP`.
- **Diagnóstico:** confirme que `--proxy-headers --forwarded-allow-ips=...` está ativo (conforme `railway.json`); caso contrário todos os clientes compartilham o IP interno do proxy.
- **Resolução:** aguardar 5 min ou, em emergência, reiniciar o container (limpa mapas em memória).

### 5.2 `HTTP 428 Precondition Required` — "Aceite obrigatório dos Termos de Uso e Marco Legal pendente"
- **Causa:** o usuário (`admin`, `gerente` ou `usuario`) ainda não aceitou a `active_terms_version` vigente em `app_settings` (ocorre em usuários migrados ou quando o `superadmin` incrementa `active_terms_version`). O `superadmin` é isento.
- **Resolução:** o usuário deve aceitar os termos pela UI (`POST /api/legal/accept`). Para auditoria, o `superadmin` consulta `GET /api/superadmin/legal-acceptances`.

### 5.3 `HTTP 403` — "Conta suspensa"
- **Causa:** a organização do usuário está com `organizations.status = 'suspended'`.
- **Resolução:** o `superadmin` reativa pelo painel global ou via `POST /api/superadmin/organizations/{org_id}/reactivate` (com opção de `extend_trial_days` ou novo `status`).

### 5.4 Usuário não recebe e-mail de recuperação de senha ou boas-vindas
- **Diagnóstico:**
  1. Confirme nos logs do Railway se aparece `[MAILER FALLBACK]` (significa que nem `RESEND_API_KEY` nem `SMTP_HOST` estão configurados) ou `Resend HTTP error` / `SMTP send error`.
  2. Verifique se o usuário tem `email` preenchido em `users` (`forgot-password` sempre retorna `200` genérico por segurança contra enumeração de contas).
  3. Verifique se `APP_BASE_URL` aponta para o domínio HTTPS correto (senão o link `#reset-token=...` pode sair com URL interna).
  4. Lembre que o token expira em **60 minutos** (`PASSWORD_RESET_TTL_MINUTES`) e é de uso único (`used_at`).

### 5.5 Perda de senha do `admin` (`superadmin`) — Lockout total
Via shell do serviço no Railway (funciona tanto em PostgreSQL quanto em SQLite):
```bash
python - <<'PY'
from database import get_conn, hash_password
nova_senha = "NOVA_SENHA_FORTE_AQUI"
with get_conn() as conn:
    conn.execute(
        "UPDATE users SET password_hash = ?, must_change_password = 1 WHERE username = 'admin'",
        (hash_password(nova_senha),),
    )
print("Senha do superadmin redefinida.")
PY
```

### 5.6 `sqlite3.OperationalError: database is locked`
- **Causa:** contenção de escrita em SQLite (ver seção 4.1) ou mais de 1 réplica usando `/data/escala.db`.
- **Resolução:** confirmar **1 réplica**, encerrar sessões `sqlite3` abertas manualmente e, para operação SaaS multi-tenant, migrar para PostgreSQL via `DATABASE_URL`.

### 5.7 `HTTP 400` — "Escala inviável" ou plano de reparo `feasible: false`
- **Verificações com o gerente:**
  1. Capacidade mínima 5x2 (cada frentista trabalha no máx. 5/7 dias; domingos `F 1x1`, `M 2x1`; férias/atestados abatem o teto semanal).
  2. OJ 360: com 2+ turnos incluindo turno noturno `> 6h` computadas, frentistas sem `fixed_shift` não podem pegar esse turno salvo `allow_8h_revezamento_cct=True`.
  3. **Carryover e fluxo condicional de virada (Etapa 1 e Etapa 2, PR [#36](https://github.com/mrdanreal/escala-posto/pull/36)):** conferir se `prev_consecutive_days`, `prev_sundays_streak`, `prev_last_shift_end_offset_min` (11h / janela 24h / Súmula 110 na `5x2` ou 36h na `12x36`) ou `prev_iso_week_days_worked`/`prev_iso_week_units_worked` (semana ISO parcial quando `start_date` não é segunda-feira) estão travando os primeiros dias ou o 1º domingo.
     - Na **Etapa 1**, sem escala anterior no sistema, o padrão é *"Começar do zero"*; só escolha *"Já existe uma escala rodando"* quando o posto vier de escala externa. Quando existe escala interna encerrada em `start_date - 1`, `GET /api/stations/{id}/carryover` prioriza `published` sobre `draft` e exibe alerta se a origem for um rascunho ainda não publicado.
     - Na **Etapa 2**, o bloco condicional *"Continuidade da escala anterior"* exibe avisos preventivos antes de gerar e oferece *"Zerar marcações"* (ou ajustar via *"Revisar ou ajustar na Etapa 2"* no modo automático).
     - Cada escala grava seu **`carryover_snapshot`** imutável em `schedules.result_json`: reparos mid-month, auditoria e `coverage_candidates` usam esse snapshot (isolados de edições posteriores em `employees.prev_*`). Para corrigir um carryover errado de rascunho ainda não publicado, ajuste as marcações na Etapa 2 e gere novamente.
  4. No reparo mid-month: conferir `timed_out` em `attempts`, remover células fixadas (`pinned`) conflitantes ou usar modo `coverage_gap` (Plano B com furo explícito).

### 5.8 `HTTP 402` ao configurar/testar webhook, chamar API Pull ou criar posto acima do limite do plano
- **Causa:** `stations.billing_status != 'active'` (padrão `'trial'`, ou `'past_due'`/`'suspended'` após inadimplência ou expiração de Cortesia Beta) nas rotas de integração paga, ou `COUNT(stations) >= organizations.max_stations` ao criar novo posto em `POST /api/stations` para conta cliente (`role="admin"`).
- **Resolução:** regularizar a assinatura recorrente via **Asaas** em *Plano & Assinatura* (`POST /api/billing/asaas/subscribe` + confirmação de webhook `PAYMENT_CONFIRMED`/`PAYMENT_RECEIVED`), ativar **Cortesia Beta** ou ajustar `max_stations` no painel Superadmin (`POST /api/superadmin/organizations/{org_id}/complimentary` ou `PUT /api/superadmin/organizations/{org_id}`), ou — em caso excepcional — atualizar `billing_status` em Integrações (`PUT /api/stations/{station_id}/integrations`).
- **Nota para `superadmin` (PR [#38](https://github.com/mrdanreal/escala-posto/pull/38)):** usuários com `role == "superadmin"` possuem `station_limit_exempt: true` (podem criar postos ilimitados e habilitar `billing_status = 'active'` no modal de integrações para testes, sem CTAs enganosos de contratação na UI); contas cliente (`role == "admin"`) permanecem sujeitas ao `HTTP 402`. Para validar a jornada de cliente real, testar em aba anônima com uma conta `admin` comum.

### 5.9 `HTTP 409` ao editar escala, retificar, aceitar termos ou enviar pedido no `/equipe`
Quatro causas distintas retornam `409`:
1. `PUT /api/schedules/{id}` em escala `published` (use `/retify` ou `/reopen`).
2. `/repair/plan` ou `/retify` alterando dia `< cutoff_date` (passado imutável — lance ausência retroativa primeiro em `/absences`).
3. `POST /api/signup` ou `POST /api/legal/accept` com `terms_version` desatualizada em relação a `app_settings.active_terms_version`.
4. `POST /api/crew/requests` com solicitação `pending` duplicada no mesmo tipo e período.

### 5.10 Webhook não chega no sistema externo
- Teste via `POST /api/stations/{station_id}/integrations/test-webhook` e inspecione `delivery` (`sent`, `http_status`, `error`).
- Causas frequentes: bloqueio SSRF (IP privado/localhost/DNS interno), timeout > 5s no receptor, erro na validação de `X-EscalaLegal-Signature: sha256=<hex>` sobre o corpo bruto, ou `auto_send` desativado / `billing_status != 'active'`.

### 5.11 Link `/equipe` perdido, vazado ou erro "Cadastro não encontrado"
- **Novo link / rotação:** `POST /api/stations/{station_id}/crew/{employee_id}/link` revoga automaticamente o anterior e gera um novo `/equipe#t=...`.
- **Revogação imediata (desligamento/vazamento):** `DELETE /api/stations/{station_id}/crew/{employee_id}/link`.
- **Cadastro não encontrado:** verifique se o `ext_id` do frentista foi alterado no salvamento de `PUT /api/stations/{id}/config`.

### 5.12 `integrity_valid: false` em escala publicada
- O `schedules.legal_hash` divergiu do recomputado por `compute_schedule_legal_hash()`. Investigue edição direta no banco em `result_json` ou regressão no esquema canônico `escala-legal-hash-v1` e compare contra `schedule_versions`.
- Desde o PR [#28](https://github.com/mrdanreal/escala-posto/pull/28), o esquema canônico inclui `"is_closed": true` **apenas** nos dias de posto fechado ([ADR-0011](adr/0011-posto-fechado-em-datas-especificas.md)); marcar ou desmarcar `is_closed` direto no `result_json` de escala publicada também quebra a integridade. O campo `carryover_snapshot` (PR [#36](https://github.com/mrdanreal/escala-posto/pull/36)) é aditivo em `result_json` e preserva a retrocompatibilidade dos hashes `v1`/`v2` de escalas anteriores.

### 5.13 Posto novo sem turnos/frentistas ou `HTTP 400` — "Cadastre ao menos 1 turno e 1 funcionário."
- **Causa:** desde o PR [#27](https://github.com/mrdanreal/escala-posto/pull/27), `POST /api/signup` e `POST /api/stations` criam o posto com **0 turnos e 0 frentistas** (comportamento esperado, não é perda de dados). `POST /api/stations/{station_id}/generate` responde `400` enquanto faltar turno ou frentista.
- **Resolução:** orientar o gerente a seguir o checklist *Configuração Inicial do Posto* em *Início & Fluxo* (ou a Etapa 2 do assistente / *Equipe & Turnos*), carregar o modelo sugerido Manhã + Tarde se quiser e **salvar**; a etapa de Turnos só fica concluída após o salvamento efetivo no banco.

### 5.14 Posto fechado: dia sem cobertura, erro `CLOSED_DAY_WORK` ou "Posto fechado nesta data"
- **Comportamento esperado (PR [#28](https://github.com/mrdanreal/escala-posto/pull/28)):** datas com `closed: true` em `stations.holidays_json` (checkbox **"Posto fechado nesta data"** no calendário da Etapa 3) saem com todos como `FECHADO`, sem exigir `min_staff`; no mural e no `/equipe` aparece o badge `FECHADO` e no REP-P o tipo `POSTO_FECHADO`.
- **`CLOSED_DAY_WORK` na auditoria:** alguém foi escalado manualmente num dia fechado. Remova a alocação ou desmarque o fechamento da data e gere/repare de novo.
- **"Posto fechado nesta data — não há necessidade de cobertura."** ao buscar cobertura (`coverage_candidates`): a data está fechada; não há o que cobrir.
- **Cliente diz que o posto abre naquela data:** conferir `holidays_json` do posto (`GET /api/stations/{station_id}/config`, campo `holidays[].closed`) e corrigir em `PUT /api/stations/{station_id}/holidays`. Escalas já publicadas só mudam via `/retify`.
- **Dúvida sobre desconto de salário/banco de horas em dia fechado:** o sistema não desconta nem compensa horas automaticamente; é decisão do empregador conforme CCT (risco **R-18**).

### 5.15 Cadastro público bloqueado (`HTTP 403` — vagas do lote atual preenchidas) ou ajuste emergencial de vagas (Soft-Launch)
- **Causa (PR [#34](https://github.com/mrdanreal/escala-posto/pull/34)):** a contagem de organizações clientes (excluindo organizações vinculadas a usuários `superadmin`) atingiu o teto ativo (`app_settings.signup_org_limit` ou, na ausência deste, `SIGNUP_ORG_LIMIT`). Na aba **Criar Conta** (`/app`), o visitante vê o aviso amigável com o `support_email` para lista de espera/convite, mantendo o campo de código de convite beta disponível.
- **Ajuste emergencial sem restart (recomendado):** no painel Superadmin → *Parâmetros & Termos* (ou `PUT /api/superadmin/settings` com `{"signup_org_limit": <N>}`), aumente o teto para abrir novas vagas, defina `0` para remover o limite, ou reduza o teto para pausar novos cadastros públicos orgânicos imediatamente. Acompanhe o uso em *Organizações* (`X / Y organizações`) ou via `GET /api/superadmin/settings` (`signup_org_count`, `signup_org_limit`, `signup_org_limit_source`, `signup_org_remaining`).
- **Atenção à precedência com `SIGNUP_ORG_LIMIT`:** alterar `SIGNUP_ORG_LIMIT` no Railway **não** sobrescreve um valor já salvo em `app_settings.signup_org_limit` (`signup_org_limit_source: "panel"`). Para emergências, ajuste pelo painel Superadmin; para voltar a herdar a env var, remova a chave `signup_org_limit` em `app_settings`.
- **Liberar um cliente específico com o lote público fechado:** gere um **Convite Beta** (`beta_coupons`) no painel Superadmin e envie `/app?convite=CODIGO` — convites beta nominais válidos continuam permitidos mesmo com o limite público atingido (desde que `public_signup_enabled` permaneça `true`).
