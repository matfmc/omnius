"""Leitura do banco do GAIJUL (só leitura): a lista de processos a coletar no SEI."""
from __future__ import annotations

import psycopg

# Processo principal dos autos ativos, só dígitos. Processo restrito ou sigiloso
# fica de fora: está indisponível para consulta (ver auto_infracao.segredo_justica).
_FILTRO = """
       a.removido_em IS NULL
   AND NOT a.segredo_justica
   AND regexp_replace(coalesce(a.processo, ''), '[^0-9]', '', 'g') <> ''
"""

SQL_PROCESSOS = f"""
SELECT DISTINCT regexp_replace(a.processo, '[^0-9]', '', 'g') AS numero
  FROM fiscalizacao.auto_infracao a
 WHERE {_FILTRO}
 ORDER BY 1
"""


def _conectar(dsn: str) -> psycopg.Connection:
    if not dsn:
        raise RuntimeError("GAIJUL_DATABASE_URL vazio no .env: rode montar-env.ps1")
    return psycopg.connect(dsn, options="-c default_transaction_read_only=on")


def processos(dsn: str) -> list[str]:
    with _conectar(dsn) as con:
        return [linha[0] for linha in con.execute(SQL_PROCESSOS)]
