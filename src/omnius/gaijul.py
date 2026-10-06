"""Lista de processos a coletar, lida do banco do GAIJUL (só leitura)."""
from __future__ import annotations

import psycopg

# Processo principal dos autos ativos, só dígitos. Processo restrito ou sigiloso
# fica de fora: está indisponível para consulta (ver auto_infracao.segredo_justica).
SQL_PROCESSOS = """
SELECT DISTINCT regexp_replace(processo, '[^0-9]', '', 'g') AS numero
  FROM fiscalizacao.auto_infracao
 WHERE removido_em IS NULL
   AND NOT segredo_justica
   AND regexp_replace(coalesce(processo, ''), '[^0-9]', '', 'g') <> ''
 ORDER BY 1
"""


def processos(dsn: str) -> list[str]:
    if not dsn:
        raise RuntimeError("GAIJUL_DATABASE_URL vazio no .env: rode montar-env.ps1")
    with psycopg.connect(dsn, options="-c default_transaction_read_only=on") as con:
        return [linha[0] for linha in con.execute(SQL_PROCESSOS)]
