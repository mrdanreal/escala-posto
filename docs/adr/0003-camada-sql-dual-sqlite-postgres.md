# ADR-0003: Camada SQL Dual (SQLite + PostgreSQL) com Tradutor

- **Status:** Aceito (retroativo, introduzido no PR #11)
- **Data:** 2026-12-13
- **Decisores:** Mantenedor

## Contexto
O sistema nasceu em SQLite (arquivo em Volume do Railway). Para multi-tenant em produção é preciso PostgreSQL, sem reescrever todas as consultas nem perder a simplicidade do desenvolvimento local.

## Decisão
`database.py` escolhe o banco em tempo de execução: PostgreSQL se `DATABASE_URL` estiver definida, senão SQLite em `DATA_DIR`. As consultas continuam escritas no dialeto SQLite e `_translate_sql_for_postgres` converte `?`→`%s`, `AUTOINCREMENT`→`SERIAL`, `INSERT OR IGNORE`→`ON CONFLICT DO NOTHING` e adiciona `RETURNING id` para as tabelas em `_PG_ID_TABLES`. As migrações em `init_db()` são aditivas e idempotentes.

## Alternativas consideradas
- **ORM (SQLAlchemy) + Alembic:** solução robusta, mas exigiria reescrever toda a camada de dados.
- **Somente PostgreSQL:** exigiria PostgreSQL também no desenvolvimento e nos testes.

## Consequências
- (+) Testes rápidos em SQLite; produção em PostgreSQL sem mudanças nas rotas.
- (−) Tradução por expressão regular pode falhar com SQL novo (risco R-09): **todo SQL novo precisa ser testado em PostgreSQL**. Recomendação: adicionar ao CI uma execução da suíte com serviço `postgres`.
- (−) Sem pool de conexões (risco R-08).
- (−) Não há ferramenta de migração dos dados SQLite → PostgreSQL; o procedimento ainda precisa ser escrito e ensaiado em staging antes de migrar uma produção existente.
