# Escala Legal — SaaS Multi-Tenant & Multi-Posto

Sistema web SaaS multi-tenant e multi-posto para geração otimizada, auditoria trabalhista, retificação versionada e distribuição de escalas **5x2**, **12x36** (Art. 59-A CLT) e **convivência mista 5x2 + 12x36** para frentistas de postos de combustíveis no Brasil, em conformidade com a **CLT**, **EC nº 141/2026**, **Portaria MTE nº 2.041/2026**, **Portaria MTP nº 671/2021 (REP-P)** e jurisprudência do **TST**.

---

## Principais Capacidades

- **SaaS Multi-Tenant (`organizations`), Soft-Launch & Painel Superadmin:** cadastro público self-service (`/api/signup`) com trial configurável, teto configurável de organizações para soft-launch (`SIGNUP_ORG_LIMIT` / `app_settings.signup_org_limit`) com fila de espera real (`waitlist_leads`), campanhas promocionais (`promo_campaigns`), Cortesia Beta e Convites Beta (`beta_coupons`), cobrança recorrente via **Asaas v3** (`billing.py`), suspensão/reativação imediata de organizações, parâmetros globais (`app_settings`), isenção explícita de limite de postos para `superadmin` e isolamento estrito por `organization_id`.
- **Marco Legal Trabalhista e Termos de Uso auditáveis (`legal.py`):** aceite obrigatório versionado (`DEFAULT_TERMS_VERSION = "2026.2"`, gate `HTTP 428` ao atualizar versão) registrado com usuário, organização, timestamp UTC, IP e User-Agent em `legal_acceptances`.
- **Gestão multi-posto com RBAC:** perfis `superadmin` (administração global da plataforma, isento do limite de postos por plano), `admin` (administrador da organização), `gerente` (1 ou vários postos da organização via N:N em `user_stations`) e `usuario` (somente leitura nos postos vinculados).
- **Motor de otimização CP-SAT (`solver.py`):** escalas de 30 a 90 dias em `5x2`, `12x36` ou modo misto garantindo teto semanal escalonado (`44h`/`42h`/`40h`), máximo de 6 dias consecutivos (OJ 410) com penalidade leve contra blocos de 6 dias na `5x2`, rodízio de domingos por gênero (`F 1x1`, `M 2x1`), interjornada de 11h, Súmula 110 (`35h`/`59h`), descanso ininterrupto de 36h na `12x36`, janela móvel de 24h, hora noturna reduzida (`52m30s` em aritmética inteira `7/8`) + Súmula 60 II TST, OJ 360, reforço desejado `seg`–`dom`, posto fechado em datas específicas, feriados nacionais pré-marcados, virada condicional de escala externa com `carryover_snapshot` e abatimento proporcional de férias/atestados sem perda de DSR.
- **Publicação congelada (*tempus regit actum*) e Laudo CLT SHA-256:** bloqueia publicação com erros trabalhistas, congela snapshot da escala sob `LEGAL_RULESET_VERSION` (`CLT-EC141-2026.2`) e grava assinatura determinística SHA-256 dual (`escala-legal-hash-v1` para `5x2` puro / `escala-legal-hash-v2` com `12x36`).
- **Reparo mid-month e retificação versionada (`repair.py`):** assistente de cobertura pontual, escada de reparo automático (`minimal` → `flex_fixed` → `coverage_gap` / `regenerate`) respeitando isolamento `5x2`/`12x36`, `carryover_snapshot` e passado imutável, histórico de versões (`schedule_versions`) e cálculo automático de *"quem precisa ser avisado"* com alerta de urgência (`< 48h`).
- **App da Equipe (`/equipe`):** interface mobile sem senha por link pessoal (`/equipe#t=<token>`), consulta da escala oficial publicada, avisos com registro de ciência (`acknowledged_at`) e solicitações de folga/férias/troca/atestado aprovadas pelo gerente.
- **E-mail Transacional (`mailer.py`), Exportações e Integrações:** envio real via **Resend**, **SMTP** ou fallback em log (boas-vindas, recuperação de senha com token expirável de 60 min, avisos *best-effort* da fila de espera `waitlist_leads` e notificação de escala publicada/retificada), exportações por competência mensal (`YYYY-MM`) em JSON (`schema_version 1.2`), CSV Folha e CSV REP-P, além de API Pull (`Bearer`) e Webhooks assinados (`HMAC-SHA256`) com proteção SSRF (gate comercial `HTTP 402`).

---

## Stack Tecnológica

- **Backend:** Python 3.12, FastAPI, Uvicorn, Pydantic v2
- **Otimização:** Google OR-Tools (`cp_model` / CP-SAT)
- **Persistência (dual backend):** **PostgreSQL** (`psycopg2-binary` via `DATABASE_URL`) ou **SQLite3** nativo (`<DATA_DIR>/escala.db`, padrão local/single-instance)
- **Cobrança & E-mail Transacional:** Asaas API v3 (`billing.py`), Resend API (`RESEND_API_KEY`), SMTP (`SMTP_HOST`) ou `log_fallback` em desenvolvimento
- **Frontend:** HTML + Tailwind CSS (CDN) + Vanilla JS (sem build step) — Landing Page pública (`/`), SPA de gestão (`/app`) e App da Equipe (`/equipe`)
- **Testes:** `pytest` + `httpx` (FastAPI `TestClient`) — **158 testes** em 17 arquivos
- **Deploy:** Railway (`railway.json`, builder `RAILPACK`, PostgreSQL gerenciado ou Volume `/data`)

---

## Mapa do Repositório

| Caminho | Responsabilidade |
| --- | --- |
| `main.py` | Aplicação FastAPI (**112 rotas HTTP** / 107 handlers, incluindo `GET/HEAD /health`, trava `HTTP 402` de vencimento de trial/cortesia/inadimplência `past_due`, limites comerciais por plano contra mega-posto e posto giratório em 30 dias, auto-recuperação de cliente de cobrança, reset administrativo `POST /api/superadmin/organizations/{org_id}/reset-billing`, coleta de Feedback Beta `beta_feedback`, fila de espera `waitlist_leads`, painel de lançamento `GET /api/superadmin/launch-overview`, suporte in-app `support_requests` e pagamento Pix nativo `GET /api/billing/pix-qrcode`), middleware de segurança (`no-store` em `/api/*` e `/health`), rate limit em memória (login/signup/waitlist/support/feedback/forgot-password), autenticação (cookie, crew token, API token) com `users.last_login_at`, RBAC multi-tenant, painel superadmin (Lançamento, Suporte, Feedback Beta, Contas, Fila de Espera, Convites Beta, Campanhas e Parâmetros), teto configurável de soft-launch, cobrança/webhook Asaas v3, Marco Legal (`428`), recuperação de senha, carryover (`published` > `draft` + `carryover_snapshot`), publicação, retificação, exportações e webhooks. |
| `billing.py` | Cliente HTTP Asaas v3 (`sandbox`/`production`) incluindo `GET /payments/{id}/pixQrCode` sem body (`payload=None`), seleção de cobrança Pix pendente (`find_pending_pix_payment`), detecção de erro de cliente inválido (`is_invalid_customer_error`), catálogo de planos (*Posto Único*, *Rede* e *Corporativo*) com limites comerciais (`get_plan_limits`: frentistas/posto, turnos/posto e frentistas distintos em 30 dias), sincronização de `stations.billing_status` via webhook (`asaas-access-token`) e gate comercial `HTTP 402`. |
| `database.py` | Camada de acesso dual **SQLite / PostgreSQL** (tradutor SQL `?` → `%s`, `RETURNING id`, `ON CONFLICT DO NOTHING`, `check_db_connection()`), `DATA_DIR`/`.secret_key`, hash PBKDF2-HMAC-SHA256, DDL das **19 tabelas** (incluindo `beta_coupons`, `waitlist_leads`, `support_requests` e `beta_feedback`), migrações aditivas inline (incluindo `users.last_login_at` e `organizations.feedback_email_sent_at`) e seed inicial (`admin` como `superadmin`). |
| `solver.py` | Regras CLT/EC 141 (`LEGAL_RULESET_VERSION = "CLT-EC141-2026.2"`), regimes `5x2` e `12x36`, cálculo de turno e hora noturna (`7/8`) + Súmula 60 II, fronteira CLT e `carryover_snapshot`, gerador CP-SAT (`generate_schedule`), auditoria (`audit_schedule_consistency`), laudo de 10/13 regras, agrupamento por competência e assinatura SHA-256 dual (`v1`/`v2`). |
| `repair.py` | Reparo mid-month em CP-SAT (`plan_schedule_repair`) com isolamento `5x2`/`12x36` e fronteira via `carryover_snapshot`, assistente de cobertura pontual (`coverage_candidates`) e diff por funcionário (`diff_schedules`). |
| `legal.py` | Texto estruturado e versionado do Marco Legal Trabalhista e Termos de Uso (`DEFAULT_TERMS_VERSION = "2026.2"`). |
| `mailer.py` | Provedor transacional de e-mail (Resend, SMTP ou `log_fallback` com `_dev_outbox`): boas-vindas, reset de senha, avisos *best-effort* da fila de espera (`waitlist_leads`), suporte e Feedback Beta (resumo para suporte + convite cordial com deep-link `/app#feedback`) e notificação de escala publicada/retificada. |
| `static/landing.html`, `static/landing.js`, `static/splash.js`, `static/media/` | Landing Page pública servida em `/` (proposta de valor 5x2/12x36, EC 141/2026, tabela de planos Mensal/Anual -20%, prazo de trial dinâmico via `data-trial-days`, FAQ, CTAs para `/app` coerentes com fila de espera e vídeo de splash 720p sob demanda e automático para visitantes do Google Ads / `?splash=1`). |
| `static/index.html`, `static/app.js`, `static/styles.css` | SPA de gestão servida em `/app` (Login/Signup/Fila de Espera/Reset de senha, modal de Marco Legal, banners de contagem regressiva e trava de vencimento do trial/cortesia + modal `402`, modal rápido de Feedback Beta com deep-link `/app#feedback`, barra *"Próximo passo"*, Início, Wizard Nova Escala, Escala & Mural, Reparo/Retificação, Férias & Atestados, Equipe & Turnos, Histórico, Plano & Assinatura com **Pix nativo na tela — QR Code + Copia e Cola**, Administração e Painel Superadmin com abas *Lançamento*, *Suporte*, *Feedback Beta*, *Contas* e *Fila de Espera*). |
| `static/crew.html`, `static/crew.js` | App mobile da equipe servido em `/equipe`. |
| `tests/` | **171 testes automatizados** em 18 arquivos: `test_solver.py` (28), `test_api.py` (21), `test_billing_asaas_beta.py` (15), `test_overview_ui.py` (11), `test_backup.py` (10), `test_billing_security_guards_and_reset.py` (10), `test_phase2_saas.py` (9), `test_beta_trial_lock_and_feedback.py` (9), `test_ux_conducao.py` (8), `test_health_and_seed_guard.py` (7), `test_ui_ctas.py` (7), `test_repair_flow.py` (6), `test_signup_org_limit.py` (6), `test_waitlist.py` (6), `test_landing_and_routing.py` (5), `test_virada_escala_externa.py` (5), `test_launch_dashboard_and_support.py` (5) e `test_splash_video.py` (3). |
| `scripts/backup_r2.py` | CLI de backup criptografado (`pg_dump` → AES-256/HMAC → Cloudflare R2), restauração e verificação de integridade SHA-256 (stdlib pura para backup/restore). |
| `popular_teste.py` | Script **destrutivo** de demonstração/desenvolvimento (apaga dados e gera 4 postos fictícios). **Nunca executar em produção** — trava ativa bloqueia execução com `DATABASE_URL` definida (exit code `1`), salvo dupla confirmação explícita em dev/homologação (`ALLOW_DESTRUCTIVE_SEED=I_UNDERSTAND python popular_teste.py --allow-database-url`). |
| `railway.json`, `.python-version`, `requirements.txt`, `pytest.ini` | Configuração de runtime, dependências, testes e deploy no Railway. |
| `iniciar.bat` | Atalho de execução local no Windows (`.venv\Scripts\python.exe`). |
| `docs/` | Documentação técnica completa de arquitetura, banco, API, motor CLT e runbook de produção; `docs/adr/` (decisões) e `docs/gestao/` (gestão do projeto). |
| `.github/` | CI (`ci.yml`), backup automatizado 6h para Cloudflare R2 (`backup.yml`), ensaio de restauração (`backup-verify-restore.yml`), template de PR, templates de issue e `CODEOWNERS`. |

---

## Execução Local

### Pré-requisitos
- Python **3.12** (64-bit).

### Linux / macOS
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env  # opcional: ajuste variáveis antes de exportar no shell
python -m uvicorn main:app --host 127.0.0.1 --port 8000 --reload
```

### Windows (PowerShell)
```powershell
py -3.12 -m venv .venv
.venv\Scripts\pip install -r requirements.txt
.\iniciar.bat
# ou manualmente:
.venv\Scripts\python.exe -m uvicorn main:app --host 127.0.0.1 --port 8000 --reload
```

Acesse:
- **Landing Page pública:** `http://127.0.0.1:8000/`
- **Painel de gestão (SPA):** `http://127.0.0.1:8000/app`
- **App da Equipe:** `http://127.0.0.1:8000/equipe#t=<TOKEN_GERADO_PELO_GERENTE>`
- **Healthcheck (app + banco):** `http://127.0.0.1:8000/health` (`GET` / `HEAD`)
- **Swagger / OpenAPI:** `http://127.0.0.1:8000/docs`

> No primeiro boot sem `ADMIN_INITIAL_PASSWORD`, o usuário inicial nasce como **`superadmin`** com login `admin` / `admin123` (`must_change_password = 1`).

### Executando os Testes (155 testes)
```bash
python -m pytest -v
```

> No Windows, se ocorrer `PermissionError` no diretório temporário do sistema:
> `python -m pytest -v --basetemp .pytest-tmp -p no:cacheprovider` (e remova `.pytest-tmp` ao terminar).

---

## Variáveis de Ambiente

Veja o template completo em [`.env.example`](.env.example).

| Variável | Obrigatória em Prod | Padrão | Descrição |
| --- | --- | --- | --- |
| `DATABASE_URL` | Recomendada (SaaS) | Vazio (usa SQLite) | URL PostgreSQL (`postgresql://...` ou `postgres://...`). Quando definida, ativa o backend PostgreSQL via `psycopg2-binary`. |
| `DATA_DIR` | Sim se SQLite (`/data`) | `.` | Diretório de `escala.db` e `.secret_key` (fallback). Obrigatório apontar para volume `/data` no Railway quando usar SQLite. |
| `APP_SECRET` | **Sim** | `<DATA_DIR>/.secret_key` | Segredo HMAC-SHA256 dos cookies `escala_session`. Gere com `python -c "import secrets; print(secrets.token_hex(32))"`. |
| `ADMIN_INITIAL_PASSWORD` | **Sim** | `admin123` (`must_change_password=1`) | Senha inicial do `admin` (`superadmin`). Promove automaticamente se ainda estiver com `admin123` + `must_change_password=1`; nunca sobrescreve após troca pela UI. |
| `APP_BASE_URL` | Recomendada | `request.base_url` | URL pública base usada nos links de recuperação de senha enviados por e-mail (ex.: `https://app.escalalegal.com.br`). |
| `MAIL_FROM` | Opcional | `Escala Legal <no-reply@escalalegal.com.br>` | Remetente dos e-mails transacionais (`mailer.py`). |
| `RESEND_API_KEY` | Opcional (ou SMTP) | Vazio | Chave da API Resend (`https://api.resend.com/emails`). Tem prioridade sobre SMTP. |
| `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `SMTP_USE_TLS`, `SMTP_USE_SSL` | Opcional (ou Resend) | Porta `587`, TLS `true`, SSL `false` | Configuração SMTP alternativa quando `RESEND_API_KEY` não está definida. Se nenhum provedor for configurado, usa `log_fallback`. |
| `ASAAS_API_KEY`, `ASAAS_ENV`, `ASAAS_WEBHOOK_TOKEN`, `ASAAS_EMIT_NFSE` | Opcional (Cobrança) | `sandbox`, `false` | Credenciais e ambiente da cobrança recorrente (`billing.py`). Deixe `ASAAS_API_KEY` vazio para rodar sem cobrança online. |
| `BILLING_ALLOWED_METHODS` | Opcional | `PIX` | Métodos de pagamento habilitados no checkout (lista separada por vírgula entre `PIX`, `BOLETO` e `CREDIT_CARD`, em ordem canônica; fallback seguro para `PIX` se vazia ou inválida). Use `PIX,BOLETO,CREDIT_CARD` para reabilitar Boleto e Cartão sem alterar código. |
| `PORT` | Automática (Railway) | `8000` (local) | Porta TCP usada no `startCommand` do `railway.json`. |

---

## Documentação Técnica (`docs/`)

| Documento | Quando consultar |
| --- | --- |
| **[`docs/RUNBOOK.md`](docs/RUNBOOK.md)** | Deploy no Railway (PostgreSQL vs SQLite), backup/restore, configuração de e-mail (Resend/SMTP), limitações conhecidas e playbooks de troubleshooting (`402`/`409`/`428`/`429`, lockout, suspensão de tenant, `database is locked`, CP-SAT, webhooks, `/equipe`). |
| **[`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md)** | Visão arquitetural multi-tenant, ciclo de vida da escala, os 4 modelos de autenticação/segurança, matriz RBAC (`superadmin`/`admin`/`gerente`/`usuario`), Marco Legal e mapa do frontend (`app.js` / `crew.js`). |
| **[`docs/DATABASE.md`](docs/DATABASE.md)** | Camada dual SQLite/PostgreSQL, schema das **18 tabelas** (incluindo `waitlist_leads` e `support_requests`), payloads JSON, migrações inline (`users.last_login_at`) e invariantes críticos (`ext_id`, `legal_hash`, *tempus regit actum*, isolamento `organization_id`). |
| **[`docs/API.md`](docs/API.md)** | Referência da API REST (**95 rotas HTTP** na aplicação — incluindo `GET/HEAD /health`, Signup, Fila de Espera `waitlist_leads`, Painel de Lançamento, Suporte in-app `support_requests`, Marco Legal, Reset de Senha, Cobrança Asaas e Superadmin), códigos de erro, exportações (`schema_version 1.2`, CSV Folha/REP-P), API Pull e validação HMAC de webhooks. |
| **[`docs/SOLVER.md`](docs/SOLVER.md)** | Regras CLT/EC 141 (`LEGAL_RULESET_VERSION`), aritmética noturna `7/8`, modelagem CP-SAT de `solver.py` e `repair.py`, pesos e evolução segura das regras. |
| **[`docs/adr/`](docs/adr/README.md)** | Registro de decisões de arquitetura (ADRs): por que monolito, CP-SAT, SQL dual, hash SHA-256, gate `402`, token da equipe e propostas em aberto. |

## Gestão do Projeto e Processo

| Documento | Quando consultar |
| --- | --- |
| **[`docs/gestao/`](docs/gestao/README.md)** | Governança (atores, RACI, cadência), matriz de riscos, releases/ambientes/rollback/RPO-RTO, suporte e SLA, LGPD e KPIs. |
| **[`CONTRIBUTING.md`](CONTRIBUTING.md)** | Fluxo de branches e PRs, Definition of Ready, Definition of Done, convenção de commits e revisão. |
| **[`CHANGELOG.md`](CHANGELOG.md)** | Histórico de versões, incluindo atualizações legais e de Termos. |
| **[`SECURITY.md`](SECURITY.md)** | Reporte de vulnerabilidades, rotação de segredos e resposta a incidentes de segurança. |
