"""Linha de comando do Omnius.

    omnius login                       testa o login e a troca para a unidade
    omnius arvore --limite 200         coleta as árvores dos processos pendentes
    omnius amostra                     sorteia a amostra fixa e exporta o GAIJUL dela
    omnius documentos                  baixa os documentos-chave da amostra e extrai o texto
    omnius ocr                         OCR (Docker) dos PDFs que vieram só com imagem
    omnius gabarito                    valida os JSON do gabarito contra o esquema
    omnius comparar                    gabarito x GAIJUL, campo a campo (CSV em dados/comparacao/)
    omnius conferencia                 página HTML para conferir o gabarito à mão
    omnius reprocessar                 relê as árvores guardadas, sem ir ao SEI
    omnius validar                     relatório de conferência em dados/relatorios/

Saída pensada para ser lida por quem supervisiona (e pelo Claude): uma linha por
processo na tela e o mesmo evento em JSONL em logs/.
"""
from __future__ import annotations

import csv
import gzip
import json
import re
import threading
import time
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta
from pathlib import Path
from typing import Annotated, Optional

import typer

from . import amostra as amostra_mod
from . import arvore as arvore_mod
from . import comparar as comparar_mod
from . import conferencia as conferencia_mod
from . import correcoes as correcoes_mod
from . import documentos as documentos_mod
from . import etl_valores as etl_mod
from . import avaliacao as avaliacao_mod
from . import classificar as classificar_mod
from . import gaijul, relatorio
from . import llm as llm_mod
from . import ocr as ocr_mod
from . import pacote as pacote_mod
from . import pistas as pistas_mod
from . import metas as metas_mod
from . import visualizar as visualizar_mod
from .config import Config, carregar
from . import esquema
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
    amostra: Annotated[bool, typer.Option(help="Coleta os processos da amostra que ainda não têm árvore.")] = False,
    refazer: Annotated[Optional[list[str]], typer.Option(help="Status a coletar de novo: erro, nao_encontrado, ok.")] = None,
    pausa: Annotated[Optional[float], typer.Option(help="Segundos entre requisições (padrão: OMNIUS_PAUSA).")] = None,
    max_erros_seguidos: Annotated[int, typer.Option(help="Para a rodada após tantos erros seguidos.")] = 5,
    paralelo: Annotated[int, typer.Option(help="Sessões do SEI trabalhando ao mesmo tempo.")] = 1,
) -> None:
    """Pesquisa cada processo do GAIJUL no SEI e grava a árvore de documentos."""
    cfg = carregar()
    banco = Banco(cfg.banco)
    registrar = Registro(cfg)

    if numero:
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
    typer.echo("cada linha: [andamento] processo  resultado  documentos na árvore  requisições  tempo")
    executor = ThreadPoolExecutor(max_workers=paralelo)
    futuros = [executor.submit(coletar, n) for n in alvos]
    try:
        for i, fut in enumerate(as_completed(futuros), 1):
            num, arv, erro, ms, req = fut.result()
            contagem["erro" if erro else "nao_encontrado" if arv is None else "ok"] += 1
            if i == len(alvos) or time.monotonic() - ultimo_resumo >= 20:
                typer.echo(resumo(i))
                ultimo_resumo = time.monotonic()
            if erro:  # registra e segue; erros seguidos param a rodada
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
        for f in futuros:
            f.cancel()
        executor.shutdown(wait=True)
        for c in clientes:
            c.fechar()
        duracao = int(time.monotonic() - inicio)
        registrar("fim", segundos=duracao, contagem=banco.contagem())
        typer.echo(f"fim da rodada em {duracao} s; situação geral: {banco.contagem()}")
        banco.fechar()


@app.command("amostra")
def criar_amostra(
    refazer: Annotated[bool, typer.Option(help="Sorteia de novo, trocando a amostra gravada.")] = False,
) -> None:
    """Sorteia a amostra fixa de autos (estratificada) e exporta o GAIJUL desses autos."""
    cfg = carregar()
    banco = Banco(cfg.banco)
    try:
        linhas = banco.amostra()
        if linhas and not refazer:
            typer.echo(f"amostra já existe ({len(linhas)} autos); use --refazer para sortear de novo")
        else:
            linhas = amostra_mod.sortear(gaijul.autos(cfg.gaijul_dsn),
                                         amostra_mod.info_arvores(banco.con))
            banco.gravar_amostra(linhas)
    finally:
        banco.fechar()

    pasta = cfg.dados / "amostra"
    pasta.mkdir(parents=True, exist_ok=True)
    with (pasta / "amostra.csv").open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["chave_ai", "auto_id", "numero", "estrato"], extrasaction="ignore")
        w.writeheader()
        w.writerows(linhas)
    exportados = gaijul.exportar(cfg.gaijul_dsn, [l["chave_ai"] for l in linhas])
    (pasta / "gaijul.json").write_text(json.dumps(exportados, ensure_ascii=False, indent=2), encoding="utf-8")
    # Uma planilha por tabela, para abrir no Excel.
    tabelas = {
        "gaijul-auto.csv": [{"chave_ai": e["chave_ai"], **e["auto"]} for e in exportados],
        "gaijul-termos.csv": [{"chave_ai": e["chave_ai"], **t} for e in exportados for t in e["termos"]],
        "gaijul-julgamentos.csv": [{"chave_ai": e["chave_ai"], **j} for e in exportados for j in e["julgamentos"]],
    }
    for nome, registros in tabelas.items():
        if registros:
            with (pasta / nome).open("w", encoding="utf-8-sig", newline="") as f:
                w = csv.DictWriter(f, fieldnames=list(registros[0]), delimiter=";")
                w.writeheader()
                w.writerows(registros)

    por_estrato: dict[str, int] = {}
    for l in linhas:
        por_estrato[l["estrato"]] = por_estrato.get(l["estrato"], 0) + 1
    typer.echo(f"{len(linhas)} autos em {len({l['numero'] for l in linhas})} processos: {por_estrato}")
    sem = [l["numero"] for l in linhas if not l.get("tem_arvore", True)]
    if sem:
        typer.echo(f"{len(sem)} processos sem árvore: rode `omnius arvore --amostra`")
    typer.echo(f"arquivos em {pasta}")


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
) -> None:
    """Baixa os documentos selecionados dos processos da amostra (ou de --todos, --numero ou --lista)."""
    cfg = carregar()
    banco = Banco(cfg.banco)
    registrar = Registro(cfg)
    if numero:
        alvos = [n for n in ("".join(c for c in x if c.isdigit()) for x in numero) if n]
    elif lista:
        alvos = [l.strip() for l in lista.read_text(encoding="utf-8").splitlines() if l.strip()]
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
            args = (cliente, num, pasta, cfg.sei_unidades_extra, not sem_digitalizacao,
                    int(limite_mb * 2**20) or None)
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
    typer.echo("cada linha: [andamento] processo  baixados de N na árvore  {situação: quantos}  tempo")
    inicio = ultimo_resumo = time.monotonic()
    total: dict[str, int] = {}
    erros = 0
    executor = ThreadPoolExecutor(max_workers=paralelo)
    futuros = [executor.submit(baixar, n) for n in alvos]
    try:
        for i, fut in enumerate(as_completed(futuros), 1):
            num, arquivos, erro, ms = fut.result()
            if i == len(alvos) or time.monotonic() - ultimo_resumo >= 20:
                taxa = i / (time.monotonic() - inicio)
                falta = (len(alvos) - i) / taxa if taxa else 0
                docs = ", ".join(f"{k} {v:,}" for k, v in sorted(total.items(), key=lambda x: -x[1]))
                typer.echo(f"── {i:,}/{len(alvos):,} processos ({100 * i / len(alvos):.1f}%) · {taxa:.1f} proc/s · "
                           f"documentos: {docs} · erros {erros} · faltam ~{_duracao(falta)} "
                           f"(termina por volta de {datetime.now() + timedelta(seconds=falta):%H:%M}) ──"
                           .replace(",", "."))
                ultimo_resumo = time.monotonic()
            if erro:
                erros += 1
                registrar("documentos", numero=num, status="erro", erro=erro)
                typer.echo(f"[{i}/{len(alvos)}] {num} ERRO {erro}")
                continue
            banco.gravar_arquivos(num, arquivos)
            sel = [a for a in arquivos if a.selecionado]
            situacao: dict[str, int] = {}
            for a in sel:
                situacao[a.status] = situacao.get(a.status, 0) + 1
                total[a.status] = total.get(a.status, 0) + 1
            registrar("documentos", numero=num, status="ok", arvore=len(arquivos),
                      baixados=len(sel), situacao=situacao, ms=ms)
            typer.echo(f"[{i}/{len(alvos)}] {num} {len(sel)} de {len(arquivos)} docs {situacao} {ms} ms")
        typer.echo(f"fim: {len(alvos)} processos em {_duracao(time.monotonic() - inicio)}")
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


def arquivo_registro(pasta, chave_ai: str):
    """Nome do JSON de um auto: a chave_ai sem caracteres que o Windows recusa."""
    return pasta / (re.sub(r"[^\w.-]", "_", chave_ai) + ".json")


@app.command()
def gabarito(
    pasta_alvo: Annotated[Optional[str], typer.Option("--pasta", help="Valida os JSON desta pasta em vez do gabarito da amostra.")] = None,
) -> None:
    """Grava o esquema em dados/gabarito/esquema.json e valida os JSON do gabarito
    (ou de --pasta, por exemplo a leitura do Claude Code)."""
    cfg = carregar()
    pasta = cfg.dados / "gabarito"
    pasta.mkdir(parents=True, exist_ok=True)
    (pasta / "esquema.json").write_text(
        json.dumps(esquema.Registro.model_json_schema(), ensure_ascii=False, indent=2), encoding="utf-8")

    if pasta_alvo:
        pasta = Path(pasta_alvo)
        amostra = [{"chave_ai": f.stem} for f in sorted(pasta.glob("*.json"))]
    else:
        banco = Banco(cfg.banco)
        amostra = banco.amostra()
        banco.fechar()
    validos, faltando, invalidos = 0, [], []
    preenchidos: dict[str, int] = {}
    for a in amostra:
        caminho = pasta / f"{a['chave_ai']}.json" if pasta_alvo else arquivo_registro(pasta, a["chave_ai"])
        if not caminho.exists():
            faltando.append(a["chave_ai"])
            continue
        try:
            reg = esquema.Registro.model_validate_json(caminho.read_text(encoding="utf-8"))
        except ValueError as e:
            invalidos.append(f"{caminho.name}: {str(e)[:300]}")
            continue
        validos += 1
        exigidos = esquema.caminhos_preenchidos(reg)
        for c in exigidos:
            chave = re.sub(r"\[\d+\]", "", c)
            preenchidos[chave] = preenchidos.get(chave, 0) + 1
        sem_evidencia = exigidos - {e.campo for e in reg.evidencias}
        if sem_evidencia:
            invalidos.append(f"{caminho.name}: sem evidência {sorted(sem_evidencia)}")
        if any(j.processo_decisao for j in reg.julgamentos):
            invalidos.append(f"{caminho.name}: processo_decisao preenchido (deve ficar nulo)")
    typer.echo(f"válidos: {validos}; faltando: {len(faltando)}; com problema: {len(invalidos)}")
    for p in invalidos:
        typer.echo(f"  {p}")
    typer.echo("preenchimento por campo: " + ", ".join(f"{k}={v}" for k, v in preenchidos.items()))


@app.command("comparar")
def comparar_cmd() -> None:
    """Compara o gabarito da amostra com o GAIJUL exportado, campo a campo."""
    cfg = carregar()
    banco = Banco(cfg.banco)
    estratos = {a["chave_ai"]: a["estrato"] for a in banco.amostra()}
    banco.fechar()
    gaijul_amostra = {g["chave_ai"]: g for g in json.loads(
        (cfg.dados / "amostra" / "gaijul.json").read_text(encoding="utf-8"))}

    linhas = []
    for chave in estratos:
        caminho = arquivo_registro(cfg.dados / "gabarito", chave)
        if not caminho.exists():
            continue
        reg = esquema.Registro.model_validate_json(caminho.read_text(encoding="utf-8"))
        evid = {}
        for e in reg.evidencias:
            evid.setdefault(e.campo, e)
        for l in comparar_mod.comparar(reg, gaijul_amostra.get(chave, {})):
            e = evid.get(l["caminho"] or "")
            linhas.append({"chave_ai": chave, "estrato": estratos[chave], **l,
                           "evidencia_sei": e.sei if e else None, "trecho": e.trecho if e else None,
                           "confianca": e.confianca if e else None})
    if not linhas:
        typer.echo("nenhum registro do gabarito para comparar")
        return

    pasta = cfg.dados / "comparacao"
    pasta.mkdir(parents=True, exist_ok=True)
    arquivo = pasta / f"gabarito-x-gaijul-{datetime.now():%Y%m%d-%H%M}.csv"
    with arquivo.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(linhas[0]))
        w.writeheader()
        w.writerows(linhas)

    ordem = ["igual", "diverge", "texto", "so_sei", "so_gaijul", "marcador", "extra"]
    typer.echo(f"{len({l['chave_ai'] for l in linhas})} autos comparados\n")
    typer.echo(f"{'grupo.campo':36}" + "".join(f"{s:>10}" for s in ordem))
    por_campo: dict[str, dict[str, int]] = {}
    for l in linhas:
        chave = f"{l['grupo']}.{l['campo']}" if l["grupo"] not in ("termos", "extras") else l["grupo"]
        por_campo.setdefault(chave, {}).setdefault(l["situacao"], 0)
        por_campo[chave][l["situacao"]] += 1
    for campo, cont in por_campo.items():
        if any(cont.get(s) for s in ordem):
            typer.echo(f"{campo:36}" + "".join(f"{cont.get(s, 0):>10}" for s in ordem))
    typer.echo(f"\ndetalhe: {arquivo}")


@app.command()
def conferencia() -> None:
    """Gera dados/comparacao/conferencia.html para a conferência humana do gabarito."""
    cfg = carregar()
    banco = Banco(cfg.banco)
    amostra = banco.amostra()
    banco.fechar()
    gaijul_amostra = {g["chave_ai"]: g for g in json.loads(
        (cfg.dados / "amostra" / "gaijul.json").read_text(encoding="utf-8"))}
    autos = conferencia_mod.montar(amostra, gaijul_amostra, cfg.dados / "gabarito",
                                   cfg.dados / "documentos", arquivo_registro)
    pasta = cfg.dados / "comparacao"
    pasta.mkdir(parents=True, exist_ok=True)
    arquivo = pasta / "conferencia.html"
    arquivo.write_text(conferencia_mod.gerar_html(autos, f"{datetime.now():%d/%m/%Y %H:%M}"),
                       encoding="utf-8")
    com_gabarito = [a for a in autos if not a["sem_gabarito"]]
    a_conferir = sum(1 for a in com_gabarito for l in a["linhas"]
                     if l["situacao"] in ("diverge", "so_sei", "so_gaijul", "marcador", "extra"))
    typer.echo(f"{len(com_gabarito)} autos com gabarito, {a_conferir} campos a conferir: {arquivo}")


def _autos_com_pacote(cfg: Config) -> list[dict]:
    """Autos da amostra cujo processo tem documentos baixados."""
    banco = Banco(cfg.banco)
    amostra = banco.amostra()
    banco.fechar()
    return [a for a in amostra if (cfg.dados / "documentos" / a["numero"] / "indice.json").exists()]


@app.command()
def pacotes(
    orcamento: Annotated[int, typer.Option(help="Máximo de caracteres por pacote.")] = pacote_mod.ORCAMENTO,
) -> None:
    """Monta o pacote de texto de cada processo da amostra (o que a extração lê)."""
    cfg = carregar()
    pasta = cfg.dados / "pacotes"
    pasta.mkdir(parents=True, exist_ok=True)
    feitos, total = set(), 0
    typer.echo("processo              caracteres  ~tokens  peças  cortadas  não couberam")
    for a in _autos_com_pacote(cfg):
        if a["numero"] in feitos:
            continue
        feitos.add(a["numero"])
        p = pacote_mod.montar(cfg.dados / "documentos" / a["numero"], orcamento)
        (pasta / f"{a['numero']}.txt").write_text(p.texto, encoding="utf-8")
        total += p.caracteres
        cortadas = sum(x.cortada for x in p.pecas)
        typer.echo(f"{a['numero']}  {p.caracteres:>10,}  {pacote_mod.tokens_aproximados(p.texto):>7,}  "
                   f"{len(p.pecas):>5}  {cortadas:>8}  {len(p.omitidas):>12}".replace(",", "."))
    media = total // max(len(feitos), 1)
    typer.echo(f"\n{len(feitos)} pacotes em {pasta}; média de {media:,} caracteres "
               f"(~{media // 4:,} tokens) por processo".replace(",", "."))


def _processar_um(numero: str, chaves: list[str], dados: str) -> tuple[str, int, int, str | None]:
    """Roda num processo à parte: pacote do processo e regex de cada auto dele."""
    try:
        base = Path(dados)
        pasta = base / "documentos" / numero
        p = pacote_mod.montar(pasta)
        (base / "pacotes").mkdir(exist_ok=True)
        (base / "pacotes" / f"{numero}.txt").write_text(p.texto, encoding="utf-8")
        arvore = json.loads((pasta / "indice.json").read_text(encoding="utf-8"))["documentos"]
        saida = base / "extracao" / "regex"
        saida.mkdir(parents=True, exist_ok=True)
        julgados = 0
        for chave in chaves:
            reg = pistas_mod.extrair(chave, p, arvore)
            julgados += bool(reg.julgamentos)
            arquivo_registro(saida, chave).write_text(
                json.dumps(reg.model_dump(), ensure_ascii=False, indent=2), encoding="utf-8")
        return numero, len(chaves), julgados, None
    except Exception as e:
        return numero, 0, 0, f"{type(e).__name__}: {e}"


@app.command()
def correcoes() -> None:
    """Correções de número, série e origem do auto, só as de firmeza alta, em
    dados/tratamento/correcoes-ai.json (e .csv). Lê a última foto do GAIJUL; nada é
    gravado no GAIJUL. O painel (omnius visualizar) mostra as correções nas células."""
    cfg = carregar()
    foto = max((cfg.dados / "gaijul").glob("autos-*.json"))
    exportados = json.loads(foto.read_text(encoding="utf-8"))["exportados"]
    lista = correcoes_mod.analisar(exportados, cfg.dados, cfg.dados / "extracao" / "regex")
    arquivo = correcoes_mod.gravar(lista, cfg.dados / "tratamento")
    contagem: dict[tuple, int] = {}
    for c in lista:
        contagem[(c["regra"], c["acao"])] = contagem.get((c["regra"], c["acao"]), 0) + 1
    for (regra, acao), n in sorted(contagem.items()):
        typer.echo(f"{regra:24} {acao:14} {n:>6}")
    typer.echo(f"{len(lista)} correções (foto {foto.name}): {arquivo}")


@app.command()
def visualizar(
    atualizar_gaijul: Annotated[bool, typer.Option(help="Tira uma foto nova do GAIJUL mesmo se já houver uma de hoje.")] = False,
) -> None:
    """Gera o painel dados/visualizacao/autos.html: uma linha por auto do GAIJUL, as colunas
    do GAIJUL, a confiança de cada valor, o andamento da coleta e a comparação com o GAIJUL.
    O GAIJUL só é lido (conexão só leitura), e a foto fica em dados/gaijul/."""
    cfg = carregar()
    fotos = cfg.dados / "gaijul"
    fotos.mkdir(parents=True, exist_ok=True)
    hoje = fotos / f"autos-{datetime.now():%Y%m%d}.json"
    if atualizar_gaijul or not hoje.exists():
        try:
            autos = [{"chave_ai": a["chave_ai"], "numero": a["numero"]} for a in gaijul.autos(cfg.gaijul_dsn)]
            typer.echo(f"lendo do GAIJUL (só leitura) {len(autos):,} autos…".replace(",", "."))
            exportados = gaijul.exportar(cfg.gaijul_dsn, [a["chave_ai"] for a in autos])
            hoje.write_text(json.dumps({"autos": autos, "exportados": exportados}, ensure_ascii=False),
                            encoding="utf-8")
        except Exception as e:
            typer.echo(f"GAIJUL indisponível ({type(e).__name__}: {e}); uso a última foto")
    foto = max(fotos.glob("autos-*.json"), default=None)
    if foto is None:
        raise typer.Exit("sem foto do GAIJUL: suba o gaijul-db e rode de novo")
    conteudo = json.loads(foto.read_text(encoding="utf-8"))
    g = {a["chave_ai"]: a for a in conteudo["exportados"]}
    data_foto = re.search(r"(\d{4})(\d{2})(\d{2})", foto.stem)
    pastas = {"gabarito": cfg.dados / "gabarito", "claude": cfg.dados / "extracao" / "claude", "haiku": cfg.dados / "extracao" / "haiku",
              "regex": cfg.dados / "extracao" / "regex"}
    anda = visualizar_mod.andamento(cfg.banco, cfg.dados)
    corr = correcoes_mod.carregar(cfg.dados / "tratamento")
    if corr:
        typer.echo(f"{len(corr)} correções locais (dados/tratamento) por cima das células")
    ops = cfg.dados / "tratamento" / "chave" / "fechamento" / "operacoes.json"
    renomear = visualizar_mod.renomeios(json.loads(ops.read_text(encoding="utf-8")), g) if ops.exists() else {}
    if renomear:
        typer.echo(f"{len(renomear)} chaves antigas da coleta seguem a chave corrigida no GAIJUL")
    indice, linhas = visualizar_mod.montar({f: p for f, p in pastas.items() if p.exists()},
                                           conteudo["autos"], g, anda, corr, renomear)
    arquivo = visualizar_mod.gravar(cfg.dados / "visualizacao", indice, linhas,
                                    f"{datetime.now():%d/%m/%Y %H:%M}",
                                    f"{data_foto[3]}/{data_foto[2]}/{data_foto[1]}")
    contagem: dict[str, int] = {}
    for l in indice["linhas"]:
        for k in range(1, len(l[4]), 2):
            contagem[l[4][k]] = contagem.get(l[4][k], 0) + 1
    nomes = {v: k for k, v in visualizar_mod.ENCONTRO.items()}
    resumo = ", ".join(f"{nomes[k]} {v:,}" for k, v in sorted(contagem.items(), key=lambda x: -x[1]) if k in nomes)
    tamanho = sum(f.stat().st_size for f in arquivo.parent.rglob("*") if f.is_file()) / 1e6
    typer.echo(f"{len(indice['linhas']):,} autos · encontros: {resumo} · {tamanho:.0f} MB: {arquivo}"
               .replace(",", "."))


@app.command("exportar-etl")
def exportar_etl(
    pasta: Annotated[Optional[Path], typer.Option(help="Destino (padrão: gaijul-arquivo/AAAA-MM-DD-omnius-etl-valores).")] = None,
) -> None:
    """Valores coletados para o ETL do GAIJUL: os que completam (GAIJUL vazio; confiança alta
    ou média) e os que corrigem (divergem; confiança alta), da última foto do GAIJUL. Fica fora
    do git: carga e ETL do GAIJUL vão para o gaijul-arquivo. Nada é gravado no GAIJUL."""
    cfg = carregar()
    foto = max((cfg.dados / "gaijul").glob("autos-*.json"))
    g = {a["chave_ai"]: a for a in json.loads(foto.read_text(encoding="utf-8"))["exportados"]}
    pastas = {"gabarito": cfg.dados / "gabarito", "claude": cfg.dados / "extracao" / "claude",
              "haiku": cfg.dados / "extracao" / "haiku", "regex": cfg.dados / "extracao" / "regex"}
    ops = cfg.dados / "tratamento" / "chave" / "fechamento" / "operacoes.json"
    renomear = visualizar_mod.renomeios(json.loads(ops.read_text(encoding="utf-8")), g) if ops.exists() else {}
    linhas = etl_mod.exportar({f: p for f, p in pastas.items() if p.exists()}, g, renomear)
    d = re.search(r"(\d{4})(\d{2})(\d{2})", foto.stem)
    destino = pasta or Path(r"C:\Users\matfm\ICMBio\gaijul-arquivo") / f"{datetime.now():%Y-%m-%d}-omnius-etl-valores"
    resumo = etl_mod.gravar(linhas, destino, f"{d[3]}/{d[2]}/{d[1]}")
    for k, v in list(resumo["por_campo"].items())[:30]:
        typer.echo(f"{v:>7}  {k}")
    typer.echo(f"{resumo['total']:,} valores ({resumo['por_tipo']}), foto {foto.name}: {destino}".replace(",", "."))


@app.command()
def metas(
    rodada: Annotated[str, typer.Option(help="Nome da rodada para o histórico (metas.csv).")] = "",
    campos: Annotated[int, typer.Option(help="Quantos campos piores mostrar.")] = 15,
) -> None:
    """Placar do ciclo: completude e confiança alta no total e por campo (meta: >90% e >95%)."""
    cfg = carregar()
    foto = max((cfg.dados / "gaijul").glob("autos-*.json"))
    conteudo = json.loads(foto.read_text(encoding="utf-8"))
    pastas = {"gabarito": cfg.dados / "gabarito", "claude": cfg.dados / "extracao" / "claude", "haiku": cfg.dados / "extracao" / "haiku",
              "regex": cfg.dados / "extracao" / "regex"}
    indice, _ = visualizar_mod.montar({f: p for f, p in pastas.items() if p.exists()}, conteudo["autos"],
                                      {a["chave_ai"]: a for a in conteudo["exportados"]},
                                      visualizar_mod.andamento(cfg.banco, cfg.dados))
    geral, por = metas_mod.placar(indice)
    prio, _ = metas_mod.placar(indice, metas_mod.PRIORIDADE)
    typer.echo(f"PRIORIDADE (julgamento e autoria): completude {prio['completude']:.1%} · alta {prio['alta']:.1%}")
    typer.echo(f"{geral['autos']:,} autos com coleta · completude {geral['completude']:.1%} (meta 90%) · "
               f"confiança alta {geral['alta']:.1%} (meta 95%)".replace(",", "."))
    typer.echo(f"{'campo':34} {'falta':>7} {'compl.':>7} {'alta':>6} {'méd/baixa':>9}")
    ordem = sorted(por.items(), key=lambda x: (x[0] not in metas_mod.PRIORIDADE, -(x[1]["falta"] + x[1]["media_baixa"])))
    for k, t in ordem[:campos]:
        typer.echo(f"{k:34} {t['falta']:7} {t['completude']:7.0%} {t['alta']:6.0%} {t['media_baixa']:9}")
    if rodada:
        metas_mod.registrar(cfg.dados / "extracao" / "metas.csv", rodada, geral, prio)


@app.command()
def referencias() -> None:
    """Exporta do GAIJUL as listas de referência da extração (nomes oficiais de UC)."""
    cfg = carregar()
    pasta = cfg.dados / "referencia"
    pasta.mkdir(parents=True, exist_ok=True)
    nomes = gaijul.unidades(cfg.gaijul_dsn)
    (pasta / "unidades.json").write_text(json.dumps(nomes, ensure_ascii=False, indent=0), encoding="utf-8")
    typer.echo(f"{len(nomes)} UCs em {pasta / 'unidades.json'}")


@app.command()
def processar(
    paralelo: Annotated[int, typer.Option(help="Processos do PC trabalhando ao mesmo tempo.")] = 8,
    refazer: Annotated[bool, typer.Option(help="Refaz mesmo os que não mudaram.")] = False,
) -> None:
    """Pacote + regex de todos os processos já baixados, um registro por auto do GAIJUL.
    Incremental: só refaz o processo cujo indice.json é mais novo que o pacote."""
    cfg = carregar()
    por_processo: dict[str, list[str]] = {}
    try:
        lista_autos = gaijul.autos(cfg.gaijul_dsn)
    except Exception as e:  # GAIJUL fora do ar (Docker parado): usa a última foto
        foto = max((cfg.dados / "gaijul").glob("autos-*.json"))
        typer.echo(f"GAIJUL indisponível ({type(e).__name__}); uso a foto {foto.name}")
        lista_autos = json.loads(foto.read_text(encoding="utf-8"))["autos"]
    for a in lista_autos:
        por_processo.setdefault(a["numero"], []).append(a["chave_ai"])
    docs, pacotes = cfg.dados / "documentos", cfg.dados / "pacotes"
    alvos = []
    for indice in docs.glob("*/indice.json"):
        numero = indice.parent.name
        pac = pacotes / f"{numero}.txt"
        if numero in por_processo and (refazer or not pac.exists() or pac.stat().st_mtime < indice.stat().st_mtime):
            alvos.append(numero)
    if not alvos:
        typer.echo("nada novo para processar")
        return
    typer.echo(f"{len(alvos):,} processos para processar ({paralelo} em paralelo)".replace(",", "."))
    inicio = ultimo = time.monotonic()
    autos = julgados = 0
    falhas = []
    with ProcessPoolExecutor(max_workers=paralelo) as executor:
        resultados = executor.map(_processar_um, alvos, [por_processo[n] for n in alvos],
                                  [str(cfg.dados)] * len(alvos), chunksize=20)
        for i, (numero, n_autos, n_julg, erro) in enumerate(resultados, 1):
            if erro:
                falhas.append(f"{numero}: {erro}")
            autos += n_autos
            julgados += n_julg
            if i == len(alvos) or time.monotonic() - ultimo >= 20:
                taxa = i / (time.monotonic() - inicio)
                typer.echo(f"── {i:,}/{len(alvos):,} processos · {taxa:.0f}/s · {autos:,} autos, "
                           f"{julgados:,} com julgamento pela regex · falhas {len(falhas)} ──".replace(",", "."))
                ultimo = time.monotonic()
    for f in falhas[:10]:
        typer.echo(f"  falha: {f}")


@app.command("regex")
def regex_cmd(
    referencia: Annotated[str, typer.Option(help="Contra o quê medir: gabarito, claude (a leitura) ou ambos.")] = "ambos",
) -> None:
    """Extração só por regex, avaliada contra o gabarito da amostra e/ou contra os
    registros lidos pelo Claude Code (dados/extracao/claude)."""
    cfg = carregar()
    saida = cfg.dados / "extracao" / "regex"
    saida.mkdir(parents=True, exist_ok=True)
    alvos: list[tuple[str, str, object]] = []  # (chave, processo, arquivo de referência)
    if referencia in ("gabarito", "ambos"):
        for a in _autos_com_pacote(cfg):
            alvos.append((a["chave_ai"], a["numero"], arquivo_registro(cfg.dados / "gabarito", a["chave_ai"])))
    if referencia in ("claude", "ambos"):
        for f in sorted((cfg.dados / "extracao" / "claude").glob("*.json")):
            reg = json.loads(f.read_text(encoding="utf-8"))
            alvos.append((reg["chave_ai"], reg["processo_pesquisado"], f))
    todas = []
    for chave, numero, ref_arq in alvos:
        pasta = cfg.dados / "documentos" / numero
        if not (pasta / "indice.json").exists():
            continue
        p = pacote_mod.montar(pasta)
        arvore = json.loads((pasta / "indice.json").read_text(encoding="utf-8"))["documentos"]
        reg = pistas_mod.extrair(chave, p, arvore)
        arquivo_registro(saida, chave).write_text(
            json.dumps(reg.model_dump(), ensure_ascii=False, indent=2), encoding="utf-8")
        if ref_arq.exists():
            ref = esquema.Registro.model_validate_json(ref_arq.read_text(encoding="utf-8"))
            todas += [{"chave_ai": chave, **l} for l in avaliacao_mod.avaliar(reg, ref)]
    _mostrar_avaliacao(cfg, f"regex-{referencia}", todas)


@app.command()
def llm(
    modelo: Annotated[Optional[str], typer.Option(help="Id do modelo no OpenRouter (padrão: LLM_MODELO).")] = None,
    limite: Annotated[int, typer.Option(help="Só os N primeiros autos (0 = todos da amostra).")] = 0,
    paralelo: Annotated[int, typer.Option(help="Chamadas ao LLM ao mesmo tempo.")] = 4,
    refazer: Annotated[bool, typer.Option(help="Extrai de novo autos que já têm resultado deste modelo.")] = False,
) -> None:
    """Extração com LLM na amostra, avaliada contra o gabarito, com custo e tempo."""
    cfg = carregar()
    modelo = modelo or cfg.llm_modelo
    if not modelo:
        typer.echo("informe --modelo ou LLM_MODELO no .env", err=True)
        raise typer.Exit(1)
    nome = re.sub(r"[^\w.-]", "_", modelo)
    saida = cfg.dados / "extracao" / nome
    saida.mkdir(parents=True, exist_ok=True)
    autos = _autos_com_pacote(cfg)
    if not refazer:
        autos = [a for a in autos if not arquivo_registro(saida, a["chave_ai"]).exists()]
    if limite:
        autos = autos[:limite]
    gaijul_amostra = {g["chave_ai"]: g for g in json.loads(
        (cfg.dados / "amostra" / "gaijul.json").read_text(encoding="utf-8"))}
    cliente = llm_mod.ClienteLLM(cfg.openrouter_chave, modelo)
    registrar = Registro(cfg)

    def um(a: dict):
        pasta = cfg.dados / "documentos" / a["numero"]
        p = pacote_mod.montar(pasta)
        arvore = json.loads((pasta / "indice.json").read_text(encoding="utf-8"))["documentos"]
        pistas = pistas_mod.extrair(a["chave_ai"], p, arvore).model_dump(exclude={"evidencias", "extras"})
        numero_ai = gaijul_amostra.get(a["chave_ai"], {}).get("auto", {}).get("numero_ai")
        return cliente.extrair(a["chave_ai"], numero_ai, p.processo, p.texto, pistas)

    typer.echo(f"{len(autos)} autos com {modelo}, {paralelo} chamadas em paralelo")
    total_custo, total_in, total_out, inicio = 0.0, 0, 0, time.monotonic()
    with ThreadPoolExecutor(max_workers=paralelo) as executor:
        futuros = {executor.submit(um, a): a for a in autos}
        for i, fut in enumerate(as_completed(futuros), 1):
            a = futuros[fut]
            try:
                reg, uso = fut.result()
            except Exception as e:
                registrar("llm", modelo=modelo, chave_ai=a["chave_ai"], status="erro", erro=str(e)[:500])
                typer.echo(f"[{i}/{len(autos)}] {a['chave_ai']} ERRO {str(e)[:200]}")
                continue
            arquivo_registro(saida, a["chave_ai"]).write_text(
                json.dumps(reg.model_dump(), ensure_ascii=False, indent=2), encoding="utf-8")
            total_custo += uso.custo
            total_in += uso.tokens_entrada
            total_out += uso.tokens_saida
            registrar("llm", modelo=modelo, chave_ai=a["chave_ai"], status="ok", custo=uso.custo,
                      tokens_entrada=uso.tokens_entrada, tokens_saida=uso.tokens_saida,
                      segundos=round(uso.segundos, 1), tentativas=uso.tentativas)
            j = ", ".join(f"{x.instancia}ª {x.resultado}" for x in reg.julgamentos) or "sem julgamento"
            typer.echo(f"[{i}/{len(autos)}] {a['chave_ai']} {j} · {uso.tokens_entrada:,}+{uso.tokens_saida:,} tokens"
                       f" · US$ {uso.custo:.4f} · {uso.segundos:.0f} s".replace(",", "."))
    cliente.fechar()
    if autos:
        typer.echo(f"\ncusto: US$ {total_custo:.4f} ({total_in:,} tokens de entrada, {total_out:,} de saída) "
                   f"em {_duracao(time.monotonic() - inicio)}; ~US$ {total_custo / len(autos):.5f} por auto"
                   .replace(",", "."))

    # Avaliação de tudo o que este modelo já extraiu
    todas = []
    for a in _autos_com_pacote(cfg):
        ext, gab = arquivo_registro(saida, a["chave_ai"]), arquivo_registro(cfg.dados / "gabarito", a["chave_ai"])
        if ext.exists() and gab.exists():
            e = esquema.Registro.model_validate_json(ext.read_text(encoding="utf-8"))
            g = esquema.Registro.model_validate_json(gab.read_text(encoding="utf-8"))
            todas += [{"chave_ai": a["chave_ai"], **l} for l in avaliacao_mod.avaliar(e, g)]
    if todas:
        _mostrar_avaliacao(cfg, nome, todas)


def _mostrar_avaliacao(cfg: Config, nome: str, linhas: list[dict]) -> None:
    pasta = cfg.dados / "extracao"
    with (pasta / f"avaliacao-{nome}.csv").open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["chave_ai", "campo", "resultado", "extraido", "gabarito"], delimiter=";")
        w.writeheader()
        w.writerows(linhas)
    res = avaliacao_mod.resumo(linhas)
    typer.echo(f"{len({l['chave_ai'] for l in linhas})} autos avaliados contra o gabarito ({nome})\n")
    typer.echo(f"{'campo':36}{'acerto':>8}{'erro':>6}{'sobrou':>8}{'faltou':>8}{'precisão':>10}{'cobertura':>11}")
    for campo, r in sorted(res.items()):
        pct = lambda v: "-" if v is None else f"{100 * v:.0f}%"
        typer.echo(f"{campo:36}{r['acerto']:>8}{r['erro']:>6}{r['sobrou']:>8}{r['faltou']:>8}"
                   f"{pct(r['precisao']):>10}{pct(r['cobertura']):>11}")
    a = sum(r["acerto"] for r in res.values())
    e = sum(r["erro"] + r["sobrou"] for r in res.values())
    f_ = sum(r["faltou"] for r in res.values())
    typer.echo(f"\ntotal: {a} acertos, {e} erros ou sobras, {f_} faltando · "
               f"precisão {100 * a / max(a + e, 1):.0f}% · cobertura {100 * a / max(a + f_, 1):.0f}%")
    typer.echo(f"detalhe: {pasta / f'avaliacao-{nome}.csv'}")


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


if __name__ == "__main__":
    app()
