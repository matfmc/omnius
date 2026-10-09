"""Cliente HTTP do SEI: login, unidade, pesquisa rápida e árvore do processo.

O mapa das telas está em docs/reconhecimento-sei.md. Todo link do SEI leva um
infra_hash calculado pelo servidor, então o cliente só segue links que as
páginas devolveram, sem montar URL.
"""
from __future__ import annotations

import re
import time
from urllib.parse import urlencode, urljoin

import httpx
from selectolax.lexbor import LexborHTMLParser as HTMLParser, LexborNode as Node

from . import arvore
from .config import Config

LOGIN = "/sip/login.php?sigla_orgao_sistema=ICMBio&sigla_sistema=SEI&infra_url=L3NlaS8="
CODIFICACAO = "iso-8859-1"
AGENTE = "Omnius/0.1 (coleta autorizada pela TI do ICMBio)"
TENTATIVAS = 4
# REGRA FIXA: o Omnius só opera na CIAM. Abrir um auto no SEI dispara para a
# unidade o alerta de que alguém abriu o processo; em qualquer outra unidade isso
# expõe a coleta a quem não deve. Não vem do .env e não tem exceção: nenhum
# processo é aberto nem documento baixado fora da CIAM.
UNIDADE_PERMITIDA = "CIAM"


class ErroSEI(Exception):
    pass


class SessaoExpirada(ErroSEI):
    pass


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


class ClienteSEI:
    def __init__(self, cfg: Config, pausa: float | None = None):
        self.cfg = cfg
        self.pausa = cfg.pausa if pausa is None else pausa
        self.base = cfg.sei_url + "/sei/"
        self.http = httpx.Client(
            follow_redirects=True,
            timeout=httpx.Timeout(60, connect=15),
            headers={"User-Agent": AGENTE},
        )
        self.acao_pesquisa: str | None = None
        self.link_unidade: str | None = None
        self.unidade_atual: str | None = None
        self.requisicoes = 0

    def fechar(self) -> None:
        self.http.close()

    # -- HTTP ------------------------------------------------------------------

    def _pedir(self, url: str, dados: dict[str, str] | None = None, *,
               verificar_sessao: bool = True) -> tuple[httpx.Response, str]:
        """GET (ou POST, com `dados`) com pausa e novas tentativas em falha de rede ou 5xx."""
        url = urljoin(self.base, url)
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

    # -- Sessão ----------------------------------------------------------------

    def login(self) -> None:
        if not (self.cfg.sei_usuario and self.cfg.sei_senha):
            raise ErroSEI("SEI_USUARIO ou SEI_SENHA vazio no .env: preencha no 1Password "
                          "(item omnius, seção dev) e rode montar-env.ps1")
        self.http.cookies.clear()
        self.acao_pesquisa = self.link_unidade = self.unidade_atual = None

        r, texto = self._pedir(self.cfg.sei_url + LOGIN, verificar_sessao=False)
        form = HTMLParser(texto).css_first("#frmLogin")
        if form is None:
            raise ErroSEI("a tela de login do SEI mudou: formulário frmLogin não encontrado")
        campos = _campos(form)
        campos.update(txtUsuario=self.cfg.sei_usuario, pwdSenha=self.cfg.sei_senha, hdnAcao="2")
        r, texto = self._pedir(urljoin(str(r.url), form.attributes.get("action") or ""),
                               campos, verificar_sessao=False)
        if _na_tela_de_login(r, texto):
            raise ErroSEI(f"login recusado pelo SEI: {_mensagem(texto)}")
        self._ler_topo(texto)
        if not self.acao_pesquisa:
            raise ErroSEI("login aceito, mas a tela inicial do SEI não tem a pesquisa rápida")
        self.trocar_unidade(UNIDADE_PERMITIDA)

    def _ler_topo(self, texto: str) -> None:
        """Guarda os links da barra do topo: pesquisa rápida e troca de unidade."""
        pagina = HTMLParser(texto)
        form = pagina.css_first("#frmProtocoloPesquisaRapida")
        if form is not None:
            self.acao_pesquisa = form.attributes.get("action")
        unidade = pagina.css_first("#lnkInfraUnidade")
        if unidade is not None:
            # O texto do link é a sigla; o title é a descrição (igual à sigla só às vezes).
            self.unidade_atual = (unidade.text(strip=True) or unidade.attributes.get("title") or "").strip()
            m = re.search(r"'([^']+)'", unidade.attributes.get("onclick") or "")
            if m:
                self.link_unidade = arvore.link(m[1])

    def _exigir_unidade_permitida(self) -> None:
        """Trava de toda ação sobre processo: só na CIAM (ver UNIDADE_PERMITIDA)."""
        if self.unidade_atual != UNIDADE_PERMITIDA:
            raise ErroSEI(f"bloqueado: a unidade atual é {self.unidade_atual}; o Omnius só "
                          f"opera na {UNIDADE_PERMITIDA}")

    def trocar_unidade(self, sigla: str) -> None:
        if sigla != UNIDADE_PERMITIDA:
            raise ErroSEI(f"bloqueado: troca para {sigla}; o Omnius só opera na {UNIDADE_PERMITIDA}")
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

    # -- Processo --------------------------------------------------------------

    def baixar(self, link: str) -> httpx.Response:
        """Conteúdo de um documento (o `src` do nó da árvore)."""
        self._exigir_unidade_permitida()
        resposta, _ = self._pedir(link)
        return resposta

    def baixar_ate(self, link: str, limite: int) -> tuple[str, bytes, int]:
        """Baixa o documento só se couber no limite de bytes. Devolve (content-type,
        conteúdo, tamanho); conteúdo vazio quando passou do limite (o tamanho vem do
        cabeçalho ou do que já tinha chegado)."""
        self._exigir_unidade_permitida()
        url = urljoin(self.base, link)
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

    def abrir_processo(self, numero: str) -> arvore.Arvore | None:
        """Árvore completa do processo, ou None se a pesquisa não o encontrou."""
        if not self.acao_pesquisa:
            raise SessaoExpirada("sem sessão: faça o login antes")
        self._exigir_unidade_permitida()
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
        return arvore.montar(principal, paginas)
