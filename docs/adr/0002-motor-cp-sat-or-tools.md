# ADR-0002: Motor de Escala com OR-Tools CP-SAT

- **Status:** Aceito (retroativo)
- **Data:** 2026-12-09
- **Decisores:** Mantenedor

## Contexto
A escala precisa respeitar simultaneamente regras rígidas da CLT (DSR, intervalo de 11h, teto semanal, rodízio de domingos por gênero, ausências, OJ 360), cobertura mínima por turno e continuidade entre meses. Heurísticas gulosas falham ou geram escalas ilegais em combinações difíceis.

## Decisão
Modelar a escala como problema de satisfação de restrições com **Google OR-Tools CP-SAT** (`solver.py`, limite de 15s) e o reparo de escala em andamento com um segundo modelo que minimiza alterações (`repair.py`, limite configurável, 8 workers). A auditoria (laudo de 10 regras) é independente do solver e reavalia a escala final, inclusive edições manuais.

## Alternativas consideradas
- **Heurística própria:** sem garantia de viabilidade e difícil de provar conformidade.
- **Programação linear inteira (MILP) com PuLP/CBC:** viável, porém mais lenta para restrições lógicas.

## Consequências
- (+) Inviabilidade detectável e explicável (`HTTP 400` com diagnóstico).
- (+) Auditoria separada permite detectar violações introduzidas manualmente.
- (−) Consumo de CPU por requisição; concorrência alta exige fila de jobs (risco R-10).
- (−) Atualizações do `ortools` devem passar pelo CI (`requirements.txt` usa `>=9.11`).
