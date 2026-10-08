"""Tratamento da chave do auto (número + série), lote 1 da rodada 2.

Monta, para cada auto ativo do GAIJUL, o dossiê do que o SEI diz sobre o número:
em que títulos da árvore ele aparece, quantas vezes o texto das peças o cita
depois de "auto de infração" e depois de "termo de ...", e quais outros números
de auto o processo cita. Daí sai a situação de cada chave:

    confirmado   o SEI cita o número como auto (título ou texto)
    grafia       o SEI cita como auto uma grafia equivalente (O/0, I/1) ou o mesmo
                 número com zeros à esquerda diferentes, e não a do GAIJUL
    serie        o SEI cita o mesmo número como auto, com outra série
    termo        o SEI cita o número só como termo
    notificacao  o SEI cita o número só como notificação
    parecido     o SEI não cita o número; cita como auto um número parecido (um
                 caractere trocado, dois invertidos, um a mais ou a menos) que não
                 é de outro auto do GAIJUL
    outro_auto   o SEI não cita o número; cita como auto número(s) que não estão no GAIJUL
    ausente      o SEI não cita o número nem outro auto
    sem_sei      processo sem texto coletado (sem árvore, restrito ou sem processo)

O dossiê é só evidência; a decisão (o que corrigir e com que firmeza) fica nas
regras de decisao() e, nos casos ambíguos, na dupla leitura por agentes.
Nada é gravado no GAIJUL.
"""
from __future__ import annotations

import json
import re
import sqlite3
from collections import Counter, defaultdict
from pathlib import Path

from .classificar import normalizar

# Rótulos que antecedem um código no texto normalizado (minúsculas, sem acento).
_ROT_AUTO = r"(?:auto\s*d[eo]\s*[il1]\s*n?\s*fra\w*|anexo\s+multa|\bai\b|\ba\.\s?i\.)"
_TERMOS = r"embargo|apreensao|demolicao|destruicao|inutilizacao|guarda|deposito"
_ROT_TERMO = rf"(?:termos?\s+de\s+(?:{_TERMOS}))"
_TIPO_DO_ROTULO = re.compile(rf"termos?\s+de\s+({_TERMOS})")
_ROT_NOTIF = r"(?:notificacao)"
_LIGA = r"[\s:,.\-]*(?:(?:de\s+)?(?:n[o°º]?|numero|num)\.?[\s:]*)?(?:de\s+)?"
_PAPEL = r"0*(\d{3,6})\s*[-/ ]?\s*([ab])(?![0-9a-z])"
_ELETR = r"((?=[0-9a-z]{0,7}[0-9])(?=[0-9a-z]{0,7}[a-z])[0-9a-z]{8})(?![0-9a-z])"
_CODIGO = re.compile(rf"(?<![0-9a-z])(?:{_PAPEL}|{_ELETR})")
_ROTULADO = re.compile(rf"(?P<rot>{_ROT_AUTO}|{_ROT_TERMO}|{_ROT_NOTIF}){_LIGA}(?:{_PAPEL}|{_ELETR})")
_TIPO_TERMO = {"embargo": "EMBARGO", "apreensao": "APREENSAO", "demolicao": "DEMOLICAO",
               "destruicao": "DESTRUICAO", "inutilizacao": "DESTRUICAO", "guarda": "GUARDA", "deposito": "GUARDA"}
_TITULO_AUTO = re.compile(r"^(?:anexo\s+)?(?:auto\s+de\s+infracao|anexo\s+multa|multa)\b(?!.*complemento)")
_TITULO_TERMO = re.compile(rf"^(?:anexo\s+)?termos?\s+de\s+({_TERMOS})")
_TITULO_NOTIF = re.compile(r"^(?:anexo\s+)?notificacao")
_CAB_DOC = re.compile(r"^=== (?:DOCUMENTO|página).*$", re.M)


def ident(numero: str, serie: str | None = None) -> str:
    """Forma de comparar: só letras e dígitos, maiúsculas, sem zeros à esquerda."""
    return re.sub(r"[^0-9A-Z]", "", f"{numero or ''}{serie or ''}".upper()).lstrip("0")


def equivalente(codigo: str) -> str:
    """Classe O/0 e I/1 (as confusões de digitação e de OCR mais comuns)."""
    return ident(codigo).translate(str.maketrans("OI", "01")).lstrip("0")


def _codigo(m, base: int) -> tuple[str, str]:
    """(forma, ident) do código casado: papel '013685-B', eletrônico 'O05YR5LT'."""
    if m.group(base):
        n, s = m.group(base), m.group(base + 1).upper()
        return f"{int(n):06d}-{s}", ident(n, s)
    c = m.group(base + 2).upper()
    return c, ident(c)


def _parecido(a: str, b: str) -> str | None:
    """Tipo de diferença pequena entre dois idents, ou None."""
    if a == b:
        return None
    if equivalente(a) == equivalente(b):
        return "O/0 ou I/1"
    if len(a) == len(b):
        dif = [i for i in range(len(a)) if a[i] != b[i]]
        if len(dif) == 1:
            return "um caractere trocado"
        if len(dif) == 2 and dif[1] == dif[0] + 1 and a[dif[0]] == b[dif[1]] and a[dif[1]] == b[dif[0]]:
            return "dois caracteres invertidos"
        return None
    curto, longo = sorted((a, b), key=len)
    if len(longo) - len(curto) == 1 and any(longo[:i] + longo[i + 1:] == curto for i in range(len(longo))):
        return "um caractere a mais ou a menos"
    return None


class Texto:
    """Árvore (sqlite) e texto das peças baixadas (documentos/<processo>/*.txt)."""

    def __init__(self, banco: Path, documentos: Path):
        self.documentos = documentos
        self.titulos: dict[str, list[tuple[str, str]]] = defaultdict(list)
        con = sqlite3.connect(f"file:{banco}?mode=ro", uri=True)
        try:
            for n, t in con.execute("SELECT numero, titulo FROM documento ORDER BY numero, ordem"):
                sei = re.search(r"\(?(\d{7,9})\)?\s*$", t or "")
                self.titulos[n].append((t or "", sei[1] if sei else ""))
            self.status = dict(con.execute("SELECT numero, status FROM processo"))
        finally:
            con.close()

    def pecas(self, processo: str) -> list[tuple[str, str, str]]:
        """[(sei, título, texto)] das peças baixadas, sem os cabeçalhos de página."""
        pasta = self.documentos / processo
        indice = pasta / "indice.json"
        if not indice.exists():
            return []
        saida = []
        for d in json.loads(indice.read_text(encoding="utf-8")).get("documentos", []):
            if d.get("texto") and (pasta / d["texto"]).exists():
                txt = (pasta / d["texto"]).read_text(encoding="utf-8", errors="replace")
                saida.append((d.get("sei") or "", d.get("titulo") or "", _CAB_DOC.sub(" ", txt)))
        return saida


def mencoes(texto: Texto, processo: str) -> dict:
    """Todos os códigos citados no processo, por papel (auto, termo, notificação), com
    contagem em título e em texto e até 3 trechos de exemplo por código."""
    m: dict[str, dict] = {}

    def anota(cod: str, idt: str, papel: str, onde: str, sei: str, titulo: str, trecho: str):
        e = m.setdefault(idt, {"forma": Counter(), "auto": 0, "termo": 0, "notificacao": 0,
                               "titulo_auto": 0, "titulo_termo": 0, "titulo_notificacao": 0,
                               "tipos_termo": Counter(), "trechos": []})
        e["forma"][cod] += 1
        e[f"titulo_{papel}" if onde == "titulo" else papel] += 1
        if len(e["trechos"]) < 3 and trecho not in [t[2] for t in e["trechos"]]:
            e["trechos"].append([sei, titulo[:90], trecho])
        return e

    for titulo, sei in texto.titulos.get(processo, []):
        t = normalizar(titulo)
        papel = ("auto" if _TITULO_AUTO.match(t) else "termo" if _TITULO_TERMO.match(t)
                 else "notificacao" if _TITULO_NOTIF.match(t) else None)
        if not papel:
            continue
        sem_sei = re.sub(r"\(?\d{7,9}\)?\s*$", "", t)
        for c in _CODIGO.finditer(sem_sei):
            cod, idt = _codigo(c, 1)
            e = anota(cod, idt, papel, "titulo", sei, titulo, titulo)
            if papel == "termo":
                e["tipos_termo"][_TIPO_TERMO[_TITULO_TERMO.match(t)[1]]] += 1
            break  # o primeiro código do título é o do documento
    for sei, titulo, corpo in texto.pecas(processo):
        t = normalizar(corpo)
        for r in _ROTULADO.finditer(t):
            rot = r["rot"]
            papel = "termo" if rot.startswith("termo") else "notificacao" if rot.startswith("notific") else "auto"
            cod, idt = _codigo(r, 2)
            trecho = re.sub(r"\s+", " ", t[max(0, r.start() - 40):r.end() + 30])
            e = anota(cod, idt, papel, "texto", sei, titulo, trecho)
            if papel == "termo":
                e["tipos_termo"][_TIPO_TERMO[_TIPO_DO_ROTULO.match(rot)[1]]] += 1
    for e in m.values():
        e["forma"] = e["forma"].most_common(1)[0][0]
        e["tipos_termo"] = dict(e["tipos_termo"])
    return m


def _como_auto(e: dict) -> int:
    return e["auto"] + e["titulo_auto"]


def situacao(auto: dict, men: dict, idents_gaijul: set[str], tem_texto: bool) -> tuple[str, dict]:
    """Situação da chave de um auto do GAIJUL diante das menções do seu processo."""
    if not tem_texto:
        return "sem_sei", {}
    papel_digitos = auto["numero_ai"].isdigit()
    proprio = ident(auto["numero_ai"], auto["serie"] if papel_digitos else None)
    e = men.get(proprio)
    if e and _como_auto(e):
        return "confirmado", {"forma": e["forma"], "como_auto": _como_auto(e), "como_termo": e["termo"] + e["titulo_termo"]}
    # grafia equivalente (O/0, I/1) citada como auto
    for idt, x in men.items():
        if idt != proprio and _como_auto(x) and equivalente(idt) == equivalente(proprio) and not papel_digitos:
            return "grafia", {"forma": x["forma"], "como_auto": _como_auto(x),
                              "gaijul_citado": bool(e), "outro_no_gaijul": idt in idents_gaijul}
    # mesmo número de papel com outra série
    if papel_digitos:
        num = ident(auto["numero_ai"])
        outras = [(idt, x) for idt, x in men.items() if _como_auto(x) and idt[:-1] == num and idt != proprio
                  and not idt[-1].isdigit()]
        if outras:
            idt, x = max(outras, key=lambda o: _como_auto(o[1]))
            return "serie", {"forma": x["forma"], "como_auto": _como_auto(x), "outro_no_gaijul": idt in idents_gaijul}
    if e and (e["termo"] + e["titulo_termo"]) and not _como_auto(e):
        return "termo", {"forma": e["forma"], "como_termo": e["termo"] + e["titulo_termo"],
                         "tipos": e["tipos_termo"]}
    if e and (e["notificacao"] + e["titulo_notificacao"]):
        return "notificacao", {"forma": e["forma"]}
    autos_sei = {idt: x for idt, x in men.items() if _como_auto(x)}
    parecidos = [(idt, x, _parecido(proprio, idt)) for idt, x in autos_sei.items()]
    parecidos = [p for p in parecidos if p[2] and p[0] not in idents_gaijul]
    if parecidos:
        idt, x, tipo = max(parecidos, key=lambda p: _como_auto(p[1]))
        return "parecido", {"forma": x["forma"], "como_auto": _como_auto(x), "diferenca": tipo}
    fora = {idt: x for idt, x in autos_sei.items() if idt not in idents_gaijul}
    if fora:
        return "outro_auto", {"formas": sorted((x["forma"], _como_auto(x)) for x in fora.values())[:6]}
    return "ausente", {"citado": bool(e)}


def dossie(autos: list[dict], texto: Texto, progresso=None) -> list[dict]:
    """Situação e evidência de cada auto ativo do GAIJUL (gaijul.chaves)."""
    idents_gaijul = {ident(a["numero_ai"], a["serie"] if a["numero_ai"].isdigit() else None) for a in autos}
    por_proc: dict[str, list] = defaultdict(list)
    for a in autos:
        por_proc[a["processo"]].append(a)
    saida = []
    for i, (proc, lista) in enumerate(sorted(por_proc.items())):
        men = mencoes(texto, proc) if proc else {}
        tem = bool(proc) and (proc in texto.titulos)
        for a in lista:
            sit, det = situacao(a, men, idents_gaijul, tem)
            saida.append({"chave_ai": a["chave_ai"], "auto_id": a["auto_id"], "processo": proc,
                          "numero_ai": a["numero_ai"], "serie": a["serie"], "origem": a["origem"],
                          "situacao": sit, "detalhe": det,
                          "status_arvore": texto.status.get(proc) if proc else None})
        if progresso and i % 2000 == 0:
            progresso(i, len(por_proc))
    return saida


def regra(item: dict, autos_proc: list[dict]) -> dict:
    """Decisão só pelo dossiê (sem leitura), no vocabulário de docs/leitura-chave.md.
    Serve de segunda fonte para a leitura do agente: as duas precisam concordar."""
    sit, det = item["situacao"], item["detalhe"]
    if sit == "confirmado":
        return {"decisao": "manter"}
    if sit == "grafia" and det.get("como_auto", 0) >= 2 and not det.get("gaijul_citado"):
        if det.get("outro_no_gaijul"):
            outro = next((a["chave_ai"] for a in autos_proc if ident(a["numero_ai"]) == ident(det["forma"])), None)
            return {"decisao": "duplicata", "numero_correto": det["forma"], "registro_que_fica": outro}
        return {"decisao": "corrigir_numero", "numero_correto": det["forma"]}
    if sit == "serie" and not det.get("outro_no_gaijul") and det.get("como_auto", 0) >= 2:
        return {"decisao": "corrigir_serie", "serie_correta": det["forma"][-1]}
    if sit == "termo":
        reais = [a["chave_ai"] for a in autos_proc
                 if a["chave_ai"] != item["chave_ai"] and a.get("situacao_dossie") == "confirmado"]
        tipo = max(det.get("tipos") or {"?": 1}, key=(det.get("tipos") or {"?": 1}).get)
        termo = {"tipo_termo": tipo, "codigo": det["forma"]}
        if len(reais) == 1:
            return {"decisao": "termo_de_auto", "termo": termo, "auto_destino": reais[0]}
        if not reais:
            return {"decisao": "termo_sem_auto", "termo": termo}
    return {"decisao": "indeterminado"}


def _termo(d: dict) -> dict:
    """O termo da decisão (alguns leitores gravam uma lista: vale o primeiro)."""
    t = d.get("termo")
    if isinstance(t, list):
        t = next((x for x in t if isinstance(x, dict)), None)
    return t if isinstance(t, dict) else {}


def concordam(a: dict, b: dict) -> bool:
    """Duas decisões dizem a mesma coisa (decisão e valores que importam)."""
    if a.get("decisao") != b.get("decisao"):
        return False
    d = a["decisao"]
    campos = {"corrigir_numero": ["numero_correto"], "corrigir_serie": ["serie_correta"],
              "duplicata": ["registro_que_fica"], "termo_de_auto": ["auto_destino"],
              "notificacao": ["auto_destino"]}.get(d, [])
    norm = lambda v: ident(str(v)) if v else ""
    if d in ("termo_de_auto", "termo_sem_auto"):
        if norm(_termo(a).get("codigo")) != norm(_termo(b).get("codigo")):
            return False
    return all(norm(a.get(c)) == norm(b.get(c)) for c in campos)


_CONF = {"alta": 2, "media": 1, "baixa": 0}


def erro_de_digitacao(atual: str, novo: str) -> bool:
    """O novo número é o mesmo código com erro de digitação (e não outro código)."""
    a, b = ident(atual), ident(re.sub(r"[-/ ]?[AB]$", "", novo) if atual.isdigit() else novo)
    if atual.isdigit():
        a = ident(atual)
    return a == b or _parecido(a, b) is not None


def _pela_regra(d: dict, auto: dict | None) -> dict:
    """Aplica a regra da chave: trocar por outro código (não erro de digitação) é manter + anotar."""
    if auto and d.get("decisao") == "corrigir_numero" and d.get("numero_correto") \
            and not erro_de_digitacao(auto["numero_ai"], str(d["numero_correto"])):
        return {**d, "decisao": "manter", "numero_impresso": str(d["numero_correto"]).upper(),
                "decisao_original": "corrigir_numero"}
    return d


def consolidar(leituras: dict[str, dict[str, dict]], autos: dict[str, dict]) -> list[dict]:
    """Junta as leituras independentes de cada chave ({fonte: {chave: decisão}}).

    aceita     as leituras concordam, nenhuma com confiança baixa: firmeza alta
    confirmado as leituras concordam em manter
    conflito   as leituras discordam: vai para uma terceira leitura
    pendente   alguma leitura é indeterminada ou de confiança baixa: servidor confere
    aguardando só uma leitura até agora
    """
    chaves = sorted({c for por_fonte in leituras.values() for c in por_fonte})
    saida = []
    for c in chaves:
        lidas = {f: _pela_regra(por[c], autos.get(c)) for f, por in leituras.items() if c in por}
        ds = list(lidas.values())
        if len(ds) < 2:
            estado = "aguardando"
        elif any(d.get("decisao") == "indeterminado" for d in ds):
            estado = "pendente"
        elif not all(concordam(ds[0], d) for d in ds[1:]):
            estado = "conflito"
        elif min(_CONF.get(d.get("confianca"), 0) for d in ds) == 0:
            estado = "pendente"
        else:
            estado = "confirmado" if ds[0]["decisao"] == "manter" else "aceita"
        a = autos.get(c, {})
        saida.append({"chave_ai": c, "processo": a.get("processo"), "estado": estado,
                      "decisao": ds[0].get("decisao") if estado in ("aceita", "confirmado") else None,
                      "leituras": lidas})
    return saida


def final(leituras: dict[str, dict], auto: dict | None) -> dict:
    """Decisão final de uma chave com a revisão Opus (fonte "rev") e as leituras anteriores.

    aceita          a revisão concorda com pelo menos uma leitura independente
    confirmado      idem, para manter
    aceita_revisao  só a revisão sustenta, com confiança alta (a lista de aprovação separa)
    pendente        revisão indeterminada ou fraca: vai para o servidor ambiental
    """
    lidas = {f: _pela_regra(d, auto) for f, d in leituras.items()}
    rev = lidas.get("rev")
    if rev is None:
        return {"estado": "pendente", "decisao": None, "leituras": lidas}
    outras = [d for f, d in lidas.items() if f != "rev"]
    impresso = rev.get("numero_impresso")
    if rev.get("decisao") == "indeterminado" or _CONF.get(rev.get("confianca"), 0) == 0:
        estado = "pendente"
    elif (rev.get("decisao") == "manter" and impresso and auto
          and ident(impresso) != ident(auto["numero_ai"]) and erro_de_digitacao(auto["numero_ai"], impresso)):
        estado = "pendente"  # o impresso é a mesma chave com outra grafia: conferir no original, não anotar
    elif rev.get("confianca") != "alta" and any(o.get("decisao") == "indeterminado" for o in outras):
        estado = "pendente"  # outra leitura não conseguiu decidir e a revisão não é firme
    elif any(concordam(rev, o) for o in outras):
        estado = "confirmado" if rev["decisao"] == "manter" else "aceita"
    elif rev.get("confianca") == "alta":
        estado = "confirmado" if rev["decisao"] == "manter" else "aceita_revisao"
    else:
        estado = "pendente"
    return {"estado": estado, "decisao": rev.get("decisao") if estado != "pendente" else None,
            "leituras": {"rev": rev, **{f: d for f, d in lidas.items() if f != "rev"}}}


def correcao(item: dict, autos: dict[str, dict]) -> list[dict]:
    """Correções no formato do painel (correcoes.analisar) para uma decisão aceita."""
    if item["estado"] not in ("aceita", "aceita_revisao", "confirmado"):
        return []
    d = next(iter(item["leituras"].values()))
    if item["estado"] == "confirmado" and not d.get("numero_impresso"):
        return []
    c, a = item["chave_ai"], autos[item["chave_ai"]]
    ev = next((e for x in item["leituras"].values() for e in x.get("evidencias") or [] if e.get("trecho")), {})
    base = {"chave_ai": c, "processo": a["processo"], "regra": "chave_lote1",
            "motivo": d.get("justificativa") or d.get("observacao") or "",
            "evidencia": {"sei": ev.get("sei") or "", "titulo": ev.get("titulo") or "", "trecho": ev.get("trecho") or ""},
            "fontes": sorted(item["leituras"]), "estado": item["estado"]}
    dec = d["decisao"]
    if dec == "duplicata" and d.get("registro_que_fica") not in autos:
        dec, d = "corrigir_numero", {**d, "numero_correto": d.get("numero_correto") or d.get("registro_que_fica")}
    impresso = d.get("numero_impresso")
    if dec == "corrigir_numero":
        novo = re.sub(r"\s", "", (d.get("numero_correto") or "").upper())
        if not erro_de_digitacao(a["numero_ai"], novo):
            dec, impresso = "manter", novo
    if dec == "manter" and impresso:
        # Regra da chave: fica o ID do GAIJUL (AI-e); o número impresso no SEI só é anotado.
        nota = f"Número impresso no auto (SEI): {impresso}. Fonte: Omnius (tratamento da chave)."
        obs = a.get("observacao") or ""
        if impresso in obs:
            return []
        return [{**base, "acao": "anotar", "destino": impresso,
                 "mudancas": {"auto.observacao": [obs or None, (obs + "\n" if obs else "") + nota]}}]
    if dec == "corrigir_numero":
        m = re.fullmatch(r"0*(\d{3,6})[-/]?([A-Z])?", novo)
        mud = {}
        if m:  # papel: número de 6 dígitos e série (às vezes vinha o código eletrônico no lugar)
            num, serie = f"{int(m[1]):06d}", (m[2] or d.get("serie_correta") or a["serie"])
            if a["origem"] != "PAPEL":
                mud["auto.origem"] = [a["origem"], "PAPEL"]
            if serie != a["serie"]:
                mud["auto.serie"] = [a["serie"], serie]
            destino = f"{num}-{serie}" if serie else num
        else:
            num, destino = novo, novo
            if a["origem"] != "ELETRONICO":
                mud["auto.origem"] = [a["origem"], "ELETRONICO"]
            if a["serie"]:
                mud["auto.serie"] = [a["serie"], None]
        return [{**base, "acao": "numero", "destino": destino,
                 "mudancas": {"auto.numero_ai": [a["numero_ai"], num], **mud}}]
    if dec == "corrigir_serie":
        return [{**base, "acao": "alterar", "destino": f"{a['numero_ai']}-{d.get('serie_correta')}",
                 "mudancas": {"auto.serie": [a["serie"], d.get("serie_correta")]}}]
    if dec == "duplicata":
        return [{**base, "acao": "desativar", "destino": d["registro_que_fica"], "mudancas": {}}]
    if dec == "notificacao":
        return [{**base, "acao": "desativar", "destino": d.get("auto_destino") or "", "mudancas": {}}]
    if dec == "processo_errado":
        return [{**base, "acao": "processo", "destino": "", "mudancas": {"auto.processo": [a["processo"], None]}}]
    termo = _termo(d)
    if dec == "termo_de_auto":
        destino = next((k for k in autos if ident(k) == ident(str(d.get("auto_destino") or ""))), None)
        saida = [{**base, "acao": "desativar", "destino": destino or str(d.get("auto_destino") or ""), "mudancas": {}}]
        if destino:
            t = autos[destino]["termos"]
            novo = {"tipo_termo": termo.get("tipo_termo"), "codigo": termo.get("codigo"), "emitido_em": a["data_lavratura"]}
            if all(ident(x["codigo"]) != ident(novo["codigo"] or "") for x in t):
                saida.append({**base, "chave_ai": destino, "processo": autos[destino]["processo"], "acao": "receber_termo",
                              "destino": c, "mudancas": {"termos": [t, t + [novo]]}})
        return saida
    if dec == "termo_sem_auto" and c.startswith("INT-SEM-AI"):
        # já é registro interno: a chave fica; só entra o termo que faltar
        t = a["termos"]
        if not termo.get("codigo") or any(ident(x["codigo"]) == ident(termo["codigo"]) for x in t):
            return []
        novo = {"tipo_termo": termo.get("tipo_termo"), "codigo": termo.get("codigo"), "emitido_em": a["data_lavratura"]}
        return [{**base, "acao": "receber_termo", "destino": c, "mudancas": {"termos": [t, t + [novo]]}}]
    if dec == "termo_sem_auto":
        from .correcoes import chave_artificial
        nova = chave_artificial(a["processo"] or c)
        return [{**base, "acao": "rechavear", "destino": nova,
                 "mudancas": {"auto.numero_ai": [a["numero_ai"], nova],
                              "termos": [a["termos"], [{"tipo_termo": termo.get("tipo_termo"), "codigo": termo.get("codigo"),
                                                         "emitido_em": a["data_lavratura"]}]]}}]
    return []


def mencoes_do_processo(texto: Texto, processo: str) -> dict:
    """As menções em JSON simples (para os agentes e para o cartão do painel)."""
    return {idt: {k: v for k, v in e.items()} for idt, e in mencoes(texto, processo).items()}
