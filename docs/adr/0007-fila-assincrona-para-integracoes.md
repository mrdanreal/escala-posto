# ADR-0007: Fila Assíncrona para Webhooks e E-mails

- **Status:** Proposto
- **Data:** 2026-12-13
- **Decisores:** Mantenedor, PO

## Contexto
Hoje o webhook (timeout de 5s) e o envio de e-mail (8–10s) são executados de forma síncrona dentro de `/publish`, `/retify`, `/signup` e `/forgot-password`. Lentidão ou falha do terceiro aumenta o tempo de resposta e, quando falha, não existe reenvio nem histórico persistido de entregas (risco R-07).

## Decisão proposta
Criar uma tabela de entregas (`integration_deliveries`: tipo, destino, payload, status, tentativas, último erro, datas) e processá-la fora da requisição — inicialmente com `BackgroundTasks` do FastAPI e um *worker* de reprocessamento com backoff exponencial; evoluir para fila dedicada se o volume crescer.

## Alternativas consideradas
- **Manter síncrono:** simples, mas sem garantia de entrega.
- **Fila externa (Redis/RQ, Celery):** robusta, mas acrescenta um serviço ao Railway.

## Consequências esperadas
- (+) Respostas rápidas na publicação e reenvio automático.
- (+) Histórico consultável pelo suporte e KPI de entregas.
- (−) Mais uma tabela e um processo a monitorar.
