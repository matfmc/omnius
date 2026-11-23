"""Diário de bordo: a mesma linha vai para a janela de comando e para o arquivo que o painel lê.

Este arquivo é o contrato entre os programas e o painel. Cada projeto leva uma cópia dele
(não há dependência entre os projetos) e usa assim:

    diario = Diario("agamemnon", pasta_de_logs, tarefa="Lista da caixa EI CT Itaituba",
                    caixa="EI CT Itaituba", caixa_padrao="Auto de Infração", unidade="processos",
                    etapas=["Entrar no SEI", "Ler a lista", "Gravar o CSV"])
    diario.inicio("entrando no SEI", etapa=0)
    diario.diga("página 12 de 20 lida", etapa=1, feitos=1200, total=1983)
    diario.diga("registro fora do schema", nivel="erro")
    diario.fim("1.983 processos gravados", feitos=1983, total=1983)

Na tela sai `17:30:31 página 12 de 20 lida`. No arquivo `eventos-AAAA-MM-DD.jsonl` sai a mesma
linha em JSON, com os números. Só `texto` é obrigatório: sem números, a rodada aparece no painel
apenas como terminal; com `feitos` e `total`, ganha barra, velocidade e previsão.

Campos de um evento:

    ts        data e hora local, ISO                 (preenchido aqui)
    projeto   nome curto do programa                 (fixo da rodada)
    rodada    identificador desta execução           (fixo da rodada)
    texto     a linha, como aparece na janela
    nivel     info | ok | aviso | erro
    estado    inicio | fim | falhou                  (só no primeiro e no último evento)
    tarefa    o que a rodada faz, em palavras simples
    caixa, caixa_padrao   a caixa do SEI em uso e a padrão do programa
    unidade   o que é contado: processos, documentos, páginas...
    feitos, total, erros  números do andamento
    etapas    lista com os passos da tarefa;  etapa: índice do passo atual
    contadores  números próprios do trabalho, ex.: {"campos gravados": 514}
    destino   onde a rodada está salvando
    sem_sinal_apos  segundos de silêncio até o painel avisar "sem sinal" (padrão 180)

Gravar o diário nunca derruba o trabalho: se o arquivo não puder ser escrito, a linha sai só
na tela.
"""
from __future__ import annotations

import json
import os
from datetime import datetime
from pathlib import Path

NIVEIS = ("info", "ok", "aviso", "erro")


class Diario:
    def __init__(self, projeto: str, pasta: str | Path, *, eco: bool = True, **fixos):
        self.projeto = projeto
        self.pasta = Path(pasta)
        self.eco = eco
        self.rodada = f"{datetime.now():%Y%m%d-%H%M%S}-{os.getpid()}"
        # O que vale para a rodada toda vai em todos os eventos: o painel pode começar a
        # ler de qualquer linha.
        self.fixos = {k: v for k, v in fixos.items() if v is not None}

    def diga(self, texto: str, *, nivel: str = "info", eco: bool | None = None, **campos) -> None:
        agora = datetime.now()
        if self.eco if eco is None else eco:
            print(f"{agora:%H:%M:%S} {texto}", flush=True)
        evento = {"ts": agora.isoformat(timespec="seconds"), "projeto": self.projeto, "rodada": self.rodada,
                  **self.fixos, "texto": texto, "nivel": nivel if nivel in NIVEIS else "info",
                  **{k: v for k, v in campos.items() if v is not None}}
        try:
            self.pasta.mkdir(parents=True, exist_ok=True)
            with (self.pasta / f"eventos-{agora:%Y-%m-%d}.jsonl").open("a", encoding="utf-8") as f:
                f.write(json.dumps(evento, ensure_ascii=False, default=str) + "\n")
        except OSError:
            pass

    def inicio(self, texto: str, **campos) -> None:
        self.diga(texto, estado="inicio", **campos)

    def fim(self, texto: str, *, ok: bool = True, **campos) -> None:
        self.diga(texto, nivel="ok" if ok else "erro", estado="fim" if ok else "falhou", **campos)
