"""Seleção de documentos e sorteio da amostra, com dados fictícios."""
from omnius.amostra import VARIOS_AUTOS, InfoArvore, sortear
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


def test_numero_sei():
    assert numero_sei("Ofício 334 (024247043)") == "024247043"
    assert numero_sei("Despacho Interlocutório 19259513") == "19259513"
    assert numero_sei("Termo de Embargo S46YPORR") is None


def test_texto_html_tira_script_e_espacos():
    html = "<html><body><script>x=1</script><p>Decido  pela\xa0homologação</p><p> </p><p>R$ 5.000,00</p></body></html>"
    assert texto_html(html) == "Decido pela homologação\nR$ 5.000,00"


def auto(chave, numero, **kw):
    base = {"auto_id": int(chave[1:]), "chave_ai": chave, "numero": numero, "ano": 2020,
            "embargo": False, "prescrito": False, "tem_1a": False, "tem_2a": False,
            "autos_no_processo": 1}
    return base | kw


def test_sortear_respeita_estratos_e_e_reprodutivel():
    autos = [auto(f"A{i}", f"P{i}", tem_1a=True) for i in range(40)]
    autos += [auto("A90", "P90", autos_no_processo=2), auto("A91", "P90", autos_no_processo=2)]
    autos += [auto(f"A{i}", f"P{i}", tem_2a=True) for i in range(100, 110)]
    arvores = {f"P{i}": InfoArvore(categorias={"julgamento_1a"}) for i in range(40)}
    arvores["P5"] = InfoArvore(categorias={"digitalizacao"})

    um = sortear(autos, arvores)
    assert sortear(autos, arvores) == um
    estratos = [l["estrato"] for l in um]
    assert estratos.count(VARIOS_AUTOS) == 2
    assert estratos.count("segunda_instancia") == 6
    assert estratos.count("papel_digitalizado") == 1
    assert estratos.count("digital_com_1a_gaijul") == 10
    # Um processo só aparece uma vez, fora o estrato de vários autos.
    numeros = [l["numero"] for l in um if l["estrato"] != VARIOS_AUTOS]
    assert len(numeros) == len(set(numeros))
