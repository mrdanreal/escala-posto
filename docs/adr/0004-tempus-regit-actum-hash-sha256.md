# ADR-0004: Snapshot Imutável *Tempus Regit Actum* com Hash SHA-256

- **Status:** Aceito (retroativo, introduzido nos PRs #9 e #10)
- **Data:** 2026-12-12
- **Decisores:** PO, Mantenedor

## Contexto
Uma escala publicada é documento com efeito trabalhista. Ela deve continuar refletindo as regras vigentes quando foi publicada, mesmo que a legislação, o cadastro dos frentistas ou o código mudem depois, e precisa ser verificável contra adulteração.

## Decisão
Ao publicar, o sistema grava um snapshot completo (escala, resumo por frentista, laudo e `LEGAL_RULESET_VERSION`) e calcula um `legal_hash` SHA-256 determinístico no esquema `escala-legal-hash-v1`. Alterações posteriores só ocorrem por **retificação**, que cria nova versão em `schedule_versions` sem apagar a anterior. A verificação recalcula o hash e devolve `integrity_valid`.

## Alternativas consideradas
- **Recalcular a escala sob demanda com as regras atuais:** perde o valor probatório.
- **Assinatura digital ICP-Brasil:** maior força jurídica, porém custo e complexidade altos nesta fase (pode virar ADR futuro).

## Consequências
- (+) Prova de integridade e histórico completo de retificações.
- (−) Dados pessoais (nome, CPF) ficam dentro de snapshots imutáveis, o que conflita com pedidos de eliminação (LGPD, lacuna L-3).
- (−) Qualquer mudança no formato do hash exige novo esquema (`-v2`) e versão MAJOR.
