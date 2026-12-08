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
CREATE TABLE IF NOT EXISTS amostra (
    chave_ai TEXT PRIMARY KEY,                      -- chave do auto no GAIJUL
    auto_id  INTEGER,
    numero   TEXT NOT NULL,                         -- processo, só dígitos
    estrato  TEXT NOT NULL,
    ordem    INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS arquivo (                -- documentos baixados (documentos.py)
    numero       TEXT NOT NULL,
    ordem        INTEGER NOT NULL,
    id_documento TEXT NOT NULL,
    sei          TEXT,
    titulo       TEXT NOT NULL,
    categoria    TEXT,
    motivo       TEXT,
    status       TEXT,                              -- ok | casca | sem_texto | erro
    tipo         TEXT,
    arquivo      TEXT,
    texto        TEXT,
    paginas      INTEGER,
    caracteres   INTEGER,
    erro         TEXT,
    baixado_em   TEXT NOT NULL,
    unidade      TEXT,                              -- unidade do SEI que abriu o documento
    PRIMARY KEY (numero, ordem)
);
CREATE TABLE IF NOT EXISTS inclusao (               -- documentos internos criados (inclusao.py)
    numero     TEXT NOT NULL,                       -- só dígitos
    serie      TEXT NOT NULL,                       -- id do tipo de documento no SEI
    estado     TEXT NOT NULL,                       -- em_conferencia | ok
    documento  TEXT,                                -- título na árvore, com o número SEI
    unidade    TEXT,                                -- caixa em que foi criado
    tentado_em TEXT NOT NULL,
    PRIMARY KEY (numero, serie)
);
"""

# Colunas acrescentadas depois que o banco já existia: (tabela, coluna, tipo).
MIGRACOES = [("arquivo", "unidade", "TEXT")]


def _agora() -> str:
    return datetime.now().isoformat(timespec="seconds")


class Banco:
    def __init__(self, caminho: Path):
        caminho.parent.mkdir(parents=True, exist_ok=True)
        self.con = sqlite3.connect(caminho)
        self.con.execute("PRAGMA journal_mode=WAL")
        self.con.execute("PRAGMA foreign_keys=ON")
        self.con.executescript(ESQUEMA)
        for tabela, coluna, tipo in MIGRACOES:
            colunas = {linha[1] for linha in self.con.execute(f"PRAGMA table_info({tabela})")}
            if coluna not in colunas:
                self.con.execute(f"ALTER TABLE {tabela} ADD COLUMN {coluna} {tipo}")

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

    def gravar_amostra(self, linhas: list[dict]) -> None:
        with self.con:
            self.con.execute("DELETE FROM amostra")
            self.con.executemany(
                "INSERT INTO amostra VALUES (?,?,?,?,?)",
                [(l["chave_ai"], l["auto_id"], l["numero"], l["estrato"], i)
                 for i, l in enumerate(linhas)])

    def amostra(self) -> list[dict]:
        cur = self.con.execute("SELECT chave_ai, auto_id, numero, estrato FROM amostra ORDER BY ordem")
        return [dict(zip(("chave_ai", "auto_id", "numero", "estrato"), l)) for l in cur]

    def gravar_arquivos(self, numero: str, arquivos: list) -> None:
        with self.con:
            self.con.execute("DELETE FROM arquivo WHERE numero = ?", (numero,))
            self.con.executemany(
                """INSERT INTO arquivo (numero, ordem, id_documento, sei, titulo, categoria, motivo,
                       status, tipo, arquivo, texto, paginas, caracteres, erro, baixado_em, unidade)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                [(numero, a.ordem, a.id_documento, a.sei, a.titulo, a.categoria, a.motivo,
                  a.status, a.tipo, a.arquivo, a.texto, a.paginas, a.caracteres, a.erro, _agora(),
                  a.unidade)
                 for a in arquivos if a.selecionado])

    def atualizar_arquivo(self, numero: str, ordem: int, **campos) -> None:
        colunas = ", ".join(f"{c} = ?" for c in campos)
        with self.con:
            self.con.execute(f"UPDATE arquivo SET {colunas} WHERE numero = ? AND ordem = ?",
                             (*campos.values(), numero, ordem))

    def contagem(self) -> dict[str, int]:
        return dict(self.con.execute(
            "SELECT status, count(*) FROM processo GROUP BY status ORDER BY 2 DESC"))

    def reservar_inclusao(self, numero: str, serie: str, unidade: str | None) -> bool:
        """Marca a tentativa de incluir o documento antes do Salvar. False se já houve
        uma: a reserva não se desfaz sozinha, quem supervisiona confere a árvore."""
        with self.con:
            cursor = self.con.execute(
                "INSERT OR IGNORE INTO inclusao(numero, serie, estado, unidade, tentado_em) "
                "VALUES (?, ?, 'em_conferencia', ?, ?)", (numero, serie, unidade, _agora()))
        return cursor.rowcount == 1

    def estado_inclusao(self, numero: str, serie: str) -> str | None:
        linha = self.con.execute("SELECT estado FROM inclusao WHERE numero = ? AND serie = ?",
                                 (numero, serie)).fetchone()
        return linha[0] if linha else None

    def concluir_inclusao(self, numero: str, serie: str, documento: str) -> None:
        with self.con:
            self.con.execute("UPDATE inclusao SET estado = 'ok', documento = ? WHERE numero = ? AND serie = ?",
                             (documento, numero, serie))
