"""Minuta: o conteúdo de um documento interno, já com a formatação marcada, que o Omnius
escreve no modelo do SEI e depois confere.

O Omnius não decide formatação nem conteúdo: só executa o que a minuta marca. As regras de
cada tipo de documento (o que vai em negrito, que linha da tabela recebe os termos etc.)
ficam com quem prepara a minuta (o Agamemnon, para a Decisão de 1ª instância).

Formato (UTF-8, um arquivo por processo, nomeado pelos 17 dígitos):

    PROCESSO 99999.000001/2026-11
    INTERESSADO: AUTOR NÃO IDENTIFICADO
    CPF: -------
    AUTO DE INFRAÇÃO => TERMO DE EMBARGO: ABCD1234
    UNIDADE DE CONSERVAÇÃO: PARQUE NACIONAL X

    Trata-se de processo instaurado a partir do **Termo de Embargo ABCD1234**. Consta:

    *“Descrição citada do termo.”*

    **Equipe de Julgamento Unificada de Primeira Instância**
    **EJUNI/CGPRO/ICMBio**

Primeiro bloco, a tabela de identificação do modelo:
- `PROCESSO <número>` confere que a minuta é do processo e preenche a linha do processo
  (achada pelo número ou pelo rótulo PROCESSO);
- `RÓTULO: valor` preenche a linha com esse rótulo;
- `NO MODELO => FINAL: valor` preenche a linha que o modelo chama de NO MODELO e troca o
  rótulo para FINAL;
- ` | ` separa linhas dentro da mesma célula (`A | B: 1 | 2`).

Blocos seguintes, separados por linha em branco: os parágrafos. Linhas seguidas num mesmo
bloco ficam no mesmo parágrafo, com quebra de linha. `**texto**` vai em negrito e `*texto*`
em itálico; as marcas não se aninham.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

from selectolax.lexbor import LexborHTMLParser as HTMLParser

from .sei import ErroSEI, formatar_processo

ROTULO_PROCESSO = "PROCESSO"
SEPARADOR_CELULA = "|"
_MARCA = re.compile(r"\*\*(.+?)\*\*|\*(.+?)\*")


@dataclass
class Linha:
    """Uma linha da tabela: como achá-la no modelo, o rótulo final e o valor."""
    procura: list[str]      # textos que identificam a linha no modelo (o primeiro que achar)
    rotulo: list[str]       # rótulo final, uma linha por item
    valor: list[str]        # valor final, uma linha por item


@dataclass
class Pedaco:
    texto: str
    negrito: bool = False
    italico: bool = False


@dataclass
class Minuta:
    processo: str
    linhas: list[Linha]
    paragrafos: list[list[list[Pedaco]]]    # parágrafo -> linhas -> pedaços

    @staticmethod
    def texto(paragrafo: list[list[Pedaco]]) -> str:
        return " ".join("".join(p.texto for p in linha) for linha in paragrafo)

    def marcados(self, negrito: bool) -> list[str]:
        """Cada trecho em negrito (ou itálico), uma vez por ocorrência."""
        return [p.texto for par in self.paragrafos for linha in par for p in linha
                if (p.negrito if negrito else p.italico)]


def _pedacos(linha: str, numero: str) -> list[Pedaco]:
    pedacos, pos = [], 0
    for m in _MARCA.finditer(linha):
        if m.start() > pos:
            pedacos.append(Pedaco(linha[pos:m.start()]))
        pedacos.append(Pedaco(m[1], negrito=True) if m[1] is not None else Pedaco(m[2], italico=True))
        pos = m.end()
    if pos < len(linha):
        pedacos.append(Pedaco(linha[pos:]))
    if any("*" in p.texto for p in pedacos):
        raise ErroSEI(f"marca * sem par ou aninhada na minuta de {numero}: {linha[:60]}")
    return pedacos


def _linha_da_tabela(texto: str, numero: str) -> Linha:
    rotulo, sep, valor = texto.partition(":")
    if not sep or not valor.strip():
        raise ErroSEI(f"linha da tabela sem 'RÓTULO: valor' na minuta de {numero}: {texto}")
    modelo, troca, final = rotulo.partition("=>")
    if not troca:
        final = modelo
    rotulos = [r.strip().upper() for r in final.split(SEPARADOR_CELULA)]
    valores = [v.strip() for v in valor.split(SEPARADOR_CELULA)]
    procura = [modelo.strip().upper()] if troca else []
    return Linha(procura + [rotulos[0]], rotulos, valores)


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
    processo = formatar_processo(numero)
    linhas = [Linha([processo, ROTULO_PROCESSO], [ROTULO_PROCESSO], [processo])]
    linhas += [_linha_da_tabela(l, numero) for l in cabecalho[1:]]
    paragrafos = [[_pedacos(l.strip(), numero) for l in b.splitlines() if l.strip()] for b in blocos[1:]]
    if not paragrafos:
        raise ErroSEI(f"a minuta de {numero} não tem corpo depois da tabela")
    return Minuta(processo, linhas, paragrafos)


def _normal(texto: str) -> str:
    texto = unicodedata.normalize("NFC", texto).replace("\xa0", " ").replace(" ", " ")
    return " ".join(texto.split())


def _compacto(texto: str) -> str:
    """Sem espaço nenhum: o HTML do SEI separa (ou não) as marcações de formas variadas."""
    return "".join(_normal(texto).split())


def _fora_de_outra(no, tags: tuple[str, ...]) -> bool:
    pai = no.parent
    while pai is not None:
        if pai.tag in tags:
            return False
        pai = pai.parent
    return True


def conferir(html: str, minuta: Minuta) -> list[str]:
    """O que falta no documento gravado (HTML que o SEI mostra na árvore). Vazio = confere."""
    arv = HTMLParser(html)
    falhas = []
    celulas = [_normal(td.text(separator=" ")) for td in arv.css("table td")]
    for linha in minuta.linhas:
        rotulo, valor = _normal(" ".join(linha.rotulo)), _normal(" ".join(linha.valor))
        if rotulo not in celulas:
            falhas.append(f"rótulo da tabela: {rotulo}")
        if valor not in celulas:
            falhas.append(f"valor da tabela: {valor}")
    corpo = _compacto("".join(p.text() for p in arv.css("p")))
    for p in minuta.paragrafos:
        if _compacto(Minuta.texto(p)) not in corpo:
            falhas.append(f"parágrafo: {Minuta.texto(p)[:60]}")
    # Conta as ocorrências: o mesmo texto marcado num lugar não cobre outro (o nome da
    # equipe no meio de um parágrafo e na assinatura, por exemplo).
    for negrito, tags, nome in ((True, ("strong", "b"), "negrito"), (False, ("em", "i"), "itálico")):
        achados = _compacto("|".join(n.text() for n in arv.css(", ".join(tags)) if _fora_de_outra(n, tags)))
        pedidos = minuta.marcados(negrito)
        for t in dict.fromkeys(pedidos):
            if achados.count(_compacto(t)) < pedidos.count(t):
                falhas.append(f"{nome}: {t[:60]}")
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
