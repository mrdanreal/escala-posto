# Governança do Projeto: Papéis, Atores, RACI e Cadência

Este documento define **quem decide, quem executa e quem é consultado** no Escala Legal 5x2, e com que frequência o projeto é revisado. Papéis marcados como **"A designar"** são lacunas conhecidas: hoje essas responsabilidades se acumulam no Patrocinador.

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
| **Superadmin da Plataforma** | `superadmin` | Operar o SaaS: parâmetros globais, campanhas, suspensão/reativação de organizações, auditoria de aceites legais. |
| **Empregador / Dono da Rede** | `admin` da organização | Contratar, configurar postos, usuários e integrações; responsável legal pela escala publicada. |
| **Gerente de Posto** | `gerente` (1 ou N postos) | Gerar, ajustar, publicar e retificar escalas; atender solicitações da equipe. |
| **Usuário de Consulta** | `usuario` | Visualizar escalas e exportações (ex.: supervisor, RH). |
| **Frentista (Titular de Dados)** | App da Equipe (`/equipe`) | Ver a própria escala, dar ciência a avisos e solicitar folgas/férias/trocas. |
| **Contador / Escritório de DP** | Consome exportações e API | Fechamento de folha e ponto (CSV Folha, REP-P, JSON, API Pull). |

### 1.3 Fornecedores e Dependências Externas

| Fornecedor | Uso | Risco associado (ver [Riscos](RISCOS.md)) |
| --- | --- | --- |
| **Railway** | Hospedagem, serviço PostgreSQL (provisionado; ativação via `DATABASE_URL` em andamento) / Volume `/data`, HTTPS no domínio `https://escalaposto.com.br/`, deploy automático. | Indisponibilidade, ausência de backups nativos (R-05), perda de volume, limites de plano (R-13). |
| **Cloudflare (DNS + R2)** | DNS do domínio `escalaposto.com.br` e bucket privado **R2** (criado) para armazenar backups criptografados do PostgreSQL a cada 6h (PR [#15](https://github.com/mrdanreal/escala-posto/pull/15), ADR-0008). | Indisponibilidade de DNS/R2 (R-13), ativação pendente dos secrets ou perda da chave `BACKUP_ENCRYPTION_KEY` (R-05, R-11). |
| **Resend / provedor SMTP** | E-mail transacional (boas-vindas, reset de senha, escala publicada); pendente conta dedicada `@escalaposto.com.br`. | Entregabilidade, credenciais. |
| **GitHub** | Código-fonte, PRs, CI e workflows de backup/ensaio de restauração (GitHub Actions). | Acesso indevido, vazamento de secrets (R-11), indisponibilidade do CI. |
| **Google OR-Tools** | Motor CP-SAT (escala 5x2 e frente 12x36 em implementação). | Mudanças de API entre versões (`ortools>=9.11`). |
| **CDNs (Tailwind CSS, Google Fonts)** | Estilo do frontend no navegador. | Bloqueio em redes restritas (R-15). |
| **Gateway de Pagamento (Fase 3: Asaas ou Stripe)** | Cobrança recorrente integrada ao `billing_status` + separação Landing Page `/` e `/app` (próxima onda planejada). | Decisão pendente — registrar em ADR (R-12). |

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

### 4.1 Marcos de Revisão Agendados (Lembretes)

| Marco | O que revisar / executar | Dono |
| --- | --- | --- |
| **Ativação final de PostgreSQL + Backup R2 (em andamento)** | PR [#15](https://github.com/mrdanreal/escala-posto/pull/15) entregue, PostgreSQL provisionado no Railway e bucket privado R2 criados. Falta ligar `DATABASE_URL` no serviço web, cadastrar os 6 secrets no GitHub Actions, rodar o 1º backup (`.github/workflows/backup.yml`) e validar o 1º ensaio de restauração (`backup-verify-restore.yml`) — fechando o risco R-05. | Mantenedor |
| **E-mail dedicado e aquisição (`escalaposto.com.br`)** | Domínio `https://escalaposto.com.br/` ativo com HTTPS no Railway e DNS na Cloudflare. Pendentes: criar e-mail dedicado `@escalaposto.com.br` (substituindo o provisório `criaescalafacil@gmail.com` em `app_settings.support_email` e `MAIL_FROM`), garantir `APP_BASE_URL=https://escalaposto.com.br` e estruturar campanha Google Ads isolada. | PO / Mantenedor |
| **Frente Escala 12x36 (em implementação)** | Plano aprovado em 14/12/2026 nos 5 pontos de decisão ([ADR-0009](../adr/0009-escala-12x36-hibrida-e-hash-dual.md)): convivência mista `5x2` + `12x36`, Art. 59-A CLT no nível da escala, teto parametrizável default `720 min`, Súmula 60 II + redução `52m30s`, feriados compensados + flag CCT, trava `1x1` mulheres (Art. 386 CLT), Marco Legal `2026.2` (re-aceite `428`) e hash dual `v1`/`v2`. Submeter a parecer jurídico quando a consultoria for contratada. | PO / Mantenedor |
| **Próxima onda — Fase 3 (Landing Page + Cobrança)** | Separar Landing Page (`/`) da aplicação (`/app`), decidir gateway recorrente (Asaas vs. Stripe via ADR) e integrar webhooks diretamente ao `billing_status` (automatizando o gate `HTTP 402`). | PO / Mantenedor |
| **~1 mês após entrada em produção** | Revisar todos os papéis em aberto (2º revisor, suporte N1–N2, consultoria jurídica, encarregado LGPD). Ao designar 2º revisor, habilitar exigência de 1 aprovação + Code Owner na proteção da `main`. | PO |

---

## 5. Artefatos de Gestão e Onde Ficam

| Artefato | Local | Dono |
| --- | --- | --- |
| Visão, planos, roadmap e monetização | `docs/monetization-and-roadmap.md` (Agent Store do Projeto) | PO |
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
