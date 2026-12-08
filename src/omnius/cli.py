"""Linha de comando do Omnius: navega no SEI e coleta os processos.

    omnius --unidade SIGLA <comando>   escolhe a caixa (padrão: SEI_UNIDADE do .env)
    omnius config                      mostra a configuração em vigor, sem segredos
    omnius login                       testa o login e a troca para a unidade
    omnius caixa                       lista os processos abertos na caixa, sem abrir nenhum
    omnius arvore --limite 200         coleta as árvores dos processos pendentes
    omnius historico --lista arq       coleta o histórico completo (andamentos) dos processos
    omnius reprocessar                 relê as árvores guardadas, sem ir ao SEI
    omnius validar                     relatório de conferência em dados/relatorios/
    omnius documentos --todos          baixa os documentos selecionados e extrai o texto
    omnius ocr                         OCR (Docker) dos PDFs que vieram só com imagem
    omnius --unidade X incluir-documento --tipo T --lista arq
                                       confere a inclusão de documento (--gravar: cria)

Saída pensada para ser lida por quem supervisiona (e pelo Claude): uma linha por
processo na tela e o mesmo evento em JSONL em logs/.
"""

from __future__ import annotations

import dataclasses
import getpass
import gzip
import json
import subprocess
import sys
import threading
import time
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta
from pathlib import Path
from typing import Annotated, Optional

import typer

from . import arvore as arvore_mod
from . import classificar as classificar_mod
from . import documentos as documentos_mod
from . import gaijul, relatorio
from . import historico as historico_mod
from . import ocr as ocr_mod
from .config import RAIZ, UNIDADE_PADRAO, Config, carregar
from .diario import Diario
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


_opcoes: dict[str, str | None] = {"unidade": None}


@app.callback()
def _principal(
    unidade: Annotated[Optional[str], typer.Option(
        help=f"Caixa (sigla da unidade do SEI) em que navegar. Padrão: SEI_UNIDADE do .env "
             f"ou '{UNIDADE_PADRAO}'.")] = None,
) -> None:
    _opcoes["unidade"] = unidade


def _versao() -> str:
    try:
        r = subprocess.run(["git", "-C", str(RAIZ), "rev-parse", "--short", "HEAD"],
                           capture_output=True, text=True, timeout=5)
        return r.stdout.strip() or "desconhecida"
    except (OSError, subprocess.SubprocessError):
        return "desconhecida"


def _retrato_config(cfg: Config, **extras) -> dict[str, str]:
    """A configuração em vigor, para mostrar a quem acompanha. Nunca leva segredo: do login
    só diz se está guardado, sem usuário nem senha."""
    itens = {
        "Endereço do SEI": cfg.sei_url,
        "Caixa": cfg.sei_unidade,
        "Pausa entre requisições": f"{cfg.pausa:g} s".replace(".", ","),
        "Caixas extras (documento restrito)": ", ".join(cfg.sei_unidades_extra) or "nenhuma",
        "Pasta de dados": str(cfg.dados),
        "Login guardado": "sim" if cfg.sei_usuario and cfg.sei_senha else "não: pede na janela",
        "Versão": _versao(),
    }
    itens.update({k: str(v) for k, v in extras.items() if v is not None})
    return itens


def _publicar_config() -> dict[str, str]:
    """Grava em logs/motor.json a configuração geral (a do .env, sem as opções da linha de
    comando), que o painel web lê e mostra. O painel não lê o .env nem altera nada."""
    cfg = carregar()
    itens = _retrato_config(cfg)
    try:
        cfg.logs.mkdir(parents=True, exist_ok=True)
        (cfg.logs / "motor.json").write_text(json.dumps(
            {"visto": f"{datetime.now():%d/%m %H:%M}", "config": itens}, ensure_ascii=False, indent=1),
            encoding="utf-8")
    except OSError:
        pass
    return itens


def _config_sei(comando: str) -> Config:
    """Configuração dos comandos que navegam no SEI: mostra sempre a caixa em uso,
    avisa quando não é a padrão e pede o login a quem supervisiona se o .env não o tem."""
    cfg = carregar(_opcoes["unidade"])
    typer.echo(f"CAIXA EM USO: {cfg.sei_unidade}", err=True)
    if cfg.sei_unidade != UNIDADE_PADRAO:
        typer.echo(f"ATENÇÃO: caixa diferente da padrão ({UNIDADE_PADRAO}). O que a sessão vê e "
                   f"pode abrir muda com a caixa; confirme que é esta mesmo.", err=True)
    if not (cfg.sei_usuario and cfg.sei_senha):
        if not sys.stdin.isatty():
            typer.echo("falhou: sem login do SEI no .env e sem terminal para pedir a quem "
                       "supervisiona; rode numa janela visível", err=True)
            raise typer.Exit(1)
        typer.echo("Login do SEI (digitado por quem supervisiona; não é gravado):", err=True)
        usuario = cfg.sei_usuario or typer.prompt("  usuário", err=True)
        senha = cfg.sei_senha or getpass.getpass("  senha: ")
        cfg = dataclasses.replace(cfg, sei_usuario=usuario, sei_senha=senha)
    Registro(cfg)("sessao", comando=comando, unidade=cfg.sei_unidade)
    _publicar_config()
    return cfg


def _nome_de_pasta(sigla: str) -> str:
    """A sigla da caixa como nome de pasta no Windows (ex.: 'EI CT Itaituba')."""
    return "".join("_" if c in '<>:"/\\|?*' else c for c in sigla).strip() or "caixa"


def _duracao(segundos: float) -> str:
    h, resto = divmod(int(segundos), 3600)
    if h:
        return f"{h}h{resto // 60:02d}"
    return f"{resto // 60} min" if resto >= 60 else f"{resto} s"


def _salvar_brutos(cfg: Config, numero: str, paginas: list[str]) -> None:
    pasta = cfg.dados / "brutos" / "arvore"
    pasta.mkdir(parents=True, exist_ok=True)
    conteudo = {"numero": numero, "coletado_em": datetime.now().isoformat(timespec="seconds"),
                "paginas": paginas}
    with gzip.open(pasta / f"{numero}.json.gz", "wt", encoding="utf-8") as f:
        json.dump(conteudo, f, ensure_ascii=False)


@app.command()
def config() -> None:
    """Mostra a configuração em vigor, sem segredos, e a publica para o painel web."""
    for rotulo, valor in _publicar_config().items():
        typer.echo(f"{rotulo + ':':38} {valor}")
    if _opcoes["unidade"]:
        typer.echo(f"\nNesta chamada, com --unidade, a caixa seria: {_opcoes['unidade']}")


@app.command()
def login() -> None:
    """Testa o login no SEI e a troca para a caixa em uso."""
    cfg = _config_sei("login")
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
def caixa(
    eventos: Annotated[bool, typer.Option(
        help="Saída em JSONL (um evento por linha), para outro programa mostrar o andamento.")] = False,
    pausa: Annotated[Optional[float], typer.Option(help="Segundos entre requisições (padrão: OMNIUS_PAUSA).")] = None,
) -> None:
    """Lista os processos abertos na caixa (tela de Controle de Processos), sem abrir nenhum."""
    cfg = _config_sei("caixa")
    registrar = Registro(cfg)
    agora = datetime.now()
    pasta = cfg.dados / "caixas" / _nome_de_pasta(cfg.sei_unidade)
    arq_lista = pasta / f"processos-{agora:%Y-%m-%d-%H%M%S}.json"
    arq_bruto = cfg.dados / "brutos" / "controle" / f"{_nome_de_pasta(cfg.sei_unidade)}-{agora:%Y-%m-%d-%H%M%S}.json.gz"

    # O diário é a linha simples da janela e, ao mesmo tempo, o que o painel web lê. Com
    # --eventos a saída é só o JSONL para quem chamou, e o diário vai apenas para o arquivo.
    diario = Diario("omnius", cfg.logs, eco=not eventos, tarefa=f"Lista da caixa {cfg.sei_unidade}",
                    caixa=cfg.sei_unidade, caixa_padrao=UNIDADE_PADRAO, unidade="processos",
                    etapas=["Entrar no SEI", "Abrir a caixa", "Ler as páginas"])

    def avisar(evento: str, texto: str, painel: dict | None = None, **dados) -> None:
        registrar(evento, **dados)
        if eventos:
            typer.echo(json.dumps({"evento": evento, **dados}, ensure_ascii=False))
            sys.stdout.flush()
        # O que se repete (entrar, abrir, cada página) ocupa uma linha só na janela.
        (diario.andamento if evento in ("login", "sessao_ok", "pagina") else diario.diga)(texto, **(painel or {}))

    inicio = time.monotonic()
    cliente = ClienteSEI(cfg, pausa)
    processos: dict[str, str] = {}  # id do SEI -> número; o dicionário tira repetidos
    brutos: list[str] = []
    total = paginas = 0
    try:
        em_vigor = _retrato_config(cfg if pausa is None else dataclasses.replace(cfg, pausa=pausa))
        avisar("login", f"entrando no SEI ({cfg.sei_url})...", {"estado": "inicio", "etapa": 0, "config": em_vigor},
               url=cfg.sei_url, unidade=cfg.sei_unidade)
        cliente.login()
        avisar("sessao_ok", f"sessão aberta na caixa {cliente.unidade_atual}; só a tela de "
               f"controle de processos será pedida", {"etapa": 1}, unidade=cliente.unidade_atual)
        t0 = time.monotonic()
        for pagina, html in cliente.listar_caixa():
            brutos.append(html)
            novos = [p.numero for p in pagina.processos if p.id not in processos]
            processos.update({p.id: p.numero for p in pagina.processos})
            total, paginas = pagina.total, pagina.paginas
            ms = int((time.monotonic() - t0) * 1000)
            avisar("pagina", f"[página {pagina.numero + 1}/{paginas}] {len(pagina.processos)} processos "
                   f"· {len(processos)} de {total} lidos · {ms} ms",
                   {"etapa": 2, "feitos": len(processos), "total": total,
                    "contadores": {"requisições": cliente.requisicoes}},
                   pagina=pagina.numero + 1, paginas=paginas, na_pagina=len(pagina.processos),
                   lidos=len(processos), total=total, ms=ms, novos=novos)
            t0 = time.monotonic()
    except ErroSEI as e:
        avisar("erro", f"falhou: {e}", {"nivel": "erro", "estado": "falhou"}, mensagem=str(e))
        raise typer.Exit(1)
    finally:
        cliente.fechar()

    confere = len(processos) == total
    pasta.mkdir(parents=True, exist_ok=True)
    arq_bruto.parent.mkdir(parents=True, exist_ok=True)
    coletado_em = agora.isoformat(timespec="seconds")
    with gzip.open(arq_bruto, "wt", encoding="utf-8") as f:
        json.dump({"unidade": cliente.unidade_atual, "coletado_em": coletado_em, "paginas": brutos},
                  f, ensure_ascii=False)
    arq_lista.write_text(json.dumps({
        "unidade": cliente.unidade_atual, "coletado_em": coletado_em, "total_declarado": total,
        "lidos": len(processos), "confere": confere,
        "processos": [{"id": i, "numero": n} for i, n in processos.items()],
    }, ensure_ascii=False, indent=1), encoding="utf-8")
    segundos = round(time.monotonic() - inicio, 1)
    avisar("fim", f"fim: {len(processos)} processos da caixa {cliente.unidade_atual} em {segundos} s, "
           f"{cliente.requisicoes} requisições",
           {"nivel": "ok" if confere else "erro", "estado": "fim" if confere else "falhou",
            "feitos": len(processos), "total": total, "destino": str(pasta),
            "contadores": {"requisições": cliente.requisicoes}},
           unidade=cliente.unidade_atual, lidos=len(processos), total=total, confere=confere,
           paginas=paginas, segundos=segundos, requisicoes=cliente.requisicoes,
           lista=str(arq_lista), bruto=str(arq_bruto))
    if not eventos:
        typer.echo(f"  lista: {arq_lista}\n  bruto: {arq_bruto}")
    if not confere:
        typer.echo(f"NÃO CONFERE: o SEI declara {total} registros e a leitura achou {len(processos)}. "
                   f"A caixa pode ter mudado durante a leitura; rode de novo.", err=True)
        raise typer.Exit(2)


@app.command()
def arvore(
    limite: Annotated[int, typer.Option(help="Máximo de processos nesta rodada (0 = todos).")] = 200,
    aleatorio: Annotated[bool, typer.Option(help="Sorteia os processos em vez da ordem numérica.")] = False,
    numero: Annotated[Optional[list[str]], typer.Option(help="Coleta só estes processos (repetível).")] = None,
    amostra: Annotated[bool, typer.Option(help="Coleta os processos da amostra que ainda não têm árvore.")] = False,
    refazer: Annotated[Optional[list[str]], typer.Option(help="Status a coletar de novo: erro, nao_encontrado, ok.")] = None,
    pausa: Annotated[Optional[float], typer.Option(help="Segundos entre requisições (padrão: OMNIUS_PAUSA).")] = None,
    max_erros_seguidos: Annotated[int, typer.Option(help="Para a rodada após tantos erros seguidos.")] = 5,
    paralelo: Annotated[int, typer.Option(help="Sessões do SEI trabalhando ao mesmo tempo.")] = 1,
    lista: Annotated[Optional[Path], typer.Option(
        help="Arquivo com um processo por linha. Só vai ao SEI o que ainda não tem árvore (ou está em --refazer).")] = None,
    resumido: Annotated[bool, typer.Option(
        help="Na janela, uma linha de andamento que se atualiza, em vez de uma linha por processo.")] = False,
) -> None:
    """Pesquisa cada processo no SEI (do GAIJUL, de --numero ou de --lista) e grava a árvore de documentos."""
    cfg = _config_sei("arvore")
    banco = Banco(cfg.banco)
    registrar = Registro(cfg)

    if lista:
        pedidos = list(dict.fromkeys(
            n for n in ("".join(c for c in l if c.isdigit()) for l in lista.read_text(encoding="utf-8-sig").splitlines()) if n))
        banco.importar(pedidos)
        status = dict(banco.con.execute("SELECT numero, status FROM processo"))
        alvos = [n for n in pedidos if status.get(n) != "ok" or "ok" in (refazer or [])]
        typer.echo(f"lista com {len(pedidos)} processos: {len(pedidos) - len(alvos)} já têm árvore, {len(alvos)} a coletar")
    elif numero:
        alvos = [n for n in ("".join(c for c in x if c.isdigit()) for x in numero) if n]
        banco.importar(alvos)
    elif amostra:
        coletados = {n for (n,) in banco.con.execute("SELECT numero FROM processo WHERE status = 'ok'")}
        alvos = list(dict.fromkeys(a["numero"] for a in banco.amostra() if a["numero"] not in coletados))
        banco.importar(alvos)
    else:
        novos = banco.importar(gaijul.processos(cfg.gaijul_dsn))
        if novos:
            typer.echo(f"{novos} processos novos do GAIJUL na fila")
        alvos = banco.a_coletar(limite or None, aleatorio, refazer or [])
    if not alvos:
        typer.echo("nada a coletar")
        return

    # Cada trabalhador tem a sua sessão do SEI; o banco e o log ficam só na thread
    # principal, que recebe os resultados à medida que saem.
    local = threading.local()
    clientes: list[ClienteSEI] = []
    trava = threading.Lock()

    def coletar(num: str):
        t0 = time.monotonic()
        cliente = getattr(local, "cliente", None)
        req0 = cliente.requisicoes if cliente else 0
        try:
            if cliente is None:
                cliente = ClienteSEI(cfg, pausa)
                with trava:
                    clientes.append(cliente)
                cliente.login()
                local.cliente = cliente
            try:
                arv = cliente.abrir_processo(num)
            except SessaoExpirada:
                cliente.login()
                arv = cliente.abrir_processo(num)
            erro = None
        except Exception as e:  # volta para a thread principal registrar
            arv, erro = None, f"{type(e).__name__}: {e}"
        req = (cliente.requisicoes if cliente else 0) - req0
        return num, arv, erro, int((time.monotonic() - t0) * 1000), req

    erros_seguidos = 0
    inicio = time.monotonic()
    contagem = {"ok": 0, "nao_encontrado": 0, "erro": 0}
    ultimo_resumo = inicio

    def resumo(i: int) -> str:
        decorrido = time.monotonic() - inicio
        taxa = i / decorrido if decorrido else 0
        falta = (len(alvos) - i) / taxa if taxa else 0
        fim = datetime.now() + timedelta(seconds=falta)
        return (f"── {i:,}/{len(alvos):,} ({100 * i / len(alvos):.1f}%) · {taxa:.1f} proc/s · "
                f"ok {contagem['ok']:,} · não encontrados {contagem['nao_encontrado']:,} · "
                f"erros {contagem['erro']:,} · faltam ~{_duracao(falta)} (termina por volta de {fim:%H:%M}) ──"
                ).replace(",", ".")

    registrar("inicio", processos=len(alvos), paralelo=paralelo)
    typer.echo(f"{len(alvos)} processos nesta rodada, {paralelo} sessões do SEI em paralelo")
    if not resumido:
        typer.echo("cada linha: [andamento] processo  resultado  documentos na árvore  requisições  tempo")
    # A mesma linha de cada processo vai para o diário, que o painel web lê.
    diario = Diario("omnius", cfg.logs, eco=resumido, tarefa=f"Árvore de {len(alvos)} processos",
                    caixa=cfg.sei_unidade, caixa_padrao=UNIDADE_PADRAO, unidade="processos")
    diario.inicio(f"{len(alvos)} processos nesta rodada, {paralelo} sessões do SEI em paralelo",
                  feitos=0, total=len(alvos), config=_retrato_config(
                      cfg if pausa is None else dataclasses.replace(cfg, pausa=pausa),
                      **{"Sessões em paralelo": paralelo}))
    parou = True

    def dizer(i: int, texto: str, nivel: str = "info") -> None:
        campos = dict(feitos=i, total=len(alvos), erros=contagem["erro"],
                      contadores={"abertos": contagem["ok"], "não encontrados": contagem["nao_encontrado"]})
        if not resumido:
            typer.echo(texto)
            diario.diga(texto, eco=False, nivel=nivel, **campos)
        elif nivel == "info":   # o que deu certo ocupa uma linha só, que se atualiza
            diario.andamento(texto, **campos)
        else:                   # erro e não encontrado ficam na janela
            diario.diga(texto, nivel=nivel, **campos)

    executor = ThreadPoolExecutor(max_workers=paralelo)
    futuros = [executor.submit(coletar, n) for n in alvos]
    try:
        for i, fut in enumerate(as_completed(futuros), 1):
            num, arv, erro, ms, req = fut.result()
            contagem["erro" if erro else "nao_encontrado" if arv is None else "ok"] += 1
            if not resumido and (i == len(alvos) or time.monotonic() - ultimo_resumo >= 20):
                typer.echo(resumo(i))
                ultimo_resumo = time.monotonic()
            if erro:  # registra e segue; erros seguidos param a rodada
                banco.marcar(num, "erro", ms=ms, requisicoes=req, erro=erro)
                registrar("processo", numero=num, status="erro", ms=ms, req=req, erro=erro)
                dizer(i, f"[{i}/{len(alvos)}] {num} ERRO {erro}", "erro")
                erros_seguidos += 1
                if erros_seguidos >= max_erros_seguidos:
                    typer.echo(f"parando: {erros_seguidos} erros seguidos", err=True)
                    registrar("parada", motivo="erros seguidos", erros=erros_seguidos)
                    raise typer.Exit(2)
                continue

            erros_seguidos = 0
            if arv is None:
                banco.marcar(num, "nao_encontrado", ms=ms, requisicoes=req)
                registrar("processo", numero=num, status="nao_encontrado", ms=ms, req=req)
                dizer(i, f"[{i}/{len(alvos)}] {num} não encontrado", "aviso")
                continue
            _salvar_brutos(cfg, num, arv.paginas)
            banco.gravar_arvore(num, arv, ms, req)
            registrar("processo", numero=num, status="ok", docs=len(arv.documentos),
                      esperados=arv.esperados, ms=ms, req=req)
            aviso = "" if len(arv.documentos) == arv.esperados else f" (pastas declaram {arv.esperados})"
            dizer(i, f"[{i}/{len(alvos)}] {num} ok {len(arv.documentos)} docs{aviso} {req} req {ms} ms")
        parou = False
    finally:
        for f in futuros:
            f.cancel()
        executor.shutdown(wait=True)
        for c in clientes:
            c.fechar()
        duracao = int(time.monotonic() - inicio)
        registrar("fim", segundos=duracao, contagem=banco.contagem())
        if not resumido:
            typer.echo(f"fim da rodada em {duracao} s; situação geral: {banco.contagem()}")
        diario.fim(f"fim da rodada em {duracao} s: {contagem['ok']} abertos, {contagem['nao_encontrado']} não "
                   f"encontrados, {contagem['erro']} erros" + (" (interrompida)" if parou else ""), ok=not parou,
                   erros=contagem["erro"])
        banco.fechar()



@app.command()
def historico(
    lista: Annotated[Path, typer.Option(help="Arquivo com um processo por linha.")],
    paralelo: Annotated[int, typer.Option(help="Sessões do SEI trabalhando ao mesmo tempo.")] = 1,
    pausa: Annotated[Optional[float], typer.Option(help="Segundos entre requisições (padrão: OMNIUS_PAUSA).")] = None,
    refazer: Annotated[bool, typer.Option(help="Coleta de novo os processos que já têm histórico guardado.")] = False,
    max_erros_seguidos: Annotated[int, typer.Option(help="Para a rodada após tantos erros seguidos.")] = 5,
) -> None:
    """Abre cada processo da lista e guarda o histórico completo (Consultar Andamento)."""
    cfg = _config_sei("historico")
    registrar = Registro(cfg)
    pasta = cfg.dados / "brutos" / "historico"
    pasta.mkdir(parents=True, exist_ok=True)
    pedidos = list(dict.fromkeys(
        n for n in ("".join(c for c in l if c.isdigit()) for l in lista.read_text(encoding="utf-8-sig").splitlines()) if n))
    # Retomável: o histórico guardado é o próprio marcador de "feito".
    alvos = [n for n in pedidos if refazer or not (pasta / f"{n}.json.gz").exists()]
    typer.echo(f"lista com {len(pedidos)} processos: {len(pedidos) - len(alvos)} já têm histórico, {len(alvos)} a coletar")
    if not alvos:
        return

    local = threading.local()
    clientes: list[ClienteSEI] = []
    trava = threading.Lock()

    def coletar(num: str):
        t0 = time.monotonic()
        try:
            cliente = getattr(local, "cliente", None)
            if cliente is None:
                cliente = ClienteSEI(cfg, pausa)
                with trava:
                    clientes.append(cliente)
                cliente.login()
                local.cliente = cliente
            try:
                paginas = cliente.historico_do_processo(num)
            except SessaoExpirada:
                cliente.login()
                paginas = cliente.historico_do_processo(num)
            return num, paginas, None, int((time.monotonic() - t0) * 1000)
        except Exception as e:
            return num, None, f"{type(e).__name__}: {e}", int((time.monotonic() - t0) * 1000)

    diario = Diario("omnius", cfg.logs, tarefa=f"Histórico de {len(alvos)} processos", caixa=cfg.sei_unidade,
                    caixa_padrao=UNIDADE_PADRAO, unidade="processos")
    diario.inicio(f"{len(alvos)} processos nesta rodada, {paralelo} sessões do SEI em paralelo", feitos=0, total=len(alvos),
                  config=_retrato_config(cfg if pausa is None else dataclasses.replace(cfg, pausa=pausa),
                                         **{"Sessões em paralelo": paralelo}))
    registrar("inicio", comando="historico", processos=len(alvos), paralelo=paralelo)
    contagem = {"ok": 0, "nao_encontrado": 0, "erro": 0}
    andamentos = erros_seguidos = 0
    inicio = time.monotonic()
    parou = True
    executor = ThreadPoolExecutor(max_workers=paralelo)
    futuros = [executor.submit(coletar, n) for n in alvos]
    try:
        for i, fut in enumerate(as_completed(futuros), 1):
            num, paginas, erro, ms = fut.result()
            lidos: list = []
            if not erro and paginas is not None:
                try:
                    lidas = [historico_mod.ler_pagina(h) for h in paginas]
                    lidos = [a for p in lidas for a in p.andamentos]
                    if len(lidos) != lidas[0].total:
                        erro = f"o SEI declara {lidas[0].total} andamentos e a leitura achou {len(lidos)}"
                except historico_mod.TelaInesperada as e:
                    erro = str(e)
            contagem["erro" if erro else "nao_encontrado" if paginas is None else "ok"] += 1
            campos = dict(feitos=i, total=len(alvos), erros=contagem["erro"],
                          contadores={"abertos": contagem["ok"], "não encontrados": contagem["nao_encontrado"],
                                      "andamentos": andamentos})
            if erro:
                registrar("historico", numero=num, status="erro", ms=ms, erro=erro)
                diario.diga(f"[{i}/{len(alvos)}] {num} ERRO {erro}", nivel="erro", **campos)
                erros_seguidos += 1
                if erros_seguidos >= max_erros_seguidos:
                    registrar("parada", motivo="erros seguidos", erros=erros_seguidos)
                    diario.diga(f"parando: {erros_seguidos} erros seguidos", nivel="erro")
                    raise typer.Exit(2)
                continue
            erros_seguidos = 0
            if paginas is None:
                registrar("historico", numero=num, status="nao_encontrado", ms=ms)
                diario.diga(f"[{i}/{len(alvos)}] {num} não encontrado", nivel="aviso", **campos)
                continue
            with gzip.open(pasta / f"{num}.json.gz", "wt", encoding="utf-8") as f:
                json.dump({"numero": num, "unidade": cfg.sei_unidade,
                           "coletado_em": datetime.now().isoformat(timespec="seconds"),
                           "total": len(lidos), "andamentos": historico_mod.em_dicionarios(lidos),
                           "paginas": paginas}, f, ensure_ascii=False)
            andamentos += len(lidos)
            campos["contadores"]["andamentos"] = andamentos
            registrar("historico", numero=num, status="ok", andamentos=len(lidos), paginas=len(paginas), ms=ms)
            diario.andamento(f"[{i}/{len(alvos)}] {num} ok {len(lidos)} andamentos {ms} ms", **campos)
        parou = False
    finally:
        for f in futuros:
            f.cancel()
        executor.shutdown(wait=True)
        for c in clientes:
            c.fechar()
        duracao = int(time.monotonic() - inicio)
        registrar("fim", comando="historico", segundos=duracao, contagem=contagem)
        diario.fim(f"fim da rodada em {duracao} s: {contagem['ok']} históricos, {contagem['nao_encontrado']} não "
                   f"encontrados, {contagem['erro']} erros" + (" (interrompida)" if parou else ""), ok=not parou,
                   erros=contagem["erro"])


@app.command()
def documentos(
    numero: Annotated[Optional[list[str]], typer.Option(help="Só estes processos (repetível).")] = None,
    refazer: Annotated[bool, typer.Option(help="Baixa de novo processos que já têm documentos.")] = False,
    pausa: Annotated[Optional[float], typer.Option(help="Segundos entre requisições (padrão: OMNIUS_PAUSA).")] = None,
    paralelo: Annotated[int, typer.Option(help="Sessões do SEI trabalhando ao mesmo tempo.")] = 1,
    todos: Annotated[bool, typer.Option(help="Todos os processos com árvore, e não só a amostra.")] = False,
    sem_digitalizacao: Annotated[bool, typer.Option(help="Pula os volumes digitalizados (grandes).")] = False,
    limite_mb: Annotated[float, typer.Option(help="Não baixa documento maior que isso (0 = sem limite); fica 'grande'.")] = 0,
    lista: Annotated[Optional[Path], typer.Option(help="Arquivo com um processo por linha (ex.: fase 2).")] = None,
    categoria: Annotated[Optional[list[str]], typer.Option(
        help="Só baixa estas categorias (repetível), nos processos em que ainda faltam.")] = None,
    selecao: Annotated[str, typer.Option(
        help="O que baixar de cada processo: gaijul (padrão, a seleção do Patroclos) ou tudo.")] = "gaijul",
    sem_unidades_extra: Annotated[bool, typer.Option(
        help="Não tenta o documento sem acesso em outras caixas (SEI_UNIDADES_EXTRA): fica 'restrito'.")] = False,
    resumido: Annotated[bool, typer.Option(
        help="Na janela, uma linha de andamento que se atualiza, em vez de uma linha por processo.")] = False,
) -> None:
    """Baixa os documentos selecionados dos processos da amostra (ou de --todos, --numero ou --lista)."""
    if selecao not in documentos_mod.SELECOES:
        typer.echo(f"seleção desconhecida: {selecao} (use {', '.join(documentos_mod.SELECOES)})", err=True)
        raise typer.Exit(1)
    cfg = _config_sei("documentos")
    banco = Banco(cfg.banco)
    registrar = Registro(cfg)
    if numero:
        alvos = [n for n in ("".join(c for c in x if c.isdigit()) for x in numero) if n]
    elif lista:
        alvos = [l.strip() for l in lista.read_text(encoding="utf-8").splitlines() if l.strip()]
    elif categoria:
        # Processos com documento dessas categorias que ainda não veio (o restrito
        # já foi tentado nas unidades extra e não volta).
        marcas = ",".join("?" * len(categoria))
        alvos = [n for (n,) in banco.con.execute(
            f"""SELECT DISTINCT d.numero FROM documento d JOIN processo p ON p.numero = d.numero
                LEFT JOIN arquivo a ON a.numero = d.numero AND a.id_documento = d.id_documento
                WHERE p.status = 'ok' AND d.tipo = 'DOCUMENTO' AND d.categoria IN ({marcas})
                  AND (a.status IS NULL OR a.status IN ('erro', 'casca'))
                ORDER BY d.numero""", list(categoria))]
    else:
        if todos:
            # Só processos cuja árvore tem peça selecionada; os com decisão no título primeiro,
            # para que uma interrupção deixe pronto o que mais importa.
            # Duas buscas pelo índice de categoria e a ordem no Python: a versão com
            # subconsultas correlacionadas levava minutos a cada partida.
            def com_categoria(categorias) -> set[str]:
                lista = ",".join("?" * len(categorias))
                return {n for (n,) in banco.con.execute(
                    f"SELECT DISTINCT numero FROM documento WHERE categoria IN ({lista})", list(categorias))}
            ok = {n for (n,) in banco.con.execute("SELECT numero FROM processo WHERE status = 'ok'")}
            uteis = com_categoria(classificar_mod.SELECIONADAS) & ok
            # "Decisão" genérica e Resumo também trazem o julgamento: sobem junto.
            com_decisao = com_categoria(classificar_mod.DECISOES | {"decisao_outra", "resumo"})
            alvos = sorted(uteis, key=lambda n: (n not in com_decisao, n))
        else:
            alvos = list(dict.fromkeys(a["numero"] for a in banco.amostra()))
        if not refazer:
            feitos = {n for (n,) in banco.con.execute("SELECT DISTINCT numero FROM arquivo")}
            alvos = [n for n in alvos if n not in feitos]
    if not alvos:
        typer.echo("nada a baixar")
        banco.fechar()
        return

    # Como em `arvore`: uma sessão do SEI por trabalhador (cada uma troca de unidade
    # por conta própria), banco e log só na thread principal.
    local = threading.local()
    clientes: list[ClienteSEI] = []
    trava = threading.Lock()

    # Totais da rodada, para o painel calcular documentos/s e MB/s.
    baixado = {"documentos": 0, "bytes": 0}

    def acumulados() -> dict:
        return {"documentos": baixado["documentos"], "MB": round(baixado["bytes"] / 2**20, 2)}

    def baixar(num: str):
        t0 = time.monotonic()
        try:
            cliente = getattr(local, "cliente", None)
            if cliente is None:
                cliente = ClienteSEI(cfg, pausa)
                with trava:
                    clientes.append(cliente)
                cliente.login()
                local.cliente = cliente
            pasta = cfg.dados / "documentos" / num
            sessao = clientes.index(cliente) + 1

            def ao_terminar(a, tamanho: int) -> None:
                with trava:
                    baixado["documentos"] += 1
                    baixado["bytes"] += tamanho

            def ao_baixar(a, n: int, de: int) -> None:
                # Qual documento está indo: na janela, a linha que se atualiza; no painel, uma linha cada.
                texto = f"sessão {sessao:>2} · {num} · documento {n} de {de}: {a.titulo}"
                if resumido:
                    diario.detalhe(texto, canal=sessao, acumulados=acumulados())   # cada sessão na sua linha
                else:
                    diario.diga(texto, eco=False)

            args = (cliente, num, pasta, [] if sem_unidades_extra else cfg.sei_unidades_extra, not sem_digitalizacao,
                    int(limite_mb * 2**20) or None, set(categoria or []) or None, selecao, ao_baixar, ao_terminar)
            try:
                arquivos = documentos_mod.baixar_processo(*args)
            except SessaoExpirada:
                cliente.login()
                arquivos = documentos_mod.baixar_processo(*args)
            return num, arquivos, None, int((time.monotonic() - t0) * 1000)
        except Exception as e:
            return num, None, f"{type(e).__name__}: {e}", int((time.monotonic() - t0) * 1000)

    typer.echo(f"{len(alvos)} processos, {paralelo} sessões do SEI em paralelo"
               + (", sem digitalizações" if sem_digitalizacao else ""))
    typer.echo(f"seleção: {selecao}" + ("; sem tentar outras caixas" if sem_unidades_extra else ""))
    if not resumido:
        typer.echo("cada linha: [andamento] processo  baixados de N na árvore  {situação: quantos}  tempo")
    diario = Diario("omnius", cfg.logs, eco=resumido, tarefa=f"Documentos de {len(alvos)} processos",
                    caixa=cfg.sei_unidade, caixa_padrao=UNIDADE_PADRAO, unidade="processos",
                    destino=str(cfg.dados / "documentos"))
    diario.inicio(f"{len(alvos)} processos, {paralelo} sessões do SEI em paralelo", feitos=0, total=len(alvos),
                  config=_retrato_config(cfg if pausa is None else dataclasses.replace(cfg, pausa=pausa),
                                         **{"Sessões em paralelo": paralelo}))
    if resumido:
        diario.andamento(f"[0/{len(alvos)}] começando", feitos=0, total=len(alvos), sem_linha=True)
    inicio = ultimo_resumo = time.monotonic()
    total: dict[str, int] = {}
    erros = 0
    soma_ms = 0
    executor = ThreadPoolExecutor(max_workers=paralelo)
    futuros = [executor.submit(baixar, n) for n in alvos]
    try:
        for i, fut in enumerate(as_completed(futuros), 1):
            num, arquivos, erro, ms = fut.result()
            soma_ms += ms
            if not resumido and (i == len(alvos) or time.monotonic() - ultimo_resumo >= 20):
                taxa = i / (time.monotonic() - inicio)
                falta = (len(alvos) - i) / taxa if taxa else 0
                docs = ", ".join(f"{k} {v:,}" for k, v in sorted(total.items(), key=lambda x: -x[1]))
                # Médio por processo numa sessão, e o efetivo com todas em paralelo.
                typer.echo(f"── {i:,}/{len(alvos):,} processos ({100 * i / len(alvos):.1f}%) · {taxa:.1f} proc/s · "
                           f"médio {soma_ms / i / 1000:.1f} s/proc por sessão, {1 / taxa:.2f} s/proc no total · "
                           f"documentos: {docs} · erros {erros} · faltam ~{_duracao(falta)} "
                           f"(termina por volta de {datetime.now() + timedelta(seconds=falta):%H:%M}) ──"
                           .replace(",", "."))
                ultimo_resumo = time.monotonic()
            if erro:
                erros += 1
                registrar("documentos", numero=num, status="erro", erro=erro)
                if not resumido:
                    typer.echo(f"[{i}/{len(alvos)}] {num} ERRO {erro}")
                diario.diga(f"[{i}/{len(alvos)}] {num} ERRO {erro}", nivel="erro", eco=resumido or None,
                            feitos=i, total=len(alvos), erros=erros)
                continue
            banco.gravar_arquivos(num, arquivos)
            sel = [a for a in arquivos if a.selecionado]
            situacao: dict[str, int] = {}
            for a in sel:
                situacao[a.status] = situacao.get(a.status, 0) + 1
                total[a.status] = total.get(a.status, 0) + 1
            registrar("documentos", numero=num, status="ok", arvore=len(arquivos),
                      baixados=len(sel), situacao=situacao, ms=ms)
            linha = f"[{i}/{len(alvos)}] {num} {len(sel)} de {len(arquivos)} docs {situacao} {ms} ms"
            if resumido:
                diario.andamento(linha, feitos=i, total=len(alvos), erros=erros, contadores=dict(total),
                                 acumulados=acumulados())
            else:
                typer.echo(linha)
                diario.diga(linha, feitos=i, total=len(alvos), erros=erros, contadores=dict(total))
        if not resumido:
            typer.echo(f"fim: {len(alvos)} processos em {_duracao(time.monotonic() - inicio)}")
        diario.fim(f"fim: {len(alvos)} processos em {_duracao(time.monotonic() - inicio)}",
                   feitos=len(alvos), total=len(alvos), erros=erros)
    finally:
        for f in futuros:
            f.cancel()
        executor.shutdown(wait=True)
        for c in clientes:
            c.fechar()
        banco.fechar()


@app.command()
def ocr(
    numero: Annotated[Optional[list[str]], typer.Option(help="Só estes processos (repetível).")] = None,
    paralelo: Annotated[int, typer.Option(help="Contêineres de OCR ao mesmo tempo.")] = 1,
    limite: Annotated[int, typer.Option(help="No máximo quantos PDFs nesta rodada (0 = todos).")] = 0,
    lista: Annotated[Optional[Path], typer.Option(help="Arquivo com um processo por linha: só estes.")] = None,
) -> None:
    """OCR (ocrmypdf em Docker) dos PDFs baixados que vieram só com imagem. As peças que
    decidem (decisões, Resumo, auto, relatórios) vão primeiro. PDF que continua sem texto
    depois do OCR fica 'ocr_vazio', para não voltar à fila."""
    cfg = carregar()
    banco = Banco(cfg.banco)
    registrar = Registro(cfg)
    sql = "SELECT numero, ordem, arquivo, texto, titulo, categoria FROM arquivo WHERE status = 'sem_texto' AND tipo = 'pdf'"
    pendentes = banco.con.execute(sql).fetchall()
    if numero:
        alvos = {"".join(c for c in x if c.isdigit()) for x in numero}
        pendentes = [p for p in pendentes if p[0] in alvos]
    if lista:
        alvos = {l.strip() for l in lista.read_text(encoding="utf-8").splitlines() if l.strip()}
        pendentes = [p for p in pendentes if p[0] in alvos]
    primeiro = classificar_mod.DECISOES | {"decisao_outra", "resumo", "auto_infracao", "relatorio_circunstanciado"}
    pendentes.sort(key=lambda p: (p[5] not in primeiro, p[0]))
    if limite:
        pendentes = pendentes[:limite]

    def um(p):
        num, ordem, arquivo, texto, titulo, _ = p
        texto = texto or arquivo.removesuffix(".pdf") + ".txt"
        t0 = time.monotonic()
        try:
            return p, texto, ocr_mod.ocr_arquivo(cfg.dados / "documentos" / num, arquivo, texto), None, \
                int(time.monotonic() - t0)
        except Exception as e:
            return p, texto, None, str(e), int(time.monotonic() - t0)

    typer.echo(f"{len(pendentes)} PDFs sem texto, {paralelo} OCR em paralelo")
    inicio = ultimo = time.monotonic()
    feitos = {"ok_ocr": 0, "ocr_vazio": 0, "erro": 0}
    try:
        with ThreadPoolExecutor(max_workers=paralelo) as ex:
            for i, fut in enumerate(as_completed([ex.submit(um, p) for p in pendentes]), 1):
                (num, ordem, arquivo, _, titulo, _), texto, res, erro, s = fut.result()
                if erro:
                    feitos["erro"] += 1
                    registrar("ocr", numero=num, ordem=ordem, status="erro", erro=erro)
                    continue
                status, paginas, caracteres = res
                status = "ok_ocr" if status == "ok_ocr" else "ocr_vazio"
                feitos[status] += 1
                banco.atualizar_arquivo(num, ordem, status=status, paginas=paginas,
                                        caracteres=caracteres, texto=texto)
                indice = cfg.dados / "documentos" / num / "indice.json"
                dados = json.loads(indice.read_text(encoding="utf-8"))
                for d in dados["documentos"]:
                    if d["ordem"] == ordem:
                        d.update(status=status, paginas=paginas, caracteres=caracteres, texto=texto)
                indice.write_text(json.dumps(dados, ensure_ascii=False, indent=2), encoding="utf-8")
                registrar("ocr", numero=num, ordem=ordem, status=status, paginas=paginas,
                          caracteres=caracteres, segundos=s)
                if i == len(pendentes) or time.monotonic() - ultimo >= 20:
                    taxa = i / (time.monotonic() - inicio)
                    falta = (len(pendentes) - i) / taxa if taxa else 0
                    typer.echo(f"── OCR {i:,}/{len(pendentes):,} · {taxa:.2f} PDF/s · {feitos} · "
                               f"faltam ~{_duracao(falta)} ──".replace(",", "."))
                    ultimo = time.monotonic()
    finally:
        banco.fechar()


def _reler_arvore(num: str, pasta: str):
    """Roda num processo à parte: relê a árvore guardada e devolve só o que se grava."""
    try:
        with gzip.open(Path(pasta) / f"{num}.json.gz", "rt", encoding="utf-8") as f:
            arv = arvore_mod.remontar(json.load(f)["paginas"])
        arv.paginas = []  # o HTML bruto não precisa voltar
        return num, arv, None
    except Exception as e:
        return num, None, f"{type(e).__name__}: {e}"


@app.command()
def reprocessar(
    paralelo: Annotated[int, typer.Option(help="Processos lendo as árvores ao mesmo tempo.")] = 12,
) -> None:
    """Relê as árvores guardadas em dados/brutos/ (sem ir ao SEI), depois de mudar
    a leitura ou a classificação."""
    cfg = carregar()
    banco = Banco(cfg.banco)
    pasta = cfg.dados / "brutos" / "arvore"
    feitos, falhas = 0, []
    numeros = [n for (n,) in banco.con.execute("SELECT numero FROM processo WHERE status = 'ok'")]
    inicio = time.monotonic()
    typer.echo(f"{len(numeros):,} árvores, {paralelo} processos lendo em paralelo".replace(",", "."))
    executor = ProcessPoolExecutor(max_workers=paralelo)
    try:
        # Os processos leem e montam as árvores (CPU); só este grava no banco, em blocos.
        resultados = executor.map(_reler_arvore, numeros, [str(pasta)] * len(numeros), chunksize=100)
        for i, (num, arv, erro) in enumerate(resultados, 1):
            if erro:
                falhas.append(f"{num}: {erro}")
            else:
                banco._gravar_documentos(num, arv)
                feitos += 1
            if i % 2000 == 0 or i == len(numeros):
                banco.con.commit()
                taxa = i / (time.monotonic() - inicio)
                typer.echo(f"── {i:,}/{len(numeros):,} ({100 * i / len(numeros):.0f}%) · {taxa:.0f}/s · "
                           f"faltam ~{_duracao((len(numeros) - i) / taxa)} ──".replace(",", "."))
    finally:
        executor.shutdown(cancel_futures=True)
        banco.con.commit()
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


@app.command("incluir-documento")
def incluir_documento(
    tipo: Annotated[str, typer.Option(help="Nome do tipo de documento interno no SEI.")],
    processo: Annotated[Optional[list[str]], typer.Option(help="Número do processo (repetível).")] = None,
    lista: Annotated[Optional[Path], typer.Option(help="Arquivo UTF-8 com um processo por linha.")] = None,
    minutas: Annotated[Optional[Path], typer.Option(
        help="Pasta com um TXT UTF-8 por processo, nomeado pelos 17 dígitos.")] = None,
    gravar: Annotated[bool, typer.Option(
        "--gravar", help="Cria o documento no SEI e preenche o modelo com a minuta.")] = False,
    retomar: Annotated[bool, typer.Option(
        "--retomar", help="Com --gravar: preenche a decisão que uma tentativa anterior criou e deixou "
                          "com o modelo vazio, sem criar outra.")] = False,
    acesso: Annotated[Optional[str], typer.Option(help="Nível de acesso: publico, restrito ou sigiloso.")] = None,
    hipotese: Annotated[Optional[str], typer.Option(help="Hipótese legal, como o SEI a mostra.")] = None,
) -> None:
    """Confere, processo a processo, o caminho até o formulário Gerar Documento, sem salvar.
    Com --gravar, cria o documento e preenche a tabela e o corpo com a minuta de cada processo."""
    from .inclusao import ACESSOS, cadastro, incluir, ler_lote
    from .minuta import ler_minuta

    # Único comando que escreve no SEI: a caixa tem de ser escolhida, nunca a padrão.
    if not (_opcoes["unidade"] or "").strip() or not tipo.strip():
        raise typer.BadParameter("informe --unidade antes do comando e --tipo depois")
    if gravar and not minutas:
        raise typer.BadParameter("--gravar exige --minutas")
    if retomar and not gravar:
        raise typer.BadParameter("--retomar só vale com --gravar")
    if acesso and acesso not in ACESSOS:
        raise typer.BadParameter(f"--acesso deve ser {', '.join(ACESSOS)}")
    try:
        lote = ler_lote(processo or [], lista, minutas)
        # Toda minuta é lida e conferida antes de ir ao SEI: erro de formato não para o
        # lote no meio.
        lidas = {n: ler_minuta(t, n) for n, t in lote.items()} if minutas else {}
    except (OSError, ErroSEI) as e:
        raise typer.BadParameter(str(e)) from e
    if gravar:
        from importlib.util import find_spec
        if find_spec("playwright") is None:
            raise typer.BadParameter("instale o suporte ao editor com: uv sync --extra inclusao")

    cfg = _config_sei("incluir-documento")
    registrar = Registro(cfg)
    banco = Banco(cfg.banco)
    cliente = ClienteSEI(cfg)
    registrar("inicio", comando="incluir-documento", tipo=tipo, processos=len(lote), gravar=gravar,
              retomar=retomar)
    numero = None
    try:
        cliente.login()
        for i, numero in enumerate(lote, 1):
            alvo = cadastro(cliente, numero, tipo)
            if not gravar:
                registrar("inclusao", numero=numero, status="conferido", tipo=alvo.nome, serie=alvo.serie)
                typer.echo(f"[{i}/{len(lote)}] {numero} cadastro conferido ({alvo.nome}); parado antes de Salvar")
                continue
            documento = incluir(cliente, banco, alvo, lidas[numero], acesso, hipotese, retomar)
            registrar("inclusao", numero=numero, status="criado", tipo=alvo.nome, serie=alvo.serie,
                      documento=documento)
            typer.echo(f"[{i}/{len(lote)}] {numero} criado: {documento}")
    except ErroSEI as e:
        registrar("inclusao", numero=numero, status="erro", erro=str(e))
        typer.echo(f"interrompido em {numero}: {e}", err=True)
        raise typer.Exit(1) from e
    except Exception as e:   # erro do navegador: fica no log antes de subir
        registrar("inclusao", numero=numero, status="erro", erro=f"{type(e).__name__}: {e}")
        raise
    finally:
        cliente.fechar()
        banco.fechar()


if __name__ == "__main__":
    app()
