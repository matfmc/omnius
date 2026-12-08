"""Minuta de decisão: o TXT que quem julga escreve, lido para preencher o modelo do SEI.

Formato (UTF-8, um arquivo por processo, nomeado pelos 17 dígitos):

    PROCESSO 99999.999999/2026-99
    INTERESSADO: AUTOR NÃO IDENTIFICADO
    TERMO DE EMBARGO: ABCD1234
    UNIDADE DE CONSERVAÇÃO: PARQUE NACIONAL X

    Primeiro parágrafo do corpo...

    “Descrição citada do termo, que vai em itálico.”

    Equipe de Julgamento Unificada de Primeira Instância
    EJUNI/CGPRO/ICMBio

O primeiro bloco é a tabela de identificação (uma linha por campo, RÓTULO: valor); os
blocos seguintes, separados por linha em branco, são os parágrafos. Linhas seguidas num
mesmo bloco ficam no mesmo parágrafo, com quebra de linha.

A formatação segue as regras do piloto (scripts/referencia/preencher-decisao-1a-instancia.cjs):
parágrafo que começa com aspas vai em itálico; a assinatura da equipe vai em negrito; cada
menção "Termo de <tipo> <código>" dos termos da tabela vai em negrito.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field

from selectolax.lexbor import LexborHTMLParser as HTMLParser

from .sei import ErroSEI, formatar_processo

# Rótulos do modelo da Decisão de 1ª instância no SEI.
ROTULO_PROCESSO = "PROCESSO"
ROTULO_TERMOS_MODELO = "AUTO DE INFRAÇÃO"   # a linha do modelo que recebe os termos
PADROES = {"CPF": "-------"}                 # o piloto usa traços quando não há CPF
ABRE_ITALICO = ("“", '"')
ABRE_NEGRITO = ("Equipe de Julgamento", "EJUNI/")
# Vão em negrito onde aparecerem no corpo, também no meio do parágrafo (no piloto, a
# equipe julgadora no "Considerando" da competência).
NEGRITO_NO_TEXTO = ("Equipe de Julgamento Unificada de Primeira Instância",)


@dataclass
class Linha:
    """Uma linha da tabela: como achá-la no modelo, o rótulo final e o valor."""
    procura: list[str]      # textos que identificam a linha no modelo (o primeiro que achar)
    rotulo: list[str]       # rótulo final, uma linha por item
    valor: list[str]        # valor final, uma linha por item


@dataclass
class Minuta:
    processo: str
    campos: list[tuple[str, str]]
    paragrafos: list[list[str]]                     # cada parágrafo: suas linhas
    linhas: list[Linha] = field(default_factory=list)

    @property
    def italicos(self) -> list[str]:
        return [" ".join(p) for p in self.paragrafos if p[0].startswith(ABRE_ITALICO)]

    @property
    def mencoes(self) -> list[str]:
        """Trechos em negrito no meio do texto: as menções "Termo de <tipo> <código>" aos
        termos da tabela e o nome da equipe julgadora, como o corpo os escreve."""
        corpo = "\n".join(" ".join(p) for p in self.paragrafos)
        trechos = [t for t in NEGRITO_NO_TEXTO if t in corpo]
        for rotulo, valor in self.campos:
            if not rotulo.startswith("TERMO"):
                continue
            tipo = _tipo_do_termo(rotulo)
            for codigo in re.split(r"\s*[;,]\s*", valor):
                mencao = f"{tipo} {codigo}"
                if codigo and mencao.casefold() in corpo.casefold():
                    trechos.append(corpo[corpo.casefold().index(mencao.casefold()):][:len(mencao)])
        return list(dict.fromkeys(trechos))

    @property
    def negritos(self) -> list[str]:
        """Trechos que vão em negrito: a assinatura e as menções aos termos da tabela."""
        assinatura = [linha for p in self.paragrafos for linha in p if linha.startswith(ABRE_NEGRITO)]
        return list(dict.fromkeys(assinatura + self.mencoes))

    def pedacos(self, linha: str) -> list[tuple[str, bool]]:
        """A linha em pedaços (texto, vai em negrito?), separando as menções aos termos.
        O negrito é ligado e desligado durante a digitação, como o itálico: o editor do SEI
        não enxerga seleção feita por JavaScript depois."""
        if not self.mencoes:
            return [(linha, False)]
        padrao = "(" + "|".join(re.escape(m) for m in sorted(self.mencoes, key=len, reverse=True)) + ")"
        return [(t, i % 2 == 1) for i, t in enumerate(re.split(padrao, linha)) if t]


def _tipo_do_termo(rotulo: str) -> str:
    """'TERMOS DE APREENSÃO' -> 'Termo de Apreensão' (como o texto corrido cita)."""
    palavras = rotulo.split()[1:]
    return " ".join(["Termo", *(p.casefold() if p.casefold() in ("de", "da", "do")
                                else "/".join(s.capitalize() for s in p.split("/")) for p in palavras)])


def ler_minuta(texto: str, numero: str) -> Minuta:
    """Lê a minuta e confere que ela é do processo pedido."""
    blocos = [b.strip("\n") for b in re.split(r"\n\s*\n", texto.replace("\r\n", "\n").strip()) if b.strip()]
    if not blocos:
        raise ErroSEI(f"minuta vazia para {numero}")
    cabecalho = [l.strip() for l in blocos[0].splitlines() if l.strip()]
    m = re.fullmatch(r"PROCESSO:?\s*([\d./-]+)", cabecalho[0], re.I)
    if not m:
        raise ErroSEI(f"a minuta de {numero} não começa pela linha PROCESSO <número>")
    if formatar_processo(m[1]) != formatar_processo(numero):
        raise ErroSEI(f"a minuta nomeada {numero} é do processo {m[1]}")
    campos = []
    for l in cabecalho[1:]:
        rotulo, sep, valor = l.partition(":")
        if not sep or not valor.strip():
            raise ErroSEI(f"linha da tabela sem 'RÓTULO: valor' na minuta de {numero}: {l}")
        campos.append((rotulo.strip().upper(), valor.strip()))
    paragrafos = [[l.strip() for l in b.splitlines() if l.strip()] for b in blocos[1:]]
    if not paragrafos:
        raise ErroSEI(f"a minuta de {numero} não tem corpo depois da tabela")
    minuta = Minuta(formatar_processo(numero), campos, paragrafos)
    minuta.linhas = _linhas(minuta)
    return minuta


def _linhas(minuta: Minuta) -> list[Linha]:
    """A tabela na ordem do modelo. A linha do processo é achada pelo número ou pelo
    rótulo; os termos vão todos para a linha AUTO DE INFRAÇÃO do modelo, com o rótulo
    trocado (no piloto, TERMO DE EMBARGO)."""
    linhas = [Linha([minuta.processo, ROTULO_PROCESSO], [ROTULO_PROCESSO], [minuta.processo])]
    dados = dict(minuta.campos)
    termos = [(r, v) for r, v in minuta.campos if r.startswith("TERMO")]
    for rotulo in ("INTERESSADO", "CPF"):
        valor = dados.get(rotulo) or PADROES.get(rotulo)
        if not valor:
            raise ErroSEI(f"a minuta de {minuta.processo} não informa {rotulo}")
        linhas.append(Linha([rotulo], [rotulo], [valor]))
    if termos:
        linhas.append(Linha([ROTULO_TERMOS_MODELO, *(r for r, _ in termos)],
                            [r for r, _ in termos], [v for _, v in termos]))
    for rotulo, valor in minuta.campos:
        if rotulo not in ("INTERESSADO", "CPF") and not rotulo.startswith("TERMO"):
            linhas.append(Linha([rotulo], [rotulo], [valor]))
    return linhas


def _normal(texto: str) -> str:
    texto = unicodedata.normalize("NFC", texto).replace("\xa0", " ").replace(" ", " ")
    return " ".join(texto.split())


def _dentro_de_negrito(no) -> bool:
    pai = no.parent
    while pai is not None:
        if pai.tag in ("strong", "b"):
            return True
        pai = pai.parent
    return False


def _compacto(texto: str) -> str:
    """Sem espaço nenhum: o HTML do SEI separa (ou não) as marcações de formas variadas."""
    return "".join(_normal(texto).split())


def conferir(html: str, minuta: Minuta) -> list[str]:
    """O que falta no documento gravado (HTML que o SEI mostra na árvore). Vazio = confere."""
    arv = HTMLParser(html)
    falhas = []
    celulas = [_normal(td.text(separator=" ")) for td in arv.css("table td")]
    for linha in minuta.linhas:
        rotulo, valor = _normal(" ".join(linha.rotulo)), _normal(" ".join(linha.valor))
        if not any(c == rotulo for c in celulas):
            falhas.append(f"rótulo da tabela: {rotulo}")
        if not any(c == valor for c in celulas):
            falhas.append(f"valor da tabela: {valor}")
    corpo = _compacto("".join(p.text() for p in arv.css("p")))
    for p in minuta.paragrafos:
        if _compacto("".join(p)) not in corpo:
            falhas.append(f"parágrafo: {p[0][:60]}")
    italicos = _compacto("".join(n.text() for n in arv.css("i, em")))
    for t in minuta.italicos:
        if _compacto(t) not in italicos:
            falhas.append(f"itálico: {t[:60]}")
    # Conta as ocorrências: o mesmo texto em negrito num lugar não cobre outro (o nome da
    # equipe aparece no meio de um parágrafo e na assinatura).
    negritos = _compacto("|".join(n.text() for n in arv.css("strong, b") if not _dentro_de_negrito(n)))
    texto_minuta = _compacto("|".join(" ".join(p) for p in minuta.paragrafos))
    for t in minuta.negritos:
        if negritos.count(_compacto(t)) < texto_minuta.count(_compacto(t)):
            falhas.append(f"negrito: {t[:60]}")
    return falhas


def modelo_vazio(html: str) -> bool:
    """O documento ainda está como o modelo veio: tabela sem valores e nenhum parágrafo
    escrito depois dela. Só assim o --retomar preenche sem risco de sobrescrever."""
    arv = HTMLParser(html)
    tabela = arv.css_first("table")
    if tabela is None:
        return False
    for tr in tabela.css("tr"):
        tds = tr.css("td")
        if len(tds) == 2 and _normal(tds[1].text()):
            return False
    depois = []
    no = tabela.next
    while no is not None:
        if no.tag == "p" and "Tabela_Texto_Alinhado_Esquerda" not in (no.attributes.get("class") or ""):
            depois.append(_normal(no.text()))
        no = no.next
    return not any(depois)
