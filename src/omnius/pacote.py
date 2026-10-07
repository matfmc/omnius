"""Pacote de texto de um processo: o que a extração (regex e LLM) lê.

Junta, num texto só e dentro de um orçamento de caracteres:
  1. a árvore do processo em uma linha por documento (códigos de termos e da
     ordem de fiscalização costumam estar só no título);
  2. as peças baixadas, por prioridade: decisões, Resumo, auto de infração,
     termos, prescrição, relatório/parecer/minuta, demais.

Para economizar, tira o rodapé repetitivo do SEI (autenticidade, CRC, "Criado
por") e, nas digitalizações longas, guarda só as primeiras páginas (o auto) e as
páginas com palavras de interesse.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

# Ordem de leitura; o que não está aqui entra por último, se couber.
PRIORIDADE = [
    "julgamento_1a", "julgamento_2a", "decisao_recurso", "decisao_outra", "resumo",
    "auto_infracao", "embargo", "prescricao", "relatorio_circunstanciado", "parecer",
    "minuta_ou_proposta", "despacho_saneador", "transito_em_julgado", "adesao_conversao",
    "conciliacao", "ata_julgamento", "publicacao_julgamento", "sentenca_judicial",
    "digitalizacao",
]
# Sem extras por enquanto: pagamento e planilha de débito não entram.
FORA = {"quitacao_pagamento", "planilha_debito"}

ORCAMENTO = 60_000  # caracteres (~15 mil tokens)
LIMITE_PECA = 15_000  # uma peça longa não come o orçamento todo
PAGINAS_INICIAIS = 3

_INTERESSE = re.compile(
    r"julgament|decid|decis|homolog|auto de infra|embarg|apreens|prescri|recurs|multa|r\$|"
    r"termo de|ordem de fiscaliza|enquadra|art\.? ?\d", re.I)
_RODAPE = re.compile(
    r"^(a autenticidade do documento pode ser conferida.*|informando o c[oó]digo verificador.*|"
    r"e o c[oó]digo crc.*|criado por.*|, vers[aã]o \d+ por.*|em \d{2}/\d{2}/\d{4} \d{2}:\d{2}:\d{2}\.|"
    r"\.|,|refer[eê]ncia: processo n[ºo°].*|sei n[ºo°] \d+)$", re.I)
_PAGINA = re.compile(r"^=== página (\d+) ===$", re.M)


@dataclass
class Peca:
    ordem: int
    sei: str | None
    titulo: str
    categoria: str | None
    texto: str
    cortada: bool = False


@dataclass
class Pacote:
    processo: str
    texto: str
    pecas: list[Peca] = field(default_factory=list)
    omitidas: list[str] = field(default_factory=list)  # títulos que não couberam

    @property
    def caracteres(self) -> int:
        return len(self.texto)


def limpar(texto: str) -> str:
    """Tira linhas vazias e o rodapé de autenticação do SEI. A linha da assinatura
    ("Documento assinado eletronicamente por ..., em dd/mm/aaaa") fica: tem a data."""
    linhas = [l.strip() for l in texto.splitlines()]
    return "\n".join(l for l in linhas if l and not _RODAPE.match(l))


def paginas_relevantes(texto: str) -> tuple[str, bool]:
    """Num texto com marcas de página, as primeiras páginas e as que têm palavra de
    interesse. Devolve o texto e se cortou alguma página."""
    partes = _PAGINA.split(texto)
    if len(partes) < 3:
        return texto, False
    paginas = [(int(partes[i]), partes[i + 1].strip()) for i in range(1, len(partes) - 1, 2)]
    escolhidas = [(n, t) for n, t in paginas if n <= PAGINAS_INICIAIS or _INTERESSE.search(t)]
    texto_novo = "\n".join(f"=== página {n} ===\n{t}" for n, t in escolhidas if t)
    return texto_novo, len(escolhidas) < len(paginas)


def _linha_arvore(d: dict) -> str:
    status = "" if d.get("status") in (None, "ok", "ok_ocr") else f" [{d['status']}]"
    return f"{d['ordem']:>3}. {d['titulo']}{status}"


def montar(pasta: Path, orcamento: int = ORCAMENTO) -> Pacote:
    indice = json.loads((pasta / "indice.json").read_text(encoding="utf-8"))
    docs = indice["documentos"]
    cabecalho = [f"PROCESSO {indice.get('protocolo_sei') or indice['processo']}",
                 "", "ÁRVORE DO PROCESSO (todos os documentos, em ordem):"]
    cabecalho += [_linha_arvore(d) for d in docs]
    texto = "\n".join(cabecalho) + "\n"

    ordem_cat = {c: i for i, c in enumerate(PRIORIDADE)}
    candidatos = [d for d in docs if d.get("texto") and d.get("status") in ("ok", "ok_ocr")
                  and d.get("categoria") not in FORA]
    candidatos.sort(key=lambda d: (ordem_cat.get(d.get("categoria"), len(PRIORIDADE)), d["ordem"]))

    pacote = Pacote(processo=indice["processo"], texto="")
    for d in candidatos:
        bruto = (pasta / d["texto"]).read_text(encoding="utf-8")
        corpo, cortada = paginas_relevantes(limpar(bruto))
        if len(corpo) > LIMITE_PECA:
            # Começo (cabeçalho, interessado, auto) e fim (dispositivo e assinaturas);
            # o que sai é o meio, a fundamentação.
            inicio, fim = LIMITE_PECA * 2 // 5, LIMITE_PECA * 3 // 5
            corpo, cortada = corpo[:inicio] + "\n[... trecho do meio cortado ...]\n" + corpo[-fim:], True
        bloco = (f"\n=== DOCUMENTO SEI {d.get('sei') or '?'} · {d['titulo']}"
                 f" · categoria {d.get('categoria') or '-'} ===\n{corpo}\n")
        if len(texto) + len(bloco) > orcamento:
            pacote.omitidas.append(d["titulo"])
            continue
        texto += bloco
        pacote.pecas.append(Peca(d["ordem"], d.get("sei"), d["titulo"], d.get("categoria"), corpo, cortada))
    pacote.texto = texto
    return pacote


def tokens_aproximados(texto: str) -> int:
    """~4 caracteres por token em português; só para estimar custo."""
    return len(texto) // 4
