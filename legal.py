from typing import Any

DEFAULT_TERMS_VERSION = "2026.2"


def get_legal_terms_document(version: str = DEFAULT_TERMS_VERSION) -> dict[str, Any]:
    ver = (version or DEFAULT_TERMS_VERSION).strip() or DEFAULT_TERMS_VERSION
    sections = [
        {
            "id": "marco_legal",
            "title": "1. Marco Legal Trabalhista de Referência",
            "body": (
                "O Escala Legal (5x2 & 12x36) utiliza regras algorítmicas parametrizadas com base na legislação trabalhista "
                "federal brasileira aplicável à jornada de trabalho em postos revendedores de combustíveis, em especial: "
                "Consolidação das Leis do Trabalho (CLT — Decreto-Lei nº 5.452/1943, Arts. 59-A, 60 parágrafo único, 66, 67, "
                "71 e §4º, 73 §§1º e 5º, 130, 134 §§1º e 3º, 193 e 386), Emenda Constitucional nº 141/2026 "
                "(redução escalonada do limite semanal 44h → 42h → 40h no regime 5x2), Lei nº 605/1949 (Repouso Semanal Remunerado), "
                "Lei nº 10.101/2000 (rodízio de domingos), Portarias do Ministério do Trabalho e Emprego — Portaria MTE nº 2.041/2026, "
                "Portaria MTE nº 1.316/2026, Portaria MTP nº 671/2021 (REP-P) e Portaria MTb nº 1.109/2016 (Anexo Benzeno/NR-9, "
                "NR-15 e NR-16) — além de entendimentos consolidados do STF (ADI nº 5994 — constitucionalidade da 12x36 por acordo "
                "individual escrito, CCT ou ACT) e do TST (Súmulas nº 60 II, nº 110 e nº 146; OJs nº 360, nº 388 e nº 410 da SDI-1)."
            ),
        },
        {
            "id": "natureza_ferramenta",
            "title": "2. Natureza de Ferramenta de Apoio Algorítmico",
            "body": (
                "A plataforma Escala Legal é uma ferramenta tecnológica de apoio à elaboração, simulação, "
                "auditoria matemática e exportação de escalas de trabalho nos regimes 5x2 e 12x36. Seus cálculos, alertas, "
                "relatórios e Laudos Técnico-Trabalhistas têm caráter exclusivamente auxiliar e técnico-informativo, "
                "NÃO substituindo assessoria jurídica trabalhista, departamento pessoal, consultoria contábil, "
                "formalização contratual/sindical em RH, sistemas oficiais de registro eletrônico de ponto (REP-P/REP-C) "
                "ou folha de pagamento."
            ),
        },
        {
            "id": "responsabilidade_usuario",
            "title": "3. Responsabilização Explícita do Usuário, Empregador e Contador",
            "body": (
                "Ao utilizar a plataforma, o USUÁRIO, o EMPREGADOR (titular do posto ou rede) e seu respectivo "
                "CONTADOR ou escritório de departamento pessoal declaram ciência e assumem responsabilidade "
                "integral e exclusiva por: (a) veracidade, exatidão e atualização dos dados inseridos no sistema "
                "(regimes 5x2/12x36, horários de turnos, intervalos concedidos ou indenizados, gênero, férias, atestados, "
                "feriados municipais/estaduais, CPFs e matrículas); (b) conferência e correta parametrização das Convenções "
                "Coletivas de Trabalho (CCT) e Acordos Coletivos de Trabalho (ACT) locais/regionais vigentes — incluindo "
                "eventual vedação ou restrição sindical à escala 12x36 em pista de abastecimento (SINPOSPETRO), pagamento "
                "de feriados em dobro na 12x36, autorização para intervalo de 30 minutos, revezamento de 8 horas, adicionais "
                "e pisos sindicais; (c) formalização e guarda em RH do acordo individual escrito, CCT ou ACT exigido pelo "
                "Art. 59-A da CLT para adoção da jornada 12x36, bem como conformidade de saúde e segurança ocupacional "
                "(PGR, PCMSO, LTCAT, periculosidade por inflamáveis — Art. 193 CLT/NR-16 — e controle de agentes insalubres "
                "como benzeno, óleos e graxas — Art. 60 CLT/NR-15/Portaria MTb nº 1.109/2016); (d) revisão humana final de "
                "toda escala gerada, editada manualmente ou retificada antes de sua publicação, afixação em mural ou "
                "comunicação à equipe; e (e) fechamento oficial da folha de pagamento, apuração de ponto (REP-P/eSocial), "
                "pagamento de verbas trabalhistas/previdenciárias (inclusive adicional noturno, prorrogação pós-05h e "
                "intrajornada indenizada) e adequação a decisões judiciais ou normas supervenientes."
            ),
        },
        {
            "id": "auditoria_lgpd",
            "title": "4. Auditoria de Aceite, Limitação de Responsabilidade e LGPD",
            "body": (
                "A plataforma não se responsabiliza por autuações fiscais, passivos trabalhistas, erros de folha "
                "ou decisões operacionais decorrentes de dados incorretos, parâmetros sindicais incompatíveis com "
                "a CCT/ACT local ou ausência de revisão final pelo empregador/contador. O aceite desta versão "
                f"({ver}) é registrado de forma auditável (usuário, organização, versão, data/hora UTC, endereço IP "
                "e navegador). Os dados cadastrais de colaboradores (incluindo CPF opcional, mascarado no mural) "
                "são tratados exclusivamente para execução das funcionalidades contratadas, em conformidade com a "
                "Lei Geral de Proteção de Dados Pessoais (LGPD — Lei nº 13.709/2018)."
            ),
        },
    ]
    full_text = "\n\n".join(f"{s['title']}\n{s['body']}" for s in sections)
    return {
        "terms_version": ver,
        "title": "Termos de Uso, Marco Legal Trabalhista e Responsabilidade Técnica",
        "summary": (
            "Ferramenta de apoio algorítmico baseada na CLT, EC nº 141/2026 e Portarias do MTE. "
            "A revisão final da escala, a conferência de CCT/ACT local, os dados inseridos e o fechamento "
            "de folha/ponto são de responsabilidade exclusiva do usuário, empregador e contador."
        ),
        "sections": sections,
        "full_text": full_text,
        "acknowledgment_checkbox_text": (
            f"Li, compreendi e aceito integralmente os Termos de Uso e Marco Legal (versão {ver}), "
            "assumindo responsabilidade pela conferência de dados, CCT/ACT local, revisão final das escalas "
            "e fechamento de folha e ponto."
        ),
    }
