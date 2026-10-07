"""Avaliação de uma extração (regex, LLM) contra o gabarito, campo a campo.

    acerto   extração e gabarito iguais
    erro     os dois têm valor, diferentes
    sobrou   a extração pôs valor onde o gabarito não tem
    faltou   o gabarito tem valor e a extração não achou

precisão = acerto / (acerto + erro + sobrou)   — quando preenche, quanto acerta
cobertura = acerto / (acerto + erro + faltou)  — do que existe, quanto achou
Texto livre (descrições, observações) não entra na conta: só se lê lado a lado.
"""
from __future__ import annotations

from collections import defaultdict

from .comparar import comparar
from .esquema import Registro

TRADUCAO = {"igual": "acerto", "diverge": "erro", "so_sei": "sobrou", "so_gaijul": "faltou"}
# A coleta é literal ("GERÊNCIA REGIONAL 4") e a referência pode estar padronizada (GR4):
# nestes campos, o acerto é medido na forma padronizada.
LITERAIS = {"unidade_julgamento", "nome_uc"}


def como_referencia(reg: Registro) -> dict:
    return {"auto": reg.auto.model_dump(),
            "termos": [t.model_dump() for t in reg.termos],
            "julgamentos": [j.model_dump() for j in reg.julgamentos]}


def avaliar(extraido: Registro, gabarito: Registro) -> list[dict]:
    linhas = []
    for l in comparar(extraido, como_referencia(gabarito), falso_e_padrao=False):
        if l["situacao"] == "diverge" and l["campo"] in LITERAIS:
            from .visualizar import comparavel
            if comparavel(l["campo"], l["sei"]) == comparavel(l["campo"], l["gaijul"]):
                l["situacao"] = "igual"
        if l["situacao"] in TRADUCAO:
            chave = l["grupo"] if l["grupo"] == "termos" else f"{l['grupo']}.{l['campo']}"
            linhas.append({"campo": chave, "resultado": TRADUCAO[l["situacao"]],
                           "extraido": l["sei"], "gabarito": l["gaijul"]})
    return linhas


def resumo(linhas: list[dict]) -> dict[str, dict]:
    cont: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for l in linhas:
        cont[l["campo"]][l["resultado"]] += 1
    saida = {}
    for campo, c in cont.items():
        a, e, s, f = c["acerto"], c["erro"], c["sobrou"], c["faltou"]
        saida[campo] = {"acerto": a, "erro": e, "sobrou": s, "faltou": f,
                        "precisao": a / (a + e + s) if a + e + s else None,
                        "cobertura": a / (a + e + f) if a + e + f else None}
    return saida
