"""Diário de bordo: a mesma linha vai para a janela de comando e para o arquivo que o painel lê.

Este arquivo é o contrato entre os programas e o painel. Cada projeto leva uma cópia dele
(não há dependência entre os projetos) e usa assim:

    diario = Diario("agamemnon", pasta_de_logs, tarefa="Lista da caixa EI CT Itaituba",
                    caixa="EI CT Itaituba", caixa_padrao="Auto de Infração", unidade="processos",
                    etapas=["Entrar no SEI", "Ler a lista", "Gravar o CSV"])
    diario.inicio("entrando no SEI", etapa=0)
    diario.andamento("página 12 de 20", etapa=1, feitos=1200, total=1983)
    diario.diga("registro fora do schema", nivel="erro")
    diario.fim("1.983 processos gravados", feitos=1983, total=1983)

`diga` escreve uma linha na janela (`17:30:31 texto`). `andamento` é para o que se repete
muitas vezes: na janela, uma linha só, que se atualiza no lugar, com barra e porcentagem;
assim a janela não vira uma lista sem fim. `detalhe` mostra, embaixo da barra, o que está
sendo feito agora (o documento que está baixando, por exemplo), sem mexer na barra. Com
`canal`, cada frente de trabalho (cada sessão do SEI) tem a sua linha fixa, em vez de todas
disputarem a mesma. No arquivo `eventos-AAAA-MM-DD.jsonl` as duas
gravam uma linha em JSON por chamada, e é esse arquivo que o painel lê.

Só `texto` é obrigatório: sem números, a rodada aparece no painel apenas como terminal; com
`feitos` e `total`, ganha barra, velocidade e previsão.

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
    config    configuração em vigor, sem segredos, ex.: {"Pausa entre requisições": "0,2 s"}
    destino   onde a rodada está salvando
    sem_sinal_apos  segundos de silêncio até o painel avisar "sem sinal" (padrão 180)
    chamador, rodada_chamador   quem chamou este programa (preenchido aqui; ver abaixo)
    sem_linha     True quando o evento só atualiza os números (uma exportação com milhares de
                  itens, por exemplo): o painel move a barra, mas não põe a linha no terminal
    acumulados    totais que só crescem durante a rodada, ex.: {"documentos": 812, "MB": 96.4}.
                  O painel calcula o ritmo de cada um (documentos/s, MB/s) pelos últimos segundos
    canal         a frente de trabalho que fala (o número da sessão do SEI): o painel mostra,
                  no cartão, uma linha por canal com o que cada um faz agora
    eco_do_motor  True quando o agente só repete o que o motor já contou: o painel aproveita
                  os números e as etapas, mas não mostra a linha duas vezes

Um programa que serve de motor a outro (o Omnius, chamado pelo Agamemnon) grava o próprio
diário. Para o painel saber de quem é o trabalho, quem chama passa `diario.para_filho()` no
ambiente do processo filho; o `Diario` do filho lê essas variáveis sozinho.

Gravar o diário nunca derruba o trabalho: se o arquivo não puder ser escrito, a linha sai só
na tela. Pode ser usado de várias threads ao mesmo tempo (várias sessões do SEI): cada chamada
escreve a linha inteira, sem misturar com a de outra.
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import threading
from datetime import datetime
from pathlib import Path

NIVEIS = ("info", "ok", "aviso", "erro")
CHAMADOR, RODADA_CHAMADOR = "DIARIO_CHAMADOR", "DIARIO_RODADA_CHAMADOR"


def linha_de_andamento(hora: str, texto: str, feitos=None, total=None, largura: int = 100) -> str:
    """A linha única da janela: hora, barra e porcentagem (se houver números) e o texto,
    cortada para caber numa linha só."""
    partes = [hora]
    if isinstance(feitos, (int, float)) and isinstance(total, (int, float)) and total > 0:
        fracao = max(0.0, min(1.0, feitos / total))
        cheio = int(20 * fracao)
        partes.append("[" + "█" * cheio + "░" * (20 - cheio) + f"] {100 * fracao:3.0f}%")
    partes.append(texto)
    linha = " ".join(partes)
    return linha if len(linha) <= largura else linha[:max(0, largura - 1)] + "…"


def _ligar_ansi() -> None:
    """No Windows, liga no console os códigos de cursor que a barra de duas linhas usa."""
    if os.name != "nt":
        return
    try:
        import ctypes
        k = ctypes.windll.kernel32
        h = k.GetStdHandle(-11)
        modo = ctypes.c_uint32()
        if k.GetConsoleMode(h, ctypes.byref(modo)):
            k.SetConsoleMode(h, modo.value | 0x0004)
    except Exception:
        pass


class Diario:
    def __init__(self, projeto: str, pasta: str | Path, *, eco: bool = True, **fixos):
        self.projeto = projeto
        self.pasta = Path(pasta)
        self.eco = eco
        self.rodada = f"{datetime.now():%Y%m%d-%H%M%S}-{os.getpid()}"
        # O que vale para a rodada toda vai em todos os eventos: o painel pode começar a
        # ler de qualquer linha.
        self.fixos = {k: v for k, v in fixos.items() if v is not None}
        if os.environ.get(CHAMADOR):
            self.fixos["chamador"] = os.environ[CHAMADOR]
            self.fixos["rodada_chamador"] = os.environ.get(RODADA_CHAMADOR, "")
        self._aberta = False   # há um bloco de andamento (barra + detalhe) aberto na janela
        self._barra = ""       # a linha da barra, como foi desenhada da última vez
        self._desenhadas = 0   # quantas linhas de detalhe já ocupam a janela
        self._detalhes: dict = {}   # as linhas de baixo, uma por canal (a sessão, por exemplo)
        _ligar_ansi()
        self._trava = threading.RLock()

    def para_filho(self) -> dict[str, str]:
        """Variáveis de ambiente para um programa chamado por este: o diário dele passa a
        dizer de quem é o trabalho."""
        return {CHAMADOR: self.projeto, RODADA_CHAMADOR: self.rodada}

    # -- janela ----------------------------------------------------------------

    def _fechar_linha(self) -> None:
        """Deixa a barra e o detalhe como estão e põe o cursor abaixo deles."""
        if self._aberta:
            print("\n" * self._desenhadas, flush=True)
            self._aberta, self._barra, self._detalhes, self._desenhadas = False, "", {}, 0

    def _desenhar(self) -> None:
        """Barra na primeira linha e uma linha por canal embaixo; o cursor volta para a primeira."""
        tamanho = shutil.get_terminal_size((100, 30))
        largura = tamanho.columns - 1
        corta = lambda t: t if len(t) <= largura else t[:max(0, largura - 1)] + "…"
        # Só o que cabe na janela: subir o cursor além da tela bagunçaria tudo.
        linhas = [self._detalhes[c] for c in sorted(self._detalhes, key=str)][:max(0, tamanho.lines - 3)]
        saida = "\r\x1b[K" + corta(self._barra)
        for linha in linhas:
            saida += "\n\x1b[K" + corta(linha)
        if linhas:
            saida += f"\x1b[{len(linhas)}A\r"
        print(saida, end="", flush=True)
        self._aberta, self._desenhadas = True, max(self._desenhadas, len(linhas))

    def _gravar(self, agora: datetime, texto: str, nivel: str, campos: dict) -> None:
        evento = {"ts": agora.isoformat(timespec="seconds"), "projeto": self.projeto, "rodada": self.rodada,
                  **self.fixos, "texto": texto, "nivel": nivel if nivel in NIVEIS else "info",
                  **{k: v for k, v in campos.items() if v is not None}}
        try:
            self.pasta.mkdir(parents=True, exist_ok=True)
            with (self.pasta / f"eventos-{agora:%Y-%m-%d}.jsonl").open("a", encoding="utf-8") as f:
                f.write(json.dumps(evento, ensure_ascii=False, default=str) + "\n")
        except OSError:
            pass

    # -- o que os programas chamam ---------------------------------------------

    def diga(self, texto: str, *, nivel: str = "info", eco: bool | None = None, **campos) -> None:
        """Uma linha na janela e um evento no arquivo."""
        with self._trava:
            agora = datetime.now()
            if self.eco if eco is None else eco:
                self._fechar_linha()
                print(f"{agora:%H:%M:%S} {texto}", flush=True)
            self._gravar(agora, texto, nivel, campos)

    def andamento(self, texto: str, **campos) -> None:
        """Para o que se repete: na janela, a mesma linha se atualiza no lugar; no arquivo,
        um evento por chamada. Fora de um terminal (saída redirecionada), nada vai à tela."""
        with self._trava:
            agora = datetime.now()
            if self.eco and sys.stdout.isatty():
                self._barra = linha_de_andamento(f"{agora:%H:%M:%S}", texto, campos.get("feitos"), campos.get("total"), 10_000)
                self._desenhar()
            self._gravar(agora, texto, "info", campos)

    def detalhe(self, texto: str, *, canal=None, **campos) -> None:
        """O que está sendo feito agora, embaixo da barra (que não se mexe). Cada `canal` tem a
        sua linha fixa: com 8 sessões, são 8 linhas, e cada sessão atualiza só a dela. No
        arquivo, um evento por chamada, como qualquer outra linha."""
        with self._trava:
            agora = datetime.now()
            if self.eco and sys.stdout.isatty():
                self._barra = self._barra or f"{agora:%H:%M:%S} em andamento"
                self._detalhes[canal if canal is not None else ""] = f"         {texto}"
                self._desenhar()
            self._gravar(agora, texto, "info", {**campos, "canal": canal})

    def inicio(self, texto: str, **campos) -> None:
        self.diga(texto, estado="inicio", **campos)

    def fim(self, texto: str, *, ok: bool = True, **campos) -> None:
        self.diga(texto, nivel="ok" if ok else "erro", estado="fim" if ok else "falhou", **campos)
