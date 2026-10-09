"""Correções de número, série e origem do auto (tratamento), só as de firmeza alta.

Nada vai para o GAIJUL: as correções saem em dados/tratamento/correcoes-ai.json
(e .csv) e o painel as mostra por cima das células, com o valor proposto.

Regras:

termo_como_auto (auto eletrônico)
    O código que o GAIJUL tem como número do auto aparece no SEI só como termo:
    título da árvore "Termo de Apreensão <código>", ou, no texto, sempre depois de
    "termo de ..." e nunca depois de "auto de infração". Nenhum título da árvore o
    trata como auto ("Auto de Infração <código>", "Anexo Multa <código>").
    - o termo já está ancorado em outro registro do GAIJUL (tabela termo, ou
      "Códigos originais" de um INT-SEM-AI): desativar;
    - a árvore tem o auto do processo e ele está no GAIJUL: desativar, e o termo
      vai para esse auto;
    - a árvore tem documento de auto sem número legível no título: nada (conferir);
    - senão: os termos do processo se agrupam num registro interno só,
      INT-SEM-AI-<hash do processo> (a convenção do GAIJUL para termo sem auto), com
      todos os termos da árvore que não são de outro registro. O primeiro registro
      é re-chaveado; os demais são desativados e os julgamentos vão para ele.

notificacao_como_auto (auto de papel)
    O número só aparece como "Notificação: <número>" no formulário cujo "Auto de
    Infração:" é outro auto do GAIJUL no mesmo processo: desativar.

serie
    O cabeçalho de uma decisão traz o mesmo número com outra série
    ("AUTO DE INFRAÇÃO: 010896/B"), nenhuma peça traz a série do GAIJUL, e a série
    nova não é de outro auto do GAIJUL.
"""
from __future__ import annotations

import csv
import hashlib
import json
import re
from collections import defaultdict
from pathlib import Path

from .classificar import normalizar
from .pistas import _AUTO_TITULO, _TERMO_TITULO, _TIPO_TERMO, _codigo_termo, _ident

# Rótulo logo antes do código, no texto: o mais próximo decide se é auto ou termo.
_ROTULO_AUTO = re.compile(r"auto\s*d[eo]\s*[il1]\s*n?\s*fra\w*|anexo\s+multa|\bai-?e?\b|\ba\.\s?i\.")
_ROTULO_TERMO = re.compile(r"termos?\s+de\s+(embargo|apreensao|demolicao|destruicao|inutilizacao|guarda|deposito)")
_NOTIFICACAO = re.compile(r"auto de infracao\s*:\s*(\d{4,6})\s*[-/]?\s*([ab])\b[^\n]{0,40}?notificacao\s*:\s*"
                          r"(\d{4,6})\s*[-/]?\s*([ab])\b")
_SERIE_CABECALHO = re.compile(r"AUTO DE (?:DE )?INFRA[ÇC][ÃA]O\s*:?\s*(?:n[º°o]\.?\s*)?(\d{4,6})\s*[-–/]\s*([A-Z])\b")
JANELA = 70


def chave_artificial(processo: str) -> str:
    """Número artificial estável para os termos sem auto de um processo (formato dos INT-SEM-AI do GAIJUL)."""
    return "INT-SEM-AI-" + hashlib.sha1(f"omnius|{processo}".encode()).hexdigest()[:12].upper()


def rotulos_no_texto(texto: str, codigo: str) -> tuple[int, dict[str, int], str]:
    """Quantas vezes o código aparece depois de rótulo de auto, e depois de cada tipo de
    termo (texto normalizado). Devolve também um trecho de exemplo."""
    t = normalizar(texto)
    auto, termos, exemplo = 0, defaultdict(int), ""
    for m in re.finditer(rf"(?<![0-9a-z]){re.escape(codigo.lower())}(?![0-9a-z])", t):
        antes = t[max(0, m.start() - JANELA):m.start()]
        pa = max((x.end() for x in _ROTULO_AUTO.finditer(antes)), default=-1)
        rt = list(_ROTULO_TERMO.finditer(antes))
        pt = rt[-1].end() if rt else -1
        if pa > pt:
            auto += 1
        elif pt > pa:
            tipo = _TIPO_TERMO[rt[-1][1]]
            termos[tipo] += 1
            exemplo = exemplo or re.sub(r"\s+", " ", t[max(0, m.start() - JANELA):m.end() + 20])
    return auto, dict(termos), exemplo


def arvore_do_processo(documentos: Path, processo: str) -> list[dict]:
    indice = documentos / processo / "indice.json"
    if not indice.exists():
        return []
    return json.loads(indice.read_text(encoding="utf-8")).get("documentos", [])


_DOC_AUTO = re.compile(r"^(?:Anexo\s+)?(?:Auto\s+de\s+Infra[çc][ãa]o|Multa)\b(?!.*complemento)", re.I)


def ler_arvore(docs: list[dict]) -> tuple[dict[str, list], dict[str, tuple], int]:
    """Da árvore: {ident do código: [(tipo do termo, código, doc)]}, {ident do auto: (número, doc)}
    e quantos documentos de auto não têm número legível no título."""
    termos, autos, sem_numero = defaultdict(list), {}, 0
    for d in docs:
        titulo = d.get("titulo") or ""
        m = _TERMO_TITULO.match(titulo)
        if m:
            tipo = _TIPO_TERMO.get(normalizar(m[1]).split()[0])
            if tipo:
                cod = _codigo_termo(m)
                termos[_ident(cod)].append((tipo, cod, d))
        m = _AUTO_TITULO.match(titulo)
        if m:
            numero = f"{m[1]}-{m[2].upper()}" if m[1] else m[3].upper()
            autos.setdefault(_ident(numero), (numero, d))
        elif _DOC_AUTO.match(titulo):
            sem_numero += 1
    return termos, autos, sem_numero


def _ev(d: dict | None, trecho: str) -> dict:
    return {"sei": (d or {}).get("sei") or "", "titulo": (d or {}).get("titulo") or "", "trecho": trecho[:300]}


def analisar(exportados: list[dict], dados: Path, regex: Path | None = None) -> list[dict]:
    """Correções de firmeza alta para os autos do GAIJUL exportados (foto local)."""
    por_ident = defaultdict(list)
    for r in exportados:
        por_ident[_ident(re.sub(r"-X\d+$", "", r["chave_ai"]))].append(r)
    ancorado = defaultdict(set)  # ident do termo -> chaves que já o têm
    for r in exportados:
        for t in r["termos"]:
            ancorado[_ident(t["codigo"])].add(r["chave_ai"])
        if r["chave_ai"].startswith("INT-SEM-AI"):
            m = re.search(r"Códigos originais:([^.]*)", r["auto"].get("observacao") or "")
            for c in re.findall(r"[0-9A-Z]{7,8}", m[1] if m else ""):
                ancorado[_ident(c)].add(r["chave_ai"])
    por_processo = defaultdict(list)
    for r in exportados:
        por_processo[re.sub(r"\D", "", r["auto"].get("processo") or "")].append(r)

    saida: list[dict] = []
    for processo, regs in sorted(por_processo.items()):
        pacote = dados / "pacotes" / f"{processo}.txt"
        if not pacote.exists():
            continue
        texto = None
        grupo: list[tuple] = []  # termos cadastrados como auto, sem auto no processo: um registro interno só
        termos_arv, autos_arv, autos_sem_numero = ler_arvore(arvore_do_processo(dados / "documentos", processo))
        for r in regs:
            a, chave = r["auto"], r["chave_ai"]
            numero = a.get("numero_ai") or ""
            if chave.startswith("INT-SEM-AI") or not numero:
                continue
            base = {"chave_ai": chave, "processo": processo}
            ident = _ident(numero + (a.get("serie") or ""))

            # termo cadastrado como auto (eletrônico)
            if not numero.isdigit() and ident not in autos_arv:
                tipo, ev = None, None
                if ident in termos_arv:
                    tipo, cod, d = termos_arv[ident][0]
                    ev = _ev(d, d.get("titulo") or "")
                else:
                    texto = texto if texto is not None else pacote.read_text(encoding="utf-8", errors="replace")
                    n_auto, n_termos, exemplo = rotulos_no_texto(texto, numero)
                    if not n_auto and n_termos:
                        tipo = max(n_termos, key=n_termos.get)
                        ev = _ev(None, exemplo)
                if tipo:
                    termo = {"tipo_termo": tipo, "codigo": numero, "emitido_em": a.get("data_lavratura")}
                    outros = sorted(ancorado.get(ident, set()) - {chave})
                    reais = [x for k in autos_arv for x in por_ident.get(k, []) if x["chave_ai"] != chave]
                    rot = f"termo de {tipo.lower()} {numero}"
                    if outros:
                        saida.append({**base, "regra": "termo_como_auto", "acao": "desativar", "destino": outros[0],
                                      "motivo": f"É o {rot}, que já está no GAIJUL ligado a {outros[0]}.",
                                      "evidencia": ev, "mudancas": {}})
                    elif reais:
                        destino = reais[0]["chave_ai"]
                        saida.append({**base, "regra": "termo_como_auto", "acao": "desativar", "destino": destino,
                                      "motivo": f"É o {rot} do auto {destino}; o termo passa para esse auto.",
                                      "evidencia": ev, "mudancas": {}})
                        saida.append({"chave_ai": destino, "processo": processo, "regra": "termo_como_auto",
                                      "acao": "receber_termo", "destino": chave,
                                      "motivo": f"Recebe o {rot}, que estava cadastrado como auto ({chave}).",
                                      "evidencia": ev,
                                      "mudancas": {"termos": [reais[0]["termos"], reais[0]["termos"] + [termo]]}})
                    elif autos_sem_numero:
                        pass  # há auto na árvore sem número no título: pode ser o deste termo
                    else:
                        grupo.append((r, termo, ev))
                    continue

            # notificação cadastrada como auto (papel)
            if numero.isdigit() and ident not in autos_arv:
                texto = texto if texto is not None else pacote.read_text(encoding="utf-8", errors="replace")
                for m in _NOTIFICACAO.finditer(normalizar(texto)):
                    if _ident(m[3] + m[4]) != ident:
                        continue
                    auto_real = _ident(m[1] + m[2])
                    reais = [x for x in por_ident.get(auto_real, []) if x["chave_ai"] != chave
                             and re.sub(r"\D", "", x["auto"].get("processo") or "") == processo]
                    if reais:
                        destino = reais[0]["chave_ai"]
                        saida.append({**base, "regra": "notificacao_como_auto", "acao": "desativar",
                                      "destino": destino,
                                      "motivo": f"{numero}-{a.get('serie')} é o número da notificação do auto "
                                                f"{destino}, que já está no GAIJUL neste processo.",
                                      "evidencia": _ev(None, m[0]), "mudancas": {}})
                        break

        if grupo:
            saida += _agrupar(processo, grupo, termos_arv, ancorado, por_ident)

    saida += _series(exportados, por_ident, regex, dados)
    return saida


def _agrupar(processo: str, grupo: list[tuple], termos_arv: dict, ancorado: dict, por_ident: dict) -> list[dict]:
    """Termos sem auto num processo: um registro interno só, INT-SEM-AI-<hash do processo>,
    com todos os termos do processo. O primeiro registro do grupo é re-chaveado; os
    demais são desativados, e os julgamentos deles vão para o registro interno."""
    grupo = sorted(grupo, key=lambda g: g[0]["chave_ai"])
    nova = chave_artificial(processo)
    chaves = {r["chave_ai"] for r, _, _ in grupo}
    ancora, _, ev_ancora = grupo[0]
    termos, vistos = [], set()

    def junta(t: dict) -> None:
        k = _ident(t["codigo"])
        if k not in vistos:
            vistos.add(k)
            termos.append(t)

    for t in ancora["termos"]:
        junta(t)
    for _, t, _ in grupo:
        junta(t)
    for k, lista in termos_arv.items():  # os demais termos da árvore, se não forem de outro registro
        if ancorado.get(k, set()) - chaves or any(x["chave_ai"] not in chaves for x in por_ident.get(k, [])):
            continue
        tipo, cod, _ = lista[0]
        junta({"tipo_termo": tipo, "codigo": cod, "emitido_em": None})
    codigos = ", ".join(f"{t['tipo_termo'].lower()} {t['codigo']}" for t in termos)
    a = ancora["auto"]
    nota = (f"Registro interno: termos sem auto de infração no processo SEI {processo} ({codigos}). "
            f"Não é número oficial de auto. Códigos originais: {' / '.join(t['codigo'] for t in termos)}. "
            "Fonte: Omnius (tratamento).")
    mud = {"auto.numero_ai": [a.get("numero_ai"), nova], "termos": [ancora["termos"], termos],
           "auto.observacao": [a.get("observacao"), (a.get("observacao") + "\n" if a.get("observacao") else "") + nota]}
    if a.get("serie"):
        mud["auto.serie"] = [a["serie"], None]
    outros = [r["chave_ai"] for r, _, _ in grupo[1:]]
    saida = [{"chave_ai": ancora["chave_ai"], "processo": processo, "regra": "termo_como_auto", "acao": "rechavear",
              "destino": nova, "evidencia": ev_ancora, "mudancas": mud,
              "motivo": f"O {a.get('numero_ai')} é termo, e o processo não tem auto de infração: vira o registro "
                        f"interno {nova}, que reúne os {len(termos)} termo(s) do processo ({codigos})"
                        + (f" e os julgamentos de {', '.join(outros)}" if outros else "") + "."}]
    for r, t, ev in grupo[1:]:
        saida.append({"chave_ai": r["chave_ai"], "processo": processo, "regra": "termo_como_auto",
                      "acao": "desativar", "destino": nova, "evidencia": ev, "mudancas": {},
                      "motivo": f"É o termo de {t['tipo_termo'].lower()} {t['codigo']}, agrupado no registro interno "
                                f"{nova} do processo" + (" (os julgamentos vão para ele)." if r["julgamentos"] else ".")})
    return saida


def _series(exportados: list[dict], por_ident: dict, regex: Path | None, dados: Path) -> list[dict]:
    """Série pelo cabeçalho das decisões, quando nenhuma peça traz a série do GAIJUL."""
    if regex is None or not regex.exists():
        return []
    saida = []
    for r in exportados:
        a, chave = r["auto"], r["chave_ai"]
        numero, serie = a.get("numero_ai") or "", a.get("serie")
        if not (numero.isdigit() and serie):
            continue
        arq = regex / f"{chave}.json"
        if not arq.exists():
            continue
        reg = json.loads(arq.read_text(encoding="utf-8"))
        nova = (reg.get("auto") or {}).get("serie")
        if not nova or nova == serie or _ident((reg["auto"].get("numero_ai") or "")) != _ident(numero):
            continue
        ev = next((e for e in reg.get("evidencias", []) if e["campo"] == "auto.serie"), None)
        if not ev or not _SERIE_CABECALHO.search(ev.get("trecho") or ""):
            continue
        if any(x["chave_ai"] != chave for x in por_ident.get(_ident(numero + nova), [])):
            continue  # a série nova é de outro auto do GAIJUL
        processo = re.sub(r"\D", "", a.get("processo") or "")
        pacote = dados / "pacotes" / f"{processo}.txt"
        texto = pacote.read_text(encoding="utf-8", errors="replace") if pacote.exists() else ""
        n = str(int(numero))
        if re.search(rf"(?<!\d)0*{n}\s*[-–/]\s*{serie}\b", texto, re.I):
            continue  # alguma peça traz a série do GAIJUL
        saida.append({"chave_ai": chave, "processo": processo, "regra": "serie", "acao": "alterar",
                      "destino": f"{numero}-{nova}",
                      "motivo": f"O cabeçalho da decisão traz {numero}-{nova}; nenhuma peça traz {numero}-{serie}.",
                      "evidencia": {"sei": ev.get("sei") or "", "titulo": ev.get("titulo") or "",
                                    "trecho": ev.get("trecho") or ""},
                      "mudancas": {"auto.serie": [serie, nova]}})
    return saida


def gravar(correcoes: list[dict], pasta: Path) -> Path:
    pasta.mkdir(parents=True, exist_ok=True)
    arquivo = pasta / "correcoes-ai.json"
    arquivo.write_text(json.dumps(correcoes, ensure_ascii=False, indent=1), encoding="utf-8")
    with (pasta / "correcoes-ai.csv").open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(["chave_ai", "processo", "regra", "acao", "destino", "campo", "de", "para", "motivo",
                    "sei", "titulo", "trecho"])
        for c in correcoes:
            ev = c.get("evidencia") or {}
            linhas = list(c["mudancas"].items()) or [("", [None, None])]
            for campo, (de, para) in linhas:
                w.writerow([c["chave_ai"], c["processo"], c["regra"], c["acao"], c.get("destino") or "", campo,
                            json.dumps(de, ensure_ascii=False) if isinstance(de, list) else de,
                            json.dumps(para, ensure_ascii=False) if isinstance(para, list) else para,
                            c["motivo"], ev.get("sei"), ev.get("titulo"), ev.get("trecho")])
    return arquivo


def carregar(pasta: Path) -> list[dict]:
    """Correções locais: as do tratamento da chave (correcoes-chave.json, lote 1) valem por cima
    das antigas (correcoes-ai.json) para o mesmo auto."""
    ler = lambda nome: json.loads((pasta / nome).read_text(encoding="utf-8")) if (pasta / nome).exists() else []
    chave = ler("correcoes-chave.json")
    cobertos = {c["chave_ai"] for c in chave}
    return chave + [c for c in ler("correcoes-ai.json") if c["chave_ai"] not in cobertos]
