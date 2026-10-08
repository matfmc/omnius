"""Extração por regex: o que é determinístico nos títulos e nos textos.

Sai um Registro parcial, com evidência em cada valor, que serve de base para a
leitura pelo Claude Code e para medir o quanto a regex já resolve. As regras
vêm do gabarito (docs/gabarito.md) e dos relatórios de padrões da leitura
(dados/extracao/claude/padroes-lote*.md). Fontes, da mais confiável à menos:
  - títulos da árvore: nº do auto, códigos de termos, ordem de fiscalização;
  - formulários lidos pelo rótulo (Relatório Circunstanciado, Parecer, Resumo
    da COARR) e o cabeçalho das decisões (INTERESSADO, CPF, AUTO DE INFRAÇÃO, UC);
  - frases-modelo das decisões ("lavrado em ..., com enquadramento no artigo ...,
    e a seguinte descrição: '...'");
  - decisões: instância, resultado pelo dispositivo, data e unidade;
  - auto de infração (OCR): CPF/CNPJ, valor e artigo, com confiança média.
"""
from __future__ import annotations

import json
import re
from datetime import date, datetime

from .classificar import normalizar
from .esquema import Auto, Evidencia, Julgamento, Registro, Termo
from .pacote import Pacote

# --- padrões gerais ---------------------------------------------------------

_TIPO_TERMO = {"embargo": "EMBARGO", "apreensao": "APREENSAO", "demolicao": "DEMOLICAO",
               "destruicao": "DESTRUICAO", "inutilizacao": "DESTRUICAO", "guarda": "GUARDA",
               "deposito": "GUARDA"}
_NOME_TERMO = (r"(Embargo|Apreens[ãa]o|Demoli[çc][ãa]o|Destrui[çc][ãa]o|Inutiliza[çc][ãa]o|"
               r"Guarda(?:\s+(?:e|ou)\s+Dep[óo]sito)?|Dep[óo]sito)")
# Código do termo: papel "026368-A", "026368/A", "15604 A"; eletrônico "MYJGDXQ7".
_CODIGO = r"(?:N[º°o.]*\s*)?(?:(\d{4,6})\s*[-/ ]\s*([A-Z])\b|([A-Z0-9]{8})\b)"
_TERMO_TITULO = re.compile(r"^(?:Anexo\s+)?Termo\s+de\s+" + _NOME_TERMO + r"\b[^A-Za-z0-9(]*" + _CODIGO, re.I)
_TERMO_TEXTO = re.compile(r"\bTermo de " + _NOME_TERMO + r"\s*" + _CODIGO, re.I)
_ORDEM = re.compile(r"^Ordem de Fiscaliza[çc][ãa]o\s+(?:N[º°o]\.?\s*)?([A-Z]{0,3}\d{4,}(?:/\d{4})?)\b", re.I)
_AUTO_TITULO = re.compile(r"^(?:Auto de Infra[çc][ãa]o|Anexo Multa)\b\D*?(?:N[º°o]\.?\s*)?"
                          r"(\d{4,6})[\s\-/]*([A-Z])\b|^(?:Auto de Infra[çc][ãa]o|Anexo Multa)\s+([A-Z0-9]{8})\b", re.I)
# Assinatura do SEI: nome e cargo separados por vírgula ou quebra de linha.
_ASSINATURA = re.compile(r"assinado eletronicamente por\s+(.{3,120}?)\s*[,\n]\s*(.{2,90}?)\s*,?\s*em\s+"
                         r"(\d{2}/\d{2}/\d{4})", re.I | re.S)
_MESES = {m: i for i, m in enumerate(["janeiro", "fevereiro", "marco", "abril", "maio", "junho", "julho",
                                      "agosto", "setembro", "outubro", "novembro", "dezembro"], 1)}
_DATA_EXTENSO = re.compile(r"\b(\d{1,2})\s*(?:º|°|o)?\s+de\s+([a-z]+)\s+de\s+(\d{4})\b")
_DATA = re.compile(r"\b(\d{1,2})\s*[./]\s*(\d{1,2})\s*[./]\s*(\d{4})\b")
_SANEADO = re.compile(r"convalid|saneador|saneament|majorad|em dobro|aditament|apos (o )?despacho")
_REAIS = re.compile(r"R\$\s*(\d{1,3}(?:,\d{3})+\.\d{2}(?!\d)|[\d.]+,\d{2})")
_ARTIGO = re.compile(r"\bart(?:igo)?s?\.?\s*(?:n[ºo°]\.?\s*)?(\d{2,3})\b", re.I)
_CPF = re.compile(r"\b(\d{3}\.\d{3}\.\d{3}-\d{2})\b")
_CNPJ = re.compile(r"\b(\d{1,3}\.\d{3}\.\d{3}/\d{4}-\d{2})\b")
_ITEM = re.compile(r"^\d+(\.\d+)+\.?\s")  # "2.6. Enquadramento ..."


def _data_iso(texto: str) -> str | None:
    """dd/mm/aaaa ou dd.mm.aaaa -> aaaa-mm-dd (None se não for data válida)."""
    m = _DATA.search(texto or "")
    if not m:
        return None
    try:
        return date(int(m[3]), int(m[2]), int(m[1])).isoformat()
    except ValueError:
        return None


def _data_por_extenso(texto: str) -> str | None:
    """A última data por extenso ("13 de maio de 2015"), do fecho de decisão em papel."""
    achadas = list(_DATA_EXTENSO.finditer(normalizar(texto)))
    for m in reversed(achadas):
        mes = _MESES.get(m[2])
        if mes:
            try:
                return date(int(m[3]), mes, int(m[1])).isoformat()
            except ValueError:
                continue
    return None


def _reais(texto: str) -> float:
    if re.fullmatch(r"\d{1,3}(?:,\d{3})+\.\d{2}", texto):  # formato americano: 100,000.00
        return float(texto.replace(",", ""))
    return float(texto.replace(".", "").replace(",", "."))


def _trecho(texto: str, inicio: int, fim: int, folga: int = 60) -> str:
    return re.sub(r"\s+", " ", texto[max(0, inicio - folga):fim + folga]).strip()[:300]


def _codigo_termo(m) -> str:
    """Código do termo no formato do gabarito: '026368-A' ou 'MYJGDXQ7'."""
    return f"{m[2]}-{m[3].upper()}" if m[2] else m[4].upper()


def _ident(texto: str) -> str:
    return re.sub(r"[^0-9A-Z]", "", (texto or "").upper()).lstrip("0")


# --- artigos e UC ------------------------------------------------------------

def artigo_do_decreto(texto: str):
    """O primeiro artigo que é infração do Decreto 6.514/2008 (arts. 24 a 93),
    pulando os da Lei 9.605 (o art. 70 dela aparece em quase todo auto), os de
    Instrução Normativa e os de outro decreto."""
    for m in _ARTIGO.finditer(texto):
        n = int(m[1])
        depois = normalizar(texto[m.end():m.end() + 60])
        if not 24 <= n <= 93:
            continue
        if re.match(r"\s*e\s+101(?!\d)", texto[m.end():m.end() + 12], re.I):
            continue
        if re.match(r"\W*(,\s*\w+\s*)?(da |do )?(lei\b|l\.? ?9\.?605|instrucao normativa|in\b|decreto (n\W*)?3\.?179)",
                    depois):
            continue
        return m
    return None


_SIGLAS_UC = {
    "parna": "parque nacional", "rebio": "reserva biologica", "resex": "reserva extrativista",
    "esec": "estacao ecologica", "flona": "floresta nacional", "apa": "area de protecao ambiental",
    "arie": "area de relevante interesse ecologico", "rds": "reserva de desenvolvimento sustentavel",
    "mona": "monumento natural", "revis": "refugio de vida silvestre", "rvs": "refugio de vida silvestre",
}
_UCS: list[tuple[str, frozenset]] | None = None


def _palavras_uc(nome: str) -> frozenset:
    t = normalizar(nome)
    t = re.sub(r"\b(" + "|".join(_SIGLAS_UC) + r")\b", lambda m: _SIGLAS_UC[m[1]], t)
    return frozenset(w for w in re.findall(r"[a-z0-9]+", t) if w not in {"de", "do", "da", "dos", "das", "e"})


def canonizar_uc(nome: str) -> str | None:
    """Nome oficial (tabela unidades do GAIJUL, vinda do CNUC) mais parecido com o
    nome achado no documento; None se nenhum for parecido o bastante."""
    global _UCS
    if _UCS is None:
        from .config import carregar
        arquivo = carregar().dados / "referencia" / "unidades.json"
        _UCS = [(n, _palavras_uc(n)) for n in json.loads(arquivo.read_text(encoding="utf-8"))] \
            if arquivo.exists() else []
    alvo = _palavras_uc(nome)
    if not alvo or not _UCS:
        return None
    melhor, nota = None, 0.0
    for oficial, palavras in _UCS:
        comum = len(alvo & palavras)
        if comum:
            j = comum / len(alvo | palavras)
            if j > nota:
                melhor, nota = oficial, j
    return melhor if nota >= 0.6 else None


def _uc_e_uf(valor: str) -> tuple[str, str | None]:
    """'Parque Nacional de Brasília/DF' -> ('Parque Nacional de Brasília', 'DF')."""
    m = re.search(r"\s*[/-]\s*([A-Z]{2})\s*\.?$", valor.strip())
    if m:
        return valor[:m.start()].strip(), m[1]
    return valor.strip(), None


# --- decisões ----------------------------------------------------------------

def _literal(texto: str, padrao: str) -> str | None:
    """O trecho do texto original que casa com o padrão, como está escrito
    (só os espaços juntados). A padronização (EIJAI = EJUNI, 'Gerência Regional 4'
    = GR4) fica para depois da coleta."""
    m = re.search(padrao, texto, re.I)
    return re.sub(r"\s+", " ", m[0]).strip(" -–") if m else None


_UNIDADE_2A = (r"GABINETE DA PRESID[ÊE]NCIA|\bGABIN/PRESI\b|Diretoria de Cria[çc][ãa]o e Manejo[^\n]{0,40}|\bDIMAN\b|"
               r"Presid[êe]ncia[^\n]{0,30}|Presidente[^\n]{0,40}")
_UNIDADE_1A = (r"\b(?:EJUNI|EIJAI)\b|Equipe de Instru[çc][ãa]o (?:Processual )?e Julgamento|"
               r"Ger[êe]ncia Regional\s*(?:n\W*)?\d|\bGR\s*-?\s*\d\b")
_UNIDADE_CR = r"Coordena[çc][ãa]o Regional\s*(?:n\W*|da\s+)?\d+[ªº°]?|\bCR\s*-?\s*\d+\b"


def unidade_do_cabecalho(texto: str, instancia: int) -> str | None:
    """A unidade julgadora como escrita no cabeçalho da decisão."""
    # "envio do processo à Presidência" é o destino, não a unidade que decide.
    cabeca = re.sub(r"(envi\w*|encaminh\w*|remet\w*)[^\n]{0,40}?\b(?:à|a|ao)\s+[^\n]*", " ", texto[:1200], flags=re.I)
    if instancia == 2:
        return _literal(cabeca, _UNIDADE_2A)
    unidade = _literal(cabeca, _UNIDADE_1A)
    if unidade:
        return unidade
    cr = _literal(cabeca, _UNIDADE_CR)
    if cr and "colegiado" in normalizar(cabeca):
        return _literal(cabeca, r"[^\n]*(?:" + _UNIDADE_CR + r")[^\n]*")[:120]
    return cr


def _achou(t: str, padrao: str, negavel: bool = True) -> bool:
    """Busca no texto normalizado, ignorando ocorrências negadas logo antes
    ('não está consumada pela prescrição', 'não ocorreu prescrição')."""
    for m in re.finditer(padrao, t):
        if negavel and re.search(r"\b(nao|nem|sem|inexist\w*|afast\w*)\b[^.;]{0,60}$", t[max(0, m.start() - 70):m.start()]):
            continue
        return True
    return False


_VALOR_FIXADO = re.compile(
    r"(?:no valor (?:ajustado |final )?de|minorando[^.;]{0,40}?para|majorando[^.;]{0,40}?para|"
    r"mantendo o valor da multa em|estabelecendo-a em|ficando consolidad[ao] em|reduzindo[^.;]{0,40}?para)"
    r"\s*R\$\s*([\d.]+,\d{2})", re.I)


def valor_fixado(texto: str) -> float | None:
    """O valor da multa fixado no dispositivo (o último na metade final da decisão)."""
    achados = list(_VALOR_FIXADO.finditer(texto[len(texto) // 2:]))
    return _reais(achados[-1][1]) if achados else None


_MARCA_DISPOSITIVO = re.compile(r"\b(?:d e c i d o|decido|decide-se|decidir|decidimos|parte dispositiva|dispositivo|"
                                r"ante o exposto|diante do exposto|pelo exposto|isto posto|face ao exposto)\b")


def dispositivo(t: str) -> str:
    """O trecho a partir da última marca de dispositivo ('DECIDO', 'Ante o exposto'...).
    Relatório e fundamentação citam pedidos de nulidade, prescrição discutida e afastada
    e o AI substituído (lotes 39 e 40): o resultado só vale no dispositivo."""
    marcas = [m.start() for m in _MARCA_DISPOSITIVO.finditer(t)]
    for ini in reversed(marcas):
        if len(t) - ini >= 60:
            return t[ini:]
    return t


def resultado_por_palavras(texto: str, valor_lavrado: float | None, valor_julgado: float | None) -> str | None:
    t = normalizar(texto)
    d = dispositivo(t)
    # Primeiro só o dispositivo; se ele não decide (marca achada cedo demais ou fora do
    # lugar), o texto inteiro, como antes da rodada 11.
    return _resultado(texto, d, valor_lavrado, valor_julgado) or         (_resultado(texto, t, valor_lavrado, valor_julgado) if d is not t else None)


def _resultado(texto: str, d: str, valor_lavrado: float | None, valor_julgado: float | None) -> str | None:
    # Preliminar padrão "não está consumada pela prescrição ... prazo prescricional quinquenal"
    d_sem_prelim = re.sub(r"nao (esta|foi) consumad\w* (pela|a) prescri[^.]*\.?", " ", d)
    if re.search(r"defer\w*.{0,80}adesao a solucao legal|adesao a solucao legal.{0,80}defer|"
                 r"defer\w* (d?o )?pedido de adesao", d):
        return "ADESÃO À SOLUÇÃO LEGAL"
    if _achou(d, r"conversao da multa (simples )?(para|em) (a sancao de )?advertencia|"
                 r"convert\w* a multa (simples )?em advertencia"):
        return "MULTA CONVERTIDA EM ADVERTÊNCIA"
    if _achou(d, r"julgo improcedente o auto|auto de infracao anulado\b|\banul\w* o auto|"
                 r"declar\w* (a )?nulidade do auto|declaro nul|pela anulacao do auto"):
        return "ANULADO"
    if re.search(r"decid\w* pela (manutencao|confirmacao|alteracao|modificacao|reforma) parcial", d):
        return "HOMOLOGADO PARCIALMENTE"
    m = re.search(r"decid\w* pela reforma.{0,400}", d)
    if m and re.search(r"majora", m[0]):
        return "HOMOLOGADO MAJORADO"
    if m and re.search(r"minora|reduz", m[0]):
        return "HOMOLOGADO PARCIALMENTE"
    if _achou(d, r"extin\w* da punibilidade"):
        return "EXTINÇÃO DE PUNIBILIDADE"
    if _achou(d_sem_prelim, r"(reconhec|declar|pronunci|decret)\w* (e declarar )?(a |da )?(ocorrencia |incidencia )?(da )?prescri|"
                            r"prescri\w* (da pretensao|intercorrente)|pela prescricao|configurada a prescricao"):
        return "PRESCRITO"
    if _achou(d, r"nao conhec\w* (d?o )?recurso|recurso nao (foi )?conhecido|inadmit\w* (o )?recurso"):
        return "RECURSO INADMITIDO"
    homologa = re.search(r"homolog\w* (o auto|a multa|o ai\b)|julgo procedente|pela procedencia do auto|"
                         r"decid\w* pela homologacao", d)
    # Cancelar só decide o auto quando o objeto é o auto ou a multa (não a apreensão ou o embargo).
    if not homologa and _achou(d, r"cancelamos o auto|auto de infracao cancelado|\bcancel\w* (o auto|a multa)|"
                                  r"cancelamento (do auto|da multa)"):
        return "CANCELADO"
    if homologa or re.search(r"homolog|manutencao da decisao|decisao mantida|mantenho a decisao", d):
        # Pelo valor fixado comparado com o lavrado, e não por palavras soltas: "agravante",
        # "em dobro" e "majoração" aparecem em fundamentação, negadas e na transcrição do art. 93.
        if valor_julgado is None:
            valor_julgado = valor_fixado(texto)
        if valor_lavrado is not None and valor_julgado is not None:
            if valor_julgado > valor_lavrado:
                return "HOMOLOGADO MAJORADO"
            if valor_julgado < valor_lavrado:
                return "HOMOLOGADO PARCIALMENTE"
        return "HOMOLOGADO"
    return None


def instancia_da_peca(categoria: str | None, texto: str) -> int | None:
    """A que instância uma peça decisória pertence (None = não é julgamento)."""
    t = normalizar(texto[:3000])
    tudo = normalizar(texto)
    if "reconsidera" in t and categoria != "julgamento_1a":
        return None
    if re.search(r"(julgamento|auto de infracao) em (segunda|2a|2o) instancia|julgamento de (segunda|2a) instancia", t):
        return 2
    if categoria == "julgamento_2a":
        return 2
    if categoria == "prescricao" and re.search(r"declaro a (ocorrencia da )?prescricao|reconheco a prescricao", tudo):
        return 1
    if categoria == "julgamento_1a":
        return 1
    # Decisão que só suspende a cobrança ou o embargo (ordem judicial) não é julgamento.
    if re.search(r"suspen\w* (da )?(exigibilidade|cobranca)|suspensao do embargo", t) and \
            not re.search(r"homolog|julgo|decido pel", t):
        return None
    if categoria in ("decisao_outra", "ata_julgamento"):
        if unidade_do_cabecalho(texto, 2) and "recurso" in tudo:
            return 2
        if re.search(r"colegiado de julgamento|julgamento.{0,60}(primeira|1a) instancia|"
                     r"coordenacao regional|coordenador regional|"
                     r"decisao n\W*o?\W*\d+/\d{4}-gr-?\d|compet\w+ da gerencia regional|"
                     r"autos? de infracao em (primeira|1a) instancia|"
                     r"declaro a (ocorrencia da )?prescricao|reconheco a prescricao", t):
            return 1
    return None


def situacao_medida(texto: str, raiz: str) -> str | None:
    """O que a decisão fez com o embargo/apreensão, pelo verbo perto da palavra.
    Anular o *termo de guarda/depósito* não é cancelar a apreensão."""
    t = normalizar(texto)
    for m in re.finditer(raiz, t):
        janela = t[max(0, m.start() - 120):m.end() + 120]
        if raiz == "apreens" and re.search(r"termo de (guarda|deposito)", janela) and \
                not re.search(r"homolog|mantenho|mantid", janela):
            continue
        if re.search(r"levant|desembarg|liberad|liberac", janela) and raiz == "embarg":
            return "LEVANTADO"
        if re.search(r"cancel", janela):
            return "CANCELADO"
        if re.search(r"revog", janela):
            return "REVOGADO"
        if re.search(r"homolog|mantid|manten|mantem|manutencao", janela):
            return "MANTIDO"
    return None


# --- formulários e cabeçalhos ------------------------------------------------

def _valor_do_rotulo(linhas: list[str], i: int) -> str | None:
    """Valor de um rótulo na linha i: depois de ':' na mesma linha, ou a próxima
    linha com conteúdo (pulando ':' e '-' sozinhos)."""
    linha = linhas[i]
    if ":" in linha:
        resto = linha.split(":", 1)[1].strip(" .-")
        if len(resto) >= 2:
            return resto
    for j in range(i + 1, min(i + 4, len(linhas))):
        v = linhas[j].strip()
        if v and v not in (":", "-", "–", "X", "x"):
            return v.lstrip(": ").strip()
    return None


# (campo, rótulo no início da linha normalizada)
_ROTULOS = [
    ("autuado", r"^(\d+(\.\d+)*\.?\s*)?(nome do autuado|interessad[oa]|autuad[oa])\b\s*:?"),
    ("documento", r"^(\d+(\.\d+)*\.?\s*)?(cpf\s*(ou|/)\s*cnpj|cpf|cnpj)\b"),
    ("numero_ai", r"^(\d+(\.\d+)*\.?\s*)?(numero e serie do auto|auto de infracao)\b(\s*n\W*)?\s*:"),
    ("uc", r"^(\d+(\.\d+)*\.?\s*)?unidade de conservacao( e estado)?\b"),
    ("desc_ai", r"^(\d+(\.\d+)*\.?\s*)?descricao da infracao"),
    ("artigo_1", r"^(\d+(\.\d+)*\.?\s*)?enquadramento principal"),
    ("artigo_2", r"^(\d+(\.\d+)*\.?\s*)?enquadramentos? subsidiari"),
    ("data_lavratura", r"^(\d+(\.\d+)*\.?\s*)?data de lavratura|^autuacao$"),
    ("valor_multa", r"^(\d+(\.\d+)*\.?\s*)?(indicacao de sancao pecuniaria|valor da multa indicada|"
                    r"valor do auto lavrado)"),
    ("desc_sancao", r"^(\d+(\.\d+)*\.?\s*)?descrever o que foi apreendido"),
]
_FRASES = [
    # (campo, padrão no texto original de linhas juntadas, grupo)
    ("data_lavratura", re.compile(r"lavrad[oa]s?\s+(?:na data de|em)\s+(\d{1,2}\s*[./]\s*\d{1,2}\s*[./]\s*\d{4})", re.I)),
    ("desc_ai", re.compile(r"(?:a seguinte descri[çc][ãa]o|fato descrito pelo agente autuante|narrativa no campo \d+)"
                           r"\s*:?\s*[\"“”']\s*(.{10,900}?)\s*[\"”“']", re.I | re.S)),
]
_FRASE_ARTIGOS = re.compile(r"com enquadramento n[oa]s?\s+art(?:igo)?s?\.?\s*(?:n[ºo°]\.?\s*)?(\d{2,3})"
                            r"(?:[^.;]{0,50}?\b(?:e|c/c)\s+(?:o\s+)?(?:art(?:igo)?\.?\s*)?(\d{2,3}))?", re.I)
_FRASE_IMPUTADA = re.compile(r"imputad[oa] (?:a|ao|à)\s+(?:(?:Sr|Sra)\.?\s+)?([A-ZÀ-Ú][^,\n]{3,100}),\s*em\s+(\d{1,2}[./]\d{1,2}[./]\d{4})", re.I)
_FRASE_MUNICIPIO = re.compile(r"munic[ií]pio de\s+([A-ZÀ-Ú][A-Za-zÀ-ú' ]{2,40}?)(?:\s*[-/]\s*([A-Z]{2}))?"
                              r"(?=[.,;)]|\s+(?:no|na|em|e)\b)")


def _medidas_cautelares(linhas: list[str]) -> dict[str, bool] | None:
    """Item 3.4 do Relatório Circunstanciado: o 'X' vem na linha antes da opção."""
    for i, l in enumerate(linhas):
        if "medidas administrativas cautelares" in normalizar(l):
            marcadas, opcoes = set(), []
            for j in range(i + 1, min(i + 20, len(linhas))):
                n = normalizar(linhas[j])
                if _ITEM.match(linhas[j]) or n.startswith("3.4.1"):
                    break
                if n in ("x", "xx"):
                    continue
                opcoes.append(n)
                if normalizar(linhas[j - 1]) in ("x", "xx"):
                    marcadas.add(n)
            if not opcoes:
                return None
            if any(o.startswith("nenhuma") for o in marcadas):
                return {"embargo": False, "apreensao": False, "demolicao": False, "destruicao": False}
            if not marcadas:
                return None
            saida = {}
            for campo, raiz in (("embargo", "embargo"), ("apreensao", "apreensao"),
                                ("demolicao", "demolicao"), ("destruicao", "destruicao")):
                saida[campo] = any(o.startswith(raiz) for o in marcadas)
            return saida
    return None


def _formulario(texto: str, p, auto: dict, evid, chave: str = "") -> None:
    """Rótulos dos formulários e do cabeçalho das decisões, e as frases-modelo."""
    linhas = [l.strip() for l in texto.splitlines() if l.strip()]
    confianca = "alta" if p.categoria in ("relatorio_circunstanciado", "resumo") else "media"

    def por(campo, valor, trecho):
        auto[campo] = valor
        evid(f"auto.{campo}", p.sei, p.titulo, trecho[:300], confianca)

    for i, l in enumerate(linhas):
        n = normalizar(l)
        for campo, rotulo in _ROTULOS:
            achado = re.search(rotulo, n)
            if not achado:
                continue
            # Rótulo de verdade: a linha é só o rótulo, ou ele vem seguido de ':', ou é
            # item numerado curto ("2.2. CPF ou CNPJ do autuado"). "Interessado foi
            # notificado..." não conta.
            resto = n[achado.end():].strip()
            if resto and not resto.startswith(":") and not (re.match(r"^\d", n) and len(resto) <= 30) \
                    and ":" not in n[:achado.end() + 2]:
                continue
            v = _valor_do_rotulo(linhas, i)
            if not v:
                continue
            nv = normalizar(v)
            trecho = f"{l} {v}"
            if campo == "autuado" and "autuado" not in auto:
                if "desconhecid" in nv:
                    auto.setdefault("conhecimento_autoria", "DESCONHECIDA")
                    auto.setdefault("tipo_documento", "NAO_INFORMADO")
                    evid("auto.tipo_documento", p.sei, p.titulo, trecho, confianca)
                    evid("auto.conhecimento_autoria", p.sei, p.titulo, trecho, confianca)
                elif re.match(r"^[a-z]", nv) and len(v) < 120 and nome_valido(v):
                    por("autuado", v.strip(" ."), trecho)
            elif campo == "documento" and "tipo_documento" not in auto and re.search(r"\*{3}\.?\d{3}\.?\d{3}-?\*{2}", v):
                por("tipo_documento", "CPF", trecho)
            elif campo == "documento" and "documento" not in auto and "*" not in v:
                d = re.sub(r"\D", "", v)
                if "/" in v and 12 <= len(d) < 14:
                    d = d.zfill(14)  # CNPJ escrito sem o zero à esquerda
                if len(d) in (11, 14):
                    por("documento", d, trecho)
                    por("tipo_documento", "CPF" if len(d) == 11 else "CNPJ", trecho)
            elif campo == "numero_ai" and "numero_ai" not in auto:
                m = re.search(r"\b(\d{4,6})\s*[-/ ]\s*([A-Z])\b", v) or re.search(r"\b([A-Z0-9]{8})\b", v)
                if m:
                    por("numero_ai", m[1], trecho)
                    if m.lastindex and m.lastindex > 1:
                        por("serie", m[2].upper(), trecho)
            elif campo == "uc" and "nome_uc" not in auto:
                nome, uf = _uc_e_uf(v)
                # Nome como escrito, desde que pareça UC (o oficial do CNUC fica para a padronização).
                if canonizar_uc(nome):
                    por("nome_uc", nome, trecho)
                if uf and "uf" not in auto:
                    por("uf", uf, trecho)
            elif campo == "desc_ai" and "desc_ai" not in auto:
                partes = []
                for j in range(i + 1, min(i + 8, len(linhas))):
                    if _ITEM.match(linhas[j]):
                        break
                    partes.append(linhas[j])
                desc = " ".join(partes).strip(" \"“”'")
                if len(desc) >= 15:
                    por("desc_ai", desc, f"{l} {desc}")
            elif campo in ("artigo_1", "artigo_2") and campo not in auto:
                numeros = [int(x) for x in re.findall(r"\b(\d{2,3})\b", v) if 24 <= int(x) <= 93]
                if numeros:
                    por(campo, f"ART-{numeros[0]}", trecho)
                    if campo == "artigo_1" and len(numeros) > 1 and "artigo_2" not in auto:
                        por("artigo_2", f"ART-{numeros[1]}", trecho)
            elif campo == "data_lavratura" and "data_lavratura" not in auto:
                d = _data_iso(v)
                if d:
                    por("data_lavratura", d, trecho)
            elif campo == "valor_multa" and "valor_multa" not in auto:
                janela = " ".join(linhas[max(0, i - 2):i + 4])
                m = _REAIS.search(v) or _REAIS.search(" ".join(linhas[i:i + 3]))
                # Decisão de 2026-10-07: vale o valor ORIGINAL lavrado, não o convalidado pelo
                # Despacho Saneador (ex.: em dobro pelo art. 93), que fica no julgamento.
                if m and not _SANEADO.search(normalizar(janela)):
                    por("valor_multa", _reais(m[1]), trecho)
            elif campo == "desc_sancao" and "desc_sancao" not in auto:
                if len(v) >= 10 and not _ITEM.match(v):
                    por("desc_sancao", v, trecho)

    if p.categoria == "relatorio_circunstanciado":
        medidas = _medidas_cautelares(linhas)
        for campo, valor in (medidas or {}).items():
            if campo not in auto:
                por(campo, valor, "3.4. Medidas administrativas cautelares (caixa marcada)")

    corrido = re.sub(r"\s*\n\s*", " ", texto)
    for campo, rx in _FRASES:
        if campo in auto:
            continue
        m = rx.search(corrido)
        if m and campo == "data_lavratura" and chave:
            perto = corrido[max(0, m.start() - 150):m.end() + 150]
            numeros = [_ident(a + b) for a, b in re.findall(r"\b(\d{4,6})\s*[-/]\s*([A-Z])\b", perto)]
            numeros += [_ident(x) for x in re.findall(r"\b([A-Z0-9]{8})\b", perto) if re.search(r"\d", x) and re.search(r"[A-Z]", x)]
            if numeros and chave not in numeros:
                m = None  # a frase fala de outro auto
        if m:
            valor = _data_iso(m[1]) if campo == "data_lavratura" else m[1].strip()
            if valor:
                por(campo, valor, _trecho(corrido, m.start(), m.end(), 0))
    m = _FRASE_ARTIGOS.search(corrido)
    if m and "artigo_1" not in auto and 24 <= int(m[1]) <= 93:
        por("artigo_1", f"ART-{int(m[1])}", _trecho(corrido, m.start(), m.end(), 0))
        if m[2] and 24 <= int(m[2]) <= 93 and "artigo_2" not in auto:
            por("artigo_2", f"ART-{int(m[2])}", _trecho(corrido, m.start(), m.end(), 0))
    m = _FRASE_IMPUTADA.search(corrido)
    if m:
        if "autuado" not in auto and nome_valido(m[1]):
            por("autuado", m[1].strip(), _trecho(corrido, m.start(), m.end(), 0))
        if "data_lavratura" not in auto and _data_iso(m[2]):
            por("data_lavratura", _data_iso(m[2]), _trecho(corrido, m.start(), m.end(), 0))
    if p.categoria in ("relatorio_circunstanciado", "julgamento_1a", "parecer") and "municipio" not in auto:
        # "conduzido à Delegacia do município de X" não é o local da infração.
        m = next((x for x in _FRASE_MUNICIPIO.finditer(corrido) if not re.search(
            r"delegacia|policia|conduzid|depositad|deposit", normalizar(corrido[max(0, x.start() - 100):x.start()]))),
            None)
        if m:
            auto["municipio"] = m[1].strip()
            evid("auto.municipio", p.sei, p.titulo, _trecho(corrido, m.start(), m.end(), 0), "media")
            if m[2] and "uf" not in auto:
                auto["uf"] = m[2]
                evid("auto.uf", p.sei, p.titulo, _trecho(corrido, m.start(), m.end(), 0), "media")


# --- Resumo da COARR ---------------------------------------------------------

def _resumo(texto: str, p, auto: dict, valor_julgado: dict, do_resumo: dict, evid) -> None:
    """Formulário do Resumo (COARR): cada rótulo numa linha e o valor na seguinte."""
    linhas = [l.strip() for l in texto.splitlines() if l.strip()]

    def depois(rotulo: str, n: int = 1) -> str | None:
        for i, l in enumerate(linhas):
            if normalizar(l).startswith(rotulo):
                return linhas[i + n] if i + n < len(linhas) else None
        return None

    uc = depois("unidade de conservacao")
    if uc and "nome_uc" not in auto:
        auto["nome_uc"] = uc
        evid("auto.nome_uc", p.sei, p.titulo, f"Unidade de Conservação {uc}")
    nome = depois("nome/razao social")
    if nome_valido(nome) and "autuado" not in auto:
        auto["autuado"] = nome
        evid("auto.autuado", p.sei, p.titulo, f"Nome/razão social {nome}")
    doc = depois("cpf/cnpj")
    if doc and "documento" not in auto and "*" not in doc and len(re.sub(r"\D", "", doc)) in (11, 14):
        digitos = re.sub(r"\D", "", doc)
        auto["documento"] = digitos
        auto["tipo_documento"] = "CNPJ" if len(digitos) == 14 else "CPF"
        evid("auto.documento", p.sei, p.titulo, f"CPF/CNPJ {doc}")
        evid("auto.tipo_documento", p.sei, p.titulo, f"CPF/CNPJ {doc}")
    lavrado = depois("valor do auto lavrado")
    if lavrado and "valor_multa" not in auto and _REAIS.search(lavrado):
        auto["valor_multa"] = _reais(_REAIS.search(lavrado)[1])
        evid("auto.valor_multa", p.sei, p.titulo, f"Valor do auto lavrado {lavrado}")
    autuacao = depois("autuacao")
    if autuacao and "data_lavratura" not in auto and _data_iso(autuacao):
        auto["data_lavratura"] = _data_iso(autuacao)
        evid("auto.data_lavratura", p.sei, p.titulo, f"Autuação {autuacao}")
    for instancia, rotulo in ((1, "julgamento 1a instancia"), (2, "julgamento 2a instancia")):
        for i, l in enumerate(linhas):
            # "Julgamento 1a instância" ou "Julgamento em 1a instância" (lote 31: 4 de 4 autos)
            if re.match(rotulo.replace("julgamento ", r"julgamento (em )?"), normalizar(l)):
                bloco = linhas[i + 1:i + 8]
                d = next((_data_iso(x) for x in [l] + bloco[:2] if _data_iso(x)), None)
                sei = next((re.sub(r"\D", "", x) for x in bloco[:3]
                            if re.fullmatch(r"(SEI\s*)?\d{6,}", x.strip(), re.I)), None)
                if d:
                    do_resumo[f"data{instancia}"] = d
                if sei:
                    do_resumo[f"sei{instancia}"] = sei
                for x in bloco:
                    unidade = _literal(x, r"\bGR\s*-?\s*\d|Coordena[çc][ãa]o Regional\s*n\W*\s*\d+")
                    if unidade and instancia == 1:
                        do_resumo["gr"] = unidade
                break
    for i, l in enumerate(linhas):
        nl = normalizar(l)
        if nl.startswith("valor do auto julgado") and _REAIS.search(" ".join(linhas[i:i + 2])):
            instancia = 2 if re.search(r"\b2", nl) else 1
            valor_julgado.setdefault(instancia, _reais(_REAIS.search(" ".join(linhas[i:i + 2]))[1]))
        if nl.startswith("gerencia regional") and "gr" not in do_resumo:
            unidade = _literal(" ".join(linhas[i:i + 2]), r"Ger[êe]ncia Regional\D{0,5}\d")
            if unidade:
                do_resumo["gr"] = unidade
    artigo = depois("tipicidade")
    if artigo and "artigo_1" not in auto:
        numeros = [int(x) for x in re.findall(r"\b(\d{2,3})\b", artigo) if 24 <= int(x) <= 93]
        if numeros:
            auto["artigo_1"] = f"ART-{numeros[0]}"
            evid("auto.artigo_1", p.sei, p.titulo, f"Tipicidade {artigo}", "media")


# --- montagem ----------------------------------------------------------------

_INTERESSADO = re.compile(r"INTERESSAD[OA]S?(?:\([AOS]\))?\s*:?\s*\n?\s*([A-ZÀ-Ú][^\n(]{2,120}?)\s*"
                          r"(?:[(,–-]\s*(?:CPF|CNPJ)(?:/CNPJ)?\s*(?:n[º°o]?\.?)?\s*:?\s*([\d.\-/]{11,20})|\n|$)")
_AUTO_CABECALHO = re.compile(r"AUTO DE (?:DE )?INFRA[ÇC][ÃA]O\s*(?:n[º°o]\.?)?\s*:\s*(\d{4,6})\s*[-–—/]\s*([A-Z])\b")
_TIPIFICOU = re.compile(r"tipificou o Auto de Infra[çc][ãa]o lavrado no art(?:igo)?\.?\s*(\d{2,3})", re.I)


def nome_valido(v: str | None) -> bool:
    """Nome de autuado plausível: não é rótulo vizinho ("CPF/CNPJ"), não tem número de
    documento nem ':' e não é o próprio ICMBio (que aparece como interessado em peças da PGF)."""
    if not v or len(v.strip()) < 3:
        return False
    n = normalizar(v)
    return not (re.search(r"\d{3}|:", v) or
                re.match(r"(cpf|cnpj|rg\b|nome|endereco|interessad|autuad|razao social|s\)|icmbio|"
                         r"instituto chico mendes|uniao\b|procuradoria|apa\b|flona\b|parna\b|resex\b|rebio\b|"
                         r"esec\b|arie\b|reserva (biologica|extrativista)|parque nacional|floresta nacional|"
                         r"estacao ecologica|area de protecao)", n) or re.search(r"\be outros\b", n))


def extrair(chave_ai: str, pacote: Pacote, arvore: list[dict]) -> Registro:
    auto: dict = {"processo": pacote.processo}
    termos: list[Termo] = []
    julgamentos: list[Julgamento] = []
    ev: list[Evidencia] = [Evidencia(campo="auto.processo", trecho=f"processo pesquisado {pacote.processo}")]
    chave = _ident(re.sub(r"-X\d+$", "", chave_ai))

    def evid(campo: str, sei, titulo, trecho: str, confianca: str = "alta") -> None:
        ev.append(Evidencia(campo=campo, sei=sei, titulo=titulo, trecho=trecho or campo, confianca=confianca))

    vistos: set = set()

    def termo(tipo_txt: str, codigo: str, sei, titulo, trecho, confianca="media") -> None:
        tipo = _TIPO_TERMO.get(normalizar(tipo_txt).split()[0])
        if tipo and (tipo, codigo) not in vistos and _ident(codigo) != chave:
            vistos.add((tipo, codigo))
            termos.append(Termo(tipo_termo=tipo, codigo=codigo))
            evid(f"termos[{len(termos) - 1}]", sei, titulo, trecho, confianca)

    # Títulos da árvore
    for d in arvore:
        titulo = d["titulo"]
        m = _TERMO_TITULO.match(titulo)
        if m:
            termo(m[1], _codigo_termo(m), d.get("sei"), titulo, titulo, "alta")
        m = _ORDEM.match(titulo)
        if m and "ordem_fisc" not in auto:
            auto["ordem_fisc"] = m[1]
            evid("auto.ordem_fisc", d.get("sei"), titulo, titulo, "media")
        m = _AUTO_TITULO.match(titulo)
        if m and "numero_ai" not in auto:
            numero = m[1] or m[3]
            # Só o auto desta chave: há processos com o PDF de outro auto.
            if chave.startswith(_ident(numero)):
                auto["numero_ai"] = numero if m[1] else numero.upper()
                evid("auto.numero_ai", d.get("sei"), titulo, titulo, "alta")
                if m[1] and chave == _ident(numero + m[2]):
                    auto["serie"] = m[2].upper()
                    evid("auto.serie", d.get("sei"), titulo, titulo, "alta")

    # Cabeçalho das decisões (leituras 27 a 30): fórmulas fixas, confiança alta.
    for p in pacote.pecas:
        if p.categoria not in ("julgamento_1a", "julgamento_2a", "decisao_outra", "prescricao", "resumo",
                               "parecer", "relatorio_circunstanciado"):
            continue
        texto = p.texto.replace("\u200b", "")
        m = _INTERESSADO.search(texto)
        if m and "autuado" not in auto and not re.match(r"(icmbio|instituto chico)", normalizar(m[1])):
            nome = re.sub(r"\s+", " ", m[1]).strip(" .,:-–")
            if "desconhecid" in normalizar(nome):
                auto["conhecimento_autoria"] = "DESCONHECIDA"
                auto["tipo_documento"] = "NAO_INFORMADO"
                evid("auto.conhecimento_autoria", p.sei, p.titulo, _trecho(texto, m.start(), m.end(), 0))
                evid("auto.tipo_documento", p.sei, p.titulo, _trecho(texto, m.start(), m.end(), 0))
            elif len(nome) <= 120 and nome_valido(nome):
                auto["autuado"] = nome
                evid("auto.autuado", p.sei, p.titulo, _trecho(texto, m.start(), m.end(), 0))
            doc = re.sub(r"\D", "", m[2] or "")
            if "documento" not in auto and len(doc) in (11, 14):
                auto["documento"], auto["tipo_documento"] = doc, "CPF" if len(doc) == 11 else "CNPJ"
                evid("auto.documento", p.sei, p.titulo, _trecho(texto, m.start(), m.end(), 0))
                evid("auto.tipo_documento", p.sei, p.titulo, _trecho(texto, m.start(), m.end(), 0))
        m = _AUTO_CABECALHO.search(texto)
        if m and "numero_ai" not in auto and chave == _ident(m[1] + m[2]):
            auto["numero_ai"], auto["serie"] = m[1], m[2].upper()
            evid("auto.numero_ai", p.sei, p.titulo, m[0])
            evid("auto.serie", p.sei, p.titulo, m[0])
        m = _TIPIFICOU.search(texto)
        if m and "artigo_1" not in auto and 24 <= int(m[1]) <= 93:
            auto["artigo_1"] = f"ART-{int(m[1])}"
            evid("auto.artigo_1", p.sei, p.titulo, m[0])

    # Peças: formulários e Resumo primeiro (dados do auto e valores), decisões depois.
    valor_julgado: dict[int, float] = {}
    do_resumo: dict[str, str] = {}
    ordem = {"resumo": 0, "relatorio_circunstanciado": 1, "parecer": 2, "auto_infracao": 3}
    for p in sorted(pacote.pecas, key=lambda p: ordem.get(p.categoria, 4)):
        texto = p.texto
        if p.categoria == "resumo":
            _resumo(texto, p, auto, valor_julgado, do_resumo, evid)
        if p.categoria in ("relatorio_circunstanciado", "parecer", "resumo", "julgamento_1a", "julgamento_2a",
                           "decisao_outra", "ata_julgamento", "despacho_saneador"):
            _formulario(texto, p, auto, evid, chave)
        # Termos citados no meio do texto ficaram de fora: na medição contra o
        # gabarito, eram em boa parte de outros autos do processo (48 sobras em 46 autos).
        if p.categoria == "auto_infracao":
            numero_titulo = _AUTO_TITULO.match(p.titulo)
            if numero_titulo and not chave.startswith(_ident(numero_titulo[1] or numero_titulo[3])):
                continue  # PDF de outro auto
            for rx, tipo in ((_CNPJ, "CNPJ"), (_CPF, "CPF")):
                m = rx.search(texto)
                if m and "documento" not in auto:
                    auto["documento"], auto["tipo_documento"] = re.sub(r"\D", "", m[1]), tipo
                    evid("auto.documento", p.sei, p.titulo, _trecho(texto, m.start(), m.end()), "media")
                    evid("auto.tipo_documento", p.sei, p.titulo, _trecho(texto, m.start(), m.end()), "media")
            m = _REAIS.search(texto)
            if m and "valor_multa" not in auto:
                auto["valor_multa"] = _reais(m[1])
                evid("auto.valor_multa", p.sei, p.titulo, _trecho(texto, m.start(), m.end()), "media")
            m = artigo_do_decreto(texto)
            if m and "artigo_1" not in auto:
                auto["artigo_1"] = f"ART-{int(m[1])}"
                evid("auto.artigo_1", p.sei, p.titulo, _trecho(texto, m.start(), m.end()), "baixa")

    for p in pacote.pecas:
        if p.categoria not in ("julgamento_1a", "julgamento_2a", "decisao_outra", "ata_julgamento", "prescricao"):
            continue
        instancia = instancia_da_peca(p.categoria, p.texto)
        if instancia is None or any(j.instancia == instancia for j in julgamentos):
            continue
        _julgamento(p, instancia, auto, valor_julgado, do_resumo, julgamentos, evid)

    # Julgamento que só aparece no Resumo (decisão sem texto ou restrita)
    for instancia in (1, 2):
        if do_resumo.get(f"data{instancia}") and not any(j.instancia == instancia for j in julgamentos):
            lavrado, julgado = auto.get("valor_multa"), valor_julgado.get(instancia)
            resultado = "HOMOLOGADO"
            if resultado == "HOMOLOGADO" and lavrado is not None and julgado is not None:
                resultado = ("HOMOLOGADO MAJORADO" if julgado > lavrado else
                             "HOMOLOGADO PARCIALMENTE" if julgado < lavrado else "HOMOLOGADO")
            idx = len(julgamentos)
            sei = do_resumo.get(f"sei{instancia}")
            julgamentos.append(Julgamento(
                instancia=instancia, resultado=resultado, data_julgamento=do_resumo[f"data{instancia}"],
                unidade_julgamento=do_resumo.get("gr") if instancia == 1 else None,
                valor_multa=julgado if julgado is not None and lavrado is not None and julgado != lavrado else None,
                observacao=f"Decisão SEI nº {sei} (segundo o Resumo)" if sei else "Segundo o Resumo da COARR"))
            trecho = f"Julgamento {instancia}a instância {do_resumo[f'data{instancia}']}"
            for campo in ("resultado", "data_julgamento", "observacao"):
                conf = "alta" if campo == "data_julgamento" else "media"
                # HOMOLOGADO de 1ª só pelo Resumo: 97% de concordância com o GAIJUL (n=1.298)
                if campo == "resultado" and instancia == 1 and resultado == "HOMOLOGADO":
                    conf = "alta"
                evid(f"julgamentos[{idx}].{campo}", None, "Resumo", trecho, conf)
            if instancia == 1 and do_resumo.get("gr"):
                evid(f"julgamentos[{idx}].unidade_julgamento", None, "Resumo", do_resumo["gr"], "media")
            if julgamentos[idx].valor_multa is not None:
                evid(f"julgamentos[{idx}].valor_multa", None, "Resumo", f"Valor do auto julgado {julgado}", "media")

    # Autoria em prosa (leituras 35 e 36): autor não identificado, CPF mascarado, CPF
    # completo conferido com o mascarado, data por "Em dd/mm/aaaa, o senhor X foi autuado".
    tudo_txt = "\n".join(p.texto for p in pacote.pecas).replace("\u200b", "")
    if "autuado" not in auto and "conhecimento_autoria" not in auto and \
            re.search(r"\bautor (nao identificado|desconhecido)\b", normalizar(tudo_txt)):
        auto["conhecimento_autoria"], auto["tipo_documento"] = "DESCONHECIDA", "NAO_INFORMADO"
        evid("auto.conhecimento_autoria", None, "texto", "autor não identificado/desconhecido")
        evid("auto.tipo_documento", None, "texto", "autor não identificado/desconhecido")
    # Memorando de encaminhamento (texto datilografado, mesmo quando o formulário do auto
    # é manuscrito e o OCR não lê): "tendo como autuado o Sr. FULANO" (lote 45).
    if "autuado" not in auto:
        m = re.search(r"(?:tendo como autuad[oa]|autuad[oa])\s+(?:o|a)\s+Sr[a]?\.?\s+([A-ZÀ-Ú][A-Za-zÀ-ú' ]{3,80}?)(?=[,.;\n(]|\s+(?:CPF|portador|inscrit|residente))",
                      tudo_txt)
        if m and nome_valido(m[1]):
            auto["autuado"] = m[1].strip()
            evid("auto.autuado", None, "texto", _trecho(tudo_txt, m.start(), m.end(), 0), "media")
    mascara = re.search(r"\*{3}\.?(\d{3})\.?(\d{3})-?\*{2}", tudo_txt)
    if "documento" not in auto:
        for m in re.finditer(r"CPF\s*(?:n[º°o.]*)?\s*:?\s*(\d{3}\.\d{3}\.\d{3}-\d{2})", tudo_txt):
            d = re.sub(r"\D", "", m[1])
            if mascara and d[3:9] == mascara[1] + mascara[2]:
                auto["documento"], auto["tipo_documento"] = d, "CPF"
                evid("auto.documento", None, "texto", _trecho(tudo_txt, m.start(), m.end(), 20))
                evid("auto.tipo_documento", None, "texto", _trecho(tudo_txt, m.start(), m.end(), 20))
                break
    if mascara and "tipo_documento" not in auto:
        auto["tipo_documento"] = "CPF"
        evid("auto.tipo_documento", None, "texto", mascara[0])
    if "data_lavratura" not in auto:
        m = re.search(r"Em\s+(\d{2}/\d{2}/\d{4}),\s+o\(?a?\)?\s*senhor[a]?\s+.{3,80}?\s+foi\s+autuad[oa]", tudo_txt, re.I)
        if m and _data_iso(m[1]):
            auto["data_lavratura"] = _data_iso(m[1])
            evid("auto.data_lavratura", None, "texto", m[0][:200], "media")

    # Nº do auto que não é o da chave fica médio; descrição pela frase-modelo entre aspas, alta.
    for e in ev:
        if e.campo == "auto.numero_ai" and auto.get("numero_ai") and not chave.startswith(_ident(auto["numero_ai"])):
            e.confianca = "media"
        if e.campo == "auto.desc_ai" and re.search(r"seguinte descri|fato descrito", e.trecho, re.I):
            e.confianca = "alta"
    if "valor_multa" not in auto:
        m = re.search(r"valor (total )?da multa (simples )?indicada (pelo agente[^R]{0,40})?(foi|era) de\s*R\$\s*"
                      r"(\d{1,3}(?:\.\d{3})*,\d{2})", tudo_txt, re.I)
        if m:
            auto["valor_multa"] = _reais(m[5])
            evid("auto.valor_multa", None, "texto", m[0][:200])
    # O CNPJ do próprio ICMBio aparece em peças e listas; nunca é o do autuado (leva 4 Haiku).
    if auto.get("documento") == "08829974000104":
        del auto["documento"]
        if auto.get("tipo_documento") == "CNPJ":
            del auto["tipo_documento"]
        ev[:] = [e for e in ev if e.campo not in ("auto.documento", "auto.tipo_documento")]
    _derivados(auto, termos, julgamentos, evid, ev)
    campos_auto = {k: v for k, v in auto.items() if k in Auto.model_fields}
    return Registro(chave_ai=chave_ai, processo_pesquisado=pacote.processo, auto=Auto(**campos_auto),
                    termos=termos, julgamentos=julgamentos, evidencias=ev)


# Regras que concordaram com o GAIJUL em 95% ou mais (n >= 50) quando o GAIJUL tem
# o campo (medido em 2026-10-07 sobre ~17 mil autos): sobem para confiança alta.
# HOMOLOGADO PARCIALMENTE/MAJORADO ficam médias: o GAIJUL grava HOMOLOGADO mesmo com
# o valor alterado (convenção), então a concordância não mede o acerto.
_RESULTADOS_CONFIAVEIS = {("julgamento_1a", "HOMOLOGADO"), ("julgamento_1a", "ADESÃO À SOLUÇÃO LEGAL"),
                          ("decisao_outra", "HOMOLOGADO")}  # 98%, n=709 (medido em 2026-10-07)


# Dispositivos em 1ª pessoa, de fórmula fixa (leitura dos casos confirmados pelo
# GAIJUL, padroes-confirmados-20..22): quando batem com o resultado, confiança alta.
_DISPOSITIVO_FORTE = [
    ("MULTA CONVERTIDA EM ADVERTÊNCIA", r"conversao da multa (simples )?(para|em) (a sancao de )?advertencia"),
    ("ANULADO", r"julgo improcedente o auto"),
    ("HOMOLOGADO PARCIALMENTE", r"decid\w* pela (manutencao|confirmacao) parcial|decid\w* pela reforma.{0,400}minora"),
    ("HOMOLOGADO MAJORADO", r"decid\w* pela reforma.{0,400}majora"),
    ("CANCELADO", r"decid\w* pelo cancelamento do auto|cancelamos o auto de infracao|fica cancelado o auto de infracao"),
    ("ANULADO", r"decid\w* pela anulacao do auto|decide por declarar a nulidade do auto|"
                r"declaro (a )?nul\w* do auto|(^|\. )anular o auto"),
    ("PRESCRITO", r"declaro a (ocorrencia da )?prescricao|decid\w* pel[ao] (reconhecimento da )?prescricao"),
    ("HOMOLOGADO", r"decid\w* pela homologacao do auto de infracao(?! .{0,20}parcial)|"
                   r"decido pela manutencao (integral )?da decisao (da autoridade julgadora )?de primeira instancia|"
                   r"recurso administrativo, o qual foi conhecido e a decisao mantida|"
                   r"julgo procedente a autuacao|homologo o auto de infracao"),
    ("ADESÃO À SOLUÇÃO LEGAL", r"deferimento do pedido de adesao"),
]


def _confianca_resultado(p, resultado: str) -> str:
    if (p.categoria, resultado) in _RESULTADOS_CONFIAVEIS:
        return "alta"
    t = normalizar(p.texto)
    if any(r == resultado and re.search(rx, t) for r, rx in _DISPOSITIVO_FORTE):
        return "alta"
    return "media"


_MEDIDA_FORTE = {
    "situacao_embargo": {"LEVANTADO": r"levant(amos|o) (o )?(do )?embargo|decisao de levantar", "CANCELADO": r"cancel(o|amos) o embargo",
                         "MANTIDO": r"mant(enho|emos) (a medida cautelar de )?(o )?embargo|homolog(o|amos|ando) o embargo"},
    "situacao_apreensao": {"MANTIDO": r"homolog(o|amos) a apreensao|mant(enho|emos) a apreensao|"
                                      r"manutencao da apreensao|perdimento d[oa]s? (bens|produtos|petrechos|instrumentos)",
                           "CANCELADO": r"cancel(o|amos) a apreensao",
                           "REVOGADO": r"revog(o|amos) a apreensao"},
}


def _julgamento(p, instancia: int, auto: dict, valor_julgado: dict, do_resumo: dict,
                julgamentos: list, evid) -> None:
    texto = p.texto
    lavrado, julgado = auto.get("valor_multa"), valor_julgado.get(instancia)
    resultado = resultado_por_palavras(texto, lavrado, julgado)
    if not resultado:
        return
    idx = len(julgamentos)
    assinaturas = [a for a in _ASSINATURA.finditer(texto)]
    data, fonte = (_data_iso(assinaturas[-1][3]), "assinatura") if assinaturas else (None, None)
    if not data:
        data, fonte = _data_por_extenso(texto[-1500:]), "fecho"
    if not data and instancia == 1 and do_resumo.get("data1"):
        data, fonte = do_resumo["data1"], "resumo"
    unidade = unidade_do_cabecalho(texto, instancia)
    if not unidade and instancia == 1 and do_resumo.get("gr"):
        unidade = do_resumo["gr"]
    mudou_valor = julgado is not None and lavrado is not None and julgado != lavrado
    sit_embargo, sit_apreensao = situacao_medida(texto, "embarg"), situacao_medida(texto, "apreens")
    julgamentos.append(Julgamento(
        instancia=instancia, resultado=resultado, data_julgamento=data, unidade_julgamento=unidade,
        valor_multa=julgado if mudou_valor else None, situacao_embargo=sit_embargo,
        situacao_apreensao=sit_apreensao, observacao=f"Decisão SEI nº {p.sei} ({p.titulo})"))
    if mudou_valor:
        evid(f"julgamentos[{idx}].valor_multa", p.sei, "Resumo", f"Valor do auto julgado R$ {julgado}", "media")
    conf_r = _confianca_resultado(p, resultado)
    if mudou_valor and resultado in ("HOMOLOGADO PARCIALMENTE", "HOMOLOGADO MAJORADO"):
        conf_r = "alta"  # "Valor do auto julgado" do Resumo contra o lavrado: confirmado nas leituras
    # Trecho da evidência: o dispositivo ("DECIDO ..."), não um pedaço qualquer do fim.
    marcas = list(re.finditer(r"\b(?:D\s?E\s?C\s?I\s?D\s?O|DECIDE-SE|DECIDIMOS|PARTE DISPOSITIVA|"
                              r"ANTE O EXPOSTO|DIANTE DO EXPOSTO|PELO EXPOSTO)\b", texto, re.I))
    trecho_r = texto[marcas[-1].start():] if marcas and len(texto) - marcas[-1].start() > 40 else texto[-1500:]
    evid(f"julgamentos[{idx}].resultado", p.sei, p.titulo, re.sub(r"\s+", " ", trecho_r)[:300], conf_r)
    evid(f"julgamentos[{idx}].observacao", p.sei, p.titulo, p.titulo)
    for campo, valor in (("situacao_embargo", sit_embargo), ("situacao_apreensao", sit_apreensao)):
        if valor:
            rx = _MEDIDA_FORTE[campo].get(valor)
            forte = rx and re.search(rx, normalizar(texto))
            evid(f"julgamentos[{idx}].{campo}", p.sei, p.titulo, valor, "alta" if forte else "media")
    if data:
        if fonte == "assinatura":
            a = assinaturas[-1]
            evid(f"julgamentos[{idx}].data_julgamento", p.sei, p.titulo, _trecho(texto, a.start(), a.end(), 0))
        else:
            evid(f"julgamentos[{idx}].data_julgamento", p.sei, p.titulo, f"data pelo {fonte}: {data}", "media")
    if unidade:
        # Cabeçalho da peça de julgamento: 97% de acerto na 1ª (n=153) e 100% na 2ª contra as referências.
        conf = "alta" if (instancia, p.categoria) in ((1, "julgamento_1a"), (2, "julgamento_2a")) else "media"
        # Cabeçalho fixo da 2ª instância (leituras 20, 22, 28): Gabinete da Presidência ou DIMAN.
        if instancia == 2 and re.search(r"gabinete da presidencia|gabin/presi|diretoria de criacao e manejo|\bdiman\b",
                                        normalizar(texto[:1500])):
            conf = "alta"
        evid(f"julgamentos[{idx}].unidade_julgamento", p.sei, p.titulo, texto[:300], conf)


# Seções do Decreto 6.514/2008, como o GAIJUL grava em tipo_infracao.
SECOES = [
    (24, 42, "Das Infrações Contra a Fauna"),
    (43, 60, "Das Infrações Contra a Flora"),
    (61, 71, "Das Infrações Relativas à Poluição e outras Infrações Ambientais"),
    (72, 75, "Das Infrações Contra o Ordenamento Urbano e o Patrimônio Cultural"),
    (76, 83, "Das Infrações Administrativas Contra a Administração Ambiental"),
    (84, 93, "Das Infrações Cometidas Exclusivamente em Unidades de Conservação"),
]
_SANCAO_DO_TERMO = {"EMBARGO": "embargo", "APREENSAO": "apreensao", "DEMOLICAO": "demolicao",
                    "DESTRUICAO": "destruicao", "GUARDA": "guarda"}


def _derivados(auto: dict, termos: list, julgamentos: list, evid, ev: list | None = None) -> None:
    """Campos que se deduzem com segurança dos já achados. A dedução é determinística,
    então herda a confiança do campo de origem."""
    confs = {e.campo: e.confianca for e in (ev or [])}

    def de(campo: str) -> str:
        return confs.get(campo, "media")
    numero = auto.get("numero_ai")
    if numero and "origem" not in auto:
        auto["origem"] = "PAPEL" if auto.get("serie") or numero.isdigit() else "ELETRONICO"
        evid("auto.origem", None, None, f"formato do número do auto: {numero}{auto.get('serie') or ''}", de("auto.numero_ai"))
    if auto.get("autuado") and "conhecimento_autoria" not in auto:
        auto["conhecimento_autoria"] = "CONHECIDA"
        evid("auto.conhecimento_autoria", None, None, f"autuado identificado: {auto['autuado']}", de("auto.autuado"))
    artigo = auto.get("artigo_1")
    if artigo and "tipo_infracao" not in auto:
        n = int(artigo.split("-")[1])
        secao = next((s for a, b, s in SECOES if a <= n <= b), None)
        if secao:
            auto["tipo_infracao"] = secao
            evid("auto.tipo_infracao", None, None, f"{artigo} está na seção '{secao}' do Decreto 6.514/2008", de("auto.artigo_1"))
    # Medida mantida pela decisão: a sanção existiu no auto.
    for j in julgamentos:
        for campo, situacao in (("embargo", j.situacao_embargo), ("apreensao", j.situacao_apreensao)):
            if situacao == "MANTIDO" and campo not in auto:
                auto[campo] = True
                evid(f"auto.{campo}", None, None, f"{campo} MANTIDO na decisão", "alta")
    for t in termos:
        campo = _SANCAO_DO_TERMO.get(t.tipo_termo)
        if campo and campo not in auto:
            auto[campo] = True
            evid(f"auto.{campo}", None, None, f"termo de {t.tipo_termo.lower()} {t.codigo}", "alta")
    if auto.get("valor_multa") and "multa" not in auto:
        auto["multa"] = True
        evid("auto.multa", None, None, f"auto com multa de R$ {auto['valor_multa']}", de("auto.valor_multa"))
    prescrito = next((j for j in julgamentos if j.resultado == "PRESCRITO"), None)
    if prescrito:
        auto["prescrito"] = True
        conf_p = de(f"julgamentos[{julgamentos.index(prescrito)}].resultado")
        evid("auto.prescrito", None, None, prescrito.observacao or "julgamento PRESCRITO", conf_p)
        if prescrito.data_julgamento:
            auto["data_decisao_prescricao"] = prescrito.data_julgamento
            evid("auto.data_decisao_prescricao", None, None,
                 f"data do julgamento PRESCRITO {prescrito.data_julgamento}", conf_p)
        m = re.search(r"SEI nº (\d+)", prescrito.observacao or "")
        if m:
            auto["numero_decisao_prescricao"] = m[1]
            evid("auto.numero_decisao_prescricao", m[1], None, prescrito.observacao, conf_p)
