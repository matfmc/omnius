"""Níveis de confiança da página de visualização."""
from omnius import visualizar

COL_UNIDADE = {"id": "j1.unidade_julgamento", "campo": "unidade_julgamento"}
COL_NUMERO = {"id": "auto.numero_ai", "campo": "numero_ai"}
COL_VALOR = {"id": "auto.valor_multa", "campo": "valor_multa"}


def ev(confianca="alta", sei="1", titulo="Decisão"):
    return {"campo": "x", "sei": sei, "titulo": titulo, "trecho": "trecho", "confianca": confianca}


def test_unidade_literal_e_padronizada_concordam():
    c = visualizar.celula(COL_UNIDADE, {"claude": ("CR8 Colegiado", ev()),
                                        "regex": ("Coordenação Regional n° 08", ev("media"))}, "1-A")
    assert c[0] == "CR8 Colegiado" and c[1] == "alta" and "formas diferentes" in c[2]
    assert visualizar.comparavel("unidade_julgamento", "EIJAI") == visualizar.comparavel("unidade_julgamento", "EJUNI")


def test_fontes_discordam_e_conflito():
    c = visualizar.celula(COL_VALOR, {"claude": (500.0, ev()), "regex": (800.0, ev())}, "1-A")
    assert c[1] == "conflito" and c[0] == "R$ 500,00"


def test_fonte_unica_usa_a_evidencia_e_deduzido_herda_confianca():
    assert visualizar.celula(COL_VALOR, {"regex": (800.0, ev("media"))}, "1-A")[1] == "media"
    deduzido = {"campo": "auto.origem", "sei": None, "titulo": None, "trecho": "formato", "confianca": "media"}
    assert visualizar.celula({"id": "auto.origem", "campo": "origem"},
                             {"regex": ("PAPEL", deduzido)}, "1-A")[1] == "media"


def test_numero_de_outro_auto_e_conflito():
    assert visualizar.celula(COL_NUMERO, {"regex": ("007388", ev())}, "007387-B")[1] == "conflito"
    assert visualizar.celula(COL_NUMERO, {"regex": ("007387", ev())}, "007387-B")[1] == "alta"


def test_encontros_com_o_gaijul():
    e = visualizar.encontro
    assert e("unidade_julgamento", "GERÊNCIA REGIONAL 4", "GR4") == "igual"
    assert e("resultado", "HOMOLOGADO", "ANULADO") == "diverge"
    assert e("resultado", "HOMOLOGADO", None) == "so_coletado"
    assert e("resultado", None, "HOMOLOGADO") == "so_gaijul"
    assert e("resultado", None, "HOMOLOGADO", processado=False) == "nao_coletado"
    assert e("resultado", None, "EM JULGAMENTO") == "marcador"
    assert e("desc_ai", "Pescar em local proibido", "pesca proibida") == "texto"
    assert e("embargo", None, False) is None  # false do GAIJUL é padrão, não afirma nada
    assert e("embargo", True, False) == "diverge"
    assert e("valor_multa", 500.0, 500) == "igual"


def test_etapas_da_coleta():
    a = {"arvore": "ok", "qtd": 30, "util": True, "baixado": True, "docs": {"ok": 5, "restrito": 1}, "pacote": "ok"}
    assert visualizar.etapas(a, None)[0] == "owop"
    assert visualizar.etapas({**a, "baixado": False, "docs": {}, "pacote": None}, None)[0] == "opvv"
    assert visualizar.etapas({"arvore": "nao_encontrado", "qtd": 0, "util": False, "baixado": False,
                              "docs": {}}, None)[0] == "xvvv"
