"""Monta a fila e os pacotes enxutos para o extrator GAIJUL.

Fila: autos ativos do GAIJUL sem julgamento de 1ª instância (ou só com os
marcadores EM JULGAMENTO / DECISÃO RECORRIDA) cujo processo tem decisão baixada
do SEI. Pacote: um .txt por processo só com as fontes do extrator (auto,
relatório de fiscalização, resumo e decisões), sem cabeçalho e rodapé do SEI.

    uv run python agentes/preparar_lote.py [--saida dados/extracao/agente-v1]

Só lê o GAIJUL (transação read-only) e o omnius.sqlite3.
"""
from __future__ import annotations

import argparse
import json
import re
import sqlite3
from collections import defaultdict
from pathlib import Path

import psycopg

from omnius.config import carregar

FONTES = {
    "auto_infracao": "AUTO DE INFRAÇÃO",
    "relatorio_fiscalizacao": "RELATÓRIO DE FISCALIZAÇÃO",
    "resumo": "RESUMO (COARR)",
    "julgamento_1a": "DECISÃO",
    "julgamento_2a": "DECISÃO",
    "decisao_recurso": "DECISÃO",
    "decisao_outra": "DECISÃO",
    "prescricao": "DECISÃO",
}
DECISOES = {"julgamento_1a", "julgamento_2a", "decisao_outra", "decisao_recurso", "prescricao"}
LIMITE_DOC = 12_000  # caracteres por documento
LIMITE_PACOTE = 60_000

SQL_FILA = """
SELECT a.chave_ai, regexp_replace(a.processo, '[^0-9]', '', 'g')
  FROM fiscalizacao.auto_infracao a
 WHERE a.removido_em IS NULL
   AND NOT a.segredo_justica
   AND regexp_replace(coalesce(a.processo, ''), '[^0-9]', '', 'g') <> ''
   AND NOT EXISTS (
         SELECT 1 FROM fiscalizacao.julgamento j
          WHERE j.auto_id = a.auto_id AND j.instancia = 1
            AND j.resultado NOT IN ('EM JULGAMENTO', 'DECISÃO RECORRIDA'))
"""

# Linhas de cabeçalho e rodapé do SEI que não informam nada ao extrator.
RUIDO = re.compile(
    r"^(MINIST[ÉE]RIO D[OA] MEIO AMBIENTE.*|INSTITUTO CHICO MENDES.*|Telefone:.*|CEP:?.*"
    r"|.*Bairro .*CEP.*|A autenticidade deste documento.*|.*acao=documento_conferir.*"
    r"|.*informando o c[óo]digo verificador.*|Refer[êe]ncia: Processo n[ºo°].*|Digitalizado com CamScanner"
    r"|=== p[áa]gina \d+ ===)$",
    re.I,
)


def limpar(texto: str) -> str:
    linhas = [l.strip() for l in texto.splitlines()]
    linhas = [l for l in linhas if l and not RUIDO.match(l)]
    # O HTML do SEI quebra "CAMPO\n:\nvalor" e frases em pedaços: junta tudo e
    # mantém quebra só depois de ponto final ou de linha em maiúsculas (título).
    saida: list[str] = []
    for l in linhas:
        if saida and not re.search(r"[.;:!?)]$", saida[-1]) and not saida[-1].isupper():
            saida[-1] += " " + l
        else:
            saida.append(l)
    return re.sub(r"[ \t]+", " ", "\n".join(saida))


def fila(dsn: str, con: sqlite3.Connection) -> dict[str, list[str]]:
    with psycopg.connect(dsn, options="-c default_transaction_read_only=on") as pg:
        autos = pg.execute(SQL_FILA).fetchall()
    com_decisao = {n for (n,) in con.execute(
        f"SELECT DISTINCT numero FROM arquivo WHERE status = 'ok' AND categoria IN "
        f"({','.join('?' * len(DECISOES))})", sorted(DECISOES))}
    por_processo: dict[str, list[str]] = defaultdict(list)
    for chave, processo in autos:
        if processo in com_decisao:
            por_processo[processo].append(chave)
    return dict(sorted(por_processo.items()))


def pacote(con: sqlite3.Connection, dados: Path, processo: str, chaves: list[str]) -> str:
    docs = con.execute(
        f"SELECT ordem, sei, titulo, categoria, texto FROM arquivo WHERE numero = ? AND status = 'ok' "
        f"AND categoria IN ({','.join('?' * len(FONTES))}) ORDER BY ordem", [processo, *FONTES]).fetchall()
    partes = [f"PROCESSO {processo}\nAUTOS DO GAIJUL NESTE PROCESSO: {', '.join(sorted(chaves))}"]
    total = 0
    for ordem, sei, titulo, categoria, texto in docs:
        caminho = dados / "documentos" / processo / (texto or "")
        if not texto or not caminho.exists():
            continue
        corpo = limpar(caminho.read_text(encoding="utf-8", errors="replace"))
        if len(corpo) > LIMITE_DOC:
            corpo = corpo[:LIMITE_DOC] + "\n[... documento cortado ...]"
        if total + len(corpo) > LIMITE_PACOTE:
            partes.append(f"\n##### [{FONTES[categoria]}] SEI {sei} | {titulo}\n[omitido: pacote no limite]")
            continue
        total += len(corpo)
        partes.append(f"\n##### [{FONTES[categoria]}] SEI {sei} | {titulo}\n{corpo}")
    return "\n".join(partes) + "\n"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--saida", default="dados/extracao/agente-v1")
    args = ap.parse_args()
    cfg = carregar()
    saida = Path(args.saida)
    (saida / "pacotes").mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(cfg.dados / "omnius.sqlite3")
    itens = fila(cfg.gaijul_dsn, con)
    tamanhos = []
    for i, (processo, chaves) in enumerate(itens.items(), 1):
        texto = pacote(con, cfg.dados, processo, chaves)
        (saida / "pacotes" / f"{processo}.txt").write_text(texto, encoding="utf-8")
        tamanhos.append(len(texto))
        if i % 500 == 0:
            print(f"{i}/{len(itens)} pacotes", flush=True)
    (saida / "fila.json").write_text(
        json.dumps([{"processo": p, "chaves": c} for p, c in itens.items()], ensure_ascii=False, indent=1),
        encoding="utf-8")
    tamanhos.sort()
    print(f"processos: {len(itens)} | autos: {sum(map(len, itens.values()))} | "
          f"pacote mediano: {tamanhos[len(tamanhos) // 2] if tamanhos else 0} car. | "
          f"total: {sum(tamanhos) / 1e6:.1f} M car.")


if __name__ == "__main__":
    main()
