"""Leitura da tela de Controle de Processos: a lista do que está aberto numa caixa.

A tela (`acao=procedimento_controlar`) é o que o SEI mostra logo depois do login. Na
visualização detalhada ela traz uma tabela só, `tblProcessosDetalhado`, com recebidos e
gerados juntos, 100 por página, e o total na legenda: "Processos (1983 registros - 1 a
100):". Cada linha é um processo (`<tr id="P<id_procedimento>">`).

Aqui só se lê o que a lista mostra. Nenhum link de processo é seguido: ver
`ClienteSEI.listar_caixa`, que trava a sessão nessa única tela.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from selectolax.lexbor import LexborHTMLParser as HTMLParser

FORMULARIO = "#frmProcedimentoControlar"
_TOTAL = re.compile(r"\(\s*([\d.]+)\s+registros?")


class TelaInesperada(Exception):
    """A tela de controle não está como a leitura espera (ex.: visualização resumida)."""


@dataclass
class Processo:
    id: str      # id_procedimento do SEI
    numero: str  # com a máscara, como o SEI mostra: 99999.000001/2026-00


@dataclass
class Pagina:
    numero: int   # página atual, a partir de 0
    paginas: int  # quantas páginas a lista tem
    total: int    # registros que o SEI declara na legenda da tabela
    processos: list[Processo] = field(default_factory=list)


def _valor(pagina: HTMLParser, campo: str) -> str | None:
    el = pagina.css_first(f"#{campo}")
    return el.attributes.get("value") if el is not None else None


def ler_pagina(html: str) -> Pagina:
    pagina = HTMLParser(html)
    if pagina.css_first(FORMULARIO) is None:
        raise TelaInesperada("a tela de Controle de Processos não veio (sem frmProcedimentoControlar)")
    if _valor(pagina, "hdnTipoVisualizacao") != "D":
        raise TelaInesperada(
            "o Controle de Processos está na visualização resumida. No SEI, nesta caixa, clique "
            "em 'Visualização detalhada' e rode de novo (o Omnius não muda preferência do usuário)")
    if _valor(pagina, "hdnMeusProcessos") != "T":
        raise TelaInesperada(
            "o Controle de Processos está em 'atribuídos a mim'. No SEI, nesta caixa, clique em "
            "'Ver todos os processos' e rode de novo (o Omnius não muda preferência do usuário)")

    tabela = pagina.css_first("#tblProcessosDetalhado")
    if tabela is None:  # caixa vazia: o SEI não desenha a tabela
        return Pagina(numero=0, paginas=1, total=0)
    legenda = tabela.css_first("caption")
    m = _TOTAL.search(legenda.text() if legenda is not None else "")
    if not m:
        raise TelaInesperada("a tabela de processos veio sem o total de registros na legenda")

    processos = []
    for linha in tabela.css("tr"):
        id_linha = linha.attributes.get("id") or ""
        if not re.fullmatch(r"P\d+", id_linha):
            continue
        link = linha.css_first('td[data-label="Processo"] a')
        numero = link.text(strip=True) if link is not None else ""
        if not numero:
            raise TelaInesperada(f"linha {id_linha} da lista sem número de processo")
        processos.append(Processo(id=id_linha[1:], numero=numero))

    seletor = pagina.css_first("#selDetalhadoPaginacaoSuperior")
    return Pagina(
        numero=int(_valor(pagina, "hdnDetalhadoPaginaAtual") or 0),
        paginas=len(seletor.css("option")) if seletor is not None else 1,
        total=int(m[1].replace(".", "")),
        processos=processos,
    )
