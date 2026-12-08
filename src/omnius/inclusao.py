"""Inclusão de documentos internos no SEI: um documento por processo e tipo.

Diferente do resto do Omnius, que só lê, este módulo escreve no SEI. Por isso:

- a conferência (`cadastro`) vai por HTTP até o formulário Gerar Documento e para ali,
  sem salvar nada;
- a gravação (`incluir`) usa o navegador (Playwright com o Edge), porque o editor do SEI
  abre em popup e só funciona dentro do conjunto de quadros da tela do processo;
- antes do primeiro Salvar a tentativa fica reservada no banco (tabela `inclusao`): se o
  resultado for incerto, a mesma combinação processo + tipo não é tentada de novo, para
  não criar documento repetido. Quem supervisiona confere a árvore e decide.

O guia da operação está em docs/inclusao-decisoes-sei.md. A gravação ainda é
experimental: o editor do modelo de Decisão de 1ª instância traz uma tabela já
preenchida, e o preenchimento validado no piloto está em
scripts/referencia/preencher-decisao-1a-instancia.cjs.
"""
from __future__ import annotations

import re
import time
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import parse_qs, urljoin, urlsplit

from selectolax.lexbor import LexborHTMLParser as HTMLParser

from . import arvore
from .estado import Banco
from .sei import ClienteSEI, ErroSEI, _campos, formatar_processo

ACESSOS = {"publico": "#optPublico", "restrito": "#optRestrito", "sigiloso": "#optSigiloso"}
DECISAO_1A_INSTANCIA = "Decisão de Julgamento - 1ª Instância"
# Marcador que a minuta pode usar para receber o número que o SEI deu à decisão.
MARCA_NUMERO = "{{NUMERO_DECISAO}}"
# Depois do Salvar, quantas vezes e de quanto em quanto tempo reler a árvore e o documento.
CONFERENCIAS = 6
ESPERA_CONFERENCIA = 2.0


@dataclass
class Cadastro:
    """O que a conferência achou: a árvore antes da inclusão e o caminho até o cadastro."""
    arvore: arvore.Arvore
    url: str        # link de Incluir Documento do processo, como o SEI o devolveu
    serie: str      # id do tipo de documento no SEI
    nome: str       # nome do tipo como aparece na lista do SEI


def chave(texto: str) -> str:
    """Forma comparável de um nome de tipo: sem acento, caixa ou pontuação, e com
    1ª/1º reduzidos a 1 (a lista do ICMBio escreve "1º Instancia")."""
    texto = unicodedata.normalize("NFKD", texto.casefold())
    texto = "".join(c for c in texto if not unicodedata.combining(c))
    return " ".join(re.findall(r"[a-z0-9]+", texto.replace("1a ", "1 ").replace("1o ", "1 ")))


def ler_lote(numeros: list[str], lista: Path | None, minutas: Path | None) -> dict[str, str]:
    """Processos pedidos (com máscara) -> texto da minuta (vazio sem --minutas).
    A minuta de cada processo é o TXT com os 17 dígitos do número na pasta."""
    entradas = list(numeros)
    if lista:
        entradas.extend(lista.read_text(encoding="utf-8-sig").splitlines())
    lote: dict[str, str] = {}
    for entrada in entradas:
        entrada = entrada.strip()
        if not entrada:
            continue
        if not re.fullmatch(r"[0-9]{17}|[0-9]{5}\.[0-9]{6}/[0-9]{4}-[0-9]{2}", entrada):
            raise ErroSEI(f"número de processo inválido na lista: {entrada}")
        numero = formatar_processo(entrada)
        if numero in lote:
            raise ErroSEI(f"processo repetido na lista: {numero}")
        texto = ""
        if minutas:
            arquivo = minutas / (re.sub(r"\D", "", numero) + ".txt")
            texto = arquivo.read_text(encoding="utf-8-sig").strip()
            if not texto:
                raise ErroSEI(f"minuta vazia para {numero}")
        lote[numero] = texto
    if not lote:
        raise ErroSEI("informe --processo ou --lista com pelo menos um número")
    return lote


def _endereco(cliente: ClienteSEI, href: str, acao: str) -> str:
    """URL absoluta de um link devolvido pelo SEI, recusada se sair do host do SEI ou
    se a ação não for a esperada (o formulário poderia mandar para outro lugar)."""
    url = urljoin(cliente.base, arvore.link(href))
    alvo = urlsplit(url)
    if (alvo.scheme, alvo.netloc) != ("https", urlsplit(cliente.base).netloc) or (
        parse_qs(alvo.query).get("acao") != [acao]
    ):
        raise ErroSEI(f"o SEI apresentou uma ação diferente da esperada ({acao})")
    return url


def cadastro(cliente: ClienteSEI, numero: str, tipo: str) -> Cadastro:
    """Abre o processo, escolhe o tipo na lista completa e confere o formulário Gerar
    Documento. Não salva nada: só GETs e os POSTs que trocam a lista de tipos."""
    if cliente.unidade_atual != cliente.cfg.sei_unidade:
        raise ErroSEI(f"a sessão está na caixa {cliente.unidade_atual}, não em {cliente.cfg.sei_unidade}")
    arv = cliente.abrir_processo(numero)
    if not arv or arv.raiz.titulo != numero:
        raise ErroSEI(f"o SEI não abriu o processo {numero}")
    hrefs = re.findall(r"""controlador\.php\?acao=documento_escolher_tipo&[^"'<>\s]+""", arv.paginas[0])
    links = {_endereco(cliente, h, "documento_escolher_tipo") for h in hrefs}
    links = {u for u in links if parse_qs(urlsplit(u).query).get("id_procedimento") == [arv.raiz.id]}
    if len(links) != 1:
        raise ErroSEI("o processo não apresentou um único botão Incluir Documento")
    url = links.pop()

    _, pagina = cliente._pedir(url)
    form = HTMLParser(pagina).css_first("#frmDocumentoEscolherTipo")
    if form is None:
        raise ErroSEI("a tela de escolha do tipo não veio")
    campos = _campos(form)
    campos.update(hdnFiltroSerie="T", hdnIdSerie="")   # "Exibir todos os tipos"
    _, pagina = cliente._pedir(_endereco(cliente, form.attributes["action"], "documento_escolher_tipo"), campos)
    form = HTMLParser(pagina).css_first("#frmDocumentoEscolherTipo")
    if form is None:
        raise ErroSEI("a lista completa de tipos não veio")
    tipos = [a for a in form.css("a[onclick]") if chave(a.text(strip=True)) == chave(tipo)]
    if len(tipos) != 1:
        raise ErroSEI(f"tipo ausente ou ambíguo no SEI: {tipo}")
    item = tipos[0]
    m = re.fullmatch(r"escolher\((\d+)\);?", item.attributes["onclick"] or "")
    if not m:
        raise ErroSEI("o tipo escolhido não é um documento interno reconhecido")
    serie = m[1]

    campos = _campos(form)
    campos["hdnIdSerie"] = serie
    _, pagina = cliente._pedir(_endereco(cliente, form.attributes["action"], "documento_escolher_tipo"), campos)
    form = HTMLParser(pagina).css_first("#frmDocumentoCadastro")
    if form is None:
        raise ErroSEI("o formulário Gerar Documento não veio")
    campos = _campos(form)
    if campos.get("hdnIdProcedimento") != arv.raiz.id or campos.get("hdnIdSerie") != serie:
        raise ErroSEI("o formulário veio de outro processo ou tipo")
    _endereco(cliente, form.attributes["action"], "documento_gerar")
    return Cadastro(arv, url, serie, item.text(strip=True))


def numero_decisao(conteudo: str) -> str:
    """Número da decisão (ex.: 12/2026) no título que o modelo do SEI gera."""
    padrao = (r"decisão\s+de\s+julgamento\s*[-–]?\s*1[ªº°]?\s+inst[âa]ncia\s+"
              r"n[º°o.]?\s*(\d+\s*/\s*\d{4})\b")
    achado = re.search(padrao, conteudo, re.I)
    if not achado:
        raise ErroSEI("confira o título do documento criado: numeração da decisão ausente")
    return re.sub(r"\s+", "", achado[1])


def _texto(cliente: ClienteSEI, src: str) -> str:
    """Texto corrido do documento, como o SEI o mostra na árvore."""
    resposta = cliente.baixar(src)
    return " ".join(HTMLParser(resposta.content.decode("latin1")).text(separator=" ").split())


def incluir(cliente: ClienteSEI, banco: Banco, alvo: Cadastro, numero: str, texto: str,
            acesso: str | None, hipotese: str | None) -> str:
    """Cria o documento pelo navegador, escreve a minuta no editor e confere o que ficou
    gravado. Devolve o título do documento na árvore (com o número SEI)."""
    from playwright.sync_api import sync_playwright

    def mesmo_tipo(no: arvore.No) -> bool:
        titulo = re.sub(r"\s*(?:\d+(?:/\d{4})?\s*)?\(\d+\)\s*$", "", no.titulo)
        return no.tipo == "DOCUMENTO" and chave(titulo) == chave(alvo.nome)

    if any(mesmo_tipo(no) for no in alvo.arvore.documentos):
        raise ErroSEI("já existe um documento desse tipo no processo")
    digitos = re.sub(r"\D", "", numero)

    with sync_playwright() as pw:
        navegador = pw.chromium.launch(channel="msedge", headless=False)
        ctx = navegador.new_context()
        # O navegador entra com a sessão que o cliente HTTP já abriu: sem novo login.
        host = urlsplit(alvo.url).hostname
        ctx.add_cookies([dict(name=c.name, value=c.value, domain=c.domain, path=c.path, secure=c.secure)
                         for c in cliente.http.cookies.jar if c.domain.lstrip(".") == host])
        page = ctx.new_page()
        page.goto(urljoin(cliente.base, cliente.link_controle))
        pesquisa = page.locator('#frmProtocoloPesquisaRapida input[name="txtPesquisaRapida"]')
        pesquisa.fill(numero)
        pesquisa.press("Enter")
        page.frame_locator("#ifrArvore").locator("#frmArvore").wait_for(state="attached")
        quadro = page.locator("#ifrArvore").element_handle().content_frame()
        raiz = next((n for n in arvore.ler_nos(quadro.content()) if n.tipo == "PROCESSO" and n.pai is None), None)
        if raiz is None or raiz.id != alvo.arvore.raiz.id or raiz.titulo != numero:
            raise ErroSEI("o navegador abriu outro processo")
        # Preserva o conjunto de quadros que o SEI usa para abrir o editor em popup.
        painel = page.locator("#ifrConteudoVisualizacao").element_handle().content_frame()
        painel.goto(alvo.url)
        expandir = painel.get_by_title("Exibir todos os tipos", exact=True)
        if expandir.count():
            expandir.click()
        painel.locator("#frmDocumentoEscolherTipo").get_by_text(alvo.nome, exact=True).click()
        form = painel.locator("#frmDocumentoCadastro")
        form.wait_for(state="attached")
        if (form.locator("#hdnIdSerie").input_value() != alvo.serie
                or form.locator("#hdnIdProcedimento").input_value() != alvo.arvore.raiz.id):
            raise ErroSEI("processo ou tipo mudou no navegador")
        if form.locator("#selUnidadesReabertura").is_visible():
            raise ErroSEI("o processo precisa ser reaberto; confira a caixa antes da inclusão")
        if acesso:
            form.locator(ACESSOS[acesso]).check()
        if not form.locator('input[name="rdoNivelAcesso"]:checked').count():
            raise ErroSEI("o SEI exige o nível de acesso: informe --acesso")
        hipoteses = form.locator("#selHipoteseLegal")
        if hipoteses.is_visible() and hipotese:
            hipoteses.select_option(label=hipotese)
        if hipoteses.is_visible() and hipoteses.input_value() in ("", "0", "null"):
            raise ErroSEI("informe --hipotese com o nome que o SEI mostra")

        if not banco.reservar_inclusao(digitos, alvo.serie, cliente.unidade_atual):
            raise ErroSEI("já houve tentativa para este processo e tipo; confira a árvore antes de repetir")
        form.locator("#btnSalvar").first.click()

        # O SEI pode demorar a mostrar o documento: relê a árvore algumas vezes, sem
        # nunca repetir o Salvar.
        anteriores = {n.id for n in alvo.arvore.documentos}
        novos: list[arvore.No] = []
        for _ in range(CONFERENCIAS):
            time.sleep(ESPERA_CONFERENCIA)
            atual = cliente.abrir_processo(numero)
            novos = [n for n in atual.documentos if n.id not in anteriores and mesmo_tipo(n)] if atual else []
            if novos:
                break
        if len(novos) != 1:
            raise ErroSEI("gravação enviada, mas o documento não apareceu uma única vez; confira a árvore")
        doc = novos[0]
        if not doc.src:
            raise ErroSEI(f"documento {doc.titulo} criado sem visualização para conferência")

        numeracao = None
        if chave(alvo.nome) == chave(DECISAO_1A_INSTANCIA):
            numeracao = numero_decisao(_texto(cliente, doc.src))
            texto = texto.replace(MARCA_NUMERO, numeracao)

        prazo = time.monotonic() + 12
        while time.monotonic() < prazo:
            editores = [p for p in ctx.pages if not p.is_closed()
                        and parse_qs(urlsplit(p.url).query).get("id_documento") == [doc.id]]
            areas = [f.locator('[contenteditable="true"]:visible') for p in editores for f in p.frames]
            vazias = [el for area in areas for el in area.all() if not el.inner_text().strip()]
            if len(vazias) == 1:
                break
            page.wait_for_timeout(250)
        else:
            raise ErroSEI(f"documento {doc.titulo} criado, mas o editor não mostrou um único campo vazio")
        vazias[0].fill(texto)
        vazias[0].page.get_by_title("Salvar", exact=True).first.click()

        esperado = " ".join(texto.split())
        for _ in range(CONFERENCIAS):
            corpo = _texto(cliente, doc.src)
            if esperado in corpo and (numeracao is None or numero_decisao(corpo) == numeracao):
                break
            time.sleep(ESPERA_CONFERENCIA)
        else:
            raise ErroSEI(f"documento {doc.titulo} criado; o conteúdo gravado precisa ser conferido no SEI")
        banco.concluir_inclusao(digitos, alvo.serie, doc.titulo)
        return doc.titulo
