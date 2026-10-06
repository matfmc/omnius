"""Leitura do banco do GAIJUL (só leitura): lista de processos, dados para
sortear a amostra e exportação dos autos para comparar com o que o SEI mostra."""
from __future__ import annotations

from datetime import date
from decimal import Decimal

import psycopg
from psycopg.rows import dict_row

from .esquema import COLUNAS_GAIJUL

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

# Um auto por linha, com o que os estratos da amostra precisam.
SQL_AUTOS = f"""
SELECT a.auto_id, a.chave_ai,
       regexp_replace(a.processo, '[^0-9]', '', 'g') AS numero,
       a.ano, a.embargo, a.prescrito,
       EXISTS (SELECT 1 FROM fiscalizacao.julgamento j
                WHERE j.auto_id = a.auto_id AND j.instancia = 1) AS tem_1a,
       EXISTS (SELECT 1 FROM fiscalizacao.julgamento j
                WHERE j.auto_id = a.auto_id AND j.instancia = 2) AS tem_2a,
       count(*) OVER (PARTITION BY regexp_replace(a.processo, '[^0-9]', '', 'g')) AS autos_no_processo
  FROM fiscalizacao.auto_infracao a
 WHERE {_FILTRO}
"""


def _conectar(dsn: str) -> psycopg.Connection:
    if not dsn:
        raise RuntimeError("GAIJUL_DATABASE_URL vazio no .env: rode montar-env.ps1")
    return psycopg.connect(dsn, options="-c default_transaction_read_only=on")


def processos(dsn: str) -> list[str]:
    with _conectar(dsn) as con:
        return [linha[0] for linha in con.execute(SQL_PROCESSOS)]


def autos(dsn: str) -> list[dict]:
    with _conectar(dsn) as con:
        con.row_factory = dict_row
        return list(con.execute(SQL_AUTOS))


def _simples(valor):
    """Valores do Postgres em tipos que vão para JSON e CSV sem surpresa."""
    if isinstance(valor, Decimal):
        return float(valor)
    if isinstance(valor, date):
        return valor.isoformat()
    return valor


def exportar(dsn: str, chaves: list[str]) -> list[dict]:
    """Os autos na forma do dataset: chave_ai, auto_id e as colunas de Campos,
    tiradas da vw_auto_completo."""
    sql = (f"SELECT auto_id, chave_ai, {', '.join(COLUNAS_GAIJUL)} "
           "FROM fiscalizacao.vw_auto_completo WHERE chave_ai = ANY(%s) ORDER BY chave_ai")
    with _conectar(dsn) as con:
        con.row_factory = dict_row
        return [{k: _simples(v) for k, v in linha.items()} for linha in con.execute(sql, (chaves,))]
