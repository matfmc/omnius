"""Estado da coleta em SQLite: o que já foi visitado, o resultado e os documentos.

A coleta retoma de onde parou: só processos `pendente` (ou os status pedidos em
--refazer) voltam ao SEI.
"""
from __future__ import annotations

import sqlite3
from datetime import datetime
from pathlib import Path

from .arvore import Arvore
from .classificar import classificar

ESQUEMA = """
CREATE TABLE IF NOT EXISTS processo (
    numero          TEXT PRIMARY KEY,               -- só dígitos, como no GAIJUL
    status          TEXT NOT NULL DEFAULT 'pendente',  -- pendente | ok | nao_encontrado | erro
    protocolo_sei   TEXT,                           -- número que o SEI mostra na raiz da árvore
    id_procedimento TEXT,
    qtd_docs        INTEGER,
    esperados       INTEGER,                        -- protocolos declarados pelas pastas
    requisicoes     INTEGER,
    ms              INTEGER,
    tentativas      INTEGER NOT NULL DEFAULT 0,
    erro            TEXT,
    coletado_em     TEXT
);
CREATE TABLE IF NOT EXISTS documento (
    numero       TEXT NOT NULL REFERENCES processo(numero) ON DELETE CASCADE,
    ordem        INTEGER NOT NULL,
    id_documento TEXT NOT NULL,
    tipo         TEXT NOT NULL,
    pai          TEXT,
    titulo       TEXT NOT NULL,
    icone        TEXT,
    categoria    TEXT,                              -- classificar.classificar(titulo)
    PRIMARY KEY (numero, ordem)
);
CREATE INDEX IF NOT EXISTS ix_documento_categoria ON documento(categoria);
"""


def _agora() -> str:
    return datetime.now().isoformat(timespec="seconds")


class Banco:
    def __init__(self, caminho: Path):
        caminho.parent.mkdir(parents=True, exist_ok=True)
        self.con = sqlite3.connect(caminho)
        self.con.execute("PRAGMA journal_mode=WAL")
        self.con.execute("PRAGMA foreign_keys=ON")
        self.con.executescript(ESQUEMA)

    def fechar(self) -> None:
        self.con.close()

    def importar(self, numeros: list[str]) -> int:
        antes = self.con.total_changes
        with self.con:
            self.con.executemany("INSERT OR IGNORE INTO processo(numero) VALUES (?)",
                                 [(n,) for n in numeros])
        return self.con.total_changes - antes

    def a_coletar(self, limite: int | None, aleatorio: bool, refazer: list[str]) -> list[str]:
        status = ["pendente", *refazer]
        sql = (f"SELECT numero FROM processo WHERE status IN ({','.join('?' * len(status))}) "
               f"ORDER BY {'random()' if aleatorio else 'numero'}")
        if limite:
            sql += f" LIMIT {int(limite)}"
        return [linha[0] for linha in self.con.execute(sql, status)]

    def gravar_arvore(self, numero: str, arv: Arvore, ms: int, requisicoes: int) -> None:
        with self.con:
            self.con.execute(
                """UPDATE processo SET status='ok', requisicoes=?, ms=?, tentativas=tentativas+1,
                       erro=NULL, coletado_em=? WHERE numero=?""",
                (requisicoes, ms, _agora(), numero))
            self._gravar_documentos(numero, arv)

    def regravar_documentos(self, numero: str, arv: Arvore) -> None:
        """Reprocessamento do HTML guardado: troca os documentos, sem mexer na coleta."""
        with self.con:
            self._gravar_documentos(numero, arv)

    def _gravar_documentos(self, numero: str, arv: Arvore) -> None:
        self.con.execute(
            "UPDATE processo SET protocolo_sei=?, id_procedimento=?, qtd_docs=?, esperados=? "
            "WHERE numero=?",
            (arv.raiz.titulo, arv.raiz.id, len(arv.documentos), arv.esperados, numero))
        self.con.execute("DELETE FROM documento WHERE numero = ?", (numero,))
        self.con.executemany(
            "INSERT INTO documento VALUES (?,?,?,?,?,?,?,?)",
            [(numero, i, d.id, d.tipo, d.pai, d.titulo, d.icone, classificar(d.titulo))
             for i, d in enumerate(arv.documentos)])

    def marcar(self, numero: str, status: str, *, ms: int | None = None,
               requisicoes: int | None = None, erro: str | None = None) -> None:
        with self.con:
            self.con.execute(
                """UPDATE processo SET status=?, ms=?, requisicoes=?, erro=?,
                       tentativas=tentativas+1, coletado_em=? WHERE numero=?""",
                (status, ms, requisicoes, erro, _agora(), numero))

    def contagem(self) -> dict[str, int]:
        return dict(self.con.execute(
            "SELECT status, count(*) FROM processo GROUP BY status ORDER BY 2 DESC"))
