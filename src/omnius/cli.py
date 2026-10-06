"""Linha de comando do Omnius.

    omnius login                       testa o login e a troca para a unidade
    omnius arvore --limite 200         coleta as árvores dos processos pendentes
    omnius reprocessar                 relê as árvores guardadas, sem ir ao SEI
    omnius validar                     relatório de conferência em dados/relatorios/

Saída pensada para ser lida por quem supervisiona (e pelo Claude): uma linha por
processo na tela e o mesmo evento em JSONL em logs/.
"""
from __future__ import annotations

import gzip
import json
import time
from datetime import datetime
from pathlib import Path
from typing import Annotated, Optional

import typer

from . import arvore as arvore_mod
from . import gaijul, relatorio
from .config import Config, carregar
from .estado import Banco
from .sei import ClienteSEI, ErroSEI, SessaoExpirada

app = typer.Typer(no_args_is_help=True, add_completion=False,
                  help="Coleta do SEI do ICMBio para completar os autos do GAIJUL.")


class Registro:
    """Eventos em JSONL, um arquivo por dia em logs/."""

    def __init__(self, cfg: Config):
        cfg.logs.mkdir(parents=True, exist_ok=True)
        self.arquivo = cfg.logs / f"omnius-{datetime.now():%Y-%m-%d}.jsonl"

    def __call__(self, evento: str, **dados) -> None:
        linha = {"ts": datetime.now().isoformat(timespec="seconds"), "evento": evento, **dados}
        with self.arquivo.open("a", encoding="utf-8") as f:
            f.write(json.dumps(linha, ensure_ascii=False) + "\n")


def _salvar_brutos(cfg: Config, numero: str, paginas: list[str]) -> None:
    pasta = cfg.dados / "brutos" / "arvore"
    pasta.mkdir(parents=True, exist_ok=True)
    conteudo = {"numero": numero, "coletado_em": datetime.now().isoformat(timespec="seconds"),
                "paginas": paginas}
    with gzip.open(pasta / f"{numero}.json.gz", "wt", encoding="utf-8") as f:
        json.dump(conteudo, f, ensure_ascii=False)


@app.command()
def login() -> None:
    """Testa o login no SEI e a troca para a unidade do .env."""
    cfg = carregar()
    cliente = ClienteSEI(cfg)
    try:
        cliente.login()
    except ErroSEI as e:
        typer.echo(f"falhou: {e}", err=True)
        raise typer.Exit(1)
    finally:
        cliente.fechar()
    typer.echo(f"ok: logado no SEI, unidade {cliente.unidade_atual}")


@app.command()
def arvore(
    limite: Annotated[int, typer.Option(help="Máximo de processos nesta rodada (0 = todos).")] = 200,
    aleatorio: Annotated[bool, typer.Option(help="Sorteia os processos em vez da ordem numérica.")] = False,
    numero: Annotated[Optional[list[str]], typer.Option(help="Coleta só estes processos (repetível).")] = None,
    refazer: Annotated[Optional[list[str]], typer.Option(help="Status a coletar de novo: erro, nao_encontrado, ok.")] = None,
    pausa: Annotated[Optional[float], typer.Option(help="Segundos entre requisições (padrão: OMNIUS_PAUSA).")] = None,
    max_erros_seguidos: Annotated[int, typer.Option(help="Para a rodada após tantos erros seguidos.")] = 5,
) -> None:
    """Pesquisa cada processo do GAIJUL no SEI e grava a árvore de documentos."""
    cfg = carregar()
    banco = Banco(cfg.banco)
    registrar = Registro(cfg)

    if numero:
        alvos = [n for n in ("".join(c for c in x if c.isdigit()) for x in numero) if n]
        banco.importar(alvos)
    else:
        novos = banco.importar(gaijul.processos(cfg.gaijul_dsn))
        if novos:
            typer.echo(f"{novos} processos novos do GAIJUL na fila")
        alvos = banco.a_coletar(limite or None, aleatorio, refazer or [])
    if not alvos:
        typer.echo("nada a coletar")
        return

    cliente = ClienteSEI(cfg, pausa)
    erros_seguidos = 0
    inicio = time.monotonic()
    try:
        cliente.login()
        registrar("inicio", processos=len(alvos), unidade=cliente.unidade_atual)
        typer.echo(f"logado, unidade {cliente.unidade_atual}; {len(alvos)} processos nesta rodada")
        for i, num in enumerate(alvos, 1):
            t0, req0 = time.monotonic(), cliente.requisicoes
            try:
                try:
                    arv = cliente.abrir_processo(num)
                except SessaoExpirada:
                    registrar("relogin", numero=num)
                    cliente.login()
                    arv = cliente.abrir_processo(num)
            except Exception as e:  # registra e segue; erros seguidos param a rodada
                ms, req = int((time.monotonic() - t0) * 1000), cliente.requisicoes - req0
                erro = f"{type(e).__name__}: {e}"
                banco.marcar(num, "erro", ms=ms, requisicoes=req, erro=erro)
                registrar("processo", numero=num, status="erro", ms=ms, req=req, erro=erro)
                typer.echo(f"[{i}/{len(alvos)}] {num} ERRO {erro}")
                erros_seguidos += 1
                if erros_seguidos >= max_erros_seguidos:
                    typer.echo(f"parando: {erros_seguidos} erros seguidos", err=True)
                    registrar("parada", motivo="erros seguidos", erros=erros_seguidos)
                    raise typer.Exit(2)
                continue

            erros_seguidos = 0
            ms, req = int((time.monotonic() - t0) * 1000), cliente.requisicoes - req0
            if arv is None:
                banco.marcar(num, "nao_encontrado", ms=ms, requisicoes=req)
                registrar("processo", numero=num, status="nao_encontrado", ms=ms, req=req)
                typer.echo(f"[{i}/{len(alvos)}] {num} não encontrado")
                continue
            _salvar_brutos(cfg, num, arv.paginas)
            banco.gravar_arvore(num, arv, ms, req)
            registrar("processo", numero=num, status="ok", docs=len(arv.documentos),
                      esperados=arv.esperados, ms=ms, req=req)
            aviso = "" if len(arv.documentos) == arv.esperados else f" (pastas declaram {arv.esperados})"
            typer.echo(f"[{i}/{len(alvos)}] {num} ok {len(arv.documentos)} docs{aviso} {req} req {ms} ms")
    finally:
        cliente.fechar()
        duracao = int(time.monotonic() - inicio)
        registrar("fim", segundos=duracao, contagem=banco.contagem())
        typer.echo(f"fim da rodada em {duracao} s; situação geral: {banco.contagem()}")
        banco.fechar()


@app.command()
def reprocessar() -> None:
    """Relê as árvores guardadas em dados/brutos/ (sem ir ao SEI), depois de mudar
    a leitura ou a classificação."""
    cfg = carregar()
    banco = Banco(cfg.banco)
    pasta = cfg.dados / "brutos" / "arvore"
    feitos, falhas = 0, []
    try:
        for (num,) in banco.con.execute("SELECT numero FROM processo WHERE status = 'ok'").fetchall():
            try:
                with gzip.open(pasta / f"{num}.json.gz", "rt", encoding="utf-8") as f:
                    banco.regravar_documentos(num, arvore_mod.remontar(json.load(f)["paginas"]))
                feitos += 1
            except Exception as e:
                falhas.append(f"{num}: {type(e).__name__}: {e}")
    finally:
        banco.fechar()
    typer.echo(f"reprocessados: {feitos}; falhas: {len(falhas)}")
    for f in falhas[:20]:
        typer.echo(f"  {f}")


@app.command()
def validar() -> None:
    """Gera o relatório de conferência da coleta das árvores."""
    cfg = carregar()
    banco = Banco(cfg.banco)
    try:
        dados = relatorio.gerar(banco)
    finally:
        banco.fechar()
    pasta = cfg.dados / "relatorios"
    pasta.mkdir(parents=True, exist_ok=True)
    arquivo = pasta / f"arvore-{datetime.now():%Y%m%d-%H%M}.json"
    arquivo.write_text(json.dumps(dados, ensure_ascii=False, indent=2), encoding="utf-8")

    a, c = dados["arvore"], dados["conferencias"]
    typer.echo(f"processos: {dados['processos']}")
    typer.echo(f"documentos: {a['documentos']} (mediana {a['docs_por_processo']['mediana']} por processo, "
               f"{a['requisicoes_mediana']} req, {a['ms_mediana']} ms)")
    typer.echo(f"processo aberto diferente do pesquisado: {c['processo_aberto_diferente']['qtd']}")
    typer.echo(f"docs diferente do declarado nas pastas: {c['docs_diferente_de_esperados']['qtd']}")
    typer.echo(f"processos ok sem decisão identificada: {dados['processos_ok_sem_decisao']}")
    for cat, v in dados["categorias"].items():
        typer.echo(f"  {cat}: {v['processos']} processos, {v['documentos']} documentos")
    typer.echo(f"relatório completo: {arquivo}")


if __name__ == "__main__":
    app()
