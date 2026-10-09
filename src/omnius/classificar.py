"""Classificação preliminar dos documentos pelo título da árvore.

Os padrões saíram da amostra do reconhecimento e vão sendo afinados com o
relatório do `omnius validar`. A ordem importa: vale a primeira categoria que
casar (minuta e proposta vêm antes para não passarem por decisão).
"""
from __future__ import annotations

import re
import unicodedata

CATEGORIAS: list[tuple[str, re.Pattern[str]]] = [
    (nome, re.compile(padrao))
    for nome, padrao in [
        ("relatorio_fiscalizacao", r"relatorio.*fiscaliza"),
        ("minuta_ou_proposta", r"^(minuta|proposta)\b"),
        ("julgamento_1a", r"^(termo de |decisao de )?julgamento\s*-?\s*(em\s*)?1\s*[ao°]?\s*inst"
                          r"|^julgamento\s*-\s*instancia"),
        ("julgamento_2a", r"^(termo de |decisao de )?julgamento\s*-?\s*(em\s*)?2\s*[ao°]?\s*inst"
                          r"|^decisao da presidencia"),
        ("decisao_recurso", r"^decisao de recurso"),
        ("transito_em_julgado", r"transito em julgado"),
        ("sentenca_judicial", r"sentenca|decisao judicial|decisao liminar"),
        ("decisao_outra", r"^decisao\b|^despacho decisorio"),
        ("despacho_saneador", r"^despacho saneador"),
        ("adesao_conversao", r"adesao|conversao (da |de )?multa|termo de compromisso"),
        ("quitacao_pagamento", r"quitacao|comprovante de pagamento|relatorio de pagamento"),
        ("resumo", r"^resumo\b"),
        ("relatorio_circunstanciado", r"^relatorio circunstanciado"),
        ("parecer", r"^parecer\b"),
        ("ata_julgamento", r"^ata\b"),
        ("publicacao_julgamento", r"(edital|intimacao|notificacao).*(julgamento|decisao)"),
        ("conciliacao", r"conciliacao"),
        ("auto_infracao", r"^(auto de infracao|anexo multa)\b"),
        ("planilha_debito", r"planilha.*(debito|consolidacao)"),
        ("embargo", r"embarg"),
        ("prescricao", r"prescri"),
        ("digitalizacao", r"digitaliza|tramite fisico"),
        # "Decisão" em qualquer posição, depois das categorias mais específicas.
        ("decisao_outra", r"\bdecis(ao|oes)\b"),
    ]
]

# Categorias que contam como decisão de julgamento no relatório.
DECISOES = {"julgamento_1a", "julgamento_2a", "decisao_recurso"}

# Documentos que valem baixar para extrair os dados do auto: decisões e as peças
# que as resumem (Resumo, minuta, relatório, parecer...). A digitalização entra
# à parte, só quando o processo não tem peça digital útil.
SELECIONADAS = DECISOES | {
    "relatorio_fiscalizacao", "minuta_ou_proposta", "transito_em_julgado", "decisao_outra", "resumo",
    "relatorio_circunstanciado", "parecer", "ata_julgamento", "publicacao_julgamento",
    "conciliacao", "auto_infracao", "embargo", "prescricao",
    "sentenca_judicial", "despacho_saneador", "adesao_conversao",
}
# Fora por enquanto (só alimentavam os extras, que estão desligados):
# planilha_debito, quitacao_pagamento.

_NUMERO_SEI = re.compile(r"\s*\(?\d{6,}\)?\s*$")
_NUMERO_FINAL = re.compile(r"\s+\d+$")


def normalizar(titulo: str) -> str:
    """Minúsculas, sem acento e com travessão virando hífen: "1ª" vira "1a"."""
    s = unicodedata.normalize("NFKD", titulo)
    s = "".join(c for c in s if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", s.lower().replace("–", "-").replace("—", "-")).strip()


def classificar(titulo: str) -> str | None:
    t = normalizar(titulo)
    for nome, padrao in CATEGORIAS:
        if padrao.search(t):
            return nome
    return None


def sem_numero(titulo: str) -> str:
    """Título sem o número SEI e o número do documento, para agrupar:
    "Julgamento - 1ª Instância 439 (021499055)" -> "Julgamento - 1ª Instância"."""
    return _NUMERO_FINAL.sub("", _NUMERO_SEI.sub("", titulo)).strip()
