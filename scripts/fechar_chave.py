"""Fecha o lote 1: decisão final por chave, correções, lista de aprovação, pendências e a migração."""
import json, collections, re, os
from pathlib import Path
import psycopg
from dotenv import load_dotenv
from omnius import chave, carga_chave
load_dotenv(".env")
B = Path("dados/tratamento/chave"); L = B / "leitura"
autos = {a["chave_ai"]: a for a in json.load(open(B / "gaijul-chaves.json", encoding="utf-8"))}
casos = {f.stem: json.loads(f.read_text(encoding="utf-8")) for f in (B / "casos").glob("*.json")}


def carrega(p):
    out = {}
    for f in p.glob("*.json"):
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
        except Exception:
            continue
        for x in d.get("decisoes", []):
            if x.get("chave_ai") in autos:
                out[x["chave_ai"]] = {**x, "_processo_caso": f.stem}
    return out


fontes = {"opus": carrega(L / "a"), "haiku": carrega(L / "haiku"), "rev": carrega(L / "opus-rev")}
for k, v in carrega(L / "api-opus").items():
    fontes["opus"].setdefault(k, v)
for v in fontes["rev"].values():
    v["_revisor"] = "Opus"
for k, v in carrega(L / "haiku-rev").items():
    fontes["rev"].setdefault(k, {**v, "_revisor": "Haiku"})
cons_antigo = {c["chave_ai"]: c for c in chave.consolidar({"opus": fontes["opus"], "haiku": fontes["haiku"]}, autos)}
alvo = sorted({c for f in fontes.values() for c in f})
finais = []
for c in alvo:
    lid = {f: d[c] for f, d in fontes.items() if c in d}
    if "rev" in lid:
        r = chave.final(lid, autos.get(c))
    else:
        r = {k: cons_antigo[c][k] for k in ("estado", "decisao", "leituras")}
    finais.append({"chave_ai": c, "processo": autos[c]["processo"], **r})
# duplicata cujo registro que fica está pendente: não desativar (a grafia que fica não está decidida)
estado_de = {f["chave_ai"]: f["estado"] for f in finais}
for f in finais:
    if f["decisao"] == "duplicata" and f["estado"] in ("aceita", "aceita_revisao"):
        fica = next(iter(f["leituras"].values())).get("registro_que_fica")
        if estado_de.get(fica) in ("pendente", "conflito"):
            f["estado"], f["decisao"] = "pendente", None
        elif fica and not chave.erro_de_digitacao(f["chave_ai"], str(fica))                 and re.sub(r"[-/]?[AB]$", "", str(fica)) != re.sub(r"[-/]?[AB]$", "", f["chave_ai"]):
            # códigos distintos (ID do AI-e x número impresso?): fora da carga, decisão do Matheus
            f["estado"], f["decisao"] = "duplicata_codigos_distintos", None
print("estados:", collections.Counter(f["estado"] for f in finais))
print("decisões:", collections.Counter((f["estado"], f["decisao"]) for f in finais if f["decisao"]))

correcoes = [x for f in finais for x in chave.correcao(f, autos)]
print("correções:", collections.Counter(c["acao"] for c in correcoes))
dsn = os.environ["GAIJUL_DATABASE_URL"]
with psycopg.connect(dsn, options="-c default_transaction_read_only=on") as con:
    existentes = {r[0] for r in con.execute("SELECT chave_ai_norm FROM fiscalizacao.auto_infracao")}
ops, recusadas = carga_chave.planejar(correcoes, autos, existentes)
print("operações:", collections.Counter(o["acao"] for o in ops), "recusadas:", len(recusadas))

saida = B / "fechamento"; saida.mkdir(exist_ok=True)
json.dump(finais, open(saida / "decisoes-finais.json", "w", encoding="utf-8"), ensure_ascii=False, indent=0)
json.dump(correcoes, open(B.parent / "correcoes-chave.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
json.dump(ops, open(saida / "operacoes.json", "w", encoding="utf-8"), ensure_ascii=False, indent=0)
(saida / "migracao.sql").write_text(carga_chave.sql(ops, "66", "08/10/2026"), encoding="utf-8")


def resumo_leituras(f):
    return " | ".join(f"{k}: {d.get('decisao')}/{d.get('confianca')}" +
                      (f" ({d.get('numero_correto') or d.get('serie_correta') or d.get('registro_que_fica') or d.get('numero_impresso') or ''})")
                      for k, d in f["leituras"].items())


aprov = []
por_chave = collections.defaultdict(list)
for o in ops:
    por_chave[o["chave_atual"]].append(o)
for c in correcoes:
    a = autos[c["chave_ai"]]
    ev = c.get("evidencia") or {}
    aprov.append({"chave_ai": c["chave_ai"], "processo": a["processo"], "autuado": a["autuado"], "acao": c["acao"],
                  "para": c.get("destino"), "firmeza": "alta" if c.get("estado") in ("aceita", "confirmado") else "só a revisão (alta)",
                  "revisor": next((f["leituras"]["rev"].get("_revisor") for f in finais if f["chave_ai"] == c["chave_ai"] and "rev" in f["leituras"]), "sem revisão"),
                  "julgamentos": a["julgamentos"], "motivo": re.sub(r"\s+", " ", c.get("motivo") or "")[:500],
                  "sei": ev.get("sei"), "trecho": re.sub(r"\s+", " ", ev.get("trecho") or "")[:300],
                  "na_migracao": "sim" if c["chave_ai"] in por_chave or c.get("destino") in por_chave else "não"})
carga_chave.gravar_csv(aprov, saida / "aprovacao.csv", list(aprov[0].keys()))
pend = []
for f in finais:
    if f["estado"] in ("pendente", "conflito", "aguardando", "duplicata_codigos_distintos"):
        a = autos[f["chave_ai"]]
        just = next((d.get("justificativa") for d in f["leituras"].values() if d.get("justificativa")), "")
        pend.append({"chave_ai": f["chave_ai"], "processo": a["processo"], "autuado": a["autuado"],
                     "data_lavratura": a["data_lavratura"], "estado": f["estado"], "leituras": resumo_leituras(f),
                     "o_que_falta": re.sub(r"\s+", " ", just or "")[:600]})
for r in recusadas:
    a = autos.get(r["chave_ai"], {})
    pend.append({"chave_ai": r["chave_ai"], "processo": a.get("processo"), "autuado": a.get("autuado"),
                 "data_lavratura": a.get("data_lavratura"), "estado": "fora da carga", "leituras": r["acao"] + " → " + str(r.get("destino")),
                 "o_que_falta": r["recusa"] + ". " + re.sub(r"\s+", " ", r.get("motivo") or "")[:400]})
carga_chave.gravar_csv(pend, saida / "pendencias-chave.csv", list(pend[0].keys()))
print("aprovação:", len(aprov), "pendências:", len(pend), "->", saida)

# --- autos do SEI que não estão no GAIJUL (candidatos a cadastro) e o quadro da rodada ---
novos = {}
for fonte in ("opus-rev", "haiku-rev", "a", "haiku"):
    for f in (L / fonte).glob("*.json"):
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
        except Exception:
            continue
        for x in d.get("autos_no_sei_fora_do_gaijul") or []:
            num = re.sub(r"[^0-9A-Za-z]", "", f"{x.get('numero') or ''}{x.get('serie') or ''}").upper()
            if len(num) < 5 or num in existentes or num.lstrip("0") in {e.lstrip("0") for e in ()}:
                continue
            if num in novos:
                novos[num]["fontes"].add(fonte)
                continue
            novos[num] = {"numero": x.get("numero"), "serie": x.get("serie"), "autuado": x.get("autuado"),
                          "processo": f.stem, "sei": x.get("sei"), "trecho": re.sub(r"\s+", " ", x.get("trecho") or "")[:300],
                          "fontes": {fonte}}
existentes_sem_zero = {e.lstrip("0") for e in existentes}
novos = {k: v for k, v in novos.items() if k.lstrip("0") not in existentes_sem_zero}
lista_novos = [{**v, "fontes": ", ".join(sorted(v["fontes"])),
                "confirmado_por": "2+ leituras" if len(v["fontes"]) > 1 else "1 leitura"} for v in novos.values()]
if lista_novos:
    carga_chave.gravar_csv(lista_novos, saida / "autos-novos-sei.csv", list(lista_novos[0].keys()))

c_ops = collections.Counter(o["acao"] for o in ops)
quadro = {
    "registros internos novos (INT-SEM-AI, termo sem auto)": c_ops["rechavear"],
    "autos do SEI fora do GAIJUL (candidatos a cadastro)": len(lista_novos),
    "  confirmados por 2+ leituras": sum(1 for v in lista_novos if v["confirmado_por"] == "2+ leituras"),
    "desativados (duplicata, termo ou notificação como auto)": c_ops["desativar"],
    "corrigidos: número": c_ops["numero"],
    "corrigidos: série": c_ops["serie"],
    "anotados (número impresso na observação, chave mantida)": c_ops["anotar"],
    "termos acrescentados a autos": c_ops["termo"],
    "pendências para o servidor ambiental": len(pend),
}
(saida / "quadro.json").write_text(json.dumps(quadro, ensure_ascii=False, indent=1), encoding="utf-8")
print("\nQUADRO DA RODADA")
for k, v in quadro.items():
    print(f"  {k}: {v}")
