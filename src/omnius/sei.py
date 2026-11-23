"""Cliente HTTP do SEI: login, unidade, controle de processos, pesquisa rápida e árvore.

O mapa das telas está em docs/reconhecimento-sei.md. Todo link do SEI leva um
infra_hash calculado pelo servidor, então o cliente só segue links que as
páginas devolveram, sem montar URL.
"""
from __future__ import annotations

import re
import ssl
import threading
import time
from collections.abc import Iterator
from urllib.parse import parse_qs, urlencode, urljoin, urlsplit

import httpx
from selectolax.lexbor import LexborHTMLParser as HTMLParser, LexborNode as Node

from . import arvore, caixa, historico
from .config import Config

LOGIN = "/sip/login.php?sigla_orgao_sistema=ICMBio&sigla_sistema=SEI&infra_url=L3NlaS8="
CODIFICACAO = "iso-8859-1"
AGENTE = "Omnius/0.1 (coleta autorizada pela TI do ICMBio)"
TENTATIVAS = 4
# Logins: um de cada vez, com um intervalo entre eles, e nova tentativa quando o SEI recusa.
# Com várias sessões entrando no mesmo instante o SEI devolve a tela de login com o aviso
# "O seu navegador precisa ser atualizado..." (visto em 23/11/2026 com 8 e com 16 sessões).
INTERVALO_LOGIN = 1.0
TENTATIVAS_LOGIN = 4
ESPERA_LOGIN = 5.0


class ErroSEI(Exception):
    pass


class SessaoExpirada(ErroSEI):
    pass


class AcaoRecusada(ErroSEI):
    """A sessão está restrita (ver `ClienteSEI.restringir`) e o pedido saía do permitido."""


def formatar_processo(numero: str) -> str:
    """Só dígitos -> máscara do SEI. 17 dígitos: 99999.999999/9999-99."""
    d = re.sub(r"\D", "", numero)
    if len(d) == 17:
        return f"{d[:5]}.{d[5:11]}/{d[11:15]}-{d[15:]}"
    return d


def _campos(form: Node) -> dict[str, str]:
    """Campos que o navegador enviaria ao submeter o formulário."""
    campos: dict[str, str] = {}
    for el in form.css("input, select, textarea"):
        nome = el.attributes.get("name")
        if not nome:
            continue
        tipo = (el.attributes.get("type") or "").lower()
        if el.tag == "select":
            opcao = el.css_first("option[selected]") or el.css_first("option")
            campos[nome] = (opcao.attributes.get("value") or "") if opcao else ""
        elif tipo in ("radio", "checkbox"):
            if "checked" in el.attributes:
                campos[nome] = el.attributes.get("value") or "on"
        elif tipo not in ("submit", "button", "image"):
            campos[nome] = el.attributes.get("value") or ""
    return campos


def _na_tela_de_login(resposta: httpx.Response, texto: str) -> bool:
    return "/sip/login.php" in str(resposta.url) or 'id="frmLogin"' in texto


def _mensagem(texto: str) -> str:
    arv = HTMLParser(texto)
    for seletor in ("#divInfraMsg0", ".alert", ".infraMensagem", "#lblMensagem"):
        el = arv.css_first(seletor)
        if el and el.text(strip=True):
            return el.text(strip=True)
    return "sem mensagem na tela; confira usuário e senha"


def _contexto_tls() -> ssl.SSLContext:
    """O host do SEI (icmbio.sei.gov.br) só aceita TLS 1.2 com troca de chave RSA,
    que o Python deixa fora das cifras padrão; sem elas o handshake falha."""
    ctx = ssl.create_default_context()
    ctx.set_ciphers(ssl._DEFAULT_CIPHERS + ":AES256-GCM-SHA384:AES128-GCM-SHA256")
    return ctx


class LoginRecusado(ErroSEI):
    pass


class ClienteSEI:
    _trava_login = threading.Lock()
    _ultimo_login = 0.0

    def __init__(self, cfg: Config, pausa: float | None = None):
        self.cfg = cfg
        self.pausa = cfg.pausa if pausa is None else pausa
        self.base = cfg.sei_url + "/sei/"
        self.http = httpx.Client(
            follow_redirects=True,
            verify=_contexto_tls(),
            timeout=httpx.Timeout(60, connect=15),
            headers={"User-Agent": AGENTE},
        )
        self.acao_pesquisa: str | None = None
        self.link_unidade: str | None = None
        self.link_controle: str | None = None
        self.unidade_atual: str | None = None
        self.acoes_permitidas: set[str] | None = None
        self.requisicoes = 0

    def fechar(self) -> None:
        self.http.close()

    # -- HTTP ------------------------------------------------------------------

    def _pedir(self, url: str, dados: dict[str, str] | None = None, *,
               verificar_sessao: bool = True) -> tuple[httpx.Response, str]:
        """GET (ou POST, com `dados`) com pausa e novas tentativas em falha de rede ou 5xx."""
        url = urljoin(self.base, url)
        self._conferir(url)
        for tentativa in range(TENTATIVAS):
            if self.pausa:
                time.sleep(self.pausa)
            try:
                if dados is None:
                    r = self.http.get(url)
                else:
                    corpo = urlencode(dados, encoding=CODIFICACAO)
                    r = self.http.post(url, content=corpo, headers={
                        "Content-Type": "application/x-www-form-urlencoded"})
                self.requisicoes += 1
                if r.status_code < 500:
                    break
                erro: Exception = ErroSEI(f"HTTP {r.status_code}")
            except httpx.TransportError as e:
                erro = e
            if tentativa == TENTATIVAS - 1:
                raise ErroSEI(f"SEI não respondeu após {TENTATIVAS} tentativas: {erro}") from erro
            time.sleep(2 * 2 ** tentativa)
        if r.status_code >= 400:
            raise ErroSEI(f"HTTP {r.status_code} em {r.url.path}")
        texto = r.content.decode(CODIFICACAO, errors="replace")
        if verificar_sessao and _na_tela_de_login(r, texto):
            raise SessaoExpirada("o SEI voltou para a tela de login")
        return r, texto

    def restringir(self, acoes: set[str]) -> None:
        """Daqui em diante a sessão só pede estas ações do SEI (o `acao=` da URL).
        Qualquer outro pedido é recusado antes de sair para a rede."""
        self.acoes_permitidas = set(acoes)

    def _conferir(self, url: str) -> None:
        if self.acoes_permitidas is None:
            return
        acao = parse_qs(urlsplit(url).query).get("acao", [""])[0]
        if acao not in self.acoes_permitidas:
            raise AcaoRecusada(f"pedido recusado: a sessão só pode {sorted(self.acoes_permitidas)}, "
                               f"e este era '{acao or urlsplit(url).path}'")

    # -- Sessão ----------------------------------------------------------------

    def login(self) -> None:
        """Entra no SEI. As sessões do mesmo programa entram uma de cada vez, espaçadas, e a
        recusa do SEI é tentada de novo com espera crescente antes de virar erro."""
        for tentativa in range(TENTATIVAS_LOGIN):
            with ClienteSEI._trava_login:
                falta = INTERVALO_LOGIN - (time.monotonic() - ClienteSEI._ultimo_login)
                if falta > 0:
                    time.sleep(falta)
                try:
                    return self._entrar()
                except LoginRecusado:
                    if tentativa == TENTATIVAS_LOGIN - 1:
                        raise
                finally:
                    ClienteSEI._ultimo_login = time.monotonic()
            time.sleep(ESPERA_LOGIN * (tentativa + 1))

    def _entrar(self) -> None:
        if not (self.cfg.sei_usuario and self.cfg.sei_senha):
            raise ErroSEI("SEI_USUARIO ou SEI_SENHA vazio no .env: preencha no 1Password "
                          "(item omnius, seção dev) e rode montar-env.ps1")
        self.http.cookies.clear()
        self.acao_pesquisa = self.link_unidade = self.link_controle = self.unidade_atual = None
        self.acoes_permitidas = None

        r, texto = self._pedir(self.cfg.sei_url + LOGIN, verificar_sessao=False)
        form = HTMLParser(texto).css_first("#frmLogin")
        if form is None:
            raise ErroSEI("a tela de login do SEI mudou: formulário frmLogin não encontrado")
        campos = _campos(form)
        campos.update(txtUsuario=self.cfg.sei_usuario, pwdSenha=self.cfg.sei_senha, hdnAcao="2")
        r, texto = self._pedir(urljoin(str(r.url), form.attributes.get("action") or ""),
                               campos, verificar_sessao=False)
        if _na_tela_de_login(r, texto):
            raise LoginRecusado(f"login recusado pelo SEI: {_mensagem(texto)}")
        self._ler_topo(texto)
        if not self.acao_pesquisa:
            raise ErroSEI("login aceito, mas a tela inicial do SEI não tem a pesquisa rápida")
        self.trocar_unidade(self.cfg.sei_unidade)

    def _ler_topo(self, texto: str) -> None:
        """Guarda os links da barra do topo: pesquisa rápida e troca de unidade."""
        pagina = HTMLParser(texto)
        form = pagina.css_first("#frmProtocoloPesquisaRapida")
        if form is not None:
            self.acao_pesquisa = form.attributes.get("action")
        controle = pagina.css_first('a[link="procedimento_controlar"]')
        if controle is not None:
            self.link_controle = controle.attributes.get("href")
        unidade = pagina.css_first("#lnkInfraUnidade")
        if unidade is not None:
            # O texto do link é a sigla; o title é a descrição (igual à sigla só às vezes).
            self.unidade_atual = (unidade.text(strip=True) or unidade.attributes.get("title") or "").strip()
            m = re.search(r"'([^']+)'", unidade.attributes.get("onclick") or "")
            if m:
                self.link_unidade = arvore.link(m[1])

    def trocar_unidade(self, sigla: str) -> None:
        if self.unidade_atual == sigla:
            return
        if not self.link_unidade:
            raise ErroSEI("link de troca de unidade não encontrado no topo do SEI")
        _, texto = self._pedir(self.link_unidade)
        pagina = HTMLParser(texto)
        id_unidade = None
        for linha in pagina.css("tr"):
            m = re.search(r"selecionarUnidade\((\d+)\)", linha.html or "")
            if m and sigla in [td.text(strip=True) for td in linha.css("td")]:
                id_unidade = m[1]
                break
        form = pagina.css_first("#frmInfraSelecaoUnidade")
        if id_unidade is None or form is None:
            raise ErroSEI(f"a unidade {sigla} não está entre as unidades do usuário")
        campos = _campos(form)
        campos["selInfraUnidades"] = id_unidade
        _, texto = self._pedir(form.attributes.get("action") or "", campos)
        self._ler_topo(texto)
        if self.unidade_atual != sigla:
            raise ErroSEI(f"a troca para {sigla} não pegou: unidade atual {self.unidade_atual}")

    # -- Caixa -----------------------------------------------------------------

    def listar_caixa(self) -> Iterator[tuple[caixa.Pagina, str]]:
        """Controle de Processos da unidade atual, página a página: gera (página lida,
        HTML bruto). Não abre processo nenhum: a sessão fica restrita a essa tela e
        recusa qualquer outro pedido até o próximo login."""
        if not self.link_controle:
            raise SessaoExpirada("sem sessão: faça o login antes")
        self.restringir({"procedimento_controlar"})
        _, texto = self._pedir(self.link_controle)
        lidos = 0
        while True:
            try:
                pagina = caixa.ler_pagina(texto)
            except caixa.TelaInesperada as e:
                raise ErroSEI(str(e)) from e
            yield pagina, texto
            proxima = pagina.numero + 1
            lidos += len(pagina.processos)
            # Com só duas páginas o SEI não desenha o seletor de página: vale o total declarado.
            if lidos >= pagina.total or not pagina.processos:
                return
            # O mesmo que o botão "próxima página": reenvia o formulário da tela com a
            # página pedida (infraAcaoPaginar).
            form = HTMLParser(texto).css_first(caixa.FORMULARIO)
            campos = _campos(form)
            campos["hdnDetalhadoPaginaAtual"] = str(proxima)
            _, texto = self._pedir(form.attributes.get("action") or "", campos)
            if caixa.ler_pagina(texto).numero != proxima:
                raise ErroSEI(f"pedi a página {proxima + 1} do controle de processos e o SEI devolveu outra")

    # -- Processo --------------------------------------------------------------

    def baixar(self, link: str) -> httpx.Response:
        """Conteúdo de um documento (o `src` do nó da árvore)."""
        resposta, _ = self._pedir(link)
        return resposta

    def baixar_ate(self, link: str, limite: int) -> tuple[str, bytes, int]:
        """Baixa o documento só se couber no limite de bytes. Devolve (content-type,
        conteúdo, tamanho); conteúdo vazio quando passou do limite (o tamanho vem do
        cabeçalho ou do que já tinha chegado)."""
        url = urljoin(self.base, link)
        self._conferir(url)
        if self.pausa:
            time.sleep(self.pausa)
        with self.http.stream("GET", url) as r:
            self.requisicoes += 1
            if r.status_code >= 400:
                raise ErroSEI(f"HTTP {r.status_code} em {r.url.path}")
            tipo = r.headers.get("content-type", "").lower()
            declarado = int(r.headers.get("content-length") or 0)
            if declarado > limite:
                return tipo, b"", declarado
            partes, total = [], 0
            for pedaco in r.iter_bytes():
                partes.append(pedaco)
                total += len(pedaco)
                if total > limite:
                    return tipo, b"", total
            conteudo = b"".join(partes)
        if "html" in tipo and 'id="frmLogin"' in conteudo[:200_000].decode(CODIFICACAO, "replace"):
            raise SessaoExpirada("o SEI voltou para a tela de login")
        return tipo, conteudo, len(conteudo)

    _LINK_HISTORICO = re.compile(r"controlador\.php\?acao=procedimento_consultar_historico[^\"'<> ]+")

    def historico_completo(self, link: str) -> list[str]:
        """Páginas (HTML) do histórico completo, a partir do link "Consultar Andamento" que a
        árvore do processo traz. A tela abre no resumido; o completo vem reenviando o formulário."""
        _, texto = self._pedir(link)
        paginas: list[str] = []
        numero = lidos = 0
        while True:
            form = HTMLParser(texto).css_first(historico.FORMULARIO)
            if form is None:
                raise ErroSEI("a tela de histórico não veio (sem frmProcedimentoHistorico)")
            campos = _campos(form)
            campos["hdnTipoHistorico"] = "P"
            campos["hdnInfraPaginaAtual"] = str(numero)
            _, texto = self._pedir((form.attributes.get("action") or "").replace("&amp;", "&"), campos)
            try:
                lida = historico.ler_pagina(texto)
            except historico.TelaInesperada as e:
                raise ErroSEI(str(e)) from e
            if lida.tipo != "P" or lida.numero != numero:
                raise ErroSEI(f"pedi a página {numero + 1} do histórico completo e o SEI devolveu outra")
            paginas.append(texto)
            numero += 1
            lidos += len(lida.andamentos)
            # Com só duas páginas o SEI não desenha o seletor de página (só o botão "próxima"),
            # então quem diz se acabou é o total declarado na legenda.
            if lidos >= lida.total or not lida.andamentos:
                return paginas

    def historico_do_processo(self, numero: str) -> list[str] | None:
        """Histórico completo do processo, ou None se a pesquisa não o encontrou."""
        if not self.acao_pesquisa:
            raise SessaoExpirada("sem sessão: faça o login antes")
        _, texto = self._pedir(self.acao_pesquisa, {"txtPesquisaRapida": formatar_processo(numero)})
        quadro = HTMLParser(texto).css_first("#ifrArvore")
        if quadro is None or not quadro.attributes.get("src"):
            return None
        _, principal = self._pedir(quadro.attributes["src"])
        # Como em abrir_processo: a pesquisa às vezes abre OUTRO processo que cita o número.
        # Só o nó do processo interessa aqui, e ele vem na página principal (as pastas, não).
        raiz = next((n for n in arvore.ler_nos(principal) if n.tipo == "PROCESSO" and n.pai is None), None)
        if raiz is None or re.sub(r"\D", "", raiz.titulo or "") != re.sub(r"\D", "", numero):
            return None
        m = self._LINK_HISTORICO.search(principal)
        if not m:
            raise ErroSEI("a árvore do processo veio sem o link de Consultar Andamento")
        return self.historico_completo(m[0].replace("&amp;", "&"))

    def abrir_processo(self, numero: str) -> arvore.Arvore | None:
        """Árvore completa do processo, ou None se a pesquisa não o encontrou."""
        if not self.acao_pesquisa:
            raise SessaoExpirada("sem sessão: faça o login antes")
        _, texto = self._pedir(self.acao_pesquisa, {"txtPesquisaRapida": formatar_processo(numero)})
        quadro = HTMLParser(texto).css_first("#ifrArvore")
        if quadro is None or not quadro.attributes.get("src"):
            return None  # a pesquisa caiu na tela de pesquisa avançada

        _, principal = self._pedir(quadro.attributes["src"])
        carregadas = arvore.pastas_carregadas(principal)
        paginas = {}
        for pasta in arvore.ler_pastas(principal):
            if pasta.numero in carregadas:
                continue
            _, paginas[pasta.numero] = self._pedir(pasta.link, {
                "hdnPastaAtual": f"PASTA{pasta.numero}",
                "hdnProtocolos": ",".join(pasta.protocolos),
            })
        arv = arvore.montar(principal, paginas)
        # Número inexistente: a pesquisa rápida às vezes abre OUTRO processo que cita o
        # número (ex.: 02303.019190/2026-05 voltou para 25 pesquisas). Só vale o próprio.
        if re.sub(r"\D", "", arv.raiz.titulo or "") != re.sub(r"\D", "", numero):
            return None
        return arv
