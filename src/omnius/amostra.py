"""Amostra fixa de autos para testar o processo antes de rodar em todos.

Estratificada pelos casos que se comportam diferente no SEI (digital, papel
digitalizado, só PDF, várias instâncias...). Os estratos que dependem da árvore
só sorteiam entre processos já coletados; os que dependem só do GAIJUL preferem
os coletados e completam com os demais (a árvore deles vem depois, com
`omnius arvore --amostra`).
"""
from __future__ import annotations

import random
from collections import defaultdict
from dataclasses import dataclass, field

from .classificar import DECISOES, SELECIONADAS

SEMENTE = 20261006


@dataclass
class InfoArvore:
    categorias: set[str] = field(default_factory=set)
    icones_selecionados: set[str] = field(default_factory=set)
    internos_selecionados: int = 0


def info_arvores(con) -> dict[str, InfoArvore]:
    info: dict[str, InfoArvore] = defaultdict(InfoArvore)
    sql = ("SELECT d.numero, d.categoria, d.icone FROM documento d "
           "JOIN processo p USING (numero) WHERE p.status = 'ok'")
    for numero, categoria, icone in con.execute(sql):
        i = info[numero]
        if categoria:
            i.categorias.add(categoria)
        if categoria in SELECIONADAS:
            i.icones_selecionados.add(icone)
            i.internos_selecionados += icone == "documento_interno"
    for (numero,) in con.execute("SELECT numero FROM processo WHERE status = 'ok'"):
        info[numero]  # processo coletado sem nenhuma categoria também conta
    return dict(info)


def _so_pdf(t: InfoArvore) -> bool:
    return (bool(t.icones_selecionados) and t.internos_selecionados == 0
            and "digitalizacao" not in t.categorias)


# (nome, quantidade, precisa da árvore, critério(auto, info da árvore ou None))
ESTRATOS = [
    ("prescrito", 2, False, lambda a, t: a["prescrito"]),
    ("segunda_instancia", 6, False, lambda a, t: a["tem_2a"]),
    ("papel_digitalizado", 8, True, lambda a, t: "digitalizacao" in t.categorias),
    ("so_pdf", 4, True, lambda a, t: _so_pdf(t)),
    ("decisao_sei_sem_1a_gaijul", 8, True,
     lambda a, t: bool(t.categorias & DECISOES) and not a["tem_1a"]),
    ("resumo", 4, True, lambda a, t: "resumo" in t.categorias),
    ("embargo", 6, False, lambda a, t: a["embargo"]),
    ("digital_com_1a_gaijul", 10, True,
     lambda a, t: "julgamento_1a" in t.categorias and a["tem_1a"]),
]
VARIOS_AUTOS = "varios_autos_no_processo"  # um processo com dois autos, os dois na amostra


def sortear(autos: list[dict], arvores: dict[str, InfoArvore],
            semente: int = SEMENTE) -> list[dict]:
    rnd = random.Random(semente)
    usados: set[str] = set()  # processos já na amostra
    escolhidos: list[dict] = []

    def pegar(auto: dict, estrato: str) -> None:
        escolhidos.append({"chave_ai": auto["chave_ai"], "auto_id": auto["auto_id"],
                           "numero": auto["numero"], "estrato": estrato,
                           "tem_arvore": auto["numero"] in arvores})
        usados.add(auto["numero"])

    # Processo com exatamente dois autos, de preferência já coletado.
    por_processo: dict[str, list[dict]] = defaultdict(list)
    for a in autos:
        if a["autos_no_processo"] == 2:
            por_processo[a["numero"]].append(a)
    pares = sorted(por_processo)
    rnd.shuffle(pares)
    pares.sort(key=lambda n: n not in arvores)
    if pares:
        for a in sorted(por_processo[pares[0]], key=lambda a: a["chave_ai"]):
            pegar(a, VARIOS_AUTOS)

    so_um = [a for a in autos if a["autos_no_processo"] == 1]
    for nome, qtd, precisa_arvore, criterio in ESTRATOS:
        candidatos = []
        for a in so_um:
            if a["numero"] in usados:
                continue
            t = arvores.get(a["numero"])
            if t is None and precisa_arvore:
                continue
            if criterio(a, t or InfoArvore()):
                candidatos.append(a)
        candidatos.sort(key=lambda a: a["chave_ai"])
        rnd.shuffle(candidatos)
        candidatos.sort(key=lambda a: a["numero"] not in arvores)  # coletados primeiro
        for a in candidatos[:qtd]:
            pegar(a, nome)
    return escolhidos
