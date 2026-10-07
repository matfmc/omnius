"""Comparação entre um registro do SEI (gabarito ou extração) e o GAIJUL exportado
(dados/amostra/gaijul.json), tabela a tabela. Nada é gravado no GAIJUL.

Situações:
    igual         os dois têm o mesmo valor (depois de normalizar)
    diverge       os dois têm valor, e são diferentes
    texto         texto livre nos dois (descrição, observação): só para ler lado a lado
    so_sei        o SEI tem e o GAIJUL não: é o que dá para completar
    so_gaijul     o GAIJUL tem e o SEI não achou
    marcador      o GAIJUL tem só um marcador (EM JULGAMENTO, DECISÃO RECORRIDA)
    extra         informação do SEI sem campo no GAIJUL
    vazio         nenhum dos dois tem
"""
from __future__ import annotations

import re
import unicodedata

from .esquema import COLUNAS_AUTO, COLUNAS_JULGAMENTO, MARCADORES, Registro

TEXTO_LIVRE = {"desc_ai", "desc_sancao", "observacao", "mudanca_enquadramento"}
SO_DIGITOS = {"documento", "processo", "processo_decisao", "numero_decisao_prescricao"}


def _sem_acento(s: str) -> str:
    s = unicodedata.normalize("NFKD", s)
    return "".join(c for c in s if not unicodedata.combining(c))


def normalizar(campo: str, valor):
    if valor is None or valor == "" or valor == []:
        return None
    if isinstance(valor, bool):
        return valor
    if isinstance(valor, (int, float)):
        return round(float(valor), 2)
    if isinstance(valor, list):
        return tuple(sorted(re.sub(r"\D", "", str(v)).lstrip("0") for v in valor)) or None
    s = str(valor).strip()
    if campo in SO_DIGITOS:
        return re.sub(r"\D", "", s).lstrip("0") or None
    if campo.startswith("artigo"):
        m = re.search(r"(\d+)", s)
        return f"ART-{int(m[1])}" if m else _sem_acento(s).upper()
    if campo in ("numero_ai", "codigo"):
        return re.sub(r"[^0-9A-Z]", "", s.upper()).lstrip("0")
    if campo == "unidade_julgamento":
        return re.sub(r"[\s\-]", "", _sem_acento(s).upper())
    return re.sub(r"\s+", " ", _sem_acento(s).upper())


def situacao(campo: str, gaijul, sei, falso_e_padrao: bool = True) -> str:
    if campo == "resultado" and gaijul in MARCADORES:
        return "marcador" if sei is None else "so_sei"
    g, s = normalizar(campo, gaijul), normalizar(campo, sei)
    # Os booleanos do GAIJUL são NOT NULL com padrão false: false lá não afirma que
    # não houve, só que ninguém marcou. Contra um SEI sem informação, não há nada.
    # No gabarito (falso_e_padrao=False), false é afirmação e conta.
    if falso_e_padrao and g is False and s is None:
        return "vazio"
    if g is None and s is None:
        return "vazio"
    if g is None:
        return "so_sei"
    if s is None:
        return "so_gaijul"
    if campo in TEXTO_LIVRE:
        return "igual" if g == s else "texto"
    return "igual" if g == s else "diverge"


def comparar(reg: Registro, g: dict, falso_e_padrao: bool = True) -> list[dict]:
    """`reg` é o lado do SEI; `g` a referência (GAIJUL exportado, ou um gabarito
    convertido por `como_referencia`)."""

    def _linha(grupo: str, id_: str, campo: str, caminho: str | None, gaijul, sei, rotulo=None) -> dict:
        return {"grupo": grupo, "id": id_, "campo": campo, "rotulo": rotulo, "caminho": caminho,
                "gaijul": gaijul, "sei": sei, "situacao": situacao(campo, gaijul, sei, falso_e_padrao)}

    linhas = []
    ga, sa = g.get("auto", {}), reg.auto.model_dump()
    for c in COLUNAS_AUTO:
        linhas.append(_linha("auto", f"auto.{c}", c, f"auto.{c}", ga.get(c), sa.get(c)))

    def chave_termo(t: dict) -> tuple:
        return t["tipo_termo"], normalizar("codigo", t["codigo"])

    gt = {chave_termo(t): t for t in g.get("termos", [])}
    st = {chave_termo(t.model_dump()): (i, t.model_dump()) for i, t in enumerate(reg.termos)}
    for k in sorted(set(gt) | set(st), key=str):
        gti = gt.get(k)
        i, sti = st.get(k, (None, None))
        rotulo = f"Termo de {k[0].lower()} {(sti or gti)['codigo']}"
        caminho = f"termos[{i}]" if i is not None else None
        linhas.append(_linha("termos", f"termo.{k[0]}.{k[1]}", "codigo", caminho,
                             gti and gti["codigo"], sti and sti["codigo"], rotulo))
        if gti and sti and (gti.get("emitido_em") or sti.get("emitido_em")):
            linhas.append(_linha("termos", f"termo.{k[0]}.{k[1]}.emitido_em", "emitido_em", caminho,
                                 gti.get("emitido_em"), sti.get("emitido_em"), rotulo + " · emissão"))

    gj = {j["instancia"]: j for j in g.get("julgamentos", [])}
    sj = {j.instancia: (i, j.model_dump()) for i, j in enumerate(reg.julgamentos)}
    for inst in (1, 2):
        g1 = gj.get(inst, {})
        i, s1 = sj.get(inst, (None, {}))
        for c in COLUNAS_JULGAMENTO:
            caminho = f"julgamentos[{i}].{c}" if i is not None else None
            linhas.append(_linha(f"julgamento_{inst}", f"julgamento{inst}.{c}", c, caminho,
                                 g1.get(c), s1.get(c)))

    for i, e in enumerate(reg.extras if falso_e_padrao else []):
        texto = e.descricao + (f" ({e.data})" if e.data else "") + (f" · SEI {e.sei}" if e.sei else "")
        linhas.append({"grupo": "extras", "id": f"extra.{i}", "campo": e.assunto, "rotulo": None,
                       "caminho": f"extras[{i}]", "gaijul": None, "sei": texto, "situacao": "extra"})
    return linhas
