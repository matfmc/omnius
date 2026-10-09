"""Exportação para ETL dos valores coletados que completam ou corrigem o GAIJUL.

Mesma comparação do painel (visualizar.celula e visualizar.encontro), célula a célula:

    completa   o GAIJUL está vazio e a coleta achou valor, com confiança alta ou média
    corrige    os dois têm valor e divergem, com confiança alta

Fica de fora a chave (número e série: tratada no lote 1, carga própria), o texto livre
(descrições, observações: não é divergência, é redação) e os campos que o GAIJUL deriva
(tipo, tipo de infração). Uma linha por valor, no formato longo, com o destino no modelo
atual do GAIJUL e a evidência (documento SEI e trecho). Nada é gravado no GAIJUL.
"""
from __future__ import annotations

import csv
import json
import re
from pathlib import Path

from . import visualizar as V

FORA = {"auto.numero_ai", "auto.serie", "auto.tipo", "auto.tipo_infracao", "j1.mudanca_enquadramento",
        "j2.mudanca_enquadramento", "j1.processo_decisao", "j2.processo_decisao"}
# Colunas que saíram de auto_infracao nas migrações 58 a 60 do GAIJUL: onde o valor entra hoje.
DESTINO = {
    "auto.embargo": "auto_sancao: EMBARGO", "auto.apreensao": "auto_sancao: APREENSAO",
    "auto.demolicao": "auto_sancao: DEMOLICAO", "auto.destruicao": "auto_sancao: DESTRUICAO",
    "auto.multa": "auto_sancao: MULTA_SIMPLES", "auto.guarda": "termo: GUARDA (ligado à apreensão)",
    "auto.nome_uc": "auto_infracao.uc_id (pelo nome em unidades.nome)",
    "auto.municipio": "auto_infracao.municipio (texto) e municipio_id (IBGE)",
    "termos": "termo (tipo_termo, codigo, emitido_em)",
}
COLUNAS_CSV = ["tipo", "chave_ai", "auto_id", "processo", "tabela", "instancia", "campo", "destino_gaijul",
               "valor_gaijul", "valor_novo", "confianca", "fonte", "sei", "documento", "trecho", "nota"]


def _destino(col_id: str) -> tuple[str, int | None, str]:
    """(tabela, instância, campo) e o destino no GAIJUL de uma coluna do painel."""
    if col_id == "termos":
        return "termo", None, "termos"
    pre, campo = col_id.split(".", 1)
    if pre == "auto":
        return "auto_infracao", None, campo
    return "julgamento", int(pre[1]), campo


def _valor(v):
    if isinstance(v, (list, dict)):
        return json.dumps(v, ensure_ascii=False)
    if isinstance(v, bool):
        return "true" if v else "false"
    return "" if v is None else str(v)


def exportar(pastas: dict[str, Path], gaijul: dict[str, dict], renomear: dict[str, str] | None = None) -> list[dict]:
    registros = V._ler_registros(pastas)
    for antiga, atual in (renomear or {}).items():
        if antiga in registros:
            velho = registros.pop(antiga)
            destino = registros.setdefault(atual, {})
            for f, r in velho.items():
                destino.setdefault(f, r)
    cols = [c for c in V.colunas() if c["id"] not in FORA]
    saida = []
    for chave, regs in sorted(registros.items()):
        g = gaijul.get(chave)
        if g is None or not regs:
            continue
        valores = {f: V._valores(r) for f, r in regs.items()}
        evs = {f: V._evidencias(r) for f, r in regs.items()}
        gvals = V._valores(g)
        for col in cols:
            if col["campo"] in V.TEXTO_LIVRE:
                continue
            achados = {}
            for f in regs:
                v, caminhos = valores[f].get(col["id"], (None, []))
                achados[f] = (v, next((evs[f][c] for c in caminhos if c in evs[f]), None))
            c = V.celula(col, achados, chave)
            if not c:
                continue
            gv = gvals.get(col["id"], (None,))[0]
            enc = V.encontro(col["campo"], c[4], gv, True)
            nivel = c[1]
            if enc == "so_coletado" and nivel in ("alta", "media"):
                tipo = "completa"
            elif enc == "diverge" and nivel == "alta":
                tipo = "corrige"
            else:
                continue
            fonte, _, sei, titulo, trecho, _, deduzido = next(
                (d for d in c[3] if d[1] != "—"), ["", "", "", "", "", "", ""])
            tabela, instancia, campo = _destino(col["id"])
            saida.append({
                "tipo": tipo, "chave_ai": chave, "auto_id": g.get("auto_id"),
                "processo": (g.get("auto") or {}).get("processo") or "",
                "tabela": tabela, "instancia": instancia or "", "campo": campo,
                "destino_gaijul": DESTINO.get(col["id"], f"{tabela}.{campo}"),
                "valor_gaijul": _valor(gv), "valor_novo": _valor(c[4]), "confianca": nivel,
                "fonte": fonte, "sei": sei, "documento": titulo,
                "trecho": re.sub(r"\s+", " ", trecho or "")[:300],
                "nota": "; ".join(x for x in (c[2], "deduzido de outro campo" if deduzido else "") if x),
            })
    return saida


def gravar(linhas: list[dict], pasta: Path, data_foto: str) -> dict:
    pasta.mkdir(parents=True, exist_ok=True)
    for tipo in ("completa", "corrige"):
        with (pasta / f"valores-{tipo}.csv").open("w", newline="", encoding="utf-8-sig") as f:
            w = csv.DictWriter(f, fieldnames=COLUNAS_CSV, delimiter=";")
            w.writeheader()
            w.writerows(l for l in linhas if l["tipo"] == tipo)
    (pasta / "valores.jsonl").write_text("\n".join(json.dumps(l, ensure_ascii=False) for l in linhas) + "\n",
                                         encoding="utf-8")
    resumo: dict = {"foto_gaijul": data_foto, "total": len(linhas), "por_tipo": {}, "por_campo": {}}
    for l in linhas:
        resumo["por_tipo"][l["tipo"]] = resumo["por_tipo"].get(l["tipo"], 0) + 1
        k = f"{l['tipo']}|{l['tabela']}{l['instancia'] and ' ' + str(l['instancia'])}.{l['campo']}|{l['confianca']}"
        resumo["por_campo"][k] = resumo["por_campo"].get(k, 0) + 1
    resumo["por_campo"] = dict(sorted(resumo["por_campo"].items(), key=lambda x: -x[1]))
    (pasta / "resumo.json").write_text(json.dumps(resumo, ensure_ascii=False, indent=1), encoding="utf-8")
    return resumo
