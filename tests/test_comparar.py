from omnius.comparar import comparar, normalizar, situacao
from omnius.esquema import Auto, Evidencia, Extra, Julgamento, Registro, Termo, caminhos_preenchidos


def test_normalizar():
    assert normalizar("artigo_1", "Art. 91") == normalizar("artigo_1", "ART-91") == "ART-91"
    assert normalizar("documento", "103.749.946-84") == "10374994684"
    assert normalizar("nome_uc", "Parque Nacional de Caparaó") == "PARQUE NACIONAL DE CAPARAO"
    assert normalizar("valor_multa", 800) == 800.0
    assert normalizar("numero_ai", "024809") == normalizar("numero_ai", "24809")
    assert normalizar("unidade_julgamento", "GR 4") == normalizar("unidade_julgamento", "GR4")
    assert normalizar("processos_adicionais", ["02126.000001/2020-01"]) == ("2126000001202001",)


def test_situacoes():
    assert situacao("resultado", None, "HOMOLOGADO") == "so_sei"
    assert situacao("resultado", "HOMOLOGADO", None) == "so_gaijul"
    assert situacao("resultado", "HOMOLOGADO", "HOMOLOGADO") == "igual"
    assert situacao("resultado", "HOMOLOGADO", "PRESCRITO") == "diverge"
    assert situacao("resultado", "DECISÃO RECORRIDA", "HOMOLOGADO") == "so_sei"
    assert situacao("resultado", "EM JULGAMENTO", None) == "marcador"
    assert situacao("embargo", None, None) == "vazio"
    assert situacao("guarda", False, None) == "vazio"
    assert situacao("guarda", False, True) == "diverge"
    assert situacao("observacao", "texto A", "texto B") == "texto"


def _registro():
    return Registro(
        chave_ai="X1", processo_pesquisado="1",
        auto=Auto(numero_ai="X1", embargo=True),
        termos=[Termo(tipo_termo="EMBARGO", codigo="MYJGDXQ7")],
        julgamentos=[Julgamento(instancia=1, resultado="HOMOLOGADO", data_julgamento="2025-06-03",
                                observacao="Decisão SEI nº 021499055: homologa o auto")],
        extras=[Extra(assunto="transito_em_julgado", descricao="certidão", data="2025-08-01", sei="1")],
        evidencias=[Evidencia(campo="julgamentos[0].resultado", sei="021499055", trecho="decide pela homologação")])


def test_comparar_tabelas():
    g = {"auto": {"numero_ai": "X1", "embargo": False},
         "termos": [{"tipo_termo": "EMBARGO", "codigo": "myjgdxq7", "emitido_em": None},
                    {"tipo_termo": "APREENSAO", "codigo": "A1", "emitido_em": None}],
         "julgamentos": [{"instancia": 1, "resultado": "DECISÃO RECORRIDA", "data_julgamento": None}]}
    linhas = {l["id"]: l for l in comparar(_registro(), g)}
    assert linhas["auto.numero_ai"]["situacao"] == "igual"
    assert linhas["auto.embargo"]["situacao"] == "diverge"
    assert linhas["termo.EMBARGO.MYJGDXQ7"]["situacao"] == "igual"
    assert linhas["termo.APREENSAO.A1"]["situacao"] == "so_gaijul"
    assert linhas["julgamento1.resultado"]["situacao"] == "so_sei"
    assert linhas["julgamento1.resultado"]["caminho"] == "julgamentos[0].resultado"
    assert linhas["julgamento2.resultado"]["situacao"] == "vazio"
    assert linhas["extra.0"]["situacao"] == "extra"


def test_caminhos_preenchidos():
    c = caminhos_preenchidos(_registro())
    assert {"auto.numero_ai", "auto.embargo", "termos[0]", "extras[0]", "julgamentos[0].resultado",
            "julgamentos[0].data_julgamento", "julgamentos[0].observacao"} == c
