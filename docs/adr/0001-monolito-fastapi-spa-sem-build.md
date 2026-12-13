# ADR-0001: Monolito FastAPI com SPA Estática sem Etapa de Build

- **Status:** Aceito (retroativo)
- **Data:** 2026-12-09
- **Decisores:** PO, Mantenedor

## Contexto
Produto em fase inicial, mantido por uma pessoa com apoio de agentes, com deploy no Railway. A prioridade é velocidade de entrega e operação simples.

## Decisão
Um único processo FastAPI (`main.py`) serve a API JSON e os arquivos estáticos (`static/index.html`, `static/app.js`, `static/crew.html`, `static/crew.js`). O frontend é JavaScript puro, com Tailwind e fontes via CDN, sem bundler nem `node_modules`.

## Alternativas consideradas
- **SPA com React/Vite separada:** melhor organização de componentes, mas exige pipeline de build e dois deploys.
- **Microsserviços (API, motor, notificações):** isolamento de carga do CP-SAT, porém complexidade operacional desproporcional ao estágio.

## Consequências
- (+) Deploy único e simples (`railway.json`); qualquer pessoa roda localmente com `uvicorn`.
- (−) `main.py` e `app.js` são grandes, o que aumenta o risco de regressões; mitigado por testes e CI.
- (−) Dependência de CDN no navegador (risco R-15).
- (−) O motor roda no mesmo processo da API (risco R-10).
