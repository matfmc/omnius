"""Histórico do processo: leitura da tela e o caminho resumido -> completo. Dados fictícios."""
import httpx

from omnius import historico
from omnius.config import Config
from omnius.sei import ClienteSEI

POR_PAGINA = 2
COMPLETO = [("01/01/2026 10:00", "UNID A", "Unidade A", "99999999901", "Fulano de Tal", "Processo recebido na unidade"),
            ("02/01/2026 11:00", "UNID B", "Unidade B", "99999999902", "Beltrana Fictícia", "Gerado documento público 1234 (Ofício 1)"),
            ("03/01/2026 12:00", "UNID B", "Unidade B", "99999999902", "Beltrana Fictícia", "Processo remetido pela unidade UNID A")]


def tela(tipo: str, pagina: int = 0) -> str:
    todos = COMPLETO if tipo == "P" else COMPLETO[:1]
    paginas = max(1, -(-len(todos) // POR_PAGINA))
    linhas = "".join(
        f'<tr class="andamentoConcluido"><td>{d}</td>'
        f'<td><a class="ancoraSigla" title="{un}">{u}</a></td><td><a class="ancoraSigla" title="{nome}">{cpf}</a></td>'
        f'<td valign="top">{desc.rsplit(" ", 1)[0]} <a class="ancoraSigla" title="x">{desc.rsplit(" ", 1)[1]}</a><br></td></tr>'
        for d, u, un, cpf, nome, desc in todos[pagina * POR_PAGINA:(pagina + 1) * POR_PAGINA])
    seletor = ('<select id="selInfraPaginacaoSuperior" name="selInfraPaginacaoSuperior">'
               + "".join(f"<option value='{i}'>{i + 1}</option>" for i in range(paginas)) + "</select>") if paginas > 2 else ""
    return f"""<html><body><form id="frmProcedimentoHistorico" method="post"
        action="controlador.php?acao=procedimento_consultar_historico&id_procedimento=1&infra_hash=abc">{seletor}
      <table id="tblHistorico"><caption>Lista de Andamentos ({len(todos)} registros):</caption>
      <tr><th>Data/Hora</th><th>Unidade</th><th>Usuário</th><th>Descrição</th></tr>{linhas}</table>
      <input type="hidden" id="hdnInfraPaginaAtual" name="hdnInfraPaginaAtual" value="{pagina}">
      <input type="hidden" id="hdnTipoHistorico" name="hdnTipoHistorico" value="{tipo}"></form></body></html>"""


def test_ler_pagina():
    p = historico.ler_pagina(tela("P", 1))
    # com duas páginas o SEI não desenha o seletor: `paginas` não serve para saber se acabou
    assert (p.tipo, p.numero, p.paginas, p.total) == ("P", 1, 1, 3)
    a = p.andamentos[0]
    assert (a.data_hora, a.unidade, a.unidade_nome) == ("03/01/2026 12:00", "UNID B", "Unidade B")
    assert (a.usuario, a.usuario_nome) == ("99999999902", "Beltrana Fictícia")
    assert a.descricao == "Processo remetido pela unidade UNID A"


class SEIFalso(ClienteSEI):
    def __init__(self):
        super().__init__(Config("https://sei.exemplo", "u", "s", "Auto de Infração", [], "", None, 0))
        self.pedidos = []

    def _pedir(self, url, dados=None, *, verificar_sessao=True):
        self.pedidos.append((url.split("&")[0], dict(dados or {})))
        d = dados or {}
        return httpx.Response(200), tela(d.get("hdnTipoHistorico", "R"), int(d.get("hdnInfraPaginaAtual", 0)))


def test_historico_completo_percorre_as_paginas():
    cliente = SEIFalso()
    paginas = cliente.historico_completo("controlador.php?acao=procedimento_consultar_historico&infra_hash=abc")
    lidas = [historico.ler_pagina(h) for h in paginas]
    assert [(p.tipo, p.numero) for p in lidas] == [("P", 0), ("P", 1)]
    assert [a.descricao for p in lidas for a in p.andamentos] == [c[5] for c in COMPLETO]
    # 1 pedido do resumido, 1 do completo, 1 da segunda página
    assert [d.get("hdnTipoHistorico") for _, d in cliente.pedidos] == [None, "P", "P"]
