# ADR-0005: Gate de Billing `402` por Posto para Integrações Pagas

- **Status:** Aceito (retroativo, introduzido nos PRs #9 e #11)
- **Data:** 2026-12-12
- **Decisores:** PO

## Contexto
O modelo comercial cobra por posto, e as integrações (webhook HMAC, API Pull com token `el_`, envio automático de e-mail) são recurso pago. Ainda não há gateway de pagamento.

## Decisão
Cada posto tem `billing_status` (`trial`, `active`, `past_due`, `suspended`). Gerar tokens, ativar envio automático e usar a API Pull exigem posto `active` (e organização ativa para quem não é `superadmin`); caso contrário a API responde **`HTTP 402 Payment Required`**. Suspensão da organização inteira responde `403`.

## Alternativas consideradas
- **Cobrança por organização:** mais simples, mas não acompanha o preço por posto do plano Rede.
- **Bloquear o sistema inteiro sem pagamento:** prejudica a ativação no trial.

## Consequências
- (+) Separação clara entre uso gratuito e recursos pagos.
- (−) Enquanto não houver gateway, `billing_status` é alterado manualmente (risco R-12).
- (−) A escolha do gateway (Asaas vs. Stripe) deve ser registrada em novo ADR.
