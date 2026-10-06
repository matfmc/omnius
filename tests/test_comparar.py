from omnius.comparar import comparar, normalizar, situacao
from omnius.esquema import Campos, Evidencia, Registro


def test_normalizar():
    assert normalizar("artigo_1", "Art. 91") == normalizar("artigo_1", "ART-91") == "ART-91"
    assert normalizar("documento", "103.749.946-84") == "10374994684"
    assert normalizar("nome_uc", "Parque Nacional de Caparaó") == "PARQUE NACIONAL DE CAPARAO"
    assert normalizar("valor_multa", 800) == 800.0
    assert normalizar("numero_ai", "024809") == normalizar("numero_ai", "24809")


def test_situacoes():
    assert situacao("julgamento_1a", None, "HOMOLOGADO") == "so_sei"
    assert situacao("julgamento_1a", "HOMOLOGADO", None) == "so_gaijul"
    assert situacao("julgamento_1a", "HOMOLOGADO", "HOMOLOGADO") == "igual"
    assert situacao("julgamento_1a", "HOMOLOGADO", "PRESCRITO") == "diverge"
    assert situacao("julgamento_1a", "DECISÃO RECORRIDA", "HOMOLOGADO") == "so_sei"
    assert situacao("julgamento_1a", "EM JULGAMENTO", None) == "marcador"
    assert situacao("embargo", None, None) == "vazio"
    assert situacao("guarda", False, None) == "vazio"
    assert situacao("guarda", False, True) == "diverge"
    assert situacao("guarda", True, None) == "so_gaijul"


def test_comparar_traz_evidencia():
    reg = Registro(chave_ai="X1", processo_pesquisado="1",
                   campos=Campos(julgamento_1a="HOMOLOGADO", data_julg_1a="2025-06-03"),
                   evidencias=[Evidencia(campo="julgamento_1a", sei="021499055", trecho="decide pela homologação")])
    linhas = {l["campo"]: l for l in comparar(reg, {"julgamento_1a": "DECISÃO RECORRIDA", "data_julg_1a": None})}
    assert linhas["julgamento_1a"]["situacao"] == "so_sei"
    assert linhas["julgamento_1a"]["sei_documento"] == "021499055"
    assert linhas["data_julg_1a"]["situacao"] == "so_sei"
