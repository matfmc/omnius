"""Leitura do banco do GAIJUL (só leitura): lista de processos, dados para
sortear a amostra e exportação dos autos para comparar com o que o SEI mostra."""
from __future__ import annotations

from datetime import date
from decimal import Decimal

import psycopg
from psycopg.rows import dict_row

from .esquema import COLUNAS_AUTO, COLUNAS_JULGAMENTO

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
       a.ano, EXISTS (SELECT 1 FROM fiscalizacao.auto_sancao s
                       WHERE s.auto_id = a.auto_id AND s.sancao = 'EMBARGO') AS embargo, a.prescrito,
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


def unidades(dsn: str) -> list[str]:
    """Nomes oficiais das UCs (tabela unidades, vinda do CNUC), para casar o nome lido."""
    with _conectar(dsn) as con:
        return [n for (n,) in con.execute("SELECT nome FROM fiscalizacao.unidades ORDER BY nome")]


def chaves(dsn: str) -> list[dict]:
    """Todos os autos ativos (com ou sem processo, inclusive restritos), com o que o
    tratamento da chave precisa: número, série, origem, processo, autuado, data,
    valor, termos e quantos julgamentos têm."""
    sql = """
    SELECT a.auto_id, a.chave_ai, a.numero_ai, a.serie, a.origem, a.conhecimento_autoria,
           regexp_replace(coalesce(a.processo, ''), '[^0-9]', '', 'g') AS processo,
           a.processos_adicionais, a.autuado, a.documento_norm AS documento, a.data_lavratura,
           a.valor_multa, a.segredo_justica, a.observacao,
           coalesce((SELECT json_agg(json_build_object('tipo_termo', t.tipo_termo, 'codigo', t.codigo,
                                                       'emitido_em', t.emitido_em) ORDER BY t.codigo)
                       FROM fiscalizacao.termo t WHERE t.auto_id = a.auto_id), '[]') AS termos,
           (SELECT count(*) FROM fiscalizacao.julgamento j WHERE j.auto_id = a.auto_id) AS julgamentos
      FROM fiscalizacao.auto_infracao a
     WHERE a.removido_em IS NULL
     ORDER BY a.chave_ai
    """
    with _conectar(dsn) as con:
        con.row_factory = dict_row
        return [{k: _simples(v) for k, v in l.items()} for l in con.execute(sql)]


def _simples(valor):
    """Valores do Postgres em tipos que vão para JSON e CSV sem surpresa."""
    if isinstance(valor, Decimal):
        return float(valor)
    if isinstance(valor, date):
        return valor.isoformat()
    return valor


def _sancao(*codigos: str) -> str:
    lista = ", ".join(f"'{c}'" for c in codigos)
    return f"EXISTS (SELECT 1 FROM fiscalizacao.auto_sancao s WHERE s.auto_id = a.auto_id AND s.sancao IN ({lista}))"


# Colunas que saíram de auto_infracao nas migrações 58 a 60 do GAIJUL (sanções em
# auto_sancao, guarda como termo, tipo e tipo de infração calculados), lidas no
# formato antigo para a foto continuar comparável com a coleta.
_DERIVADAS = {
    "nome_uc": "u.nome",
    "embargo": _sancao("EMBARGO"),
    "apreensao": _sancao("APREENSAO"),
    "demolicao": _sancao("DEMOLICAO"),
    "destruicao": _sancao("DESTRUICAO"),
    "multa": _sancao("MULTA_SIMPLES", "MULTA_DIARIA"),
    "guarda": "EXISTS (SELECT 1 FROM fiscalizacao.termo t WHERE t.auto_id = a.auto_id AND t.tipo_termo = 'GUARDA')",
    "tipo": "o.tipo",
    "tipo_infracao": "e.tipo_infracao",
}


def exportar(dsn: str, chaves: list[str]) -> list[dict]:
    """Os autos na forma do dataset (esquema.Registro): auto, termos e julgamentos,
    com chave_ai e auto_id para casar."""
    colunas = ", ".join(f"{_DERIVADAS[c]} AS {c}" if c in _DERIVADAS else f"a.{c}" for c in COLUNAS_AUTO)
    sql_autos = (f"SELECT a.auto_id, a.chave_ai, {colunas} FROM fiscalizacao.auto_infracao a "
                 "LEFT JOIN fiscalizacao.unidades u USING (uc_id) "
                 "LEFT JOIN fiscalizacao.auto_origem_etl o USING (auto_id) "
                 "LEFT JOIN fiscalizacao.enquadramento e ON e.codigo = a.artigo_1 "
                 "WHERE a.chave_ai = ANY(%s) ORDER BY a.chave_ai")
    sql_termos = ("SELECT a.chave_ai, t.tipo_termo, t.codigo, t.emitido_em FROM fiscalizacao.termo t "
                  "JOIN fiscalizacao.auto_infracao a USING (auto_id) WHERE a.chave_ai = ANY(%s) "
                  "ORDER BY t.tipo_termo, t.codigo")
    # mudanca_enquadramento saiu na migração 58 (no lugar, a caixa houve_alteracao).
    julg = ", ".join("NULL::text AS mudanca_enquadramento" if c == "mudanca_enquadramento" else f"j.{c}"
                     for c in COLUNAS_JULGAMENTO)
    sql_julg = (f"SELECT a.chave_ai, j.instancia, {julg} "
                "FROM fiscalizacao.julgamento j JOIN fiscalizacao.auto_infracao a USING (auto_id) "
                "WHERE a.chave_ai = ANY(%s) ORDER BY j.instancia")
    with _conectar(dsn) as con:
        con.row_factory = dict_row
        autos = {l["chave_ai"]: {"chave_ai": l["chave_ai"], "auto_id": l["auto_id"],
                                 "auto": {c: _simples(l[c]) for c in COLUNAS_AUTO},
                                 "termos": [], "julgamentos": []}
                 for l in con.execute(sql_autos, (chaves,))}
        for l in con.execute(sql_termos, (chaves,)):
            autos[l.pop("chave_ai")]["termos"].append({k: _simples(v) for k, v in l.items()})
        for l in con.execute(sql_julg, (chaves,)):
            autos[l.pop("chave_ai")]["julgamentos"].append({k: _simples(v) for k, v in l.items()})
    return list(autos.values())
