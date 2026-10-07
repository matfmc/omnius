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
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta
from typing import Annotated, Optional

import typer

from . import amostra as amostra_mod
from . import arvore as arvore_mod
from . import comparar as comparar_mod
from . import conferencia as conferencia_mod
from . import documentos as documentos_mod
from . import gaijul, relatorio
from . import ocr as ocr_mod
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
) -> None:
    """Baixa os documentos selecionados dos processos da amostra (ou dos --numero)."""
    cfg = carregar()
    banco = Banco(cfg.banco)
    registrar = Registro(cfg)
    if numero:
        alvos = [n for n in ("".join(c for c in x if c.isdigit()) for x in numero) if n]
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
            try:
                arquivos = documentos_mod.baixar_processo(cliente, num, pasta, cfg.sei_unidades_extra)
            except SessaoExpirada:
                cliente.login()
                arquivos = documentos_mod.baixar_processo(cliente, num, pasta, cfg.sei_unidades_extra)
            return num, arquivos, None, int((time.monotonic() - t0) * 1000)
        except Exception as e:
            return num, None, f"{type(e).__name__}: {e}", int((time.monotonic() - t0) * 1000)

    typer.echo(f"{len(alvos)} processos, {paralelo} sessões do SEI em paralelo")
    typer.echo("cada linha: [andamento] processo  baixados de N na árvore  {situação: quantos}  tempo")
    inicio = time.monotonic()
    executor = ThreadPoolExecutor(max_workers=paralelo)
    futuros = [executor.submit(baixar, n) for n in alvos]
    try:
        for i, fut in enumerate(as_completed(futuros), 1):
            num, arquivos, erro, ms = fut.result()
            if erro:
                registrar("documentos", numero=num, status="erro", erro=erro)
                typer.echo(f"[{i}/{len(alvos)}] {num} ERRO {erro}")
                continue
            banco.gravar_arquivos(num, arquivos)
            sel = [a for a in arquivos if a.selecionado]
            situacao: dict[str, int] = {}
            for a in sel:
                situacao[a.status] = situacao.get(a.status, 0) + 1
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
) -> None:
    """OCR (ocrmypdf em Docker) dos PDFs baixados que vieram só com imagem."""
    cfg = carregar()
    banco = Banco(cfg.banco)
    registrar = Registro(cfg)
    sql = "SELECT numero, ordem, arquivo, texto, titulo FROM arquivo WHERE status = 'sem_texto' AND tipo = 'pdf'"
    pendentes = banco.con.execute(sql).fetchall()
    if numero:
        alvos = {"".join(c for c in x if c.isdigit()) for x in numero}
        pendentes = [p for p in pendentes if p[0] in alvos]
    try:
        for i, (num, ordem, arquivo, texto, titulo) in enumerate(pendentes, 1):
            pasta = cfg.dados / "documentos" / num
            texto = texto or arquivo.removesuffix(".pdf") + ".txt"
            t0 = time.monotonic()
            try:
                status, paginas, caracteres = ocr_mod.ocr_arquivo(pasta, arquivo, texto)
            except Exception as e:
                registrar("ocr", numero=num, ordem=ordem, status="erro", erro=str(e))
                typer.echo(f"[{i}/{len(pendentes)}] {num} {titulo[:50]} ERRO {e}")
                continue
            banco.atualizar_arquivo(num, ordem, status=status, paginas=paginas,
                                    caracteres=caracteres, texto=texto)
            indice = pasta / "indice.json"
            dados = json.loads(indice.read_text(encoding="utf-8"))
            for d in dados["documentos"]:
                if d["ordem"] == ordem:
                    d.update(status=status, paginas=paginas, caracteres=caracteres, texto=texto)
            indice.write_text(json.dumps(dados, ensure_ascii=False, indent=2), encoding="utf-8")
            s = int(time.monotonic() - t0)
            registrar("ocr", numero=num, ordem=ordem, status=status, paginas=paginas,
                      caracteres=caracteres, segundos=s)
            typer.echo(f"[{i}/{len(pendentes)}] {num} {titulo[:50]} {status} {paginas} pág {caracteres} car {s} s")
    finally:
        banco.fechar()


def arquivo_registro(pasta, chave_ai: str):
    """Nome do JSON de um auto: a chave_ai sem caracteres que o Windows recusa."""
    return pasta / (re.sub(r"[^\w.-]", "_", chave_ai) + ".json")


@app.command()
def gabarito() -> None:
    """Grava o esquema em dados/gabarito/esquema.json e valida os JSON do gabarito."""
    cfg = carregar()
    pasta = cfg.dados / "gabarito"
    pasta.mkdir(parents=True, exist_ok=True)
    (pasta / "esquema.json").write_text(
        json.dumps(esquema.Registro.model_json_schema(), ensure_ascii=False, indent=2), encoding="utf-8")

    banco = Banco(cfg.banco)
    amostra = banco.amostra()
    banco.fechar()
    validos, faltando, invalidos = 0, [], []
    preenchidos: dict[str, int] = {}
    for a in amostra:
        caminho = arquivo_registro(pasta, a["chave_ai"])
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
