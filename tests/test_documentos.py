"""Seleção de documentos, com dados fictícios."""
from omnius.arvore import Arvore, No
from omnius.documentos import numero_sei, selecionar, texto_html


def doc(i, titulo, icone="documento_interno", tipo="DOCUMENTO"):
    return No(i, tipo, str(1000 + i), "PASTA1", titulo, icone, f"src{i}")


def test_selecionar_decisoes_e_volumes_digitalizados():
    docs = [
        doc(0, "Memorando Abertura de Processo (0231658)", "documento_pdf"),
        doc(1, "Volume II (0231659)", "documento_pdf"),
        doc(2, "Registro Histórico do SGDOC (0281434)", "documento_pdf"),
        doc(3, "Termo de Encerramento de Trâmite Físico 0281444"),
        doc(4, "Despacho Interlocutório 0459393"),
        doc(5, "Ofício 12 (0459999)", "documento_pdf"),
        doc(6, "Resumo 11243266"),
        doc(7, "Julgamento - 1ª Instância 439 (021499055)"),
        doc(8, "99999.000002/2012-85", "processo_anexado", "PROCESSO_ANEXADO"),
        doc(9, "Evidência KML do termo de embargo V93RAR6F (20961756)", "documento_zip"),
        doc(10, "Arquivo .kml Embargo 06MLZL3J (17092856)", "documento_zip"),
    ]
    arq = {a.ordem: a for a in selecionar(Arvore(raiz=doc(99, "x"), documentos=docs, esperados=9, paginas=[]))}
    assert [o for o, a in arq.items() if a.selecionado] == [0, 1, 2, 6, 7]
    assert arq[0].categoria == "digitalizacao" and "volume" in arq[0].motivo
    assert arq[5].selecionado is False  # PDF depois do encerramento não é volume
    assert arq[7].sei == "021499055" and arq[6].sei == "11243266"


def test_selecao_tudo_pega_todo_documento():
    docs = [doc(0, "Ofício 12 (0459999)", "documento_pdf"), doc(1, "Despacho Interlocutório 0459393"),
            doc(2, "Arquivo .kml Embargo 06MLZL3J (17092856)", "documento_zip"),
            doc(3, "99999.000002/2012-85", "processo_anexado", "PROCESSO_ANEXADO")]
    arv = Arvore(raiz=doc(99, "x"), documentos=docs, esperados=4, paginas=[])
    tudo = selecionar(arv, selecao="tudo")
    assert [a.selecionado for a in tudo] == [True, True, True, False]   # o anexado fica listado
    assert [a.selecionado for a in selecionar(arv)] == [False, False, False, False]   # o padrão segue o GAIJUL
    try:
        selecionar(arv, selecao="qualquer")
        assert False
    except ValueError:
        pass


def test_numero_sei():
    assert numero_sei("Ofício 334 (024247043)") == "024247043"
    assert numero_sei("Despacho Interlocutório 19259513") == "19259513"
    assert numero_sei("Termo de Embargo S46YPORR") is None


def test_texto_html_tira_script_e_espacos():
    html = "<html><body><script>x=1</script><p>Decido  pela\xa0homologação</p><p> </p><p>R$ 5.000,00</p></body></html>"
    assert texto_html(html) == "Decido pela homologação\nR$ 5.000,00"



def test_aviso_antes_de_cada_documento(tmp_path):
    """Quem acompanha vê qual documento está indo; o sem acesso não gera aviso nem pedido."""
    import httpx
    from omnius.documentos import baixar_processo

    docs = [doc(0, "Ofício 1 (1001)"), doc(1, "Despacho 2 (1002)"), doc(2, "Sem acesso (1003)")]
    docs[2].acessivel = False
    arv = Arvore(raiz=doc(99, "99999.000001/2026-00"), documentos=docs, esperados=3, paginas=[])

    class Falso:
        unidade_atual = "Auto de Infração"
        def abrir_processo(self, numero):
            return arv
        def baixar(self, link):
            return httpx.Response(200, headers={"content-type": "text/html"}, content=b"<p>texto</p>")

    avisos = []
    arquivos = baixar_processo(Falso(), "99999000001202600", tmp_path, [], selecao="tudo",
                               ao_baixar=lambda a, n, de: avisos.append((n, de, a.titulo)))
    assert avisos == [(1, 2, "Ofício 1 (1001)"), (2, 2, "Despacho 2 (1002)")]
    assert [a.status for a in arquivos] == ["ok", "ok", "restrito"]
