# Registro de Decisões de Arquitetura (ADR)

Cada ADR registra **uma** decisão técnica estrutural: contexto, decisão, alternativas e consequências. Um ADR aceito não é editado; se a decisão mudar, crie um novo ADR que o **substitui** e atualize o status do antigo.

Os ADRs 0001–0006 foram escritos **retroativamente** para documentar decisões já presentes no código até o PR [#12](https://github.com/mrdanreal/escala-posto/pull/12).

| ADR | Título | Status |
| --- | --- | --- |
| [0001](0001-monolito-fastapi-spa-sem-build.md) | Monolito FastAPI com SPA estática sem etapa de build | Aceito |
| [0002](0002-motor-cp-sat-or-tools.md) | Motor de escala com OR-Tools CP-SAT | Aceito |
| [0003](0003-camada-sql-dual-sqlite-postgres.md) | Camada SQL dual (SQLite + PostgreSQL) com tradutor | Aceito |
| [0004](0004-tempus-regit-actum-hash-sha256.md) | Snapshot imutável *tempus regit actum* com hash SHA-256 | Aceito |
| [0005](0005-gate-de-billing-402-por-posto.md) | Gate de billing `402` por posto para integrações pagas | Aceito |
| [0006](0006-token-da-equipe-no-fragmento-da-url.md) | Token do App da Equipe no fragmento da URL | Aceito |
| [0007](0007-fila-assincrona-para-integracoes.md) | Fila assíncrona para webhooks e e-mails | Proposto |
| [0008](0008-backup-criptografado-postgres-cloudflare-r2.md) | Backup criptografado PostgreSQL → Cloudflare R2 (6h) | Aceito (ativo e validado em produção — 15/12/2026) |
| [0009](0009-escala-12x36-hibrida-e-hash-dual.md) | Escala 12x36 híbrida (Art. 59-A CLT) e hash dual `v1`/`v2` | Aceito (entregue no PR [#17](https://github.com/mrdanreal/escala-posto/pull/17)) |
| [0010](0010-cobranca-asaas-v3-cortesia-e-convites-beta.md) | Cobrança recorrente via Asaas v3, Cortesia Beta e Convites Beta | Aceito (entregue no PR [#25](https://github.com/mrdanreal/escala-posto/pull/25)) |
| [0011](0011-posto-fechado-em-datas-especificas.md) | Posto fechado em datas específicas (`closed` em `holidays_json`) com hash retrocompatível | Aceito (entregue no PR [#28](https://github.com/mrdanreal/escala-posto/pull/28)) |

## Quando escrever um ADR

- Troca ou inclusão de banco, fila, provedor externo (hospedagem, e-mail, pagamento).
- Mudança em formato de exportação, hash de integridade, autenticação ou isolamento multi-tenant.
- Mudança no modelo de restrições do motor que altere a interpretação legal.

## Modelo

```markdown
# ADR-NNNN: Título

- **Status:** Proposto | Aceito | Substituído por ADR-XXXX | Rejeitado
- **Data:** AAAA-MM-DD
- **Decisores:** (papéis, ver docs/gestao/GOVERNANCA.md)

## Contexto
## Decisão
## Alternativas consideradas
## Consequências
```
