"""Correções de número, série e origem do auto (dados fictícios)."""
import json

from omnius import correcoes, visualizar


def auto(chave, numero, serie=None, processo="02000000001202301", termos=(), obs=None):
    return {"chave_ai": chave, "auto": {"numero_ai": numero, "serie": serie, "origem": "ELETRONICO",
                                       "processo": processo, "observacao": obs, "data_lavratura": "2023-01-02"},
            "termos": list(termos), "julgamentos": [{"instancia": 1}]}


def processo(tmp_path, numero, titulos, texto=""):
    docs = tmp_path / "documentos" / numero
    docs.mkdir(parents=True)
    (docs / "indice.json").write_text(json.dumps(
        {"processo": numero, "documentos": [{"ordem": i, "titulo": t, "sei": str(100 + i)} for i, t in enumerate(titulos)]}),
        encoding="utf-8")
    (tmp_path / "pacotes").mkdir(exist_ok=True)
    (tmp_path / "pacotes" / f"{numero}.txt").write_text(texto, encoding="utf-8")


def test_rotulo_mais_proximo_decide():
    n_auto, termos, _ = correcoes.rotulos_no_texto("TERMO DE APREENSÃO: AB12CD34 e o termo", "AB12CD34")
    assert (n_auto, termos) == (0, {"APREENSAO": 1})
    n_auto, termos, _ = correcoes.rotulos_no_texto("Termo de embargo X, Auto de Infração nº AB12CD34", "AB12CD34")
    assert (n_auto, termos) == (1, {})


def test_termos_sem_auto_agrupados_no_registro_interno_do_processo(tmp_path):
    processo(tmp_path, "02000000001202301", ["Ordem de Fiscalização RO052517", "Termo de Apreensão AB12CD34",
                                             "Termo de Embargo EE77FF88", "Termo de Destruição 7ZSYVXYM"])
    c = correcoes.analisar([auto("EE77FF88", "EE77FF88"), auto("AB12CD34", "AB12CD34")], tmp_path)
    assert [(x["chave_ai"], x["acao"]) for x in c] == [("AB12CD34", "rechavear"), ("EE77FF88", "desativar")]
    novo = correcoes.chave_artificial("02000000001202301")
    assert novo.startswith("INT-SEM-AI-") and c[0]["mudancas"]["auto.numero_ai"][1] == novo == c[1]["destino"]
    assert [(t["tipo_termo"], t["codigo"]) for t in c[0]["mudancas"]["termos"][1]] == [
        ("APREENSAO", "AB12CD34"), ("EMBARGO", "EE77FF88"), ("DESTRUICAO", "7ZSYVXYM")]


def test_termo_de_auto_existente_e_desativado(tmp_path):
    processo(tmp_path, "02000000001202301", ["Auto de Infração ZZ99YY88", "Termo de Embargo AB12CD34"])
    c = correcoes.analisar([auto("AB12CD34", "AB12CD34"), auto("ZZ99YY88", "ZZ99YY88")], tmp_path)
    assert {(x["chave_ai"], x["acao"]) for x in c} == {("AB12CD34", "desativar"), ("ZZ99YY88", "receber_termo")}


def test_termo_ja_ancorado_e_auto_sem_numero(tmp_path):
    processo(tmp_path, "02000000001202301", ["Termo de Embargo AB12CD34"])
    outro = auto("QQ11WW22", "QQ11WW22", processo="02000000002202301",
                 termos=[{"tipo_termo": "EMBARGO", "codigo": "AB12CD34", "emitido_em": None}])
    c = correcoes.analisar([auto("AB12CD34", "AB12CD34"), outro], tmp_path)
    assert [(x["acao"], x["destino"]) for x in c] == [("desativar", "QQ11WW22")]
    # auto na árvore sem número legível: pode ser o deste termo, não re-chaveia
    processo(tmp_path, "02000000003202301", ["Auto de Infração Jardel", "Termo de Depósito AB55CD66"])
    assert correcoes.analisar([auto("AB55CD66", "AB55CD66", processo="02000000003202301")], tmp_path) == []


def test_notificacao_como_auto(tmp_path):
    processo(tmp_path, "02000000001202301", ["Despacho"],
             "AUTO DE INFRAÇÃO : 031742-A NOTIFICAÇÃO : 12052-A OUTROS")
    regs = [auto("012052-A", "012052", "A"), auto("031742-A", "031742", "A")]
    c = correcoes.analisar(regs, tmp_path)
    assert [(x["chave_ai"], x["acao"], x["destino"]) for x in c] == [("012052-A", "desativar", "031742-A")]


def test_proposta_no_indice_do_painel():
    cols = visualizar.colunas()
    p = visualizar.propostas([{"acao": "alterar", "regra": "serie", "motivo": "m", "destino": "010896-B",
                               "evidencia": {"sei": "1", "titulo": "Decisão", "trecho": "AUTO DE INFRAÇÃO: 010896/B"},
                               "mudancas": {"auto.serie": ["A", "B"]}}], cols)
    i = next(k for k, c in enumerate(cols) if c["id"] == "auto.serie")
    assert p["p"][i] == ["B", "A"] and p["i"][0][0] == "a"
