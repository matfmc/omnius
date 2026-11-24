"""Leitura da árvore do processo a partir do HTML do SEI.

A árvore vem como chamadas JavaScript (ver docs/reconhecimento-sei.md):

    Nos[8] = new infraArvoreNo("DOCUMENTO","<id>","PASTA4","<link>","ifrVisualizacao","<título>",...);
    Nos[8].src = '<link do conteúdo>';
    Pastas[1]['link'] = '<link>';
    Pastas[1]['protocolos'] = '<id>,<id>,...';

Funções puras, sem rede: o cliente baixa as páginas e entrega aqui.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from html import unescape

# Tipos de nó que são conteúdo do processo (o resto é PASTA, AGUARDE...). O
# processo anexado é outro processo dentro deste, com documentos próprios; o
# documento movido continua ocupando o lugar na árvore.
CONTEUDO = {"DOCUMENTO", "DOCUMENTO_MOVIDO", "PROCESSO", "PROCESSO_ANEXADO"}

_INICIO_NO = re.compile(r"\bNos\[(\d+)\]\s*=\s*new infraArvoreNo\(")
_ARG = re.compile(r'\s*(?:"((?:[^"\\]|\\.)*)"|(null|true|false|-?\d+))\s*([,)])')
_SRC = re.compile(r"\bNos\[(\d+)\]\.src\s*=\s*'((?:[^'\\]|\\.)*)'\s*;")
# ZIP, RAR, vídeo e outros anexos que o SEI não mostra na tela: src vazio, e o link de
# download vem no html do nó ("Clique <a href=...documento_download_anexo...>aqui</a>").
_HTML = re.compile(r"\bNos\[(\d+)\]\.html\s*=\s*'((?:[^'\\]|\\.)*)'\s*;")
_DOWNLOAD = re.compile(r"""href=["']([^"']*acao=documento_download_anexo[^"']*)["']""")
_PASTA = re.compile(
    r"Pastas\[(\d+)\]\['link'\]\s*=\s*'([^']*)';\s*"
    r"Pastas\[\1\]\['protocolos'\]\s*=\s*'([^']*)'"
)
_ESCAPE_JS = re.compile(r"\\(.)")


@dataclass
class No:
    indice: int  # posição em Nos[] na página; reinicia em cada pasta
    tipo: str
    id: str
    pai: str | None
    titulo: str
    icone: str | None
    src: str | None = None
    # Falso quando a unidade atual não pode abrir o documento (acesso restrito): o
    # SEI manda o link "about:blank", src vazio e o 12º argumento false.
    acessivel: bool = True


@dataclass
class Pasta:
    numero: int
    link: str
    protocolos: list[str]


@dataclass
class Arvore:
    raiz: No
    documentos: list[No]  # na ordem da árvore
    esperados: int  # protocolos que as pastas declaram
    paginas: list[str]  # HTML bruto, guardado para reprocessar sem voltar ao SEI


def link(s: str) -> str:
    """Link de dentro do HTML. Só desfaz o &amp;: um unescape completo
    transformaria parâmetros como &para... em entidades."""
    return s.replace("&amp;", "&")


def _texto_js(s: str) -> str:
    return unescape(_ESCAPE_JS.sub(r"\1", s))


def _argumentos(html: str, pos: int) -> list[str | None]:
    args: list[str | None] = []
    while True:
        m = _ARG.match(html, pos)
        if not m:
            raise ValueError(f"argumento inesperado na árvore: {html[pos:pos + 80]!r}")
        if m.group(1) is not None:
            args.append(_texto_js(m.group(1)))
        else:
            args.append(None if m.group(2) == "null" else m.group(2))
        pos = m.end()
        if m.group(3) == ")":
            return args


def _icone(caminho: str | None) -> str | None:
    # "svg/documento_pdf.svg?11" -> "documento_pdf"
    if not caminho:
        return None
    return caminho.rsplit("/", 1)[-1].split(".", 1)[0]


def ler_nos(html: str) -> list[No]:
    nos: dict[int, No] = {}
    for m in _INICIO_NO.finditer(html):
        a = _argumentos(html, m.end())
        a += [None] * (12 - len(a))
        indice = int(m.group(1))
        acessivel = a[3] != "about:blank" and a[11] != "false"
        nos[indice] = No(indice, a[0] or "", a[1] or "", a[2], a[5] or "", _icone(a[7]),
                         acessivel=acessivel)
    for m in _SRC.finditer(html):
        no = nos.get(int(m.group(1)))
        if no:
            no.src = link(_texto_js(m.group(2)))
    for m in _HTML.finditer(html):
        no = nos.get(int(m.group(1)))
        if no and no.acessivel and not no.src:
            d = _DOWNLOAD.search(_ESCAPE_JS.sub(r"\1", m.group(2)))
            if d:
                no.src = link(d.group(1))
    return list(nos.values())


def ler_pastas(html: str) -> list[Pasta]:
    return [
        Pasta(int(m[1]), link(m[2]), [p for p in m[3].split(",") if p])
        for m in _PASTA.finditer(html)
    ]


def pastas_carregadas(html: str) -> set[int]:
    """Pastas cujo conteúdo já veio na página (as demais só têm o nó AGUARDE)."""
    return {
        int(no.pai[5:])
        for no in ler_nos(html)
        if no.tipo in CONTEUDO and no.pai and no.pai.startswith("PASTA")
    }


def remontar(paginas: list[str]) -> Arvore:
    """Árvore a partir das páginas guardadas em Arvore.paginas (a principal e as
    pastas baixadas, em ordem numérica), sem voltar ao SEI."""
    principal, *baixadas = paginas
    carregadas = pastas_carregadas(principal)
    numeros = sorted(p.numero for p in ler_pastas(principal) if p.numero not in carregadas)
    if len(numeros) != len(baixadas):
        raise ValueError(f"{len(baixadas)} pastas guardadas para {len(numeros)} esperadas")
    return montar(principal, dict(zip(numeros, baixadas)))


def montar(principal: str, paginas: dict[int, str]) -> Arvore:
    """Junta a página da árvore e as pastas baixadas, na ordem das pastas."""
    nos_principal = ler_nos(principal)
    raiz = next((n for n in nos_principal if n.tipo == "PROCESSO" and n.pai is None), None)
    if raiz is None:
        raise ValueError("página da árvore sem o nó do processo")

    pastas = ler_pastas(principal)
    if pastas:
        carregadas = pastas_carregadas(principal)
        ordem = []
        for p in sorted(pastas, key=lambda p: p.numero):
            if p.numero in paginas:
                ordem.append(paginas[p.numero])
            elif p.numero in carregadas:
                ordem.append(principal)
            else:
                raise ValueError(f"pasta {p.numero} não foi carregada")
        esperados = sum(len(p.protocolos) for p in pastas)
    else:
        ordem = [principal]
        esperados = None

    documentos = []
    for html in dict.fromkeys(ordem):  # a principal pode aparecer uma vez só
        documentos += [n for n in ler_nos(html) if n.tipo in CONTEUDO and n.pai is not None]
    return Arvore(
        raiz=raiz,
        documentos=documentos,
        esperados=len(documentos) if esperados is None else esperados,
        paginas=[principal, *(paginas[k] for k in sorted(paginas))],
    )
