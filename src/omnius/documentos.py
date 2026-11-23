"""Download dos documentos de um processo e extração do texto.

Quem chama escolhe a seleção:
- "gaijul" (o padrão, usado pelo Patroclos): pelo título (classificar.SELECIONADAS) mais a
  digitalização dos processos de papel: os PDFs que vêm antes do "Termo de Encerramento de
  Trâmite Físico" são os volumes digitalizados, qualquer que seja o título que receberam;
- "tudo" (usado pelo Agamemnon): todos os documentos da árvore.

Cada processo vira uma pasta em dados/documentos/<processo>/ com o arquivo
original, o texto (.txt) e um indice.json que lista a árvore inteira e o que foi
baixado. É a saída da coleta, que o tratamento lê.
"""
from __future__ import annotations

import io
import json
import mimetypes
import logging
import re
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path

from pypdf import PdfReader
from selectolax.lexbor import LexborHTMLParser

from .arvore import Arvore
from .classificar import SELECIONADAS, classificar, normalizar
from .sei import CODIFICACAO, ClienteSEI

_SEI_NO_TITULO = re.compile(r"\(?(\d{6,})\)?\s*$")
_SO_GEOMETRIA = re.compile(r"\bkml\b|\bkmz\b|arquivo coordenadas")
# O pypdf avisa de cada fonte que não consegue decodificar por completo; o texto
# sai mesmo assim, e os avisos afogam o log.
logging.getLogger("pypdf").setLevel(logging.ERROR)
# PDF com menos que isso de texto por página é tratado como imagem (precisa de OCR).
MIN_CARACTERES_POR_PAGINA = 80
SELECOES = ("gaijul", "tudo")
_NOME_NO_CABECALHO = re.compile(r"""filename\*?=(?:UTF-8'')?["']?([^"';]+)""", re.I)


@dataclass
class Arquivo:
    ordem: int
    id_documento: str
    sei: str | None
    titulo: str
    categoria: str | None
    icone: str | None
    selecionado: bool
    motivo: str | None = None  # por que foi baixado
    status: str | None = None  # ok | casca | sem_texto | restrito | grande | erro
    unidade: str | None = None  # unidade do SEI que conseguiu abrir o documento
    tipo: str | None = None  # html | pdf | outro
    mime: str | None = None  # o content-type que o SEI mandou
    arquivo: str | None = None
    texto: str | None = None
    paginas: int | None = None
    caracteres: int | None = None
    erro: str | None = None


def numero_sei(titulo: str) -> str | None:
    m = _SEI_NO_TITULO.search(titulo)
    return m[1] if m else None


def selecionar(arv: Arvore, com_digitalizacao: bool = True, selecao: str = "gaijul") -> list[Arquivo]:
    """A árvore inteira, marcando o que baixar e por quê. Sem `com_digitalizacao`,
    os volumes digitalizados (grandes, de papel) ficam para depois. Com `selecao="tudo"`,
    todo documento entra; processo anexado fica listado, mas não é aberto."""
    if selecao not in SELECOES:
        raise ValueError(f"seleção desconhecida: {selecao} (use {', '.join(SELECOES)})")
    docs = arv.documentos
    encerramento = next((i for i, d in enumerate(docs)
                         if "tramite fisico" in normalizar(d.titulo)), None)
    saida = []
    for i, d in enumerate(docs):
        categoria = classificar(d.titulo)
        motivo = None
        if selecao == "tudo":
            if d.tipo in ("DOCUMENTO", "DOCUMENTO_MOVIDO"):
                motivo = "seleção tudo"
        elif _SO_GEOMETRIA.search(normalizar(d.titulo)):
            pass  # KML e coordenadas do embargo: geometria, sem texto para extrair
        elif d.tipo == "DOCUMENTO" and categoria in SELECIONADAS:
            motivo = f"categoria {categoria}"
        elif (com_digitalizacao and encerramento is not None and i < encerramento
              and d.tipo == "DOCUMENTO" and d.icone == "documento_pdf"):
            motivo = "volume digitalizado (antes do encerramento do trâmite físico)"
            categoria = categoria or "digitalizacao"
        elif com_digitalizacao and categoria == "digitalizacao" and d.icone == "documento_pdf":
            motivo = "digitalização"
        saida.append(Arquivo(ordem=i, id_documento=d.id, sei=numero_sei(d.titulo),
                             titulo=d.titulo, categoria=categoria, icone=d.icone,
                             selecionado=motivo is not None, motivo=motivo))
    return saida


def texto_html(html: str) -> str:
    pagina = LexborHTMLParser(html)
    for el in pagina.css("script, style"):
        el.decompose()
    corpo = pagina.body
    texto = corpo.text(separator="\n") if corpo else ""
    linhas = (re.sub(r"[ \t\xa0]+", " ", l).strip() for l in texto.split("\n"))
    return "\n".join(l for l in linhas if l)


def texto_pdf(conteudo: bytes) -> tuple[str, int, int]:
    """Texto por página (marcado com === página N ===), nº de páginas e caracteres."""
    leitor = PdfReader(io.BytesIO(conteudo))
    partes = []
    total = 0
    for n, pagina in enumerate(leitor.pages, 1):
        try:
            t = pagina.extract_text() or ""
        except Exception:  # página corrompida não derruba o documento
            t = ""
        total += len(t.strip())
        partes.append(f"=== página {n} ===\n{t.strip()}")
    return "\n\n".join(partes), len(leitor.pages), total


def _casca(html: str) -> bool:
    """O SEI devolve a tela inteira (menu, barra) em vez do documento, por exemplo
    em minuta ainda não assinada."""
    return 'id="lnkInfraUnidade"' in html or 'id="frmProtocoloPesquisaRapida"' in html


def _baixar(cliente: ClienteSEI, a: Arquivo, link: str, pasta: Path, limite: int | None = None) -> None:
    """Baixa um documento, grava o original e o texto, e preenche o Arquivo. Com
    `limite` (bytes), o que passar dele não é baixado: fica com status "grande",
    para a fase das digitalizações."""
    try:
        nome = ""
        if limite:
            tipo, conteudo, tamanho = cliente.baixar_ate(link, limite)
            if not conteudo:
                a.status, a.erro = "grande", f"{tamanho / 2**20:.0f} MB, acima do limite"
                return
        else:
            r = cliente.baixar(link)
            tipo, conteudo = r.headers.get("content-type", "").lower(), r.content
            m = _NOME_NO_CABECALHO.search(r.headers.get("content-disposition", ""))
            nome = m[1] if m else ""
        a.mime = tipo.split(";")[0].strip() or None
        base = f"{a.ordem:03d}-{a.sei or a.id_documento}"
        if "pdf" in tipo:
            a.tipo, a.arquivo = "pdf", f"{base}.pdf"
            (pasta / a.arquivo).write_bytes(conteudo)
            texto, a.paginas, a.caracteres = texto_pdf(conteudo)
            a.status = ("ok" if a.caracteres >= MIN_CARACTERES_POR_PAGINA * a.paginas
                        else "sem_texto")
        elif "html" in tipo:
            html = conteudo.decode(CODIFICACAO, errors="replace")
            a.tipo, a.arquivo = "html", f"{base}.html"
            # Bytes originais: a página declara iso-8859-1 e abre certa no navegador.
            (pasta / a.arquivo).write_bytes(conteudo)
            if _casca(html):
                a.status, texto = "casca", ""
            else:
                texto = texto_html(html)
                a.status = "ok"
            a.caracteres = len(texto)
        else:
            # Extensão pelo nome que o SEI manda ou, sem ele, pelo tipo; .bin só em último caso.
            extensao = Path(nome).suffix.lower() or mimetypes.guess_extension(a.mime or "") or ".bin"
            a.tipo, a.status = "outro", "ok"
            a.arquivo = f"{base}{extensao}"
            (pasta / a.arquivo).write_bytes(conteudo)
            texto = ""
        if texto:
            a.texto = f"{base}.txt"
            (pasta / a.texto).write_text(texto, encoding="utf-8")
        a.erro = None
    except Exception as e:  # um documento ruim não perde os outros
        a.status, a.erro = "erro", f"{type(e).__name__}: {e}"


def baixar_processo(cliente: ClienteSEI, numero: str, pasta: Path,
                    unidades_extra: list[str] | None = None,
                    com_digitalizacao: bool = True, limite: int | None = None,
                    somente: set[str] | None = None, selecao: str = "gaijul",
                    ao_baixar: Callable[[Arquivo, int, int], None] | None = None,
                    ao_terminar: Callable[[Arquivo, int], None] | None = None) -> list[Arquivo]:
    """Baixa os documentos selecionados na unidade atual. Os que vierem restritos
    são tentados nas `unidades_extra`, em ordem: o documento restrito só abre nas
    unidades por onde o processo passou. No fim, volta à unidade de origem.
    Com `somente`, só vão ao SEI as categorias listadas; as outras selecionadas
    ficam sem status, para uma rodada posterior. `ao_baixar(arquivo, n, total)` é chamado
    antes de cada documento ir ao SEI, para quem acompanha ver qual está indo;
    `ao_terminar(arquivo, bytes)` é chamado depois, com o tamanho do que foi gravado."""
    arv = cliente.abrir_processo(numero)
    if arv is None:
        raise LookupError("processo não encontrado na pesquisa")
    pasta.mkdir(parents=True, exist_ok=True)
    arquivos = selecionar(arv, com_digitalizacao, selecao)
    origem = cliente.unidade_atual
    # Rebaixa (fase 2): o que já veio com texto na rodada anterior não volta ao SEI.
    anterior = pasta / "indice.json"
    if anterior.exists():
        feitos = {d["id_documento"]: d for d in json.loads(anterior.read_text(encoding="utf-8"))["documentos"]
                  if d.get("status") in ("ok", "ok_ocr", "sem_texto", "ocr_vazio") and d.get("arquivo")
                  and (pasta / d["arquivo"]).exists()}
        for a in arquivos:
            d = feitos.get(a.id_documento)
            if a.selecionado and d:
                for campo in ("status", "tipo", "mime", "arquivo", "texto", "paginas", "caracteres", "unidade"):
                    if hasattr(a, campo) and campo in d:
                        setattr(a, campo, d[campo])

    def tentar(nos: dict, unidade: str) -> None:
        a_baixar = [a for a in arquivos if a.selecionado and a.status in (None, "restrito")
                    and not (somente and a.categoria not in somente)
                    and (no := nos.get(a.id_documento)) is not None and no.acessivel and no.src]
        n = 0
        for a in arquivos:
            if not a.selecionado or a.status not in (None, "restrito"):
                continue
            if somente and a.categoria not in somente:
                continue
            no = nos.get(a.id_documento)
            if no is None or not no.acessivel:
                a.status = "restrito"
                continue
            if not no.src:
                a.status, a.erro = "erro", "documento sem link de conteúdo"
                continue
            a.unidade = unidade
            if ao_baixar:
                n += 1
                ao_baixar(a, n, len(a_baixar))
            _baixar(cliente, a, no.src, pasta, limite)
            if ao_terminar:
                gravado = pasta / a.arquivo if a.arquivo else None
                ao_terminar(a, gravado.stat().st_size if gravado is not None and gravado.exists() else 0)

    tentar({d.id: d for d in arv.documentos}, origem)
    try:
        for unidade in unidades_extra or []:
            if not any(a.status == "restrito" for a in arquivos):
                break
            cliente.trocar_unidade(unidade)
            outra = cliente.abrir_processo(numero)
            if outra is not None:
                tentar({d.id: d for d in outra.documentos}, unidade)
    finally:
        if cliente.unidade_atual != origem:
            cliente.trocar_unidade(origem)

    indice = {"processo": numero, "protocolo_sei": arv.raiz.titulo,
              "documentos": [asdict(a) for a in arquivos]}
    (pasta / "indice.json").write_text(json.dumps(indice, ensure_ascii=False, indent=2),
                                       encoding="utf-8")
    return arquivos
