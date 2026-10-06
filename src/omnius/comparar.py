"""Comparação campo a campo entre um registro do SEI (gabarito ou extração) e o
GAIJUL exportado (dados/amostra/gaijul.json). Nada é gravado no GAIJUL.

Situações:
    igual         os dois têm o mesmo valor (depois de normalizar)
    diverge       os dois têm valor, e são diferentes
    so_sei        o SEI tem e o GAIJUL não: é o que dá para completar
    so_gaijul     o GAIJUL tem e o SEI não achou
    marcador      o GAIJUL tem só um marcador (EM JULGAMENTO, DECISÃO RECORRIDA)
    vazio         nenhum dos dois tem
"""
from __future__ import annotations

import re
import unicodedata

from .esquema import COLUNAS_GAIJUL, Registro

MARCADORES = {"EM JULGAMENTO", "DECISÃO RECORRIDA"}
SO_DIGITOS = {"documento", "processo", "processo_decisao_1a", "processo_decisao_2a",
              "numero_decisao_prescricao"}


def _sem_acento(s: str) -> str:
    s = unicodedata.normalize("NFKD", s)
    return "".join(c for c in s if not unicodedata.combining(c))


def normalizar(campo: str, valor):
    if valor is None or valor == "":
        return None
    if isinstance(valor, bool):
        return valor
    if isinstance(valor, (int, float)) and not isinstance(valor, bool):
        return round(float(valor), 2)
    s = str(valor).strip()
    if campo in SO_DIGITOS:
        return re.sub(r"\D", "", s).lstrip("0") or None
    if campo.startswith("artigo"):
        m = re.search(r"(\d+)", s)
        return f"ART-{int(m[1])}" if m else _sem_acento(s).upper()
    if campo == "numero_ai":
        return re.sub(r"[^0-9A-Z]", "", s.upper()).lstrip("0")
    return re.sub(r"\s+", " ", _sem_acento(s).upper())


def situacao(campo: str, gaijul, sei) -> str:
    if campo in ("julgamento_1a", "julgamento_2a") and gaijul in MARCADORES:
        return "marcador" if sei is None else "so_sei"
    g, s = normalizar(campo, gaijul), normalizar(campo, sei)
    # Os booleanos do GAIJUL são NOT NULL com padrão false: false lá não afirma que
    # não houve, só que ninguém marcou. Contra um SEI sem informação, não há nada.
    if g is False and s is None:
        return "vazio"
    if g is None and s is None:
        return "vazio"
    if g is None:
        return "so_sei"
    if s is None:
        return "so_gaijul"
    return "igual" if g == s else "diverge"


def comparar(registro: Registro, gaijul: dict) -> list[dict]:
    campos = registro.campos.model_dump()
    evid = {}
    for e in registro.evidencias:
        evid.setdefault(e.campo, e)
    linhas = []
    for campo in COLUNAS_GAIJUL:
        e = evid.get(campo)
        linhas.append({
            "chave_ai": registro.chave_ai,
            "campo": campo,
            "gaijul": gaijul.get(campo),
            "sei": campos.get(campo),
            "situacao": situacao(campo, gaijul.get(campo), campos.get(campo)),
            "sei_documento": e.sei if e else None,
            "trecho": e.trecho if e else None,
            "confianca": e.confianca if e else None,
        })
    return linhas
