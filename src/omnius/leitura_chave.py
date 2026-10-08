"""Leitura da chave do auto pela API da Anthropic (lote 1 da rodada 2).

Mesma tarefa dos agentes do Claude Code (docs/leitura-chave.md), numa chamada só
por caso: o caso, o texto das peças que importam e as imagens do auto e dos
termos vão juntos na mensagem, e a resposta é o JSON da saída. É a segunda
leitura independente: a decisão só vale quando concorda com a outra.
"""
from __future__ import annotations

import asyncio
import base64
import io
import json
import re
from pathlib import Path

import anthropic
from PIL import Image

from .classificar import normalizar

MODELO = "claude-haiku-5-5"  # sem fallback no servidor; o Opus fica para a terceira leitura
ORCAMENTO_TEXTO = 180_000  # caracteres de peças por caso
MAX_IMAGENS = 6
LADO_MAX = 2000
_PRIORIDADE = [r"^(?:anexo\s+)?(?:auto\s+de\s+infracao|anexo\s+multa|multa)\b", r"^resumo", r"julgamento",
               r"^decisao", r"relatorio\s+circunstanciado", r"despacho\s+(?:saneador|decisorio)", r"^parecer",
               r"^(?:anexo\s+)?termos?\s+de", r"notificacao", r"certidao", r"prescricao", r"^despacho", r"^nota"]

_AVISO_API = """
## Nesta leitura

Você não tem ferramentas: o caso, o texto das peças e as imagens do auto e dos
termos estão nesta mensagem. Peças que não couberam aparecem listadas como
omitidas. Responda só com o JSON da saída, sem texto antes ou depois.
"""


def _peso(titulo: str) -> int:
    t = normalizar(titulo)
    return next((i for i, p in enumerate(_PRIORIDADE) if re.search(p, t)), len(_PRIORIDADE))


def _imagem(caminho: str) -> dict | None:
    try:
        im = Image.open(caminho)
        im.load()
    except Exception:
        return None
    if im.mode not in ("RGB", "L"):
        im = im.convert("RGB")
    if max(im.size) > LADO_MAX:
        im.thumbnail((LADO_MAX, LADO_MAX))
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=88)
    return {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                        "data": base64.standard_b64encode(buf.getvalue()).decode()}}


def montar(caso: dict) -> list[dict]:
    """Conteúdo da mensagem: imagens, depois o caso e as peças."""
    blocos: list[dict] = []
    rotulos = []
    for im in [i for i in caso.get("imagens", []) if i.get("imagem")][:MAX_IMAGENS]:
        b = _imagem(im["imagem"])
        if b:
            blocos.append(b)
            rotulos.append(f"imagem {len(rotulos) + 1}: página {im['pagina']} de \"{im['titulo']}\"")
    docs = [d for d in caso.get("documentos", []) if d.get("texto")]
    docs.sort(key=lambda d: (_peso(d["titulo"]), d["ordem"]))
    pecas, omitidas, usado = [], [], 0
    for d in docs:
        try:
            txt = Path(d["texto"]).read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        txt = re.sub(r"\n{3,}", "\n\n", txt)
        if usado + len(txt) > ORCAMENTO_TEXTO:
            omitidas.append(d["titulo"])
            continue
        usado += len(txt)
        pecas.append(f"=== PEÇA {d['ordem']}: {d['titulo']} ===\n{txt}")
    enxuto = {k: v for k, v in caso.items() if k not in ("documentos", "imagens")}
    enxuto["arvore"] = [f"{d['ordem']}. {d['titulo']}" + ("" if d.get("texto") else "  [não baixada]")
                        for d in caso.get("documentos", [])]
    texto = ("IMAGENS ACIMA, NA ORDEM:\n" + "\n".join(rotulos) + "\n\n" if rotulos else "SEM IMAGENS.\n\n")
    texto += "CASO:\n" + json.dumps(enxuto, ensure_ascii=False, indent=1)
    texto += "\n\nPEÇAS (texto extraído; OCR de papel pode estar ruim):\n\n" + "\n\n".join(pecas)
    if omitidas:
        texto += "\n\nPEÇAS OMITIDAS POR TAMANHO: " + "; ".join(omitidas)
    blocos.append({"type": "text", "text": texto})
    return blocos


def _json(texto: str) -> dict:
    """O primeiro objeto JSON da resposta (tolera texto depois e quebra de linha dentro de string)."""
    i = texto.find("{")
    if i < 0:
        raise ValueError("resposta sem JSON")
    return json.JSONDecoder(strict=False).raw_decode(texto[i:])[0]


async def ler(client: anthropic.AsyncAnthropic, sistema: str, caso_arq: Path, saida: Path,
              sem: asyncio.Semaphore, modelo: str = MODELO, extra=None) -> tuple[str, str]:
    destino = saida / caso_arq.name
    if destino.exists():
        return caso_arq.stem, "já lido"
    caso = json.loads(caso_arq.read_text(encoding="utf-8"))
    async with sem:
        try:
            opcoes = ({"betas": ["server-side-fallback-2026-07-01"], "fallbacks": "default"}
                      if modelo.startswith("claude-opus") else {})
            conteudo = montar(caso) + ([{"type": "text", "text": extra(caso_arq)}] if extra else [])
            resp = await client.beta.messages.create(
                model=modelo, max_tokens=16000, system=sistema,
                output_config={"effort": "high"},
                messages=[{"role": "user", "content": conteudo}], **opcoes,
            )
        except anthropic.APIStatusError as e:
            return caso_arq.stem, f"erro {e.status_code}: {str(e.message)[:120]}"
        except anthropic.APIConnectionError as e:
            return caso_arq.stem, f"erro de conexão: {e}"
    if resp.stop_reason == "refusal":
        return caso_arq.stem, "recusado"
    texto = "".join(b.text for b in resp.content if b.type == "text")
    try:
        dado = _json(texto)
    except (ValueError, json.JSONDecodeError) as e:
        (saida / f"{caso_arq.stem}.bruto.txt").write_text(texto, encoding="utf-8")
        return caso_arq.stem, f"JSON inválido: {e}"
    dado["_modelo"] = resp.model
    dado["_uso"] = {"entrada": resp.usage.input_tokens, "saida": resp.usage.output_tokens}
    destino.write_text(json.dumps(dado, ensure_ascii=False, indent=1), encoding="utf-8")
    return caso_arq.stem, ",".join(f"{d.get('chave_ai')}:{d.get('decisao')}" for d in dado.get("decisoes", []))


async def rodar(casos: list[Path], instrucoes: Path | list[Path], saida: Path, paralelo: int, chave_api: str,
                workspace: str = "", aviso=print, modelo: str = MODELO, extra=None) -> None:
    saida.mkdir(parents=True, exist_ok=True)
    arquivos = instrucoes if isinstance(instrucoes, list) else [instrucoes]
    sistema = "\n\n".join(a.read_text(encoding="utf-8") for a in arquivos) + _AVISO_API
    sem = asyncio.Semaphore(paralelo)
    async with anthropic.AsyncAnthropic(
            api_key=chave_api, max_retries=6, timeout=900,
            default_headers={"anthropic-workspace-id": workspace} if workspace else None) as client:
        tarefas = [asyncio.create_task(ler(client, sistema, c, saida, sem, modelo, extra)) for c in casos]
        for i, t in enumerate(asyncio.as_completed(tarefas), 1):
            proc, res = await t
            aviso(f"[{i}/{len(casos)}] {proc} {res}")


# --- Message Batches API: sem limite de concorrência, metade do preço -----------

def _pedido(caso_arq: Path, sistema: list[dict], modelo: str, extra=None) -> dict:
    caso = json.loads(caso_arq.read_text(encoding="utf-8"))
    conteudo = montar(caso)
    if extra:
        conteudo.append({"type": "text", "text": extra(caso_arq)})
    return {"custom_id": caso_arq.stem, "params": {
        "model": modelo, "max_tokens": 16000, "system": sistema, "output_config": {"effort": "high"},
        "messages": [{"role": "user", "content": conteudo}]}}


def enviar_lotes(casos: list[Path], instrucoes: Path | list[Path], registro: Path, chave_api: str,
                 workspace: str = "", modelo: str = MODELO, limite_mb: float = 180, aviso=print,
                 extra=None) -> list[str]:
    """Envia os casos em lotes de até limite_mb e anota os ids em `registro` (JSON).
    extra(caso_arq) -> texto acrescentado à mensagem (ex.: as propostas a revisar)."""
    arquivos = instrucoes if isinstance(instrucoes, list) else [instrucoes]
    sistema = [{"type": "text", "text": "\n\n".join(a.read_text(encoding="utf-8") for a in arquivos) + _AVISO_API,
                "cache_control": {"type": "ephemeral"}}]
    client = anthropic.Anthropic(api_key=chave_api, max_retries=6, timeout=900,
                                 default_headers={"anthropic-workspace-id": workspace} if workspace else None)
    ids = json.loads(registro.read_text(encoding="utf-8")) if registro.exists() else []
    atual, tamanho = [], 0

    def envia():
        nonlocal atual, tamanho
        if atual:
            b = client.messages.batches.create(requests=atual)
            ids.append(b.id)
            registro.write_text(json.dumps(ids, indent=0), encoding="utf-8")
            aviso(f"lote {b.id}: {len(atual)} casos, {tamanho / 1e6:.0f} MB")
        atual, tamanho = [], 0

    for c in casos:
        p = _pedido(c, sistema, modelo, extra)
        t = len(json.dumps(p))
        if tamanho + t > limite_mb * 1e6:
            envia()
        atual.append(p)
        tamanho += t
    envia()
    return ids


def coletar_lotes(registro: Path, saida: Path, chave_api: str, workspace: str = "", aviso=print) -> dict:
    """Grava os resultados dos lotes terminados (um JSON por caso). Devolve o estado de cada lote."""
    client = anthropic.Anthropic(api_key=chave_api, max_retries=6, timeout=900,
                                 default_headers={"anthropic-workspace-id": workspace} if workspace else None)
    saida.mkdir(parents=True, exist_ok=True)
    estado = {}
    for bid in json.loads(registro.read_text(encoding="utf-8")):
        b = client.messages.batches.retrieve(bid)
        estado[bid] = b.processing_status
        if b.processing_status != "ended":
            continue
        for r in client.messages.batches.results(bid):
            destino = saida / f"{r.custom_id}.json"
            if destino.exists():
                continue
            if r.result.type != "succeeded":
                aviso(f"{r.custom_id}: {r.result.type}")
                continue
            msg = r.result.message
            texto = "".join(b.text for b in msg.content if b.type == "text")
            try:
                dado = _json(texto)
            except (ValueError, json.JSONDecodeError):
                (saida / f"{r.custom_id}.bruto.txt").write_text(texto, encoding="utf-8")
                continue
            dado["_modelo"] = msg.model
            dado["_uso"] = {"entrada": msg.usage.input_tokens, "saida": msg.usage.output_tokens, "lote": bid}
            destino.write_text(json.dumps(dado, ensure_ascii=False, indent=1), encoding="utf-8")
    return estado
