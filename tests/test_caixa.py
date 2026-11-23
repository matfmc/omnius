"""Controle de Processos: leitura da lista e a trava que impede abrir processo. Dados fictícios."""
import httpx
import pytest

from omnius import caixa
from omnius.config import Config
from omnius.sei import AcaoRecusada, ClienteSEI, ErroSEI

POR_PAGINA = 3


def numero(i: int) -> str:
    return f"99999.{i:06d}/2026-00"


def tela(pagina: int, total: int, visualizacao: str = "D", meus: str = "T") -> str:
    """Tela de controle no formato do SEI, com `POR_PAGINA` processos por página."""
    paginas = max(1, -(-total // POR_PAGINA))
    ids = range(pagina * POR_PAGINA, min(total, (pagina + 1) * POR_PAGINA))
    linhas = "".join(
        f'<tr id="P{1000 + i}" class="infraTrClara">'
        f'<td><input type="checkbox" name="chkDetalhadoItem{i}" value="{1000 + i}"></td>'
        f'<td data-label="Processo"><a class="processoVisualizado" '
        f'href="controlador.php?acao=procedimento_trabalhar&id_procedimento={1000 + i}&infra_hash=abc">'
        f'{numero(i)}</a></td><td data-label="Tipo">TIPO FICTÍCIO</td></tr>'
        for i in ids)
    opcoes = "".join(f'<option value="{p}"{" selected" if p == pagina else ""}>{p + 1}</option>'
                     for p in range(paginas))
    seletor = f'<select id="selDetalhadoPaginacaoSuperior" name="selDetalhadoPaginacaoSuperior">{opcoes}</select>'
    faixa = f" - {ids.start + 1} a {ids.stop}" if paginas > 1 else ""
    tabela = (f'<table id="tblProcessosDetalhado"><caption>Processos ({total:,} registros{faixa}):</caption>'
              f'<tr><th>Processo</th><th>Tipo</th></tr>{linhas}</table>').replace(",", ".") if total else ""
    if paginas == 2:   # com só duas páginas o SEI não desenha o seletor
        seletor = ""
    return f"""<html><body>
      <a id="linkMenu22" link="procedimento_controlar" href="controlador.php?acao=procedimento_controlar&reset=1&infra_hash=abc"></a>
      <form id="frmProcedimentoControlar" method="post" action="controlador.php?acao=procedimento_controlar&infra_hash=def">
        {seletor if paginas > 1 else ""}{tabela}
        <input type="hidden" id="hdnDetalhadoPaginaAtual" name="hdnDetalhadoPaginaAtual" value="{pagina}">
        <input type="hidden" id="hdnTipoVisualizacao" name="hdnTipoVisualizacao" value="{visualizacao}">
        <input type="hidden" id="hdnMeusProcessos" name="hdnMeusProcessos" value="{meus}">
      </form></body></html>"""


def test_ler_pagina():
    p = caixa.ler_pagina(tela(1, 1983))
    assert (p.numero, p.paginas, p.total) == (1, 661, 1983)
    assert [(x.id, x.numero) for x in p.processos] == [
        ("1003", numero(3)), ("1004", numero(4)), ("1005", numero(5))]


def test_ler_pagina_unica_e_caixa_vazia():
    p = caixa.ler_pagina(tela(0, 2))
    assert (p.numero, p.paginas, p.total, len(p.processos)) == (0, 1, 2, 2)
    vazia = caixa.ler_pagina(tela(0, 0))
    assert (vazia.paginas, vazia.total, vazia.processos) == (1, 0, [])


def test_nao_muda_preferencia_do_usuario():
    """Visualização resumida ou 'atribuídos a mim': para e pede a quem supervisiona."""
    with pytest.raises(caixa.TelaInesperada, match="resumida"):
        caixa.ler_pagina(tela(0, 5, visualizacao="R"))
    with pytest.raises(caixa.TelaInesperada, match="atribuídos a mim"):
        caixa.ler_pagina(tela(0, 5, meus="M"))


class SEIFalso(ClienteSEI):
    """Cliente sem rede: responde a tela de controle e anota o que foi pedido."""

    def __init__(self, total: int):
        cfg = Config("https://sei.exemplo", "u", "s", "Auto de Infração", [], "", None, 0)
        super().__init__(cfg)
        self.total = total
        self.pedidos: list[str] = []
        self.link_controle = "controlador.php?acao=procedimento_controlar&reset=1&infra_hash=abc"

    def _pedir(self, url, dados=None, *, verificar_sessao=True):
        self._conferir(self.base + url)
        self.pedidos.append(url)
        pagina = int((dados or {}).get("hdnDetalhadoPaginaAtual", 0))
        return httpx.Response(200), tela(pagina, self.total)


def test_listar_caixa_percorre_todas_as_paginas():
    cliente = SEIFalso(total=8)
    paginas = [p for p, _ in cliente.listar_caixa()]
    assert [p.numero for p in paginas] == [0, 1, 2]
    assert [x.numero for p in paginas for x in p.processos] == [numero(i) for i in range(8)]
    assert all("acao=procedimento_controlar" in u for u in cliente.pedidos)


def test_listar_caixa_com_duas_paginas_sem_seletor():
    cliente = SEIFalso(total=5)
    assert [x.numero for p, _ in cliente.listar_caixa() for x in p.processos] == [numero(i) for i in range(5)]


def test_listar_caixa_nao_deixa_abrir_processo():
    """Depois de listar, a sessão recusa qualquer pedido fora do controle de processos."""
    cliente = SEIFalso(total=2)
    list(cliente.listar_caixa())
    with pytest.raises(AcaoRecusada):
        cliente._pedir("controlador.php?acao=procedimento_trabalhar&id_procedimento=1000&infra_hash=abc")
    with pytest.raises(AcaoRecusada):
        cliente.baixar_ate("controlador.php?acao=documento_visualizar&id_documento=1", 10)
    assert len(cliente.pedidos) == 1


def test_trava_vale_no_cliente_de_verdade():
    """A recusa acontece antes de qualquer pedido sair para a rede."""
    cfg = Config("https://sei.exemplo", "u", "s", "Auto de Infração", [], "", None, 0)
    cliente = ClienteSEI(cfg)
    cliente.restringir({"procedimento_controlar"})
    with pytest.raises(AcaoRecusada):
        cliente._pedir("controlador.php?acao=procedimento_trabalhar&id_procedimento=1")
    assert cliente.requisicoes == 0
    assert issubclass(AcaoRecusada, ErroSEI)


def test_login_recusado_e_tentado_de_novo(monkeypatch):
    """O SEI às vezes recusa o login quando várias sessões entram juntas: espera e tenta outra vez."""
    from omnius import sei
    monkeypatch.setattr(sei, "INTERVALO_LOGIN", 0)
    monkeypatch.setattr(sei, "ESPERA_LOGIN", 0)
    cfg = Config("https://sei.exemplo", "u", "s", "Auto de Infração", [], "", None, 0)
    cliente, chamadas = ClienteSEI(cfg), []

    def entrar():
        chamadas.append(1)
        if len(chamadas) < 3:
            raise sei.LoginRecusado("login recusado pelo SEI: navegador")

    monkeypatch.setattr(cliente, "_entrar", entrar)
    cliente.login()
    assert len(chamadas) == 3

    monkeypatch.setattr(cliente, "_entrar", lambda: (_ for _ in ()).throw(sei.LoginRecusado("sempre")))
    with pytest.raises(sei.LoginRecusado):
        cliente.login()
