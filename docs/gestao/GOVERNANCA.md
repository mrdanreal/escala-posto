# Governança do Projeto: Papéis, Atores, RACI e Cadência

Este documento define **quem decide, quem executa e quem é consultado** no Escala Legal, e com que frequência o projeto é revisado. Papéis marcados como **"A designar"** são lacunas conhecidas: hoje essas responsabilidades se acumulam no Patrocinador.

---

## 1. Mapa de Atores (Stakeholders)

### 1.1 Equipe Interna

| Papel | Responsabilidade principal | Titular atual |
| --- | --- | --- |
| **Patrocinador / Product Owner (PO)** | Visão, priorização do backlog, aprovação de escopo, preços e roadmap; aceite final das entregas. | MrDan ([@mrdanreal](https://github.com/mrdanreal)) |
| **Mantenedor / Tech Lead** | Arquitetura, revisão e merge de PRs, releases, decisões técnicas (ADRs) e segurança. | MrDan (acumula) |
| **Agentes de Desenvolvimento (Cursor Cloud Agents)** | Implementam PRs a partir de tarefas do tracker, escrevem testes e documentação. Nunca fazem merge sem aprovação humana. | Coordenador + workers do Projeto "ESCALA" |
| **Segundo Revisor de Código** | Revisão independente de PRs críticos (motor CLT, segurança, migrações, billing). | **A designar** (hoje MrDan — revisar ~1 mês após produção) |
| **Operação / Suporte N1–N2** | Atendimento de clientes, triagem de incidentes, execução do [Runbook](../RUNBOOK.md). | **A designar** (hoje MrDan — revisar ~1 mês após produção) |
| **Consultoria Jurídica Trabalhista** | Valida interpretações da CLT/EC 141/TST antes de cada alteração de `LEGAL_RULESET_VERSION` e revisa o texto do Marco Legal (`legal.py`). | **A contratar** (previsto na seção 6.2 do roadmap — revisar ~1 mês após produção) |
| **Encarregado de Dados (LGPD)** | Canal com titulares e ANPD, inventário de dados e resposta a incidentes de privacidade (ver [LGPD](LGPD.md)). | **A designar** (hoje MrDan — revisar ~1 mês após produção; avaliar dispensa para agente de pequeno porte, Resolução CD/ANPD nº 2/2022, mantendo canal de contato publicado) |

### 1.2 Atores Externos (Usuários do Sistema)

| Ator | Perfil no sistema | Interesse |
| --- | --- | --- |
| **Superadmin da Plataforma** | `superadmin` | Operar o SaaS: parâmetros globais, limite de organizações do soft-launch (`signup_org_limit`), campanhas, **Cortesia Beta** e **Gerador de Convites Beta (`beta_coupons`)**, suspensão/reativação de organizações, auditoria de aceites legais e gestão de postos com isenção explícita de cota por plano (`station_limit_exempt`, PR [#38](https://github.com/mrdanreal/escala-posto/pull/38)). |
| **Empregador / Dono da Rede** | `admin` da organização | Contratar e gerir assinatura recorrente (**Asaas v3** ou transição de Cortesia Beta → plano pago), configurar postos, usuários e integrações; responsável legal pela escala publicada. |
| **Gerente de Posto** | `gerente` (1 ou N postos) | Gerar, ajustar, publicar e retificar escalas; atender solicitações da equipe. |
| **Usuário de Consulta** | `usuario` | Visualizar escalas e exportações (ex.: supervisor, RH). |
| **Frentista (Titular de Dados)** | App da Equipe (`/equipe`) | Ver a própria escala, dar ciência a avisos e solicitar folgas/férias/trocas. |
| **Contador / Escritório de DP** | Consome exportações e API | Fechamento de folha e ponto (CSV Folha, REP-P, JSON, API Pull). |

### 1.3 Fornecedores e Dependências Externas

| Fornecedor | Uso | Risco associado (ver [Riscos](RISCOS.md)) |
| --- | --- | --- |
| **Railway** | Hospedagem, serviço **PostgreSQL** ativo (projeto `airy-hope`), HTTPS no domínio `https://escalaposto.com.br/`, deploy automático. | Indisponibilidade, ausência de backups nativos (R-05, mitigado com R2), limites de plano (R-13). |
| **Cloudflare (DNS + R2)** | DNS do domínio `escalaposto.com.br` e bucket privado **R2** `escalaposto` (jurisdição EU — `<ACCOUNT_ID>.eu.r2.cloudflarestorage.com`) ativo para backups criptografados do PostgreSQL a cada 6h (PR [#15](https://github.com/mrdanreal/escala-posto/pull/15), PR [#20](https://github.com/mrdanreal/escala-posto/pull/20), [ADR-0008](../adr/0008-backup-criptografado-postgres-cloudflare-r2.md)). | Indisponibilidade de DNS/R2 (R-13) ou perda da chave `BACKUP_ENCRYPTION_KEY` (R-11). |
| **Resend / provedor SMTP** | E-mail transacional (boas-vindas, reset de senha, escala publicada); `suporte@escalaposto.com.br` já com Cloudflare Email Routing ativo e domínio verificado no Resend, aguardando Passo 4 no Railway (`RESEND_API_KEY` / `MAIL_FROM` e `app_settings.support_email`). | Entregabilidade, credenciais. |
| **GitHub** | Código-fonte, PRs, CI e workflows de backup/ensaio de restauração (GitHub Actions). | Acesso indevido, vazamento de secrets (R-11), indisponibilidade do CI. |
| **Google OR-Tools** | Motor CP-SAT (escalas `5x2`, `12x36`, convivência mista, reforço desejado por turno/dia da semana e penalidade soft `WEIGHT_CONSECUTIVE_6_DAYS = 4` na `5x2`). | Mudanças de API entre versões (`ortools>=9.11`). |
| **CDNs (Tailwind CSS, Google Fonts)** | Estilo do frontend no navegador (`landing.html`, `index.html`, `crew.html`). | Bloqueio em redes restritas (R-15). |
| **Asaas (API v3)** | Cobrança recorrente (Pix, boleto, cartão; `ASAAS_EMIT_NFSE=false` por padrão; nome do provedor não exibido ao cliente desde o PR [#30](https://github.com/mrdanreal/escala-posto/pull/30)) + webhook autenticado (`asaas-access-token`) sincronizando `stations.billing_status` e automatizando o gate `HTTP 402` (PR [#25](https://github.com/mrdanreal/escala-posto/pull/25), [ADR-0010](../adr/0010-cobranca-asaas-v3-cortesia-e-convites-beta.md)). | Credenciais `ASAAS_*` (R-11), ativação de conta/webhook em produção (R-12) e formalização DPA/LGPD (L-6). |

---

## 2. Matriz RACI

**R** = Responsável (executa) · **A** = Aprovador (presta contas, decisão final, apenas 1 por linha) · **C** = Consultado · **I** = Informado

| Atividade | PO | Mantenedor | Agentes Cursor | 2º Revisor | Suporte | Jurídico | Encarregado LGPD |
| --- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| Priorizar backlog e definir escopo das fases | **A/R** | C | I | — | C | C | — |
| Especificar critérios de aceite de uma tarefa | **A** | R | C | — | C | C | — |
| Implementar funcionalidade / correção | I | **A** | **R** | C | — | — | — |
| Revisar e aprovar PR | I | **A/R** | — | R (PRs críticos) | — | — | — |
| Alterar regra trabalhista (`solver.py`, `repair.py`, `LEGAL_RULESET_VERSION`) | **A** | R | R | C | I | **C (obrigatório)** | — |
| Alterar Marco Legal / Termos (`legal.py`, `active_terms_version`) | **A** | R | R | — | I | **C (obrigatório)** | C |
| Migração de schema / dados em produção | I | **A/R** | R | C | I | — | C |
| Publicar release e fazer deploy em produção | I | **A/R** | — | C | I | — | — |
| Rollback / restauração de backup | I | **A/R** | — | — | C | — | I |
| Atender incidente P1/P2 | I | **A** | C | — | **R** | — | C (se dado pessoal) |
| Responder solicitação de titular (LGPD) | I | R | — | — | C | C | **A** |
| Alterar preços, planos, campanhas promocionais | **A/R** | C | — | — | I | C | — |
| Rotacionar segredos (`APP_SECRET`, tokens de integração, SMTP/Resend) | I | **A/R** | — | — | I | — | I |
| Comunicar mudança legal/changelog aos clientes | **A** | R | — | — | R | C | — |

> Enquanto um papel estiver "A designar", suas atribuições **R** recaem sobre o Mantenedor e as **A** sobre o PO. Isso é um risco aceito e registrado como **R-01 (bus factor)** na [Matriz de Riscos](RISCOS.md).

---

## 3. Processo de Decisão

1. **Decisões de produto e negócio** (escopo, preço, plano, prioridade): PO decide; registro na tarefa do tracker do Projeto ou em `docs/monetization-and-roadmap.md` (Agent Store do Projeto).
2. **Decisões técnicas estruturais** (banco, filas, provedores, padrões de segurança, formato de hash/exportação): registrar um **ADR** em [`docs/adr/`](../adr/README.md) antes ou junto do PR que a implementa.
3. **Decisões de interpretação legal** (CLT, EC, Portarias, Súmulas, OJs, CCT): exigem parecer do Jurídico (quando contratado), novo `LEGAL_RULESET_VERSION` e entrada no [CHANGELOG](../../CHANGELOG.md) na seção "Atualização Legal".
4. **Escalonamento:** divergência entre Agentes e Mantenedor → Mantenedor decide; entre Mantenedor e PO em tema técnico com impacto de negócio → PO decide após ouvir o Mantenedor.

---

## 4. Cadência de Governança

| Rito | Frequência | Participantes | Entradas | Saídas |
| --- | --- | --- | --- | --- |
| **Revisão de status** | Semanal | PO, Mantenedor | Tracker do Projeto, PRs abertos, CI | Prioridades da semana, bloqueios removidos |
| **Revisão de riscos** | Quinzenal | PO, Mantenedor | [Matriz de Riscos](RISCOS.md) | Riscos reavaliados, novos donos e ações |
| **Revisão de KPIs** | Mensal | PO, Mantenedor, Suporte | [KPIs](KPIS.md) | Metas ajustadas, decisões de roadmap |
| **Monitoramento legislativo** | Mensal (DOU, TST, eSocial, sindicatos) | Mantenedor, Jurídico | Fontes oficiais | Necessidade de novo `RulePack` |
| **Consultoria jurídica** | Trimestral + sob demanda | PO, Jurídico | Mudanças legais, laudo, Marco Legal | Parecer registrado, versão de termos |
| **Teste de restauração de backup** | Trimestral | Mantenedor | [Releases e Ambientes](RELEASES-E-AMBIENTES.md) §5 | Evidência do teste, RTO medido |
| **Revisão pós-incidente** | Até 5 dias úteis após P1/P2 | Mantenedor, Suporte | Linha do tempo do incidente | Causa raiz, ações corretivas no tracker |
| **Planejamento de fase** | Ao fim de cada fase do roadmap | PO, Mantenedor | KPIs, riscos, backlog | Escopo e critérios de saída da próxima fase |

### 4.1 Marcos de Revisão Agendados e Entregas Recentes (atualizado em 17/12/2026)

| Marco / Frente | Status / O que revisar ou executar | Dono |
| --- | --- | --- |
| **PostgreSQL + Backup R2 (6h)** | **Ativo e validado ponta a ponta em produção (15/12/2026):** workflows `Backup PostgreSQL -> Cloudflare R2 (6h)` (`.github/workflows/backup.yml`) e `Ensaio de Restauração (Backup R2)` (`.github/workflows/backup-verify-restore.yml`) executados com sucesso (verdes), validando backup + descriptografia + restauração ponta a ponta com PostgreSQL no Railway (`airy-hope`) e bucket privado `escalaposto` no Cloudflare R2 com jurisdição EU (`<ACCOUNT_ID>.eu.r2.cloudflarestorage.com`), com diagnóstico S3/R2 e `User-Agent` explícito (PR [#15](https://github.com/mrdanreal/escala-posto/pull/15), PR [#20](https://github.com/mrdanreal/escala-posto/pull/20)). Risco **R-05** mitigado; manter o ensaio trimestral via `backup-verify-restore.yml`. | Mantenedor |
| **Escala 12x36, Reforço Desejado, Segurança e UX (`PRs #17–#21`)** | **Entregues na `main` (71/71 testes passando):** PR [#17](https://github.com/mrdanreal/escala-posto/pull/17) (escala `12x36` Art. 59-A CLT + convivência mista `5x2+12x36`, `CLT-EC141-2026.2`, Marco Legal `2026.2`, hash dual `v1`/`v2`), PR [#18](https://github.com/mrdanreal/escala-posto/pull/18) (segurança: remoção de `password_hash` do JSON de `POST /api/login`), PR [#19](https://github.com/mrdanreal/escala-posto/pull/19) (reforço desejado soft por turno e dia da semana `seg`–`dom` compatível com `5x2`, `12x36` e `repair.py`), PR [#20](https://github.com/mrdanreal/escala-posto/pull/20) (diagnóstico seguro S3/R2 + `User-Agent` em `scripts/backup_r2.py`) e PR [#21](https://github.com/mrdanreal/escala-posto/pull/21) (limpeza da tela `Início & Fluxo` para `admin`/`gerente`, removendo *Primeiro Ciclo do Posto* e colapsando *Configuração Inicial do Posto* sob demanda após setup). Submeter regras `12x36` / Marco Legal `2026.2` a parecer jurídico quando a consultoria for contratada. | PO / Mantenedor |
| **Fase 3 — Landing Page (`/`), Conforto 5x2 e Cobrança Asaas v3 + Beta (`PRs #23–#25`)** | **Entregues na `main` (86/86 testes passando):** PR [#23](https://github.com/mrdanreal/escala-posto/pull/23) (separação da Landing Page pública `/` e SPA autenticada `/app`, preservando `/equipe` e compatibilidade de `/reset-password` e links de recuperação); PR [#24](https://github.com/mrdanreal/escala-posto/pull/24) (penalidade leve *soft constraint* `WEIGHT_CONSECUTIVE_6_DAYS = 4` no `solver.py` e `repair.py` para evitar blocos de 6 dias consecutivos na `5x2` sem afetar viabilidade nem equidade de domingos); PR [#25](https://github.com/mrdanreal/escala-posto/pull/25) (integração **Asaas v3** — Pix, boleto, cartão, `ASAAS_EMIT_NFSE=false` por padrão, webhook → `stations.billing_status` + gate `HTTP 402` —, Cortesia Beta no Superadmin, Gerador de Convites Beta com validade obrigatória sem cupons perpétuos via `?convite=CODIGO` sem cartão e transição limpa da cortesia para plano pago; [ADR-0010](../adr/0010-cobranca-asaas-v3-cortesia-e-convites-beta.md)). **Pendência operacional de go-live:** configurar `ASAAS_API_KEY`, `ASAAS_ENV=production` e `ASAAS_WEBHOOK_TOKEN` no Railway e cadastrar o webhook no painel Asaas. | PO / Mantenedor |
| **Onboarding, Posto Fechado, Limpeza de UX e Assinatura Reativa (`PRs #27–#30`)** | **Entregues na `main` (104/104 testes passando):** PR [#27](https://github.com/mrdanreal/escala-posto/pull/27) (postos novos via `POST /api/signup` e `POST /api/stations` começam com **0 turnos e 0 frentistas**; o checklist *Configuração Inicial do Posto* reflete o progresso real salvo no banco e o modelo sugerido Manhã + Tarde vira rascunho editável; `POST /generate` sem turnos/frentistas responde `HTTP 400`); PR [#28](https://github.com/mrdanreal/escala-posto/pull/28) (**Posto fechado** em feriados ou datas comuns — `closed` em `holidays_json` / `closed_dates` —, cobertura zerada no solver, reparo e auditoria com regra `CLOSED_DAY_WORK`, badge `FECHADO` no mural e no `/equipe`, tipo `POSTO_FECHADO` no REP-P e hash retrocompatível; [ADR-0011](../adr/0011-posto-fechado-em-datas-especificas.md)); PR [#29](https://github.com/mrdanreal/escala-posto/pull/29) (remoção de botões/CTAs redundantes em *Escala & Mural*, *Início & Fluxo*, *Equipe & Turnos* e *Histórico*); PR [#30](https://github.com/mrdanreal/escala-posto/pull/30) (remoção das menções visíveis a "Asaas" na SPA e nas mensagens da API ao cliente — trocadas por termos neutros como "Assinatura Ativa" e "provedor de pagamento", preservando variáveis `ASAAS_*`, rota de webhook e logs técnicos — e atualização automática do status da assinatura sem F5 via campo `payment_pending` em `GET /api/billing/status` + polling leve de 5s no frontend). **Acompanhar:** orientar clientes beta sobre o efeito remuneratório de dias fechados (risco **R-18**) e medir a ativação de postos zerados (KPI *Ativação*). | PO / Mantenedor |
| **Condução do Gerente Leigo, Feriados Nacionais e Mobile `/equipe` (`PR #32`)** | **Entregue na `main` (111/111 testes passando):** PR [#32](https://github.com/mrdanreal/escala-posto/pull/32) (barra fixa *"Próximo passo"* no cabeçalho conduzindo a jornada real do posto — turnos → equipe → gerar → publicar → enviar links → acompanhar pedidos/ciência → próximo período —, substituindo `#topbarActions` e CTAs concorrentes; rascunho não conclui mais o setup *"Gerar e publicar"* — checklist exibe *"Falta publicar"* / *"Publicar agora"* e abre o modal de envio de links automaticamente após publicar —; **feriados nacionais** fixos e móveis pré-marcados e editáveis no assistente com desmarcação lembrada por posto, Corpus Christi apenas sugerido e alerta na revisão quando um feriado nacional fica desmarcado; **linguagem simples** com jargão jurídico/técnico recolhido em blocos `<details>` *"Base legal"* / *"Detalhes técnicos"*, banner *"Padrão recomendado"* na etapa de regras e mensagens de erro OJ 360 acionáveis em `solver.py`; correções mobile em `/equipe` — campos em `16px` evitando zoom automático no iOS, abas e botões `>= 44px`, altura com `min-h-dvh` e datas de solicitação iniciando vazias). **Acompanhar:** impacto na conversão de setup para primeira escala publicada (KPI *Ativação*) e na *Ciência da equipe* via celular. | PO / Mantenedor |
| **Lançamento Controlado (Soft-Launch) — Limite de Organizações no Signup (`PR #34`)** | **Entregue na `main` (117/117 testes passando):** PR [#34](https://github.com/mrdanreal/escala-posto/pull/34) (teto configurável de organizações clientes no cadastro público `POST /api/signup` via env var `SIGNUP_ORG_LIMIT` — padrão `0` = sem limite — com sobrescrita em tempo real pelo painel Superadmin em `app_settings.signup_org_limit`, prevalecendo sobre a env var sem exigir reinicialização; contagem consistente em SQLite e PostgreSQL excluindo a conta técnica da plataforma vinculada a `superadmin`; bypass garantido para convites beta nominais válidos em `beta_coupons`, mantendo o cadastro liberado mesmo com o teto público atingido e retornando `HTTP 403` com `support_email` para lista de espera/convite nos demais casos; campos aditivos em `GET /api/public/signup-config` — `public_signup_open`, `signup_limit_reached`, `signup_spots_limited`, `beta_invite_allowed` —, aviso amigável na aba *Criar Conta* (`/app`) preservando o campo de convite beta e contador `X / Y organizações` em *Organizações* e *Parâmetros & Termos* do Superadmin). **Acompanhar:** ocupação do lote inicial (KPI *Cadastros* × `signup_org_limit`), pedidos de lista de espera via `support_email` e revisão do teto antes de abrir campanhas pagas (risco **R-19**). | PO / Mantenedor |
| **Continuidade de Escala Vigente Externa (Caminho B) e `carryover_snapshot` (`PR #36`)** | **Entregue na `main` (123/123 testes passando):** PR [#36](https://github.com/mrdanreal/escala-posto/pull/36) (fluxo condicional na Etapa 1 — *"Começar do zero"* vs. *"Já existe uma escala rodando"* — e bloco condicional *"Continuidade da escala anterior"* na Etapa 2 substituindo as antigas colunas transitórias *Domingos seguidos* / *Dias seguidos* da tabela permanente da equipe, com marcação visual dos domingos e últimos 6 dias na `5x2`, último plantão na `12x36`, validação preventiva de viabilidade e resumo explícito na Etapa 5; priorização de escalas `published` sobre `draft` em `GET /api/stations/{id}/carryover` com alerta quando só houver rascunho; fronteira CLT completa no `solver.py`, `repair.py` e `audit_schedule_consistency` — interjornada 11h, janela móvel 24h, Súmula 110 35h/59h, descanso 36h na `12x36` inclusive plantão noturno no dia -2, e semana ISO parcial via `prev_iso_week_days_worked`/`prev_iso_week_units_worked`; persistência do snapshot imutável `carryover_snapshot` em `schedules.result_json` isolando reparos mid-month, auditoria e `coverage_candidates` de alterações futuras em `employees.prev_*` sem alterar `escala-legal-hash-v1`/`v2`). **Acompanhar:** adoção por postos migrando de planilhas/escalas em papel (KPI *Ativação*) e qualidade do preenchimento manual no Caminho B (risco **R-20**). | PO / Mantenedor |
| **Isenção explícita de limite de postos e UI para `superadmin` (`PR #38`)** | **Entregue na `main` (125/125 testes passando; governança sincronizada em PR [#37](https://github.com/mrdanreal/escala-posto/pull/37)):** PR [#38](https://github.com/mrdanreal/escala-posto/pull/38) (expõe `station_limit_exempt` e `is_superadmin` em `/api/me`, `/api/login` e `/api/billing/status`, suprime `show_subscribe_cta` e `show_migrate_from_complimentary_cta` para `role == "superadmin"` e exibe `ilimitado (Superadmin)` sem CTAs enganosos de contratação na sidebar, badge de cota, painel *Plano & Assinatura*, modal de integrações e lista de organizações do Painel Superadmin, preservando intacto o bloqueio `HTTP 402` para contas cliente `role == "admin"` e `HTTP 403` para `gerente`). | PO / Mantenedor |
| **Healthcheck público (`GET/HEAD /health`) e trava `DATABASE_URL` em `popular_teste.py` (`PR #39`)** | **Entregue na `main` (132/132 testes passando):** PR [#39](https://github.com/mrdanreal/escala-posto/pull/39) (endpoint público leve `GET /health` e `HEAD /health` sem autenticação nem rate limit, com `Cache-Control: no-store`, executando `SELECT 1` em SQLite/PostgreSQL via `database.check_db_connection()` e respondendo `200` `{"status": "ok", "database": "ok"}` ou `503` `{"status": "error", "database": "unavailable"}` sem vazar credenciais/DSN/stack traces; trava preventiva em `popular_teste.py` abortando com exit code `1` antes de importar/conectar ao banco quando `DATABASE_URL` estiver definida, salvo dupla confirmação explícita em dev/homologação `ALLOW_DESTRUCTIVE_SEED=I_UNDERSTAND python popular_teste.py --allow-database-url`). Risco **R-16** mitigado em código e endpoint `/health` pronto para monitor externo na fila operacional de go-live. | Mantenedor |
| **Avaliação geral do projeto, fila operacional de go-live e decisão de `staging` (16–17/12/2026)** | **Concluída** (`docs/avaliacao-projeto-e-prontidao-producao.md` no Agent Store do Projeto): veredito **pronto para abrir Beta Pago / Soft-Launch controlado (3–10 postos reais)**. Com `GET/HEAD /health` e a trava em `popular_teste.py` (R-16) já entregues no PR [#39](https://github.com/mrdanreal/escala-posto/pull/39), a **fila operacional de go-live em andamento** concentra-se em: (1) e-mail `suporte@escalaposto.com.br` Passos 4–5 no Railway, (2) virada Asaas para Produção + 1 Pix real, (3) ativar monitor externo apontando para `GET/HEAD https://escalaposto.com.br/health`, (4) definir `signup_org_limit` do 1º lote no Superadmin e (5) ensaio ponta a ponta em aba anônima como `role="admin"` + celular físico. **Decisão explícita do PO (MrDan, 17/12/2026):** manter a fila atual de go-live e criar o ambiente de testes (`staging`) em paralelo no Railway após um período inicial em produção, para validar novas funcionalidades e correções sem perturbar a produção (ver [Releases e Ambientes](RELEASES-E-AMBIENTES.md) §2 e risco **R-04**). **Produção ampla (`v1.0.0` + mídia paga)** condicionada a pilotos ativos, `staging` (R-04), `pytest` contra PostgreSQL no CI (R-09), pool/fila assíncrona (ADR-0007 / R-07 / R-08), parecer jurídico formal (R-03/R-17/R-18) e lacunas LGPD. | PO / Mantenedor |
| **Backlog registrado — Próxima onda pós-validação beta** | Dois itens priorizados para a onda seguinte após feedback dos postos beta: **(a) Avisos operacionais ao gerente sobre regras de conforto (*soft constraints*)** — notificar na UI quando o motor precisar relaxar alguma meta de conforto (ex.: blocos de 6 dias consecutivos na `5x2`, reforço desejado parcial/no mínimo, troca de turno ou backup de almoço) mesmo mantendo 100% de conformidade CLT; **(b) Cadastro de WhatsApp do frentista e envio/compartilhamento do link `/equipe`** — campo de WhatsApp no cadastro da equipe com fluxo facilitado para enviar o link pessoal `/equipe#t=...` (avaliando aderência LGPD antes da implementação). | PO / Mantenedor |
| **E-mail dedicado e aquisição (`escalaposto.com.br`)** | Domínio `https://escalaposto.com.br/` ativo com HTTPS no Railway, DNS na Cloudflare e Landing Page `/` publicada (PR [#23](https://github.com/mrdanreal/escala-posto/pull/23)). **E-mail dedicado `suporte@escalaposto.com.br`:** Cloudflare Email Routing ativo e domínio verificado no Resend, aguardando o Passo 4 no Railway (atualizar `RESEND_API_KEY`/`MAIL_FROM`, garantir `APP_BASE_URL=https://escalaposto.com.br` e atualizar `app_settings.support_email` substituindo o provisório `criaescalafacil@gmail.com`) + campanha Google Ads isolada. | PO / Mantenedor |
| **~1 mês após entrada em produção** | Revisar todos os papéis em aberto (2º revisor, suporte N1–N2, consultoria jurídica, encarregado LGPD). Ao designar 2º revisor, habilitar exigência de 1 aprovação + Code Owner na proteção da `main`. | PO |

---

## 5. Artefatos de Gestão e Onde Ficam

| Artefato | Local | Dono |
| --- | --- | --- |
| Visão, planos, roadmap e monetização | `docs/monetization-and-roadmap.md` (Agent Store do Projeto) | PO |
| Avaliação geral e prontidão para produção | `docs/avaliacao-projeto-e-prontidao-producao.md` (Agent Store do Projeto) | PO / Mantenedor |
| Tarefas e status | Tracker do Projeto "ESCALA" (Grok Build) | PO |
| Governança, RACI e cadência | Este documento | PO |
| Matriz de Riscos | [`RISCOS.md`](RISCOS.md) | Mantenedor |
| Releases, ambientes, backup/DR | [`RELEASES-E-AMBIENTES.md`](RELEASES-E-AMBIENTES.md) | Mantenedor |
| Definition of Ready / Done e fluxo de contribuição | [`CONTRIBUTING.md`](../../CONTRIBUTING.md) | Mantenedor |
| Suporte, severidades e SLA | [`SUPORTE-E-SLA.md`](SUPORTE-E-SLA.md) | Suporte |
| Privacidade e LGPD | [`LGPD.md`](LGPD.md) | Encarregado LGPD |
| KPIs e metas | [`KPIS.md`](KPIS.md) | PO |
| Decisões técnicas (ADRs) | [`docs/adr/`](../adr/README.md) | Mantenedor |
| Histórico de versões | [`CHANGELOG.md`](../../CHANGELOG.md) | Mantenedor |
| Política de segurança | [`SECURITY.md`](../../SECURITY.md) | Mantenedor |
| Documentação técnica e Runbook | [`docs/`](../) | Mantenedor |
