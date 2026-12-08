"""Inclusão de documentos internos no SEI: um documento por processo e tipo.

Diferente do resto do Omnius, que só lê, este módulo escreve no SEI. Por isso:

- a conferência (`cadastro`) vai por HTTP até o formulário Gerar Documento e para ali,
  sem salvar nada;
- a gravação (`incluir`) usa o navegador (Playwright com o Edge), porque o editor do SEI
  abre em popup e só funciona dentro do conjunto de quadros da tela do processo;
- antes do primeiro Salvar a tentativa fica reservada no banco (tabela `inclusao`): se o
  resultado for incerto, a mesma combinação processo + tipo não é tentada de novo, para
  não criar documento repetido. Quem supervisiona confere a árvore e decide.

A minuta (minuta.py) preenche a tabela de identificação do modelo e o corpo, com a
formatação do piloto (scripts/referencia/preencher-decisao-1a-instancia.cjs). O guia da
operação está em docs/inclusao-decisoes-sei.md.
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
from .minuta import ABRE_ITALICO, ABRE_NEGRITO, Minuta, conferir, modelo_vazio
from .sei import ClienteSEI, ErroSEI, _campos, formatar_processo

ACESSOS = {"publico": "#optPublico", "restrito": "#optRestrito", "sigiloso": "#optSigiloso"}
DECISAO_1A_INSTANCIA = "Decisão de Julgamento - 1ª Instância"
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
    """HTML do documento, como o SEI o mostra na árvore."""
    return cliente.baixar(src).content.decode("latin1")


# -- Editor --------------------------------------------------------------------------
# Os passos abaixo seguem o preenchimento validado no piloto
# (scripts/referencia/preencher-decisao-1a-instancia.cjs).

CORPO = '[aria-label="Corpo do Documento"][contenteditable=true]'
ESPERA_EDITOR_MS = 65_000

_SELECIONAR_CELULA = """el => {
    const r = document.createRange(); r.selectNodeContents(el.querySelector('p') || el);
    const s = getSelection(); s.removeAllRanges(); s.addRange(r);
}"""
def _escrever(pagina, linhas: list[str], minuta: Minuta | None = None) -> None:
    """Digita as linhas (Shift+Enter entre elas). Com a minuta, liga o negrito nas
    menções aos termos enquanto digita."""
    for i, linha in enumerate(linhas):
        if i:
            pagina.keyboard.press("Shift+Enter")
        for texto, negrito in (minuta.pedacos(linha) if minuta else [(linha, False)]):
            if negrito:
                pagina.keyboard.press("Control+b")
            pagina.keyboard.insert_text(texto)
            if negrito:
                pagina.keyboard.press("Control+b")


def preencher(pagina, minuta: Minuta) -> None:
    """Preenche a tabela e o corpo do modelo no editor aberto em `pagina` e confere a
    formatação antes de salvar. Não salva."""
    corpo = pagina.locator(CORPO)
    corpo.wait_for(timeout=ESPERA_EDITOR_MS)
    if minuta.processo not in corpo.inner_text():
        raise ErroSEI("o corpo do documento aberto no editor é de outro processo")

    tabela = corpo.locator("table")
    for linha in minuta.linhas:
        tr = next((achadas for texto in linha.procura
                   if (achadas := tabela.locator("tr").filter(has_text=texto)).count() == 1), None)
        if tr is None:
            raise ErroSEI(f"o modelo não tem a linha {linha.procura[0]} na tabela")
        celulas = tr.locator("td, th")
        if celulas.count() != 2:
            raise ErroSEI(f"linha {linha.procura[0]} da tabela fora do formato rótulo | valor")
        for celula, texto in ((celulas.nth(1), linha.valor), (celulas.nth(0), linha.rotulo)):
            celula.click()
            celula.evaluate(_SELECIONAR_CELULA)
            _escrever(pagina, texto)

    ultimo = corpo.locator(":scope > p").last
    if ultimo.inner_text().strip():
        raise ErroSEI("o modelo não tem o parágrafo vazio depois da tabela")
    ultimo.click()
    pagina.keyboard.press("End")
    for i, paragrafo in enumerate(minuta.paragrafos):
        if i:
            pagina.keyboard.press("Enter")
        atalho = ("Control+i" if paragrafo[0].startswith(ABRE_ITALICO)
                  else "Control+b" if paragrafo[0].startswith(ABRE_NEGRITO) else None)
        if atalho:
            pagina.keyboard.press(atalho)
        # A assinatura já vai toda em negrito: sem ligar e desligar por dentro.
        _escrever(pagina, paragrafo, None if atalho == "Control+b" else minuta)
        if atalho:
            pagina.keyboard.press(atalho)

    for texto in minuta.italicos:
        if not corpo.locator("em, i").filter(has_text=texto[:40]).count():
            raise ErroSEI(f"o itálico não pegou: {texto[:60]}")
    for texto in minuta.negritos:
        if not corpo.locator("strong, b").filter(has_text=texto).count():
            raise ErroSEI(f"o negrito não pegou: {texto[:60]}")


def incluir(cliente: ClienteSEI, banco: Banco, alvo: Cadastro, minuta: Minuta,
            acesso: str | None, hipotese: str | None, retomar: bool = False) -> str:
    """Cria o documento pelo navegador, preenche o modelo com a minuta e confere o que
    ficou gravado. Devolve o título do documento na árvore (com o número SEI).

    Com `retomar`, não cria: abre Editar Conteúdo no documento que uma tentativa anterior
    criou e deixou com o modelo vazio (sem consumir outro número de decisão)."""
    from playwright.sync_api import sync_playwright

    numero = minuta.processo
    digitos = re.sub(r"\D", "", numero)

    def mesmo_tipo(no: arvore.No) -> bool:
        titulo = re.sub(r"\s*(?:\d+(?:/\d{4})?\s*)?\(\d+\)\s*$", "", no.titulo)
        return no.tipo == "DOCUMENTO" and chave(titulo) == chave(alvo.nome)

    existentes = [no for no in alvo.arvore.documentos if mesmo_tipo(no)]
    if retomar:
        if len(existentes) != 1 or not existentes[0].src:
            raise ErroSEI(f"--retomar pede um único documento desse tipo no processo; há {len(existentes)}")
        if banco.estado_inclusao(digitos, alvo.serie) != "em_conferencia":
            raise ErroSEI("--retomar só vale para uma tentativa do Omnius que ficou em conferência")
        if not modelo_vazio(_texto(cliente, existentes[0].src)):
            raise ErroSEI(f"{existentes[0].titulo} já tem conteúdo: confira no SEI, o Omnius não sobrescreve")
        protocolo = re.search(r"\((\d+)\)\s*$", existentes[0].titulo)
        if not protocolo:
            raise ErroSEI(f"sem número SEI no título {existentes[0].titulo}")
    elif existentes:
        raise ErroSEI("já existe um documento desse tipo no processo (se o Omnius o criou e ele ficou "
                      "com o modelo vazio, use --retomar)")

    with sync_playwright() as pw:
        navegador = pw.chromium.launch(channel="msedge", headless=False)
        try:
            ctx = navegador.new_context()
            # O navegador entra com a sessão que o cliente HTTP já abriu: sem novo login.
            host = urlsplit(alvo.url).hostname
            ctx.add_cookies([dict(name=c.name, value=c.value, domain=c.domain, path=c.path, secure=c.secure)
                             for c in cliente.http.cookies.jar if c.domain.lstrip(".") == host])
            page = ctx.new_page()
            page.set_default_timeout(60_000)
            page.goto(urljoin(cliente.base, cliente.link_controle), wait_until="domcontentloaded")
            pesquisa = page.locator('input[name="txtPesquisaRapida"]')
            pesquisa.fill(numero)
            pesquisa.press("Enter")
            page.frame_locator("#ifrArvore").locator("#frmArvore").wait_for(state="attached")
            quadro = page.frame(name="ifrArvore")
            raiz = next((n for n in arvore.ler_nos(quadro.content()) if n.tipo == "PROCESSO" and n.pai is None), None)
            if raiz is None or raiz.id != alvo.arvore.raiz.id or raiz.titulo != numero:
                raise ErroSEI("o navegador abriu outro processo")
            if retomar:
                editor = _abrir_editor_existente(page, ctx, quadro, protocolo[1])
            else:
                editor = _criar(page, ctx, banco, alvo, digitos, cliente.unidade_atual, acesso, hipotese)
            editor.set_default_timeout(60_000)
            preencher(editor, minuta)
            editor.get_by_role("button", name="Salvar", exact=True).click()
            editor.wait_for_timeout(2500)
        finally:
            navegador.close()

    # Conferência pelo HTTP: o documento novo, uma única vez, com tudo o que a minuta pede.
    anteriores = {n.id for n in alvo.arvore.documentos} - {n.id for n in existentes if retomar}
    novos: list[arvore.No] = []
    for _ in range(CONFERENCIAS):
        atual = cliente.abrir_processo(numero)
        novos = [n for n in atual.documentos if n.id not in anteriores and mesmo_tipo(n)] if atual else []
        if novos:
            break
        time.sleep(ESPERA_CONFERENCIA)
    if len(novos) != 1 or not novos[0].src:
        raise ErroSEI("gravação enviada, mas o documento não apareceu uma única vez; confira a árvore")
    doc = novos[0]
    falhas: list[str] = []
    for _ in range(CONFERENCIAS):
        html = _texto(cliente, doc.src)
        falhas = conferir(html, minuta)
        if chave(alvo.nome) == chave(DECISAO_1A_INSTANCIA):
            try:
                numero_decisao(" ".join(HTMLParser(html).text(separator=" ").split()))
            except ErroSEI as e:
                falhas.append(str(e))
        if not falhas:
            break
        time.sleep(ESPERA_CONFERENCIA)
    if falhas:
        raise ErroSEI(f"documento {doc.titulo} criado, mas não confere: {'; '.join(falhas[:5])}")
    banco.concluir_inclusao(digitos, alvo.serie, doc.titulo)
    return doc.titulo


def _esperar_quadro(page, localizar, tentativas: int = 40):
    """O quadro da tela do processo em que `localizar(quadro)` aparece."""
    for _ in range(tentativas):
        for quadro in page.frames:
            try:
                if localizar(quadro).count() and localizar(quadro).first.is_visible():
                    return quadro
            except Exception:   # quadro que navegou no meio da busca
                continue
        page.wait_for_timeout(250)
    raise ErroSEI("a tela do processo não mostrou o que se esperava (Incluir Documento ou tipos)")


def _criar(page, ctx, banco: Banco, alvo: Cadastro, digitos: str, unidade: str | None,
           acesso: str | None, hipotese: str | None):
    """Incluir Documento pela barra do processo, como uma pessoa faria (o editor só abre em
    popup a partir desse conjunto de quadros). Salva o cadastro uma vez e devolve o editor."""
    painel = _esperar_quadro(page, lambda f: f.get_by_title("Incluir Documento", exact=True).first)
    painel.get_by_title("Incluir Documento", exact=True).first.click()
    painel = _esperar_quadro(page, lambda f: f.locator("#frmDocumentoEscolherTipo"))
    painel.locator("#hdnFiltroSerie").wait_for(state="attached")
    with painel.expect_navigation(wait_until="domcontentloaded"):
        painel.evaluate("() => exibirSeries('T')")
    item = painel.get_by_text(alvo.nome, exact=True)
    item.wait_for(state="attached")
    if f"escolher({alvo.serie})" not in (item.get_attribute("onclick") or ""):
        raise ErroSEI("o tipo na tela não é o conferido")
    with painel.expect_navigation(wait_until="domcontentloaded"):
        item.evaluate("el => el.click()")
    form = painel.locator("#frmDocumentoCadastro")
    form.wait_for(state="attached")
    if (form.locator("#hdnIdSerie").input_value() != alvo.serie
            or form.locator("#hdnIdProcedimento").input_value() != alvo.arvore.raiz.id):
        raise ErroSEI("processo ou tipo mudou no navegador")
    if form.locator("#selUnidadesReabertura").is_visible():
        raise ErroSEI("o processo precisa ser reaberto; confira a caixa antes da inclusão")
    if acesso:
        opcao = ACESSOS[acesso]
        painel.locator(f"label[for={opcao[1:]}]:visible").first.click()
        if not form.locator(opcao).is_checked():
            raise ErroSEI(f"o nível de acesso {acesso} não ficou marcado")
    if not form.locator('input[name="rdoNivelAcesso"]:checked').count():
        raise ErroSEI("o SEI exige o nível de acesso: informe --acesso")
    hipoteses = form.locator("#selHipoteseLegal")
    if hipoteses.is_visible() and hipotese:
        hipoteses.select_option(label=hipotese)
    if hipoteses.is_visible() and hipoteses.input_value() in ("", "0", "null"):
        raise ErroSEI("informe --hipotese com o nome que o SEI mostra")

    if not banco.reservar_inclusao(digitos, alvo.serie, unidade):
        raise ErroSEI("já houve tentativa para este processo e tipo; confira a árvore antes de repetir")
    with ctx.expect_page(timeout=ESPERA_EDITOR_MS) as popup:
        form.locator("#btnSalvar:visible").first.click()
    return popup.value


EDITAR_CONTEUDO = '[title*="Editar Conteúdo" i], [alt*="Editar Conteúdo" i]'


def _abrir_editor_existente(page, ctx, arvore_quadro, protocolo: str):
    """Abre o documento na árvore pelo número SEI e clica em Editar Conteúdo."""
    arvore_quadro.locator("a").filter(has_text=protocolo).first.click()
    painel = _esperar_quadro(page, lambda f: f.locator(EDITAR_CONTEUDO).first, tentativas=60)
    with ctx.expect_page(timeout=ESPERA_EDITOR_MS) as popup:
        painel.locator(EDITAR_CONTEUDO).first.click()
    return popup.value
