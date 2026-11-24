"""Leitura da árvore com páginas sintéticas no formato do SEI (dados fictícios)."""
import pytest

from omnius import arvore

LINK = "controlador.php?acao=arvore_visualizar&amp;id_procedimento=100&amp;infra_hash=abc"


def no(i, tipo, id_, pai, titulo, icone="svg/documento_interno.svg?11"):
    pai_js = "null" if pai is None else f'"{pai}"'
    return (f'Nos[{i}] = new infraArvoreNo("{tipo}","{id_}",{pai_js},"{LINK}","ifrVisualizacao",'
            f'"{titulo}","{titulo}","{icone}","{icone}","{icone}",true,true,null,null,"noVisitado","x");\n'
            f"Nos[{i}].src = 'controlador.php?acao=documento_visualizar&amp;id_documento={id_}&amp;infra_hash=h';\n")


def pasta_decl(n, protocolos):
    return (f"Pastas[{n}] = [];\n"
            f"Pastas[{n}]['link'] = 'controlador.php?acao=procedimento_paginar&amp;no_pai=PASTA{n}&amp;pagina_hash=p{n}';\n"
            f"Pastas[{n}]['protocolos'] = '{','.join(protocolos)}';\n")


RAIZ = no(0, "PROCESSO", "100", None, "99999.000001/2024-11", "svg/processo.svg?11")

# Processo com duas pastas: a 1 por carregar, a 2 já na página.
PRINCIPAL = (
    "<script>\n" + RAIZ
    + "Nos[1] = new infraArvoreNo(\"PASTA\",\"PASTA1\",\"100\",\"javascript:abrirFecharPasta('PASTA1');\","
      "null,\"I\",\"I\",null,null,null,false,true,null,null,null);\n"
    + 'Nos[2] = new infraArvoreNo("AGUARDE","AGUARDE1","PASTA1",null,null,"Aguarde...","Aguarde...",'
      '"/infra_css/svg/aguarde.svg",null,null,false,true,null,null,null);\n'
    + "Nos[3] = new infraArvoreNo(\"PASTA\",\"PASTA2\",\"100\",\"javascript:abrirFecharPasta('PASTA2');\","
      "null,\"II\",\"II\",null,null,null,false,true,null,null,null);\n"
    + no(4, "DOCUMENTO", "203", "PASTA2", "Decisão de Recurso 80 (000000203)")
    + no(5, "DOCUMENTO", "204", "PASTA2", "Ofício 1 (000000204)", "svg/documento_pdf.svg?11")
    + pasta_decl(1, ["201", "202"]) + pasta_decl(2, ["203", "204"])
    + "</script>"
)
PASTA1 = (
    "<script>\n"
    + no(0, "DOCUMENTO", "201", "PASTA1", "Auto de Infração AAA, com vírgula (000000201)", "svg/documento_pdf.svg?11")
    + no(1, "DOCUMENTO", "202", "PASTA1", "Julgamento - 1ª Instância 439 (000000202)")
    + "</script>"
)


def test_ler_nos_le_argumentos_e_src():
    nos = {n.id: n for n in arvore.ler_nos(PRINCIPAL)}
    assert nos["100"].tipo == "PROCESSO" and nos["100"].pai is None
    assert nos["100"].titulo == "99999.000001/2024-11"
    assert nos["PASTA1"].tipo == "PASTA"  # link com ');' dentro da string não quebra a leitura
    assert nos["204"].icone == "documento_pdf"
    assert nos["203"].src == "controlador.php?acao=documento_visualizar&id_documento=203&infra_hash=h"


def test_titulo_com_virgula_e_aspas_escapadas():
    html = no(0, "DOCUMENTO", "1", "PASTA1", 'Anexo \\"mapa\\", área &amp; entorno')
    (doc,) = arvore.ler_nos(html)
    assert doc.titulo == 'Anexo "mapa", área & entorno'


def test_pastas_declaradas_e_carregadas():
    pastas = arvore.ler_pastas(PRINCIPAL)
    assert [(p.numero, p.protocolos) for p in pastas] == [(1, ["201", "202"]), (2, ["203", "204"])]
    assert pastas[0].link == "controlador.php?acao=procedimento_paginar&no_pai=PASTA1&pagina_hash=p1"
    assert arvore.pastas_carregadas(PRINCIPAL) == {2}


def test_montar_junta_pastas_na_ordem():
    arv = arvore.montar(PRINCIPAL, {1: PASTA1})
    assert arv.raiz.id == "100"
    assert [d.id for d in arv.documentos] == ["201", "202", "203", "204"]
    assert arv.esperados == 4
    assert arv.paginas == [PRINCIPAL, PASTA1]


def test_remontar_das_paginas_guardadas():
    original = arvore.montar(PRINCIPAL, {1: PASTA1})
    de_novo = arvore.remontar(original.paginas)
    assert [d.id for d in de_novo.documentos] == [d.id for d in original.documentos]


def test_processo_anexado_e_documento_movido_contam():
    html = (RAIZ + no(1, "PROCESSO_ANEXADO", "401", "100", "99999.000002/2012-85", "svg/processo_anexado.svg")
            + no(2, "DOCUMENTO_MOVIDO", "402", "100", "Anexo (000000402)", "svg/documento_movido.svg"))
    arv = arvore.montar(html, {})
    assert [(d.tipo, d.id) for d in arv.documentos] == [("PROCESSO_ANEXADO", "401"), ("DOCUMENTO_MOVIDO", "402")]


def test_montar_sem_pastas():
    html = RAIZ + no(1, "DOCUMENTO", "301", "100", "Despacho 1 (000000301)")
    arv = arvore.montar(html, {})
    assert [d.id for d in arv.documentos] == ["301"]
    assert arv.esperados == 1


def test_montar_recusa_pasta_faltando():
    with pytest.raises(ValueError, match="pasta 1"):
        arvore.montar(PRINCIPAL, {})


def test_documento_restrito():
    html = ('Nos[6] = new infraArvoreNo("DOCUMENTO","17","PASTA3","about:blank","ifrVisualizacao",'
            '"Defesa (16850987)","Defesa","svg/documento_pdf.svg?11","x","x",true,false,null,null,"noVisitado","1");\n'
            "Nos[6].src = '';\n")
    (doc,) = arvore.ler_nos(html)
    assert doc.acessivel is False and not doc.src
    (aberto,) = arvore.ler_nos(no(0, "DOCUMENTO", "1", "PASTA1", "Ofício 1"))
    assert aberto.acessivel is True


def test_link_nao_vira_entidade():
    assert arvore.link("a.php?x=1&amp;para=2&not=3") == "a.php?x=1&para=2&not=3"


def test_anexo_sem_src_usa_link_de_download_do_html():
    # RAR/ZIP: o SEI manda src vazio e o link de download no html do nó.
    icone = "svg/documento_rar.svg?25"
    html = (f'Nos[7] = new infraArvoreNo("DOCUMENTO","301","PASTA1","{LINK}","ifrConteudoVisualizacao",'
            f'"Anexo 1 (000000301)","Anexo 1 (000000301)","{icone}","{icone}","{icone}",true,true,null,null,"noVisitado","x");\n'
            "Nos[7].src = '';\n"
            "Nos[7].html = 'Clique <a href=\"controlador.php?acao=documento_download_anexo&amp;id_anexo=9&amp;download=1&amp;infra_hash=z\" "
            "target=\"_blank\" class=\"ancoraVisualizacaoDocumento\">aqui</a> para visualizar.';\n")
    (doc,) = arvore.ler_nos(html)
    assert doc.src == "controlador.php?acao=documento_download_anexo&id_anexo=9&download=1&infra_hash=z"


def test_documento_restrito_nao_ganha_link_do_html():
    html = (f'Nos[1] = new infraArvoreNo("DOCUMENTO","302","PASTA1","about:blank","ifrVisualizacao",'
            '"Anexo","Anexo",null,null,null,true,true,null,null,"noVisitado","false");\n'
            "Nos[1].html = '<a href=\"controlador.php?acao=documento_download_anexo&amp;id_anexo=9\">aqui</a>';\n")
    (doc,) = arvore.ler_nos(html)
    assert not doc.acessivel and not doc.src
