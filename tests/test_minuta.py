"""Minuta marcada: leitura, preenchimento num editor de mentira e conferência do HTML
gravado. O Omnius só executa as marcas; as regras da decisão estão no Agamemnon. Dados fictícios."""
import pytest

from omnius.minuta import conferir, ler_minuta, modelo_vazio
from omnius.sei import ErroSEI

NUMERO = "99999.000001/2026-11"
EQUIPE = "Equipe de Julgamento Unificada de Primeira Instância"
MINUTA = f"""PROCESSO {NUMERO}
INTERESSADO: AUTOR NÃO IDENTIFICADO
CPF: -------
AUTO DE INFRAÇÃO => TERMO DE EMBARGO: ABCD1234
UNIDADE DE CONSERVAÇÃO: PARQUE NACIONAL FICTÍCIO

Trata-se de processo instaurado a partir do **Termo de Embargo ABCD1234** (SEI nº 1), de autoria desconhecida. Consta do termo:

Considerando que o julgamento é da **{EQUIPE}** – EJUNI;

*“Desmatar 1,0 ha conforme mapa em anexo.”*

Decide-se pela homologação do **Termo de Embargo ABCD1234**.

**{EQUIPE}**
**EJUNI/CGPRO/ICMBio**
"""


def test_le_tabela_e_marcas():
    m = ler_minuta(MINUTA, "99999000001202611")
    assert [(l.procura[0], l.rotulo, l.valor) for l in m.linhas] == [
        (NUMERO, ["PROCESSO"], [NUMERO]),
        ("INTERESSADO", ["INTERESSADO"], ["AUTOR NÃO IDENTIFICADO"]),
        ("CPF", ["CPF"], ["-------"]),
        ("AUTO DE INFRAÇÃO", ["TERMO DE EMBARGO"], ["ABCD1234"]),     # linha do modelo, rótulo trocado
        ("UNIDADE DE CONSERVAÇÃO", ["UNIDADE DE CONSERVAÇÃO"], ["PARQUE NACIONAL FICTÍCIO"]),
    ]
    assert len(m.paragrafos) == 5 and len(m.paragrafos[-1]) == 2      # assinatura: duas linhas
    assert m.marcados(negrito=False) == ["“Desmatar 1,0 ha conforme mapa em anexo.”"]
    assert m.marcados(negrito=True) == ["Termo de Embargo ABCD1234", EQUIPE, "Termo de Embargo ABCD1234",
                                        EQUIPE, "EJUNI/CGPRO/ICMBio"]
    assert m.texto(m.paragrafos[3]) == "Decide-se pela homologação do Termo de Embargo ABCD1234."


def test_varias_linhas_na_mesma_celula():
    texto = MINUTA.replace("AUTO DE INFRAÇÃO => TERMO DE EMBARGO: ABCD1234",
                           "AUTO DE INFRAÇÃO => TERMOS DE APREENSÃO | TERMO DE EMBARGO: AAAA1111; BBBB2222 | ABCD1234")
    termos = ler_minuta(texto, NUMERO).linhas[3]
    assert termos.procura == ["AUTO DE INFRAÇÃO", "TERMOS DE APREENSÃO"]
    assert termos.rotulo == ["TERMOS DE APREENSÃO", "TERMO DE EMBARGO"]
    assert termos.valor == ["AAAA1111; BBBB2222", "ABCD1234"]


def test_recusa_minuta_errada():
    with pytest.raises(ErroSEI, match="é do processo"):
        ler_minuta(MINUTA, "99999.000002/2026-11")
    with pytest.raises(ErroSEI, match="corpo"):
        ler_minuta(MINUTA.split("\n\n")[0], NUMERO)
    with pytest.raises(ErroSEI, match="PROCESSO"):
        ler_minuta("INTERESSADO: X\n\nTexto", NUMERO)
    with pytest.raises(ErroSEI, match="sem par"):
        ler_minuta(MINUTA.replace("**Termo de Embargo ABCD1234** (SEI", "**Termo de Embargo ABCD1234 (SEI"), NUMERO)


def _gravado(negrito_meio=True, italico=True) -> str:
    termo = "<strong>Termo de Embargo ABCD1234</strong>"
    equipe = f"<strong>{EQUIPE}</strong>" if negrito_meio else EQUIPE
    citacao = "“Desmatar 1,0 ha conforme mapa em anexo.”"
    return f"""<html><body><table><tr><td colspan="2"><strong>DECISÃO DE JULGAMENTO - 1ª INSTÂNCIA Nº </strong>7/2026</td></tr>
<tr><td><span>PROCESSO</span></td><td>{NUMERO}</td></tr><tr><td>INTERESSADO</td><td>AUTOR NÃO IDENTIFICADO</td></tr>
<tr><td>CPF</td><td>-------</td></tr><tr><td>TERMO DE EMBARGO</td><td>ABCD1234</td></tr>
<tr><td>UNIDADE DE CONSERVAÇÃO</td><td>PARQUE NACIONAL FICTÍCIO</td></tr></table>
<p>Trata-se de processo instaurado a partir do {termo} (SEI nº 1), de autoria desconhecida. Consta do termo:</p>
<p>Considerando que o julgamento é da {equipe} – EJUNI;</p>
<p>{f"<i>{citacao}</i>" if italico else citacao}</p>
<p>Decide-se pela homologação do {termo}.</p>
<p><strong>{EQUIPE}</strong><br><strong>EJUNI/CGPRO/ICMBio</strong></p>
</body></html>"""


def test_conferencia_do_html_gravado():
    m = ler_minuta(MINUTA, NUMERO)
    assert conferir(_gravado(), m) == []
    assert conferir(_gravado(italico=False), m) == ["itálico: “Desmatar 1,0 ha conforme mapa em anexo.”"]
    assert any(f.startswith("valor da tabela") for f in conferir(_gravado().replace("ABCD1234</td>", "</td>"), m))


def test_negrito_conta_cada_ocorrencia():
    """O nome da equipe em negrito na assinatura não cobre o do meio do parágrafo."""
    assert conferir(_gravado(negrito_meio=False), ler_minuta(MINUTA, NUMERO)) == [f"negrito: {EQUIPE}"]


def test_modelo_vazio_so_quando_nada_foi_escrito():
    vazio = f"""<html><body><table><tr><td colspan="2"><p>DECISÃO Nº 7/2026</p></td></tr>
<tr><td><span>{NUMERO}</span></td><td>&nbsp;</td></tr><tr><td>INTERESSADO</td><td>&nbsp;</td></tr></table>
<p>&nbsp;</p><p class="Tabela_Texto_Alinhado_Esquerda">O ICMBio informa que...</p></body></html>"""
    assert modelo_vazio(vazio)
    assert not modelo_vazio(vazio.replace("<td>&nbsp;</td></tr><tr><td>INTERESSADO",
                                          "<td>X</td></tr><tr><td>INTERESSADO"))
    assert not modelo_vazio(vazio.replace("<p>&nbsp;</p>", "<p>Trata-se de...</p>"))
    assert not modelo_vazio(_gravado())


# Modelo de mentira, no formato encontrado no SEI: a linha do processo traz o número no
# rótulo e o valor vazio; os termos entram na linha AUTO DE INFRAÇÃO.
EDITOR = f"""<html><body><script>document.execCommand('defaultParagraphSeparator', false, 'p')</script>
<div aria-label="Corpo do Documento" contenteditable="true">
<table border="1"><tr><td colspan="2"><p>DECISÃO DE JULGAMENTO - 1ª INSTÂNCIA Nº 7/2026</p></td></tr>
<tr><td>{NUMERO}</td><td></td></tr><tr><td>INTERESSADO</td><td></td></tr><tr><td>CPF</td><td></td></tr>
<tr><td>AUTO DE INFRAÇÃO</td><td></td></tr><tr><td>UNIDADE DE CONSERVAÇÃO</td><td></td></tr></table>
<p><br></p></div></body></html>"""


def test_preenche_editor_de_mentira():
    sync_api = pytest.importorskip("playwright.sync_api")
    from omnius.inclusao import CORPO, preencher

    m = ler_minuta(MINUTA, NUMERO)
    with sync_api.sync_playwright() as pw:
        try:
            navegador = pw.chromium.launch(channel="msedge", headless=True)
        except Exception as e:
            pytest.skip(f"sem Microsoft Edge: {e}")
        try:
            pagina = navegador.new_page()
            pagina.set_content(EDITOR)
            preencher(pagina, m)
            html = pagina.locator(CORPO).inner_html()
            considerando = pagina.locator(f"{CORPO} p").filter(has_text="Considerando")
            assert considerando.locator("strong, b").inner_text() == EQUIPE   # negrito no meio do parágrafo
        finally:
            navegador.close()
    assert conferir(f"<html><body>{html}</body></html>", m) == []
