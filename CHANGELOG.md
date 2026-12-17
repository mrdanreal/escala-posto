# Changelog

Todas as mudanças relevantes do Escala Legal 5x2 são registradas aqui.
Formato baseado em [Keep a Changelog](https://keepachangelog.com/pt-BR/1.1.0/) e [Versionamento Semântico](https://semver.org/lang/pt-BR/) — regras em [`docs/gestao/RELEASES-E-AMBIENTES.md`](docs/gestao/RELEASES-E-AMBIENTES.md).

Categorias: **Adicionado**, **Alterado**, **Corrigido**, **Removido**, **Segurança** e **Atualização Legal** (mudança de `LEGAL_RULESET_VERSION` ou da versão dos Termos/Marco Legal).

> As versões de `0.1.0` a `0.6.1` foram atribuídas retroativamente a partir do histórico de PRs; as tags `v0.1.0` a `v0.6.1` foram criadas sobre os commits indicados.

---

## [Não lançado]

### Adicionado
- **Fila de espera real (`waitlist_leads`) quando `signup_org_limit` é atingido** ([#41](https://github.com/mrdanreal/escala-posto/pull/41)) (`database.py`, `main.py`, `mailer.py`, `static/index.html`, `static/app.js`, `static/landing.js`, `tests/test_waitlist.py`):
  - Nova tabela idempotente `waitlist_leads` compatível com SQLite e PostgreSQL (`_PG_ID_TABLES` + `CHECK(status IN ('pending', 'contacted', 'invited', 'archived'))`) com comportamento idempotente case-insensitive por `email` enquanto `status = 'pending'`.
  - Novo endpoint público `POST /api/public/waitlist` com rate limit por IP (`MAX_WAITLIST_PER_IP`), validação de nome, posto, e-mail e WhatsApp opcional, persistência idempotente e envio de e-mail *best-effort* (aviso ao `support_email` configurado em `app_settings` + confirmação acolhedora ao interessado, sem nunca falhar a requisição caso o mailer falhe ou não esteja configurado), preservando `POST /api/signup` retornando `HTTP 403` sem convite beta válido.
  - Novos endpoints protegidos por `require_superadmin`: `GET /api/superadmin/waitlist`, `PUT /api/superadmin/waitlist/{lead_id}` e `DELETE /api/superadmin/waitlist/{lead_id}`.
  - Interface dedicada de **Fila de Espera** em `/app#signup` quando `signup_limit_reached === true` (com card de confirmação, alternância clara para *"Já tenho um código de convite beta"* e deep-link `?convite=` direto para o cadastro beta), aba **Fila de Espera** no Painel Superadmin (contador de pendentes, filtro/busca, link direto `wa.me`, troca rápida de status, notas e exclusão) e coerência suave dos CTAs na Landing Page (`static/landing.js`).
- **Endpoint público de saúde (`GET/HEAD /health`) e trava de segurança `DATABASE_URL` em `popular_teste.py`** ([#39](https://github.com/mrdanreal/escala-posto/pull/39)) (`main.py`, `database.py`, `popular_teste.py`, `docs/RUNBOOK.md`, `tests/test_health_and_seed_guard.py`):
  - **Healthcheck (`GET /health` e `HEAD /health`):** endpoint público leve sem autenticação nem rate limit, com `Cache-Control: no-store` e cabeçalhos defensivos, executando `SELECT 1` via `database.check_db_connection()` (compatível com SQLite e PostgreSQL): responde `200` (`{"status": "ok", "database": "ok"}`) quando saudável e `503` (`{"status": "error", "database": "unavailable"}`) quando o banco falha, sem vazar credenciais, DSN ou stack traces. Mantido `healthcheckPath: "/"` no `railway.json` e documentado o apontamento para monitores externos gratuitos.
  - **Trava preventiva em `popular_teste.py` (risco R-16):** ao iniciar, aborta imediatamente (exit code `1`, antes de importar/conectar ao banco) sempre que `DATABASE_URL` estiver definida no ambiente; uso consciente exclusivamente em desenvolvimento/homologação exige dupla confirmação explícita (`ALLOW_DESTRUCTIVE_SEED=I_UNDERSTAND python popular_teste.py --allow-database-url`).
- **Fluxo condicional de virada de escala vigente externa (Caminho B) e `carryover_snapshot`** ([#36](https://github.com/mrdanreal/escala-posto/pull/36)):
  - **Assistente (Etapas 1, 2 e 5 — `static/index.html`, `static/app.js`):** na Etapa 1 sem escala anterior no sistema, escolha explícita entre *"Começar do zero"* (padrão) e *"Já existe uma escala rodando antes de DD/MM/AAAA"*; quando existe escala interna anterior, exibe continuidade automática com alerta caso a origem seja um rascunho ainda não publicado e atalho *"Revisar ou ajustar na Etapa 2"*. Na Etapa 2, removidas as colunas transitórias *"Domingos seguidos"* e *"Dias seguidos"* do cadastro permanente da equipe e substituídas pelo bloco condicional *"Continuidade da escala anterior"* (`#wizContinuitySection`) com seleção visual dos domingos e últimos 6 dias na `5x2`, último plantão na `12x36`, sincronização bidirecional, validação preventiva de viabilidade (`validateCarryoverFeasibility`) e diferenciação dos 3 estados na revisão da Etapa 5.
  - **Fronteira CLT 5x2/12x36 e semana ISO parcial (`solver.py`, `repair.py`, `main.py`):** novas travas de fronteira inicial na `5x2` (`resolve_5x2_prev_boundary`: interjornada `11h`, janela móvel `24h` e Súmula 110 `35h`/`59h`), novos campos `prev_iso_week_days_worked` e `prev_iso_week_units_worked` para respeitar o limite `5x2` e o teto semanal EC 141 quando `start_date` cai no meio da semana ISO, e validação de fronteira `12x36` (`CONSECUTIVE_12X36`, `REST_36H_VIOLATION` inclusive plantão noturno no dia -2, e domingos `F 1x1`).
  - **`carryover_snapshot` imutável e prioridade `published` > `draft` (`main.py`, `solver.py`, `repair.py`):** `POST /api/stations/{id}/generate` persiste `carryover_snapshot` em `schedules.result_json` (`build_carryover_snapshot`), consumido por `audit_schedule_consistency`, `coverage_candidates` e `plan_schedule_repair` (`apply_carryover_snapshot_to_employees`) para isolar reparos mid-month de alterações futuras em `employees.prev_*` sem alterar `escala-legal-hash-v1`/`v2` de escalas legadas; `GET /api/stations/{id}/carryover` prioriza escalas `published` sobre `draft` e retorna `source_status` e dados da semana ISO parcial.
- **Limite configurável de organizações no cadastro público para lançamento controlado (soft-launch)** ([#34](https://github.com/mrdanreal/escala-posto/pull/34)):
  - Regra de teto configurável em `POST /api/signup` via variável de ambiente `SIGNUP_ORG_LIMIT` (padrão `0` = sem limite) com sobrescrita em tempo real pelo painel Superadmin (`app_settings.signup_org_limit`, prevalecendo sobre a env var sem exigir reinicialização; `0` = sem limite).
  - Contabilização consistente das organizações clientes excluindo a conta técnica da plataforma (organizações vinculadas a usuários `superadmin`), compatível com SQLite e PostgreSQL.
  - Bypass garantido para convites beta nominais válidos (`beta_coupons`), mantendo o cadastro liberado mesmo quando o teto público está cheio; tentativas públicas sem convite beta válido retornam `HTTP 403` com mensagem amigável em português e o `support_email` para lista de espera ou convite.
  - Exposição aditiva do estado de vagas em `GET /api/public/signup-config` (`public_signup_open`, `signup_limit_reached`, `signup_spots_limited`, `beta_invite_allowed`) e aviso amigável na aba **Criar Conta** (`/app`) exibindo o contato de suporte sem ocultar o campo de código de convite beta.
  - Controle no painel Superadmin exibindo o uso atual vs. limite (`X / Y organizações` ou `X organizações (sem limite)`) em *Organizações* e *Parâmetros & Termos*, com edição imediata do teto.
- **Suporte a "Posto fechado" em datas específicas (feriados ou datas comuns sem expediente)** ([#28](https://github.com/mrdanreal/escala-posto/pull/28)):
  - Modelo de dados e API (`database.py`, `main.py`): suporte retrocompatível ao atributo opcional `closed: bool = False` nos itens de `holidays_json` (e campo opcional `closed_dates` em `PUT /api/stations/{id}/holidays` e `POST /api/stations/{id}/generate`), com normalização idempotente para bancos legados em SQLite e PostgreSQL.
  - Motor CP-SAT (`solver.py`), reparo mid-month (`repair.py`) e auditoria (`audit_schedule_consistency`): datas marcadas como `closed` travam `worked_day[e, d] == 0` (`"FECHADO"`, preservando `FÉRIAS`/`ATESTADO`), dispensam `min_staff` e alertas de almoço, ajustam `min_work`/`max_work` da semana ISO na 5x2 sem causar inviabilidade, preservam o descanso ininterrupto de 36h na 12x36, validam `CLOSED_DAY_WORK` em edições manuais e permitem publicação/congelamento SHA-256 com 0 erros (sem alterar `legal_hash` de escalas anteriores).
  - Interface (`static/index.html`, `static/app.js`, `static/crew.js`): checkbox **"Posto fechado nesta data"** no modal do calendário da Etapa 3, legenda e destaque visual próprio no calendário, badges `"FECHADO"` na grade do mural, App da Equipe (`/equipe`) e exportações JSON/CSV/REP-P (`POSTO_FECHADO`).
- **Cobrança recorrente com Asaas v3, Cortesia / Beta Gratuito e Gerador de Cupons de Convite Beta** ([#25](https://github.com/mrdanreal/escala-posto/pull/25)):
  - Novo módulo `billing.py` com cliente HTTP limpo para a API v3 do Asaas (`sandbox.asaas.com/api/v3` e `api.asaas.com/v3`), catálogo de planos (*Posto Único* R$ 149/mês ou R$ 119/mês no anual; *Rede até 5 postos* R$ 499/mês ou R$ 399/mês no anual), suporte a Pix, Boleto e Cartão de Crédito, variáveis `ASAAS_API_KEY`, `ASAAS_ENV`, `ASAAS_WEBHOOK_TOKEN` e `ASAAS_EMIT_NFSE` (`false` por padrão, sem NFS-e obrigatória).
  - Endpoints autenticados `GET /api/billing/status`, `POST /api/billing/asaas/subscribe`, `POST /api/billing/asaas/cancel` e webhook `POST /api/billing/asaas/webhook` validando `asaas-access-token` contra `ASAAS_WEBHOOK_TOKEN` (401/403 se inválido ou ausente) e sincronizando `stations.billing_status` (`PAYMENT_CONFIRMED`/`PAYMENT_RECEIVED` → `active`, `PAYMENT_OVERDUE` → `past_due`, `SUBSCRIPTION_DELETED`/`PAYMENT_REFUNDED` → `suspended`), 100% integrado ao gate `HTTP 402`.
  - **Cortesia / Beta Gratuito** persistente em `organizations` (`complimentary_active`, `complimentary_until`, `complimentary_reason`, etc.) com migração idempotente em SQLite e PostgreSQL, ativação/revogação em 1 clique no painel Superadmin, liberação automática de todos os postos sem exigir Asaas, proteção contra rebaixamento por webhooks durante vigência, expiração automática sem intervenção manual (reativando gate `HTTP 402`) e transição limpa para plano pago no Asaas (saída antecipada com aviso `<= 7` dias e encerramento da cortesia na confirmação do pagamento).
  - **Gerador de Cupons de Convite Beta (`beta_coupons`)** no Superadmin com geração automática de códigos únicos (`BETA-XXXX-XXXX`), validade obrigatória para resgate (`valid_until`/`redeem_days`) e duração obrigatória da cortesia (`complimentary_days`, sem cupons perpétuos), link pronto `/app?convite=CODIGO` com leitura automática na tela de cadastro (e redirecionamento automático de `/?convite=CODIGO` → `/app?convite=CODIGO`) e auto-liberação completa sem cartão e sem aprovação manual.
  - Nova UI de **Plano & Assinatura** na SPA (`/app`) exibindo Trial, Ativo via Asaas, Cortesia Beta com data de vencimento + migração antecipada, Cortesia Expirada e Inadimplente.
- **Separação da Landing Page pública (`/`) e SPA autenticada (`/app`)** ([#23](https://github.com/mrdanreal/escala-posto/pull/23)):
  - Nova Landing Page responsiva sem build step (`static/landing.html`, `static/landing.js`) na raiz `/` com Hero focado em escalas 5x2 e 12x36, transição EC 141/2026 (`44h → 42h → 40h`), Laudo Técnico-Trabalhista assinado SHA-256, diferenciais (zero burocracia, auditoria CLT 10 regras, App da Equipe `/equipe`, ponte Folha/REP-P Portaria 671), tabela transparente de planos com toggle Mensal/Anual (-20%), FAQ jurídico/operacional e CTAs diretos para `/app#signup` e `/app`.
  - Rota `/app` (e `/app/`) servindo a SPA de gestão (`static/index.html`) com deep-linking de autenticação (`#signup`, `?mode=signup`, `?convite=...`, `?cupom=...`, `#forgot`, `#reset-token=...`, `?token=...`) e link de retorno para `/`.
  - Compatibilidade preservada para links de recuperação de senha: e-mails de `POST /api/auth/forgot-password` agora apontam para `{APP_BASE_URL}/app#reset-token=...` (sem duplicar `/app`), nova rota de redirecionamento `GET /reset-password` → `/app#reset` / `/app#reset-token=...` e redirecionamento automático em `/` para links legados `/#reset-token=...`.
  - `Cache-Control: no-cache` estendido no middleware de segurança para `/`, `/app`, `/app/` e `/equipe`.
- ADR [0010](docs/adr/0010-cobranca-asaas-v3-cortesia-e-convites-beta.md) documentando a adoção do **Asaas v3**, Cortesia Beta e Convites Beta com validade obrigatória.
- **Reforço desejado e capacidade individualizada por turno e dia da semana (`seg`–`dom`)** ([#19](https://github.com/mrdanreal/escala-posto/pull/19)):
  - Banco (`database.py`) e API (`main.py`): novas colunas aditivas e idempotentes em `shifts` (`desired_staff`, `min_staff_by_weekday_json`, `desired_staff_by_weekday_json`) para SQLite e PostgreSQL, com 100% de retrocompatibilidade e validação `desejado >= mínimo` (HTTP 422).
  - Motor CP-SAT (`solver.py`) e reparo mid-month (`repair.py`): mínimo por dia da semana como restrição rígida e desejado como meta `soft` calibrada (`WEIGHT_DESIRED_DEFICIT = 10` + desempate côncavo `WEIGHT_DESIRED_ZERO_REINF = 2`), compatível com `5x2`, `12x36` e modo misto, sem nunca gerar `INFEASIBLE` nem violar CLT/equidade de domingos.
  - Auditoria e exportação: exposição de `coverage_summary` (`mínimo × desejado × alocado`, taxa de preenchimento e períodos no mínimo/parciais) e `days[].shift_coverage` sem alterar `legal_hash` (`v1`/`v2`).
  - Frontend (`static/index.html`, `static/app.js`): painel expansível *"+ Reforço seg–dom"* nos cards de turno com presets rápidos (`+1 Sex/Sáb`, `+1 Sex–Dom`, `Limpar`), KPI de *Reforço Desejado*, badges visuais no mural (*Reforçado / Parcial / No mínimo*) e tabela consolidada na aba *Auditoria Legal / Folha*.
- **Suporte completo à escala 12x36 (Art. 59-A CLT / STF ADI 5994)** com convivência mista `5x2 + 12x36` no mesmo posto e isolamento estrito entre regimes ([#17](https://github.com/mrdanreal/escala-posto/pull/17)):
  - Modelo híbrido `shifts.regime` (`'5x2' | '12x36'`), `shifts.intrajornada_mode` (`'granted' | 'indemnified'` +50%), `employees.work_regime` e `employees.prev_last_shift_end_offset_min`, com migração automática idempotente em SQLite e PostgreSQL.
  - Motor CP-SAT (`solver.py`) e reparo mid-month (`repair.py`) com limite configurável de plantão 12x36 (`600–720 min`, teto legal 12h), descanso ininterrupto `>= 36h`, carryover preciso para virada de mês (incluindo noturno 19h–07h), rodízio de domingos 1x1 rígido para mulheres (Art. 386 CLT) e isolamento total entre regimes em todos os modos de reparo.
  - Apuração trabalhista dedicada para folha: prorrogação noturna pós-05h (Súmula 60 II TST / Art. 73 §5º CLT), hora ficta noturna (52m30s), intrajornada indenizada (+50%, Art. 71 §4º CLT) e feriados 12x36 compensados por padrão (Art. 59-A § único) com opção de dobra 100% por CCT.
  - Laudo Técnico-Trabalhista estendido com 3 regras 12x36 (incluindo alerta SST de Periculosidade NR-16 vs. Insalubridade/benzeno NR-15/Portaria MTb 1.109/2016 e CCT SINPOSPETRO), hash dual (`escala-legal-hash-v1` preservado para 5x2 puro e `escala-legal-hash-v2` com 12x36), `export.json` v1.2 e novas colunas append-only em `export-payroll.csv` e `export-rep.csv`.
  - Interface completa no painel (presets `+ 12x36`, seletor de regime e intrajornada, bloco condicional na Etapa 4 do assistente, badges `12x36` no mural/auditoria e popover filtrado por regime) e no App da Equipe (`/equipe`).
- Governança do projeto: atores, matriz RACI, cadência, matriz de riscos, releases e ambientes, suporte e SLA, LGPD e KPIs (`docs/gestao/`) ([#13](https://github.com/mrdanreal/escala-posto/pull/13)).
- Registro de decisões de arquitetura (ADRs 0001–0007 em `docs/adr/`) ([#13](https://github.com/mrdanreal/escala-posto/pull/13)).
- CI no GitHub Actions (`pytest` + checagem de sintaxe do frontend), template de PR com Definition of Done, templates de issue, `CODEOWNERS`, `CONTRIBUTING.md`, `SECURITY.md` e este `CHANGELOG.md` ([#13](https://github.com/mrdanreal/escala-posto/pull/13)).
- Tags retroativas `v0.1.0` a `v0.6.1` criadas no repositório.
- Rotina automatizada de backup criptografado do PostgreSQL para Cloudflare R2 a cada 6h (`scripts/backup_r2.py`, `.github/workflows/backup.yml`) e workflow de ensaio de restauração (`.github/workflows/backup-verify-restore.yml`), atendendo RPO/RTO de 6h/6h ([#15](https://github.com/mrdanreal/escala-posto/pull/15)); diagnóstico seguro de erros S3/R2 e `User-Agent` explícito em `scripts/backup_r2.py` ([#20](https://github.com/mrdanreal/escala-posto/pull/20)).
- ADRs [0008](docs/adr/0008-backup-criptografado-postgres-cloudflare-r2.md) (backup criptografado PostgreSQL → Cloudflare R2) e [0009](docs/adr/0009-escala-12x36-hibrida-e-hash-dual.md) (Escala 12x36 híbrida Art. 59-A CLT e hash dual `v1`/`v2`) ([#16](https://github.com/mrdanreal/escala-posto/pull/16)).

### Corrigido
- **Isenção explícita de limite de postos e UI para `superadmin`** ([#38](https://github.com/mrdanreal/escala-posto/pull/38)) (`main.py`, `static/app.js`, `tests/test_phase2_saas.py`):
  - Expostos `station_limit_exempt` e `is_superadmin` em `/api/me`, `/api/login` e `/api/billing/status`, suprimindo `show_subscribe_cta` e `show_migrate_from_complimentary_cta` para `role == "superadmin"` e padronizando a checagem via `_is_superadmin()`.
  - Sidebar, badge de cota em *Postos & Usuários*, painel *Plano & Assinatura*, modal de integrações e lista de organizações no Painel Superadmin passam a exibir `ilimitado (Superadmin)` e aviso dedicado sem CTAs enganosos de contratação para `superadmin`, preservando integralmente o bloqueio `HTTP 402` e os CTAs de assinatura para contas cliente (`role == "admin"`).
- **App da Equipe (`/equipe`) no celular** ([#32](https://github.com/mrdanreal/escala-posto/pull/32)): a regra de telas compactas reduzia a fonte raiz para 13px, deixando campos com 11px (zoom automático no iOS) e abas de 26px. Agora os campos têm 16px, abas e botões ≥ 44px e a altura usa `dvh`. As datas do pedido começam vazias, em vez de pré-preenchidas com "amanhã".
- Mensagens do motor sobre turno noturno/revezamento (OJ 360) reescritas dizendo o que fazer e em qual etapa ([#32](https://github.com/mrdanreal/escala-posto/pull/32)).
- **Posto recém-criado inicia zerado (0 turnos e 0 frentistas)** ([#27](https://github.com/mrdanreal/escala-posto/pull/27)): removida a pré-inserção automática de 2 turnos padrão em `POST /api/signup` e `POST /api/stations` (mantendo opcional `shifts` explícito em `POST /api/stations` e preservando o posto seed inicial de demonstração em `database.py`). No frontend (`static/app.js`), o checklist colapsável **Configuração Inicial do Posto** exibe a etapa de Turnos como pendente com 0 turnos e só a marca como concluída após o salvamento efetivo no banco, enquanto a Etapa 2 do **Assistente de Configuração** e **Equipe & Turnos** oferecem carregamento rápido do modelo sugerido (Manhã + Tarde) como rascunho editável antes de salvar. `POST /api/stations/{id}/generate` passa a responder `HTTP 400` ("Cadastre ao menos 1 turno e 1 funcionário.") quando não há turnos ou frentistas.
- **Remoção de botões/CTAs redundantes nas telas da SPA (`/app`)** ([#29](https://github.com/mrdanreal/escala-posto/pull/29)) (`static/index.html`, `static/app.js`, `tests/test_ui_ctas.py`):
  - **Escala & Mural (`#view-schedule`)**: removido o botão duplicado `+ Próximo Período` (`#btnNextFromSchedule`) da barra de controles (mantendo o CTA único no cabeçalho `#topbarActions` e o empty state `#scheduleEmptyCta`); removido o botão duplicado `Exportar JSON (RH / Folha)` na seção de laudo da sub-aba *Auditoria Legal / Folha* (mantendo `JSON (RH / API)` na barra de exportação e `Imprimir Laudo & Auditoria` no laudo); evitada duplicação de `Resolver Automaticamente` no banner de consistência quando a barra de edição manual (`#manualEditBar`) ou o banner de escala publicada (`#frozenScheduleBanner`) já exibe a mesma ação.
  - **Início & Fluxo (`#view-overview`)**: suprimido o CTA `+ Próximo Período` / `+ Nova Escala` no `#topbarActions` para não duplicar o botão principal do card Hero logo abaixo (`Gerar Próximo Período` / `Criar Primeira Escala`).
  - **Equipe & Turnos (`#view-team`)**: removido o botão redundante `Ir para Nova Escala →` da barra de ações (já atendido pelo CTA no `#topbarActions`).
  - **Histórico (`#view-history`)**: removido o botão redundante `+ Nova Escala Consecutiva` (`#btnNewFromHistory`) do cabeçalho do card (mantendo `#topbarActions` e o botão contextual `Continuar (DD/MM/AAAA)` por linha da tabela), além de sincronizar `#topbarActions` ao excluir escalas e preservar a sugestão automática de feriados em viradas consecutivas.
- Chamada indefinida `shift_units_in_window` em `solver.audit_schedule_consistency` substituída por `overlap_units_in_24h` na auditoria de janela móvel de 24h (5x2) ([#17](https://github.com/mrdanreal/escala-posto/pull/17)).

### Segurança
- Removido vazamento do campo `password_hash` no JSON retornado por `POST /api/login`: consultas de autenticação em `main.py` agora selecionam colunas explícitas e `_build_user_context()` aplica allowlist estrita de campos públicos do usuário ([#18](https://github.com/mrdanreal/escala-posto/pull/18)).

### Atualização Legal
- `LEGAL_RULESET_VERSION` atualizado para `CLT-EC141-2026.2` e Marco Legal / Termos de Uso atualizados para `DEFAULT_TERMS_VERSION = "2026.2"`, incorporando Art. 59-A CLT, ADI 5994 STF, Súmula 60 II TST, Art. 60 § único, Art. 71 §4º, Art. 193 CLT, NR-15/NR-16 e Portaria MTb nº 1.109/2016 (benzeno) ([#17](https://github.com/mrdanreal/escala-posto/pull/17)).

### Alterado
- Sincronização dos documentos de gestão (`docs/gestao/`: `README.md`, `GOVERNANCA.md`, `KPIS.md`, `RELEASES-E-AMBIENTES.md`, `RISCOS.md`, `SUPORTE-E-SLA.md`) e [`README.md`](README.md) após o PR [#39](https://github.com/mrdanreal/escala-posto/pull/39) (`GET/HEAD /health` pronto para monitoramento externo, mitigação em código do risco **R-16** via trava `DATABASE_URL` em `popular_teste.py`, registro da decisão explícita do PO em **R-04** e `RELEASES-E-AMBIENTES.md` de manter a fila atual de go-live e criar o ambiente `staging` em paralelo no Railway após um período inicial em produção, e atualização das métricas verificadas no repositório: **132 testes** em 13 arquivos, **84 rotas HTTP** / 82 handlers, **16 tabelas**).
- Sincronização dos documentos de gestão (`docs/gestao/`), [`docs/RUNBOOK.md`](docs/RUNBOOK.md), [`docs/SOLVER.md`](docs/SOLVER.md) e [`README.md`](README.md) com as entregas dos PRs [#36](https://github.com/mrdanreal/escala-posto/pull/36) (fluxo condicional de virada de escala externa Caminho B nas Etapas 1, 2 e 5, fronteira CLT 5x2/12x36 + semana ISO parcial no solver/reparo/auditoria, prioridade `published` > `draft` em `/carryover`, `carryover_snapshot` imutável preservando hashes legados e risco **R-20**) e [#38](https://github.com/mrdanreal/escala-posto/pull/38) (isenção explícita de limite de postos e UI para `superadmin` mantendo bloqueio `HTTP 402` para contas cliente `admin`), além da conclusão da avaliação geral de prontidão para produção e atualização das métricas verificadas no repositório (**125 testes**, **82 rotas HTTP**, **16 tabelas**) ([#37](https://github.com/mrdanreal/escala-posto/pull/37)).
- Sincronização dos documentos de gestão (`docs/gestao/`) e [`docs/RUNBOOK.md`](docs/RUNBOOK.md) com as entregas do PR [#34](https://github.com/mrdanreal/escala-posto/pull/34) (limite configurável de organizações no cadastro público para soft-launch via `SIGNUP_ORG_LIMIT` ou painel Superadmin `app_settings.signup_org_limit`, contagem exclusiva de organizações clientes, bypass de convites beta nominais, campos aditivos em `GET /api/public/signup-config`, aviso amigável em `/app` e registro do risco **R-19**; 117 testes verdes) ([#35](https://github.com/mrdanreal/escala-posto/pull/35)).
- Sincronização dos documentos de gestão (`docs/gestao/`) com as entregas do PR [#32](https://github.com/mrdanreal/escala-posto/pull/32) (barra fixa *"Próximo passo"*, rascunho sem concluir setup, feriados nacionais pré-marcados e editáveis com alerta na revisão, linguagem simples com base legal recolhida em `<details>` e correções mobile no `/equipe`; 111 testes verdes) ([#33](https://github.com/mrdanreal/escala-posto/pull/33)).
- **Condução do gerente leigo** ([#32](https://github.com/mrdanreal/escala-posto/pull/32)) (`static/app.js`, `static/index.html`, `static/styles.css`):
  - Barra fixa **"Próximo passo"** no cabeçalho de todas as telas (exceto no assistente). Ela segue o estado real do posto: turnos → equipe → gerar → publicar → enviar links → acompanhar pedidos/ciência → próximo período. Substitui o antigo botão do topo (`#topbarActions`) e os CTAs concorrentes do Início.
  - Rascunho não conta mais como "Gerar e publicar" concluído: o checklist mostra "Falta publicar" e "Publicar agora". Depois de publicar, o modal de envio de links abre automaticamente.
  - **Feriados nacionais** (fixos e móveis: Sexta-Feira Santa) vêm pré-marcados no período do assistente. Continuam editáveis, e a desmarcação é lembrada por posto. Corpus Christi só é sugerido. A revisão lista os feriados e alerta quando um feriado nacional ficou desmarcado.
  - **Linguagem simples**: "Publicar para a equipe", "Reabrir para edição", "Domingos seguidos", "Limite por semana", etc. Súmulas, OJ, CCT, SHA-256 e EC 141 ficam em blocos "Base legal" / "Detalhes técnicos" recolhidos. A etapa de regras ganha o banner "Padrão recomendado" (com botão para restaurar) e a etiqueta "Recomendado: ligado/desligado" em cada regra.
- **Fluxo de assinatura mais limpo e reativo (sem expor provedor externo nem exigir F5)** ([#30](https://github.com/mrdanreal/escala-posto/pull/30)):
  - Removidas todas as menções visíveis ao nome "Asaas" no frontend (`static/index.html`, `static/app.js`) e nas mensagens/labels voltadas ao cliente na API (`main.py`, `billing.py`), substituindo por termos neutros ("Assinatura Ativa", "Assinatura criada com sucesso", "provedor de pagamento", "fatura"), preservando intactos identificadores técnicos, variáveis `ASAAS_*` e rota de webhook.
  - Adicionado campo `payment_pending` em `GET /api/billing/status` e atualização automática de status no frontend (`static/app.js`) com polling leve a cada 5s (pausado com aba oculta e limpo ao sair/ativar) + revalidação imediata em `visibilitychange`/`focus`, liberando automaticamente painel de assinatura, sidebar, modais abertos, cota de postos e integrações assim que o pagamento é confirmado.
- Sincronização dos documentos de gestão (`docs/gestao/`), [`docs/RUNBOOK.md`](docs/RUNBOOK.md) e [ADR-0011](docs/adr/0011-posto-fechado-em-datas-especificas.md) com as entregas dos PRs [#27](https://github.com/mrdanreal/escala-posto/pull/27)–[#30](https://github.com/mrdanreal/escala-posto/pull/30) (posto novo zerado + checklist *Configuração Inicial do Posto*, *Posto fechado* em feriados/datas, remoção de CTAs redundantes e assinatura sem menção visível ao provedor com status atualizado sem F5; 104 testes verdes) e registro do risco **R-18** (uso indevido de *Posto fechado* × remuneração dos frentistas) ([#31](https://github.com/mrdanreal/escala-posto/pull/31)).
- **Penalidade leve (*soft constraint*) para blocos de 6 dias consecutivos na 5x2 (`solver.py`, `repair.py`)** ([#24](https://github.com/mrdanreal/escala-posto/pull/24)): adicionada constante calibrada `WEIGHT_CONSECUTIVE_6_DAYS = 4` (abaixo de equidade de domingos `20` e reforço desejado `10`) penalizando janelas deslizantes de 6 dias trabalhados seguidos (incluindo a fronteira `prev_consecutive_days` na virada entre escalas e a fronteira do corte no reparo mid-month), preservando intacta a restrição rígida OJ 410 (`<= 6` dias seguidos), cobertura mínima e viabilidade em equipes enxutas.
- Sincronização dos documentos de gestão (`docs/gestao/`), [`docs/RUNBOOK.md`](docs/RUNBOOK.md), [`SECURITY.md`](SECURITY.md) e [ADR-0010](docs/adr/0010-cobranca-asaas-v3-cortesia-e-convites-beta.md) com as entregas dos PRs [#23](https://github.com/mrdanreal/escala-posto/pull/23)–[#25](https://github.com/mrdanreal/escala-posto/pull/25) (86 testes verdes) e registro no backlog pós-validação beta dos avisos operacionais de regras de conforto (*soft constraints*) e do cadastro de WhatsApp do frentista + envio do link `/equipe`.
- Calibração dos documentos de gestão com as decisões do PO: proteção da `main` ativada (exigindo PR + check `testes`), RPO/RTO definidos em 6h/6h, SLA aprovado, ausência de backups nativos no Railway registrada, e-mail provisório de suporte documentado e marcos de revisão agendados (antes de produção plena e ~1 mês após produção) ([#14](https://github.com/mrdanreal/escala-posto/pull/14)).
- Atualização dos documentos de gestão (`docs/gestao/`) com status de produção no domínio `https://escalaposto.com.br/` (HTTPS Railway + DNS Cloudflare), progresso da ativação de PostgreSQL + Backup R2 (R-05), plano aprovado da frente Escala 12x36 (R-17) e próxima onda planejada (Fase 3: Landing Page `/` separada de `/app` + cobrança recorrente Asaas/Stripe) ([#16](https://github.com/mrdanreal/escala-posto/pull/16)).
- Sincronização dos documentos de gestão (`docs/gestao/`), ADRs `0008`/`0009` e `docs/RUNBOOK.md` com as entregas dos PRs [#17](https://github.com/mrdanreal/escala-posto/pull/17)–[#21](https://github.com/mrdanreal/escala-posto/pull/21), ativação e validação ponta a ponta em produção (15/12/2026) do backup criptografado PostgreSQL (`airy-hope`) → Cloudflare R2 (`escalaposto`, jurisdição EU `<ACCOUNT_ID>.eu.r2.cloudflarestorage.com`) e do ensaio de restauração (`backup-verify-restore.yml`), mitigando o risco **R-05** ([#22](https://github.com/mrdanreal/escala-posto/pull/22)).
- **Tela inicial do posto (`Início & Fluxo`) para perfis `admin` e `gerente`** ([#21](https://github.com/mrdanreal/escala-posto/pull/21)):
  - Quadro *Configuração Inicial do Posto* agora permanece disponível sob demanda em todos os estados, iniciando expandido durante o setup inicial e **colapsado por padrão** assim que o posto entra em operação (turnos, equipe e primeira escala salvos), com botão claro de expandir/ocultar passos (`aria-expanded`).

### Removido
- Quadro redundante *Primeiro Ciclo do Posto* no painel lateral da tela inicial do posto (`#ovNextCycleCard` antes da primeira escala salva), cuja ação já existia no banner superior, no checklist de configuração inicial e nos atalhos de *Nova Escala*; o card passa a ser exibido apenas após a primeira escala salva para *Virada de Mês* e alertas de consistência ([#21](https://github.com/mrdanreal/escala-posto/pull/21)).

---

## [0.6.1] — 2026-12-13 · commit `e3a2bee`

### Adicionado
- Documentação técnica para manutenção e suporte: `README.md`, `.env.example`, `docs/RUNBOOK.md`, `docs/ARCHITECTURE.md`, `docs/DATABASE.md`, `docs/API.md`, `docs/SOLVER.md` ([#12](https://github.com/mrdanreal/escala-posto/pull/12)).

### Removido
- `CONTINUAR.md` (conteúdo obsoleto, substituído pelo README e pelo Runbook).

## [0.6.0] — 2026-12-13 · commit `714090b`

### Adicionado
- SaaS Fase 2 multi-tenant: organizações, painel `superadmin`, campanhas promocionais, cadastro público (`/api/signup`), suspensão de contas, recuperação de senha por e-mail (Resend/SMTP) e suporte a PostgreSQL via `DATABASE_URL` ([#11](https://github.com/mrdanreal/escala-posto/pull/11)).

### Atualização Legal
- Marco Legal e Termos de Uso versionados (`DEFAULT_TERMS_VERSION = 2026.1`) com aceite obrigatório (gate `HTTP 428`) e registro de IP/User-Agent.

## [0.5.0] — 2026-12-12 · commit `aeaef72`

### Adicionado
- Reparo de escala em andamento, retificação versionada (`schedule_versions`) e App da Equipe (`/equipe`) com ciência de avisos e solicitações ([#10](https://github.com/mrdanreal/escala-posto/pull/10)).

## [0.4.0] — 2026-12-12 · commit `c272a38`

### Adicionado
- Férias e quadro anual, gerente multi-posto (N:N), laudo técnico CLT com hash SHA-256, exportações CSV Folha / REP-P / JSON e integrações pagas (webhook e API Pull) ([#9](https://github.com/mrdanreal/escala-posto/pull/9)).

### Atualização Legal
- Laudo com 10 regras auditadas e `LEGAL_RULESET_VERSION = CLT-EC141-2026.1`.

## [0.3.0] — 2026-12-11 · commit `5423f19`

### Adicionado
- Etapa de turnos e equipe no assistente, auditoria de consistência e edição manual da escala ([#4](https://github.com/mrdanreal/escala-posto/pull/4)).
- Equipe recomendada no onboarding, turno fixo/variável por frentista e layout HD compacto ([#5](https://github.com/mrdanreal/escala-posto/pull/5)).
- Edição direta por clique na célula e tela inicial operacional ([#7](https://github.com/mrdanreal/escala-posto/pull/7)).
- Separação entre férias futuras e atestados vigentes com aplicação estrita da CLT ([#8](https://github.com/mrdanreal/escala-posto/pull/8)).

### Corrigido
- Cálculo de capacidade do assistente, validações de turno e reset de anomalias ([#6](https://github.com/mrdanreal/escala-posto/pull/6)).

## [0.2.0] — 2026-12-09 · commit `525d3c4`

### Alterado
- Redesenho do fluxo de UX e da interface corporativa ([#3](https://github.com/mrdanreal/escala-posto/pull/3)).

## [0.1.1] — 2026-12-09 · commit `0a9a203`

### Segurança
- Cabeçalhos de proxy do Railway, rate limit por IP e datas em UTC ([#1](https://github.com/mrdanreal/escala-posto/pull/1)).

### Corrigido
- Promoção de `ADMIN_INITIAL_PASSWORD` no admin padrão existente e cookie de sessão sem aspas ([#2](https://github.com/mrdanreal/escala-posto/pull/2)).

## [0.1.0] — 2026-12-09 · commit `c6de42e`

### Adicionado
- Versão inicial: geração de escala 5x2 com OR-Tools CP-SAT, regras CLT e interface web.
