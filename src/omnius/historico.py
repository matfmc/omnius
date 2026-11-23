"""Leitura da tela de histórico do processo ("Consultar Andamento").

A tela (`acao=procedimento_consultar_historico`) abre no histórico resumido
(`hdnTipoHistorico=R`); o completo (`P`) vem reenviando o formulário
`frmProcedimentoHistorico`, que é o que o botão "Ver histórico completo" faz. A tabela
`tblHistorico` tem quatro colunas: data e hora, unidade, usuário e descrição. A legenda traz
o total: "Lista de Andamentos (54 registros):". O usuário aparece pelo login (o CPF), com o
nome na dica do link; a unidade, pela sigla, com o nome na dica.
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass

from selectolax.lexbor import LexborHTMLParser as HTMLParser, LexborNode as Node

FORMULARIO = "#frmProcedimentoHistorico"
_TOTAL = re.compile(r"\(\s*([\d.]+)\s+registros?")


class TelaInesperada(Exception):
    pass


@dataclass
class Andamento:
    data_hora: str
    unidade: str
    unidade_nome: str
    usuario: str
    usuario_nome: str
    descricao: str


@dataclass
class Pagina:
    tipo: str     # "R" resumido, "P" completo
    numero: int   # página atual, a partir de 0
    paginas: int
    total: int    # registros que o SEI declara
    andamentos: list[Andamento]


def _texto(celula: Node) -> str:
    return re.sub(r"\s+", " ", celula.text(separator=" ")).strip()


def _dica(celula: Node) -> str:
    link = celula.css_first("a[title]")
    return (link.attributes.get("title") or "").strip() if link is not None else ""


def ler_pagina(html: str) -> Pagina:
    pagina = HTMLParser(html)
    if pagina.css_first(FORMULARIO) is None:
        raise TelaInesperada("a tela de histórico não veio (sem frmProcedimentoHistorico)")
    tipo = pagina.css_first("#hdnTipoHistorico")
    atual = pagina.css_first("#hdnInfraPaginaAtual")
    seletor = pagina.css_first("#selInfraPaginacaoSuperior")
    tabela = pagina.css_first("#tblHistorico")
    andamentos, total = [], 0
    if tabela is not None:
        legenda = tabela.css_first("caption")
        m = _TOTAL.search(legenda.text() if legenda is not None else "")
        if not m:
            raise TelaInesperada("a tabela de andamentos veio sem o total de registros na legenda")
        total = int(m[1].replace(".", ""))
        for linha in tabela.css("tr"):
            celulas = linha.css("td")
            if len(celulas) < 4:
                continue
            andamentos.append(Andamento(
                data_hora=_texto(celulas[0]), unidade=_texto(celulas[1]), unidade_nome=_dica(celulas[1]),
                usuario=_texto(celulas[2]), usuario_nome=_dica(celulas[2]), descricao=_texto(celulas[3])))
    return Pagina(
        tipo=(tipo.attributes.get("value") or "") if tipo is not None else "",
        numero=int((atual.attributes.get("value") or 0) if atual is not None else 0),
        paginas=len(seletor.css("option")) if seletor is not None else 1,
        total=total, andamentos=andamentos)


def em_dicionarios(andamentos: list[Andamento]) -> list[dict]:
    return [asdict(a) for a in andamentos]
