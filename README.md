# Escala Legal 5x2 — SaaS Multi-Tenant & Multi-Posto

Sistema web SaaS multi-tenant e multi-posto para geração otimizada, auditoria trabalhista, retificação versionada e distribuição de escalas 5x2 para frentistas de postos de combustíveis no Brasil, em conformidade com a **CLT**, **EC nº 141/2026**, **Portaria MTE nº 2.041/2026** e jurisprudência do **TST**.

---

## Principais Capacidades

- **SaaS Multi-Tenant (`organizations`) & Painel Superadmin:** cadastro público self-service (`/api/signup`) com trial configurável, campanhas promocionais (`promo_campaigns`), suspensão/reativação imediata de organizações, parâmetros globais (`app_settings`) e isolamento estrito por `organization_id`.
- **Marco Legal Trabalhista e Termos de Uso auditáveis (`legal.py`):** aceite obrigatório versionado (`DEFAULT_TERMS_VERSION = "2026.1"`, gate `HTTP 428` ao atualizar versão) registrado com usuário, organização, timestamp UTC, IP e User-Agent em `legal_acceptances`.
- **Gestão multi-posto com RBAC:** perfis `superadmin` (administração global da plataforma), `admin` (administrador da organização), `gerente` (1 ou vários postos da organização via N:N em `user_stations`) e `usuario` (somente leitura nos postos vinculados).
- **Motor de otimização CP-SAT (`solver.py`):** escalas de 30 a 90 dias garantindo teto semanal escalonado (`44h`/`42h`/`40h`), máximo de 6 dias consecutivos (OJ 410), rodízio de domingos por gênero (`F 1x1`, `M 2x1`), interjornada de 11h, Súmula 110 (`35h`/`59h`), janela móvel de 24h, hora noturna reduzida (`52m30s` em aritmética inteira `7/8`), OJ 360, feriados por posto e abatimento proporcional de férias/atestados sem perda de DSR.
- **Publicação congelada (*tempus regit actum*) e Laudo CLT SHA-256:** bloqueia publicação com erros trabalhistas, congela snapshot da escala sob `LEGAL_RULESET_VERSION` e grava assinatura determinística SHA-256 (`legal_hash`).
- **Reparo mid-month e retificação versionada (`repair.py`):** assistente de cobertura pontual, escada de reparo automático (`minimal` → `flex_fixed` → `coverage_gap` / `regenerate`) preservando o passado imutável, histórico de versões (`schedule_versions`) e cálculo automático de *"quem precisa ser avisado"* com alerta de urgência (`< 48h`).
- **App da Equipe (`/equipe`):** interface mobile sem senha por link pessoal (`/equipe#t=<token>`), consulta da escala oficial publicada, avisos com registro de ciência (`acknowledged_at`) e solicitações de folga/férias/troca/atestado aprovadas pelo gerente.
- **E-mail Transacional (`mailer.py`), Exportações e Integrações:** envio real via **Resend**, **SMTP** ou fallback em log (boas-vindas, recuperação de senha com token expirável de 60 min e notificação de escala publicada/retificada), exportações por competência mensal (`YYYY-MM`) em JSON (`schema_version 1.1`), CSV Folha e CSV REP-P, além de API Pull (`Bearer`) e Webhooks assinados (`HMAC-SHA256`) com proteção SSRF (gate comercial `HTTP 402`).

---

## Stack Tecnológica

- **Backend:** Python 3.12, FastAPI, Uvicorn, Pydantic v2
- **Otimização:** Google OR-Tools (`cp_model` / CP-SAT)
- **Persistência (dual backend):** **PostgreSQL** (`psycopg2-binary` via `DATABASE_URL`) ou **SQLite3** nativo (`<DATA_DIR>/escala.db`, padrão local/single-instance)
- **E-mail Transacional:** Resend API (`RESEND_API_KEY`), SMTP (`SMTP_HOST`) ou `log_fallback` em desenvolvimento
- **Frontend:** HTML + Tailwind CSS (CDN) + Vanilla JS (sem build step) — Landing Page pública (`/`), SPA de gestão (`/app`) e App da Equipe (`/equipe`)
- **Testes:** `pytest` + `httpx` (FastAPI `TestClient`) — **46 testes**
- **Deploy:** Railway (`railway.json`, builder `RAILPACK`, PostgreSQL gerenciado ou Volume `/data`)

---

## Mapa do Repositório

| Caminho | Responsabilidade |
| --- | --- |
| `main.py` | Aplicação FastAPI (**69 rotas HTTP**), middleware de segurança, rate limit em memória (login/signup/forgot-password), autenticação (cookie, crew token, API token), RBAC multi-tenant, painel superadmin, Marco Legal (`428`), recuperação de senha, carryover, publicação, retificação, exportações e webhooks. |
| `database.py` | Camada de acesso dual **SQLite / PostgreSQL** (tradutor SQL `?` → `%s`, `RETURNING id`, `ON CONFLICT DO NOTHING`), `DATA_DIR`/`.secret_key`, hash PBKDF2-HMAC-SHA256, DDL das **15 tabelas**, migrações inline (incluindo migração do `CHECK(role)` no SQLite para `superadmin`) e seed inicial. |
| `solver.py` | Regras CLT/EC 141 (`LEGAL_RULESET_VERSION`), cálculo de turno e hora noturna (`7/8`), gerador CP-SAT (`generate_schedule`), auditoria (`audit_schedule_consistency`), laudo de 10 regras, agrupamento por competência e assinatura SHA-256. |
| `repair.py` | Reparo mid-month em CP-SAT (`plan_schedule_repair`), assistente de cobertura pontual (`coverage_candidates`) e diff por funcionário (`diff_schedules`). |
| `legal.py` | Texto estruturado e versionado do Marco Legal Trabalhista e Termos de Uso (`DEFAULT_TERMS_VERSION = "2026.1"`). |
| `mailer.py` | Provedor transacional de e-mail (Resend, SMTP ou `log_fallback` com `_dev_outbox`): boas-vindas, reset de senha e notificação de escala publicada/retificada. |
| `static/landing.html`, `static/landing.js` | Landing Page pública servida em `/` (proposta de valor 5x2/12x36, EC 141/2026, tabela de planos Mensal/Anual -20%, FAQ e CTAs para `/app`). |
| `static/index.html`, `static/app.js`, `static/styles.css` | SPA de gestão servida em `/app` (Login/Signup/Reset de senha, modal de Marco Legal, Início, Wizard Nova Escala, Escala & Mural, Reparo/Retificação, Férias & Atestados, Equipe & Turnos, Histórico, Administração e Painel Superadmin). |
| `static/crew.html`, `static/crew.js` | App mobile da equipe servido em `/equipe`. |
| `tests/test_solver.py` | 14 testes unitários do motor CP-SAT, auditoria CLT, laudo de 10 regras, competências e SHA-256. |
| `tests/test_api.py` | 13 testes de integração de API (migração, RBAC, proxy/rate limit, CPF mod11, férias CLT, congelamento, exportações, webhooks e gate `402`). |
| `tests/test_phase2_saas.py` | 7 testes da Fase 2 SaaS (isolamento multi-tenant, superadmin vs admin, signup + cupons, suspensão/reativação, aceite de Marco Legal `428`, reset de senha + mailer, migração SQLite e tradutor PostgreSQL). |
| `tests/test_repair_flow.py` | 4 testes de integração do reparo mid-month, retificação versionada, `/equipe` e isolamento de usuário sem posto. |
| `tests/test_backup.py` | 8 testes unitários e de integração local da rotina de backup criptografado R2/S3 (URL Postgres, AES-256 + HMAC, SigV4 e retenção). |
| `scripts/backup_r2.py` | CLI de backup criptografado (`pg_dump` → AES-256/HMAC → Cloudflare R2), restauração e verificação de integridade SHA-256 (stdlib pura para backup/restore). |
| `popular_teste.py` | Script **destrutivo** de demonstração/desenvolvimento (apaga dados e gera 4 postos fictícios). **Nunca executar em produção.** |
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
- **Painel de gestão:** `http://127.0.0.1:8000/`
- **App da Equipe:** `http://127.0.0.1:8000/equipe#t=<TOKEN_GERADO_PELO_GERENTE>`
- **Swagger / OpenAPI:** `http://127.0.0.1:8000/docs`

> No primeiro boot sem `ADMIN_INITIAL_PASSWORD`, o usuário inicial nasce como **`superadmin`** com login `admin` / `admin123` (`must_change_password = 1`).

### Executando os Testes (46 testes)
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
| `PORT` | Automática (Railway) | `8000` (local) | Porta TCP usada no `startCommand` do `railway.json`. |

---

## Documentação Técnica (`docs/`)

| Documento | Quando consultar |
| --- | --- |
| **[`docs/RUNBOOK.md`](docs/RUNBOOK.md)** | Deploy no Railway (PostgreSQL vs SQLite), backup/restore, configuração de e-mail (Resend/SMTP), limitações conhecidas e playbooks de troubleshooting (`402`/`409`/`428`/`429`, lockout, suspensão de tenant, `database is locked`, CP-SAT, webhooks, `/equipe`). |
| **[`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md)** | Visão arquitetural multi-tenant, ciclo de vida da escala, os 4 modelos de autenticação/segurança, matriz RBAC (`superadmin`/`admin`/`gerente`/`usuario`), Marco Legal e mapa do frontend (`app.js` / `crew.js`). |
| **[`docs/DATABASE.md`](docs/DATABASE.md)** | Camada dual SQLite/PostgreSQL, schema das **15 tabelas**, payloads JSON, migrações inline e invariantes críticos (`ext_id`, `legal_hash`, *tempus regit actum*, isolamento `organization_id`). |
| **[`docs/API.md`](docs/API.md)** | Referência completa das **69 rotas HTTP** (incluindo Signup, Marco Legal, Reset de Senha e Superadmin), códigos de erro, exportações (`schema_version 1.1`, CSV Folha/REP-P), API Pull e validação HMAC de webhooks. |
| **[`docs/SOLVER.md`](docs/SOLVER.md)** | Regras CLT/EC 141 (`LEGAL_RULESET_VERSION`), aritmética noturna `7/8`, modelagem CP-SAT de `solver.py` e `repair.py`, pesos e evolução segura das regras. |
| **[`docs/adr/`](docs/adr/README.md)** | Registro de decisões de arquitetura (ADRs): por que monolito, CP-SAT, SQL dual, hash SHA-256, gate `402`, token da equipe e propostas em aberto. |

## Gestão do Projeto e Processo

| Documento | Quando consultar |
| --- | --- |
| **[`docs/gestao/`](docs/gestao/README.md)** | Governança (atores, RACI, cadência), matriz de riscos, releases/ambientes/rollback/RPO-RTO, suporte e SLA, LGPD e KPIs. |
| **[`CONTRIBUTING.md`](CONTRIBUTING.md)** | Fluxo de branches e PRs, Definition of Ready, Definition of Done, convenção de commits e revisão. |
| **[`CHANGELOG.md`](CHANGELOG.md)** | Histórico de versões, incluindo atualizações legais e de Termos. |
| **[`SECURITY.md`](SECURITY.md)** | Reporte de vulnerabilidades, rotação de segredos e resposta a incidentes de segurança. |
