"""Relatório de conferência da coleta das árvores (`omnius validar`)."""
from __future__ import annotations

import re
import statistics
from collections import Counter
from datetime import datetime

from .classificar import DECISOES, sem_numero
from .estado import Banco


def _mediana(valores: list[int]) -> float | None:
    return statistics.median(valores) if valores else None


def gerar(banco: Banco) -> dict:
    con = banco.con
    ok = con.execute(
        "SELECT numero, protocolo_sei, qtd_docs, esperados, requisicoes, ms "
        "FROM processo WHERE status = 'ok'").fetchall()

    # O processo aberto tem de ser o pesquisado.
    trocados = [n for n, prot, *_ in ok if re.sub(r"\D", "", prot or "") != n]
    # Pastas declaram mais protocolos do que a árvore mostrou (ou menos).
    faltando = [(n, docs, esp) for n, _, docs, esp, *_ in ok if docs != esp]

    categorias = {
        cat: {"documentos": docs, "processos": procs}
        for cat, docs, procs in con.execute(
            "SELECT categoria, count(*), count(DISTINCT numero) FROM documento "
            "WHERE categoria IS NOT NULL GROUP BY 1 ORDER BY 3 DESC")
    }
    marcadores = ",".join("?" * len(DECISOES))
    sem_decisao = con.execute(
        f"""SELECT count(*) FROM processo p WHERE status = 'ok' AND NOT EXISTS (
               SELECT 1 FROM documento d WHERE d.numero = p.numero
                  AND d.categoria IN ({marcadores}))""", sorted(DECISOES)).fetchone()[0]

    titulos = Counter(sem_numero(t) for (t,) in con.execute("SELECT titulo FROM documento"))
    sem_categoria = Counter(
        sem_numero(t) for (t,) in con.execute(
            "SELECT titulo FROM documento WHERE categoria IS NULL "
            "AND (titulo LIKE '%ecis%' OR titulo LIKE '%ulga%' OR titulo LIKE '%ecurso%')"))

    return {
        "gerado_em": datetime.now().isoformat(timespec="seconds"),
        "processos": banco.contagem(),
        "arvore": {
            "documentos": sum(r[2] for r in ok),
            "docs_por_processo": {
                "min": min((r[2] for r in ok), default=None),
                "mediana": _mediana([r[2] for r in ok]),
                "max": max((r[2] for r in ok), default=None),
            },
            "requisicoes_mediana": _mediana([r[4] for r in ok]),
            "ms_mediana": _mediana([r[5] for r in ok]),
            "por_icone": dict(con.execute(
                "SELECT icone, count(*) FROM documento GROUP BY 1 ORDER BY 2 DESC")),
        },
        "conferencias": {
            "processo_aberto_diferente": {"qtd": len(trocados), "exemplos": trocados[:10]},
            "docs_diferente_de_esperados": {
                "qtd": len(faltando),
                "exemplos": [{"numero": n, "docs": d, "esperados": e} for n, d, e in faltando[:10]],
            },
        },
        "categorias": categorias,
        "processos_ok_sem_decisao": sem_decisao,
        "titulos_frequentes": titulos.most_common(60),
        "parecem_decisao_sem_categoria": sem_categoria.most_common(30),
        "erros": [{"numero": n, "erro": e} for n, e in con.execute(
            "SELECT numero, erro FROM processo WHERE status = 'erro' LIMIT 20")],
    }
