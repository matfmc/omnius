"""Extração com LLM via OpenRouter: pacote do processo + pistas da regex -> Registro.

As regras são as do docs/gabarito.md (as mesmas do gabarito), e a saída é
validada pelo modelo Registro; se vier fora do formato, o modelo recebe o erro e
tenta mais uma vez. Os provedores que guardam ou treinam com os dados ficam de
fora (data_collection: deny).
"""
from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass

import httpx

from .config import RAIZ
from .esquema import Registro

URL = "https://openrouter.ai/api/v1/chat/completions"
TENTATIVAS_FORMATO = 2


@dataclass
class Uso:
    modelo: str
    tokens_entrada: int = 0
    tokens_saida: int = 0
    custo: float = 0.0
    segundos: float = 0.0
    tentativas: int = 0


def instrucoes() -> str:
    regras = (RAIZ / "docs" / "gabarito.md").read_text(encoding="utf-8")
    esquema = json.dumps(Registro.model_json_schema(), ensure_ascii=False, separators=(",", ":"))
    return (
        "Você extrai dados de processos de auto de infração ambiental do ICMBio a partir de "
        "documentos do SEI, no formato das tabelas do sistema GAIJUL. Siga as regras abaixo à "
        "risca. Leia só o pacote enviado; nunca invente: sem evidência, o campo fica null.\n\n"
        "Responda APENAS com um objeto JSON válido no esquema `Registro` (abaixo), sem texto antes "
        "ou depois. `extras` sempre vazio. Uma evidência por valor preenchido, com o caminho do "
        "campo (ex.: 'auto.valor_multa', 'termos[0]', 'julgamentos[0].resultado') e um trecho "
        "literal curto do documento. As PISTAS vêm de expressões regulares: confira no texto antes "
        "de usar.\n\n"
        f"=== REGRAS ===\n{regras}\n\n=== ESQUEMA JSON (Registro) ===\n{esquema}\n"
    )


def _json_da_resposta(texto: str) -> dict:
    texto = texto.strip()
    m = re.search(r"```(?:json)?\s*(\{.*\})\s*```", texto, re.S)
    if m:
        texto = m[1]
    inicio, fim = texto.find("{"), texto.rfind("}")
    return json.loads(texto[inicio:fim + 1])


class ClienteLLM:
    def __init__(self, chave: str, modelo: str, timeout: float = 600):
        if not chave:
            raise RuntimeError("OPENROUTER_API_KEY vazio no .env: rode montar-env.ps1")
        self.modelo = modelo
        self.http = httpx.Client(timeout=timeout, headers={
            "Authorization": f"Bearer {chave}",
            "X-Title": "Omnius (ICMBio)",
        })
        self.sistema = instrucoes()

    def fechar(self) -> None:
        self.http.close()

    def _chamar(self, mensagens: list[dict], uso: Uso) -> str:
        corpo = {
            "model": self.modelo,
            "messages": mensagens,
            "response_format": {"type": "json_object"},
            "max_tokens": 16000,
            "usage": {"include": True},
            "provider": {"data_collection": "deny"},
        }
        for tentativa in range(4):
            try:
                r = self.http.post(URL, json=corpo)
                if r.status_code in (429, 500, 502, 503, 504):
                    raise httpx.HTTPStatusError(f"HTTP {r.status_code}", request=r.request, response=r)
                r.raise_for_status()
                dados = r.json()
                break
            except (httpx.TransportError, httpx.HTTPStatusError) as e:
                if tentativa == 3 or (isinstance(e, httpx.HTTPStatusError)
                                      and e.response.status_code not in (429, 500, 502, 503, 504)):
                    detalhe = e.response.text[:300] if isinstance(e, httpx.HTTPStatusError) else str(e)
                    raise RuntimeError(f"OpenRouter falhou: {detalhe}") from e
                time.sleep(5 * 2 ** tentativa)
        if "error" in dados:
            raise RuntimeError(f"OpenRouter: {dados['error']}")
        u = dados.get("usage") or {}
        uso.tokens_entrada += u.get("prompt_tokens", 0)
        uso.tokens_saida += u.get("completion_tokens", 0)
        uso.custo += float(u.get("cost") or 0)
        return dados["choices"][0]["message"].get("content") or ""

    def extrair(self, chave_ai: str, numero_ai: str | None, processo: str, pacote: str,
                pistas: dict) -> tuple[Registro, Uso]:
        uso = Uso(self.modelo)
        t0 = time.monotonic()
        usuario = (f"chave_ai: {chave_ai}\nnúmero do auto (do cadastro): {numero_ai}\n"
                   f"processo pesquisado: {processo}\n\n"
                   f"=== PISTAS (regex; confira) ===\n{json.dumps(pistas, ensure_ascii=False)}\n\n"
                   f"=== PACOTE DO PROCESSO ===\n{pacote}")
        mensagens = [{"role": "system", "content": self.sistema}, {"role": "user", "content": usuario}]
        erro = None
        for _ in range(TENTATIVAS_FORMATO):
            uso.tentativas += 1
            resposta = self._chamar(mensagens, uso)
            try:
                dados = _json_da_resposta(resposta)
                dados["chave_ai"], dados["processo_pesquisado"], dados["extras"] = chave_ai, processo, []
                reg = Registro.model_validate(dados)
                uso.segundos = time.monotonic() - t0
                return reg, uso
            except (ValueError, json.JSONDecodeError) as e:
                erro = str(e)[:1500]
                mensagens += [{"role": "assistant", "content": resposta},
                              {"role": "user", "content": f"A resposta não validou no esquema: {erro}\n"
                                                          "Responda de novo só com o JSON corrigido."}]
        uso.segundos = time.monotonic() - t0
        raise ValueError(f"resposta fora do esquema após {TENTATIVAS_FORMATO} tentativas: {erro}")
