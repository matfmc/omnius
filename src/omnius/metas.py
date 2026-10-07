"""Placar do ciclo de melhoria: completude e confiança alta, no total e por campo.

Sobre os autos que já têm coleta (registro da regex, da leitura ou do gabarito):
    existe      o campo tem valor na coleta ou no GAIJUL (o false padrão do GAIJUL
                não conta)
    completude  coletado / existe
    alta        coletado com confiança alta / coletado

Metas do ciclo: completude > 90% e alta > 95%. Cada medição vira uma linha em
dados/extracao/metas.csv, para ver a evolução rodada a rodada.
"""
from __future__ import annotations

import csv
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path


# Prioridade do Matheus (2026-10-07): julgamento e autoria, datas e categorias.
PRIORIDADE = {"auto.autuado", "auto.documento", "auto.tipo_documento", "auto.conhecimento_autoria",
              "auto.data_lavratura"} | {f"j{i}.{c}" for i in (1, 2) for c in
                                         ("data_julgamento", "resultado", "unidade_julgamento",
                                          "situacao_embargo", "situacao_apreensao")}


def placar(indice: dict, so: set | None = None) -> tuple[dict, dict[str, dict]]:
    cols = indice["colunas"]
    total: Counter = Counter()
    por: dict[str, Counter] = defaultdict(Counter)
    autos = 0
    for linha in indice["linhas"]:
        if not linha[5]:
            continue
        autos += 1
        cod = linha[4]
        for i, col in enumerate(cols):
            if so and col["id"] not in so:
                continue
            nivel, enc = cod[2 * i], cod[2 * i + 1]
            coletado = nivel != "_"
            if not coletado and enc not in "g":
                continue
            for c in (total, por[col["id"]]):
                c["existe"] += 1
                c["coletado"] += coletado
                c["alta"] += nivel == "a"
    def taxas(c):
        return {"existe": c["existe"], "falta": c["existe"] - c["coletado"],
                "completude": c["coletado"] / c["existe"] if c["existe"] else 0,
                "alta": c["alta"] / c["coletado"] if c["coletado"] else 0,
                "media_baixa": c["coletado"] - c["alta"]}
    return {"autos": autos, **taxas(total)}, {k: taxas(v) for k, v in por.items()}


def registrar(arquivo: Path, rodada: str, geral: dict, prio: dict | None = None) -> None:
    novo = not arquivo.exists()
    with arquivo.open("a", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        if novo:
            w.writerow(["quando", "rodada", "autos", "campos", "completude", "alta",
                        "completude_prioridade", "alta_prioridade"])
        w.writerow([f"{datetime.now():%Y-%m-%d %H:%M}", rodada, geral["autos"], geral["existe"],
                    f"{geral['completude']:.4f}", f"{geral['alta']:.4f}",
                    f"{prio['completude']:.4f}" if prio else "", f"{prio['alta']:.4f}" if prio else ""])
