# ADR-0010: Cobrança Recorrente via Asaas v3, Cortesia Beta e Convites Beta com Validade Obrigatória

- **Status:** Aceito (entregue no PR [#25](https://github.com/mrdanreal/escala-posto/pull/25))
- **Data:** 2026-12-15
- **Decisores:** PO, Mantenedor

## Contexto
O [ADR-0005](0005-gate-de-billing-402-por-posto.md) definiu o gate `HTTP 402` por posto (`stations.billing_status`), mas a alteração do status era manual (risco **R-12**). Na Fase 3, o produto precisa:
1. Automatizar cobrança recorrente no Brasil com **Pix, boleto e cartão de crédito**, sem travar o go-live com emissão automática obrigatória de NFS-e.
2. Operar uma fase de **validação beta** com postos convidados sem exigir cartão de crédito na entrada, mas **sem criar cupons perpétuos** e com caminho claro de saída/transição para o plano pago.

## Decisão
Adotar **Asaas (API v3)** como gateway de cobrança recorrente e implementar gestão nativa de Cortesia Beta e Convites Beta no monolito (`billing.py`, `database.py`, `main.py`, `static/app.js`):

1. **Integração Asaas v3 (`billing.py`):**
   - Cliente HTTP leve (biblioteca padrão `urllib`, sem SDK pesado) suportando `ASAAS_ENV=sandbox` e `production`.
   - Planos iniciais: *Posto Único* (`R$ 149/mês` ou `R$ 119/mês` no anual) e *Rede até 5 postos* (`R$ 499/mês` ou `R$ 399/mês` no anual), aceitando `PIX`, `BOLETO` e `CREDIT_CARD`.
   - Emissão de NFS-e desativada por padrão via `ASAAS_EMIT_NFSE=false` (habilitável posteriormente sem mudar o contrato).
2. **Webhook autenticado sincronizando `stations.billing_status`:**
   - `POST /api/billing/asaas/webhook` valida o header `asaas-access-token` com `hmac.compare_digest` contra `ASAAS_WEBHOOK_TOKEN` (`HTTP 403` se não configurado no servidor; `HTTP 401` se ausente ou inválido).
   - Mapeamento de eventos para `stations.billing_status` (automatizando o gate `HTTP 402` do ADR-0005): `PAYMENT_CONFIRMED` / `PAYMENT_RECEIVED` → `active`; `PAYMENT_OVERDUE` → `past_due`; `SUBSCRIPTION_DELETED` / `PAYMENT_REFUNDED` → `suspended`.
3. **Cortesia Beta no Superadmin (`organizations.complimentary_*`):**
   - Colunas aditivas e idempotentes em `organizations` (`complimentary_active`, `complimentary_until`, `complimentary_reason`, `complimentary_granted_by`, `complimentary_granted_at`, `beta_coupon_code`).
   - Enquanto vigente, libera todos os postos da organização (`billing_status = 'active'`) sem exigir Asaas e protege contra rebaixamento indevido por eventos de webhook.
   - Expira automaticamente ao atingir `complimentary_until` (reativando o gate `HTTP 402` sem intervenção manual) e suporta **saída/transição limpa para plano pago** (alerta antecipado com `<= 7` dias restantes e encerramento da cortesia na confirmação do primeiro pagamento no Asaas).
4. **Gerador de Convites Beta (`beta_coupons`) sem cupons perpétuos:**
   - Nova tabela `beta_coupons` (incluída em `_PG_ID_TABLES` para compatibilidade SQLite/PostgreSQL).
   - Exige obrigatoriamente **prazo de validade para resgate** (`valid_until` ou `redeem_days`) **e** **duração da cortesia** (`complimentary_days`, 1–730 dias) — cupons perpétuos são rejeitados na validação.
   - Gera códigos únicos (`BETA-XXXX-XXXX`) e link pronto `/app?convite=CODIGO` (com redirecionamento de `/?convite=CODIGO` → `/app?convite=CODIGO`) para cadastro com auto-liberação imediata sem cartão.

## Alternativas consideradas
- **Stripe:** excelente para cartão internacional, mas exige configurações adicionais para boleto/Pix recorrente no mercado brasileiro de postos; Asaas oferece Pix, boleto e cartão nativamente em uma única API v3.
- **Manter ativação manual de `billing_status` durante todo o beta:** aumenta erro operacional e não valida o fluxo real de cobrança e conversão.
- **Permitir cupons/cortesia sem data de expiração:** gera base gratuita permanente sem incentivo ou mecanismo automático de transição para plano pago.

## Consequências
- (+) Automatiza o gate `HTTP 402` (ADR-0005) e mitiga o risco **R-12** no código.
- (+) Permite aquisição e validação beta sem atrito de cartão, com expiração determinística e transição assistida para assinatura paga.
- (−) Introduz duas novas credenciais sensíveis (`ASAAS_API_KEY`, `ASAAS_WEBHOOK_TOKEN`) sob gestão de segredos (risco **R-11** e [`SECURITY.md`](../../SECURITY.md)).
- (−) Inclui o **Asaas** como sub-operador de dados pessoais/cadastrais (CPF/CNPJ, e-mail, telefone) a formalizar na lista de sub-operadores e DPA ([`docs/gestao/LGPD.md`](../gestao/LGPD.md), lacuna L-6).
- **Estado em 15/12/2026:** implementado e coberto por testes automatizados na `main` (PR [#25](https://github.com/mrdanreal/escala-posto/pull/25)); ativação em produção depende apenas de configurar `ASAAS_API_KEY`, `ASAAS_ENV=production` e `ASAAS_WEBHOOK_TOKEN` no Railway e cadastrar o webhook no painel Asaas.
