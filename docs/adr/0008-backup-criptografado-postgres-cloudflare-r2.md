# ADR-0008: Backup Criptografado PostgreSQL → Cloudflare R2 (6h)

- **Status:** Aceito (entregue no PR [#15](https://github.com/mrdanreal/escala-posto/pull/15); ativação final em andamento)
- **Data:** 2026-12-13
- **Decisores:** PO, Mantenedor

## Contexto
O plano atual do Railway não oferece backups automáticos do banco de dados, e o PO aprovou metas de continuidade **RPO = 6h** e **RTO = 6h** ([Releases e Ambientes](../gestao/RELEASES-E-AMBIENTES.md) §5, risco **R-05**). Além disso, o repositório `mrdanreal/escala-posto` é público, o que impede o uso de artifacts do GitHub Actions para armazenar dumps contendo dados pessoais de frentistas e usuários (LGPD).

## Decisão
Implementar uma rotina externa automatizada via **GitHub Actions** + **`scripts/backup_r2.py`** com destino a um **bucket privado no Cloudflare R2** (fora do Railway):

1. **Execução a cada 6 horas (`.github/workflows/backup.yml`):** conecta ao PostgreSQL no Railway (`BACKUP_DATABASE_URL`), detecta a versão do servidor, executa `pg_dump --format=custom`, valida o dump com `pg_restore --list`, criptografa na origem com **AES-256-CBC (PBKDF2 200k iterações) + HMAC-SHA256** (`BACKUP_ENCRYPTION_KEY`) e envia `.dump.enc` + `.meta.json` ao bucket privado no Cloudflare R2 via SigV4 (sem gravar artifacts no GitHub).
2. **Retenção:** 30 dias, preservando no mínimo os 8 snapshots mais recentes.
3. **Ensaio automatizado de restauração (`.github/workflows/backup-verify-restore.yml`):** baixa o backup mais recente do R2, valida integridade HMAC/SHA-256, sobe um PostgreSQL efêmero da mesma versão, executa `pg_restore` e verifica tabelas essenciais + `integrity_valid` SHA-256 das escalas publicadas, sem expor dados pessoais nos logs.

## Alternativas consideradas
- **Upgrade de plano / snapshots internos apenas no Railway:** mantém banco e backups no mesmo provedor (ponto único de falha).
- **Backup manual sob demanda:** não garante RPO de 6h e depende de disciplina operacional.
- **S3 da AWS / GCS:** funcionais, porém o Cloudflare R2 elimina custo de *egress* na restauração e centraliza DNS (`escalaposto.com.br`) e armazenamento de backup no mesmo provedor secundário.

## Consequências
- (+) Cópia criptografada fora do Railway com RPO/RTO de 6h/6h e ensaio trimestral reproduzível em 1 clique.
- (+) Conformidade com LGPD ao criptografar antes do upload e nunca gravar dumps em artifacts públicos.
- (−) A perda de `BACKUP_ENCRYPTION_KEY` torna os backups irrecuperáveis — exige guarda em cofre de senhas (risco **R-11**).
- (−) Inclui a Cloudflare (DNS + R2) como sub-operador a formalizar no DPA ([LGPD](../gestao/LGPD.md), lacuna L-6).
- **Estado em 14/12/2026:** PR [#15](https://github.com/mrdanreal/escala-posto/pull/15) mergeado em `main`, serviço PostgreSQL provisionado no Railway e bucket privado R2 criados; ativação final (`DATABASE_URL` no serviço web + cadastro dos 6 GitHub Secrets + 1º backup e ensaio de restauração) em andamento.
