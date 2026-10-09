"""Painel do dataset: uma linha por auto do GAIJUL, as colunas do GAIJUL.

Para cada auto junta o que cada fonte achou (gabarito e leitura pelo Claude Code,
que são leituras cuidadosas, e a regex), o andamento da coleta e, para comparar,
o que o GAIJUL tem hoje. O GAIJUL só é lido (conexão só leitura, uma foto em
dados/gaijul/); nada é gravado nele.

Confiança do valor coletado (ícone; cor quando a comparação está desligada):
    alta      duas fontes concordam, ou uma fonte com evidência de confiança alta
    media     uma fonte só, com evidência de confiança média (palavra-chave)
    baixa     evidência de confiança baixa, ou campo deduzido de outro
    conflito  as fontes discordam, ou o número do auto não é o da chave

Encontro com o GAIJUL (cor quando a comparação está ligada):
    igual         coletado e GAIJUL iguais (na forma padronizada)
    diverge       os dois têm valor, diferentes
    so_coletado   o GAIJUL está vazio e a coleta achou: é o que dá para completar
    so_gaijul     o GAIJUL tem, e a coleta (já feita) não achou
    texto         texto livre diferente: só para ler lado a lado
    marcador      o GAIJUL tem só EM JULGAMENTO / DECISÃO RECORRIDA
    nao_coletado  o GAIJUL tem, e o processo ainda não foi processado

Os valores ficam como coletados (literais); a forma padronizada só decide se
dois valores concordam.

Correções propostas (dados/tratamento, de correcoes.py) aparecem por cima das
células, com o valor proposto; são só locais, nada vai para o GAIJUL.

A página é estática: `autos.html` + `indice.js` (códigos de cada célula, para
filtrar e contar) + `partes/NNNN.js` (valores, evidências e GAIJUL de 25 autos
cada, carregados só quando aparecem na tela).
"""
from __future__ import annotations

import json
import re
import shutil
import sqlite3
import unicodedata
from pathlib import Path

from .classificar import SELECIONADAS
from .comparar import TEXTO_LIVRE
from .comparar import normalizar as normalizar_campo
from .conferencia import ROTULOS
from .esquema import COLUNAS_AUTO, COLUNAS_JULGAMENTO, MARCADORES
from .pistas import canonizar_uc

FONTES = ("gabarito", "claude", "haiku", "regex")  # ordem de preferência do valor exibido
NOME_FONTE = {"gabarito": "gabarito", "claude": "leitura Claude", "haiku": "leitura Haiku", "regex": "regex"}
CAMPOS_JULGAMENTO = [c for c in COLUNAS_JULGAMENTO if c != "processo_decisao"]
TRECHO_MAX = 200
POR_PARTE = 25
NIVEL = {"alta": "a", "media": "m", "baixa": "b", "conflito": "c"}
ENCONTRO = {"igual": "i", "diverge": "d", "so_coletado": "s", "so_gaijul": "g", "texto": "t",
            "marcador": "k", "nao_coletado": "n"}


AJUDA = {
    "numero_ai": "Número do auto de infração. Vem do título do documento na árvore do SEI ou do cabeçalho das decisões.",
    "serie": "Letra da série do auto de papel (ex.: 024809-A). Auto eletrônico não tem série.",
    "origem": "PAPEL ou ELETRONICO, deduzido do formato do número.",
    "conhecimento_autoria": "Se o autor é conhecido. Deduzido do autuado identificado, ou 'autor desconhecido'.",
    "autuado": "Nome do autuado. Cabeçalho 'INTERESSADO:' das decisões, Resumo da COARR ou Relatório Circunstanciado.",
    "tipo_documento": "CPF, CNPJ ou não informado, pelo número de dígitos ou pela máscara.",
    "documento": "CPF/CNPJ só com dígitos. Muitas peças trazem o CPF mascarado (***.123.456-**).",
    "valor_multa": "Valor lavrado no auto. Preferência: 'Valor do auto lavrado' do Resumo.",
    "data_lavratura": "Data em que o auto foi lavrado ('lavrado em', 'imputada a X, em', Resumo).",
    "artigo_1": "Artigo do Decreto 6.514/2008 do enquadramento principal.",
    "tipo_infracao": "Seção do Decreto 6.514/2008 a que o artigo pertence (deduzido do artigo).",
    "nome_uc": "Unidade de conservação, como escrita no documento.",
    "data_julgamento": "Data da assinatura da autoridade julgadora na decisão, ou a do Resumo.",
    "resultado": "Resultado da decisão, pelo dispositivo ('DECIDO ...'). PARCIALMENTE/MAJORADO vêm do valor fixado comparado com o lavrado.",
    "unidade_julgamento": "Quem julgou, como escrito no cabeçalho da decisão (ex.: 'GERÊNCIA REGIONAL 4').",
    "situacao_embargo": "O que a decisão fez com o embargo (MANTIDO, LEVANTADO, CANCELADO...).",
    "situacao_apreensao": "O que a decisão fez com a apreensão.",
    "valor_multa_j": "Valor fixado na decisão, quando diferente do lavrado.",
    "observacao": "Nº SEI e título da decisão de onde o julgamento saiu.",
    "termos": "Termos de embargo, apreensão, depósito etc., pelos títulos da árvore do processo.",
}


def colunas() -> list[dict]:
    cols = [{"id": f"auto.{c}", "grupo": "Auto de infração", "rotulo": ROTULOS.get(c, c), "campo": c,
             "ajuda": AJUDA.get(c, "")} for c in COLUNAS_AUTO]
    cols.append({"id": "termos", "grupo": "Termos", "rotulo": "Termos", "campo": "termos", "ajuda": AJUDA["termos"]})
    for inst in (1, 2):
        cols += [{"id": f"j{inst}.{c}", "grupo": f"Julgamento {inst}ª instância",
                  "rotulo": ROTULOS.get(c, c), "campo": c,
                  "ajuda": AJUDA.get("valor_multa_j" if c == "valor_multa" else c, "")} for c in CAMPOS_JULGAMENTO]
    return cols


# --- comparação --------------------------------------------------------------

def _sem_acento(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c))


def _unidade_padrao(v: str) -> str:
    s = re.sub(r"[^A-Z0-9 ]", " ", _sem_acento(v).upper())
    s = re.sub(r"GERENCIA REGIONAL\s*(N\s*)?", "GR", s)
    s = re.sub(r"COORDENACAO REGIONAL\s*(N\s*|DA\s+)?", "CR", s)
    s = s.replace(" ", "")
    if re.search(r"EJUNI|EIJAI|EQUIPEDEINSTRUCAO", s):
        return "EJUNI"
    if "DIRETORIADECRIACAO" in s or "DIMAN" in s:
        return "DIMAN"
    if "PRESIDEN" in s:
        return "PRESIDENCIA"
    # "CR8 Colegiado" e "Coordenação Regional nº 08" são a mesma unidade: o colegiado
    # nem sempre está no cabeçalho, e não é motivo de conflito.
    m = re.search(r"(GR|CR)0*(\d+)", s)
    if m:
        return m[1] + m[2]
    return s


def _vazio(v) -> bool:
    return v is None or v == "" or v == []


def comparavel(campo: str, valor):
    """Forma padronizada só para comparar (não é o valor gravado)."""
    if _vazio(valor):
        return None
    if campo == "unidade_julgamento":
        return _unidade_padrao(str(valor))
    if campo == "nome_uc":
        return normalizar_campo(campo, canonizar_uc(str(valor)) or str(valor))
    if campo == "termos":
        return tuple(sorted(f"{t['tipo_termo']} {normalizar_campo('codigo', t['codigo'])}" for t in valor))
    return normalizar_campo(campo, valor)


def encontro(campo: str, coletado, gaijul, processado: bool = True) -> str | None:
    """Tipo de encontro entre o valor coletado e o do GAIJUL (None: nenhum dos dois)."""
    if gaijul is False and coletado is None:
        gaijul = None  # booleano do GAIJUL é NOT NULL com padrão false: não afirma nada
    if campo == "resultado" and gaijul in MARCADORES:
        return "marcador" if _vazio(coletado) else "so_coletado"
    if _vazio(gaijul) and _vazio(coletado):
        return None
    if _vazio(gaijul):
        return "so_coletado"
    if _vazio(coletado):
        return "so_gaijul" if processado else "nao_coletado"
    if comparavel(campo, coletado) == comparavel(campo, gaijul):
        return "igual"
    return "texto" if campo in TEXTO_LIVRE else "diverge"


# --- valores e evidências ------------------------------------------------------

def _exibir(campo: str, valor) -> str:
    if valor is None:
        return ""
    if isinstance(valor, bool):
        return "sim" if valor else "não"
    if campo == "valor_multa" and isinstance(valor, (int, float)):
        return "R$ " + f"{valor:,.2f}".replace(",", "_").replace(".", ",").replace("_", ".")
    if isinstance(valor, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", valor):
        a, m, d = valor.split("-")
        return f"{d}/{m}/{a}"
    if campo == "termos":
        return "; ".join(f"{t['tipo_termo'].title()} {t['codigo']}" for t in valor)
    if isinstance(valor, list):
        return ", ".join(map(str, valor))
    return str(valor)


def _valores(reg: dict) -> dict[str, tuple]:
    """{coluna: (valor, [caminhos de evidência])} de um registro (ou do GAIJUL exportado)."""
    saida: dict[str, tuple] = {}
    for c, v in reg["auto"].items():
        saida[f"auto.{c}"] = (v, [f"auto.{c}"])
    if reg.get("termos"):
        saida["termos"] = (reg["termos"], [f"termos[{i}]" for i in range(len(reg["termos"]))])
    for i, j in enumerate(reg.get("julgamentos") or []):
        for c in CAMPOS_JULGAMENTO:
            col = f"j{j['instancia']}.{c}"
            if col not in saida:  # a primeira decisão da instância
                saida[col] = (j.get(c), [f"julgamentos[{i}].{c}"])
    return saida


def _evidencias(reg: dict) -> dict[str, dict]:
    ev: dict[str, dict] = {}
    for e in reg.get("evidencias") or []:
        ev.setdefault(e["campo"], e)
    return ev


def _deduzido(e: dict | None) -> bool:
    return bool(e) and not e.get("sei") and not e.get("titulo") and e["campo"] != "auto.processo"


def _ident(texto: str) -> str:
    return re.sub(r"[^0-9A-Z]", "", (texto or "").upper()).lstrip("0")


def celula(col: dict, achados: dict[str, tuple], chave_ai: str) -> list | None:
    """[texto exibido, nível, nota, detalhes por fonte] ou None se nenhuma fonte achou.
    achados: {fonte: (valor, evidência ou None)}."""
    campo = col["campo"]
    presentes = {f: a for f, a in achados.items() if not _vazio(a[0])}
    if not presentes:
        return None
    exibida = next(f for f in FONTES if f in presentes)
    valor, ev = presentes[exibida]
    formas = {f: comparavel(campo, a[0]) for f, a in presentes.items()}
    distintas = set(formas.values())
    literais = {json.dumps(a[0], ensure_ascii=False, sort_keys=True) for a in presentes.values()}
    nota = ""
    if len(presentes) > 1 and len(distintas) > 1 and campo not in TEXTO_LIVRE:
        nivel, nota = "conflito", "As fontes discordam."
    elif len(presentes) > 1 and len(distintas) == 1:
        nivel = "alta"
        if len(literais) > 1:
            nota = "Mesmo valor, escrito de formas diferentes."
    else:
        conf = (ev or {}).get("confianca") or ("media" if exibida == "regex" else "alta")
        nivel = conf  # dedução determinística herda a confiança da origem (pistas._derivados)
        if len(presentes) > 1:
            nota = "Texto diferente entre as fontes; vale o da leitura."
    if col["id"] == "auto.numero_ai":
        if not _ident(re.sub(r"-X\d+$", "", chave_ai)).startswith(_ident(str(valor))):
            nivel, nota = "conflito", f"O número {valor} não é o da chave {chave_ai}."
    detalhes = []
    for f in FONTES:
        if f not in achados:
            continue
        v, e = achados[f]
        e = e or {}
        trecho = re.sub(r"\s+", " ", e.get("trecho") or "")
        detalhes.append([NOME_FONTE[f], _exibir(campo, v) or "—", e.get("sei") or "", e.get("titulo") or "",
                         trecho[:TRECHO_MAX] + ("…" if len(trecho) > TRECHO_MAX else ""),
                         e.get("confianca") or "", "deduzido" if _deduzido(e) else ""])
    return [_exibir(campo, valor), nivel, nota, detalhes, valor]


# --- andamento da coleta -------------------------------------------------------

PECAS_MOTIVO = {"julgamento_1a", "julgamento_2a", "decisao_recurso", "decisao_outra", "resumo", "prescricao",
                "auto_infracao", "relatorio_circunstanciado", "parecer", "digitalizacao"}


def _tipo_fonte(detalhes: list) -> str:
    """De que tipo de peça veio o valor exibido (para a taxa de concordância da regra)."""
    from .classificar import classificar
    for fonte, valor, sei, titulo, trecho, conf, ded in detalhes:
        if valor == "—":
            continue
        if ded:
            return "deduzido de outro campo"
        if titulo == "Resumo":
            return "Resumo processual"
        if titulo == "texto":
            return "texto das peças"
        cat = classificar(titulo or "") if titulo else None
        return (cat or "título da árvore").replace("_", " ")
    return "?"


def andamento(banco: Path, dados: Path) -> dict[str, dict]:
    """Por processo: árvore, documentos, processamento. Só lê o estado local."""
    con = sqlite3.connect(f"file:{banco}?mode=ro", uri=True)
    try:
        proc = {n: {"arvore": s, "qtd": q or 0} for n, s, q in
                con.execute("SELECT numero, status, qtd_docs FROM processo")}
        lista = ",".join("?" * len(SELECIONADAS))
        uteis = {n for (n,) in con.execute(
            f"SELECT DISTINCT numero FROM documento WHERE categoria IN ({lista})", sorted(SELECIONADAS))}
        docs: dict[str, dict] = {}
        for n, s, q in con.execute("SELECT numero, status, count(*) FROM arquivo GROUP BY 1, 2"):
            docs.setdefault(n, {})[s or "?"] = q
        # Peças que costumam trazer julgamento e autoria, com o status do download/OCR.
        pecas: dict[str, list] = {}
        cats = sorted(PECAS_MOTIVO)
        for n, sei, titulo, cat, st in con.execute(
                f"SELECT numero, sei, titulo, categoria, status FROM arquivo WHERE categoria IN ({','.join('?' * len(cats))})"
                " ORDER BY numero, ordem", cats):
            lista_p = pecas.setdefault(n, [])
            if len(lista_p) < 15:
                lista_p.append([sei or "", (titulo or "")[:70], cat, st or "?"])
    finally:
        con.close()
    pacotes = {p.stem: p.stat().st_mtime for p in (dados / "pacotes").glob("*.txt")}
    saida = {}
    for n, p in proc.items():
        indice = dados / "documentos" / n / "indice.json"
        baixado = n in docs or indice.exists()
        p.update(util=n in uteis, baixado=baixado, docs=docs.get(n, {}), pecas=pecas.get(n, []))
        if n in pacotes:
            p["pacote"] = "ok" if not indice.exists() or pacotes[n] >= indice.stat().st_mtime else "velho"
        saida[n] = p
    return saida


def etapas(a: dict | None, leitura: str | None) -> tuple[str, list[str]]:
    """Códigos das 4 etapas (árvore, documentos, processado, leitura) e o texto da dica.
    o = feito, w = feito com ressalva, x = falhou, p = pendente, v = não se aplica."""
    if a is None:
        return "pvvv" if not leitura else "pvvo", ["Árvore: ainda não coletada"]
    linhas = []
    arv = {"ok": "o", "nao_encontrado": "x", "erro": "x"}.get(a["arvore"], "p")
    linhas.append({"o": f"Árvore: ok, {a['qtd']} documentos", "x": f"Árvore: {a['arvore'].replace('_', ' ')}",
                   "p": "Árvore: pendente"}[arv])
    if arv != "o":
        doc = "v"
    elif a["baixado"]:
        problemas = sum(q for s, q in a["docs"].items() if s not in ("ok", "ok_ocr"))
        doc = "w" if problemas else "o"
        linhas.append("Documentos: " + (", ".join(f"{q} {s.replace('_', ' ')}" for s, q in
                                                  sorted(a["docs"].items(), key=lambda x: -x[1])) or "baixados"))
    elif a["util"]:
        doc = "p"
        linhas.append("Documentos: na fila")
    else:
        doc = "v"
        linhas.append("Documentos: nenhuma peça útil na árvore")
    pac = a.get("pacote")
    proc = "o" if pac == "ok" else "w" if pac == "velho" else ("p" if doc in "ow" else "v")
    linhas.append({"o": "Processado: sim", "w": "Processado: desatualizado (baixou depois)",
                   "p": "Processado: ainda não", "v": "Processado: —"}[proc])
    lei = "o" if leitura else ("p" if proc in "ow" else "v")
    linhas.append(f"Leitura: {leitura}" if leitura else "Leitura: ainda não")
    return arv + doc + proc + lei, linhas


# --- montagem ------------------------------------------------------------------

def _ler_registros(pastas: dict[str, Path]) -> dict[str, dict[str, dict]]:
    registros: dict[str, dict[str, dict]] = {}
    for fonte, pasta in pastas.items():
        for f in pasta.glob("*.json"):
            try:
                reg = json.loads(f.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, UnicodeDecodeError):
                continue
            if isinstance(reg, dict) and "chave_ai" in reg and "auto" in reg:
                registros.setdefault(reg["chave_ai"], {})[fonte] = reg
    return registros


ACAO = {"rechavear": "r", "desativar": "x", "receber_termo": "t", "alterar": "a", "numero": "n",
        "anotar": "o", "processo": "p"}


def propostas(lista: list[dict], cols: list[dict]) -> dict:
    """Correções de um auto (correcoes.analisar) no formato do índice do painel:
    {"p": {coluna: [proposto, atual]}, "i": [[ação, regra, motivo, destino, sei, título, trecho]]}."""
    pos = {c["id"]: i for i, c in enumerate(cols)}
    p, itens = {}, []
    for c in lista:
        ev = c.get("evidencia") or {}
        itens.append([ACAO[c["acao"]], c["regra"], c["motivo"], c.get("destino") or "", ev.get("sei") or "",
                      ev.get("titulo") or "", re.sub(r"\s+", " ", ev.get("trecho") or "")[:TRECHO_MAX]])
        for coluna, (de, para) in c["mudancas"].items():
            campo = coluna.split(".")[-1]
            p[pos[coluna]] = [_exibir(campo, para) or "(vazio)", _exibir(campo, de) or "(vazio)"]
        if c["acao"] == "desativar":
            p[pos["auto.numero_ai"]] = [f"desativar (ver {c.get('destino')})", ""]
    return {"p": p, "i": itens}


def renomeios(operacoes: list[dict], gaijul: dict[str, dict]) -> dict[str, str]:
    """{chave antiga: chave atual} das operações da carga da chave já aplicadas no GAIJUL da foto.
    A chave atual vem da foto pelo auto_id (renomeio) ou pelo registro que ficou (desativado)."""
    por_id = {a["auto_id"]: c for c, a in gaijul.items() if a.get("auto_id") is not None}
    mapa = {}
    for o in operacoes:
        antiga = o["chave_atual"]
        if o["acao"] in ("numero", "serie", "rechavear"):
            atual = por_id.get(o["auto_id"])
        elif o["acao"] == "desativar" and antiga not in gaijul:
            atual = por_id.get(o["destino_auto_id"])
        else:
            continue
        if atual and atual != antiga:
            mapa[antiga] = atual
    return mapa


def montar(pastas: dict[str, Path], autos_gaijul: list[dict], gaijul: dict[str, dict],
           anda: dict[str, dict], correcoes: list[dict] | None = None,
           renomear: dict[str, str] | None = None) -> tuple[dict, list[dict]]:
    """Índice (códigos para filtrar e contar) e as linhas completas, na mesma ordem.
    autos_gaijul: [{chave_ai, numero}]; gaijul: {chave_ai: auto exportado};
    correcoes: as propostas locais de correcoes.analisar, mostradas por cima das células;
    renomear: {chave antiga: chave atual} (renomeios), para a coleta seguir a chave corrigida
    no GAIJUL. Os arquivos da coleta não mudam; o registro que ficou guarda a coleta dele, e a
    do desativado só entra nas fontes que ele não tem."""
    registros = _ler_registros(pastas)
    for antiga, atual in (renomear or {}).items():
        if antiga in registros:
            velho = registros.pop(antiga)
            destino = registros.setdefault(atual, {})
            for f, r in velho.items():
                destino.setdefault(f, r)
    por_chave: dict[str, list] = {}
    for c in correcoes or []:
        por_chave.setdefault(c["chave_ai"], []).append(c)
    processo_de = {a["chave_ai"]: a["numero"] for a in autos_gaijul}
    for chave, regs in registros.items():
        processo_de.setdefault(chave, next(iter(regs.values())).get("processo_pesquisado", ""))
    cols = colunas()
    i_autuado = next(i for i, c in enumerate(cols) if c["id"] == "auto.autuado")
    indice, linhas = [], []
    regras: dict[tuple, list] = {}   # (coluna, tipo de fonte, nível) -> [id, igual, diverge]
    pares: dict[tuple, list] = {}    # (coluna, coletado, gaijul) -> [id, exib. coletado, exib. gaijul, n]
    for chave in sorted(processo_de):
        numero = processo_de[chave]
        regs = registros.get(chave, {})
        leitura = next((NOME_FONTE[f] for f in ("gabarito", "claude", "haiku") if f in regs), None)
        a = anda.get(numero)
        cod_etapas, dica_etapas = etapas(a, leitura)
        processado = bool(regs)
        valores = {f: _valores(r) for f, r in regs.items()}
        evs = {f: _evidencias(r) for f, r in regs.items()}
        g = gaijul.get(chave)
        gvals = _valores(g) if g else {}
        codigos, celulas, pares_linha = [], {}, []
        for i, col in enumerate(cols):
            achados = {}
            for f in regs:
                v, caminhos = valores[f].get(col["id"], (None, []))
                ev = next((evs[f][c] for c in caminhos if c in evs[f]), None)
                achados[f] = (v, ev)
            c = celula(col, achados, chave) if regs else None
            gv = gvals.get(col["id"], (None,))[0]
            enc = encontro(col["campo"], c[4] if c else None, gv, processado)
            codigos.append((NIVEL[c[1]] if c else "_") + (ENCONTRO[enc] if enc else "_"))
            if c or enc:
                gexib = _exibir(col["campo"], gv) if not (gv is False and not c) else ""
                regra = par = -1
                if c:
                    k = (i, _tipo_fonte(c[3]), c[1])
                    r = regras.setdefault(k, [len(regras), 0, 0])
                    regra = r[0]
                    if enc == "igual":
                        r[1] += 1
                    elif enc == "diverge":
                        r[2] += 1
                if enc == "diverge":
                    k = (i, str(comparavel(col["campo"], c[4])), str(comparavel(col["campo"], gv)))
                    pr = pares.setdefault(k, [len(pares), c[0], gexib, 0])
                    pr[3] += 1
                    par = pr[0]
                    pares_linha.append(par)
                celulas[i] = [c[0] if c else "", c[2] if c else "", c[3] if c else [], gexib, regra, par]
        autuado = celulas.get(i_autuado) or ["", "", [], ""]
        obs = [f"{NOME_FONTE[f]}: {r['observacoes']}" for f, r in regs.items() if r.get("observacoes")]
        corr = por_chave.get(chave)
        indice.append([chave, numero, autuado[0] or autuado[3], cod_etapas, "".join(codigos),
                       "".join(sorted(f[0] for f in regs)), pares_linha,
                       "".join(sorted({ACAO[c["acao"]] for c in corr})) if corr else "",
                       propostas(corr, cols) if corr else 0])
        linhas.append({"c": celulas, "obs": obs, "and": dica_etapas, "pecas": (a or {}).get("pecas", [])})
    lista_regras = [None] * len(regras)
    for (i, tipo, nivel), (rid, igual, diverge) in regras.items():
        lista_regras[rid] = [tipo, nivel, igual, diverge]
    lista_pares = [None] * len(pares)
    for (i, _, _), (pid, colet, gaij, n) in pares.items():
        lista_pares[pid] = [i, colet, gaij, n]
    return {"colunas": cols, "linhas": indice, "regras": lista_regras, "pares": lista_pares}, linhas


def gravar(pasta: Path, indice: dict, linhas: list[dict], gerado_em: str, foto_gaijul: str) -> Path:
    """Escreve autos.html, indice.js e partes/NNNN.js (refaz a pasta de partes)."""
    pasta.mkdir(parents=True, exist_ok=True)
    partes = pasta / "partes"
    if partes.exists():
        shutil.rmtree(partes)
    partes.mkdir()
    for k in range(0, len(linhas), POR_PARTE):
        corpo = json.dumps(linhas[k:k + POR_PARTE], ensure_ascii=False, separators=(",", ":"))
        (partes / f"{k // POR_PARTE:04d}.js").write_text(f"OMNIUS_PARTE({k // POR_PARTE},{corpo});",
                                                         encoding="utf-8")
    indice = {**indice, "gerado": gerado_em, "gaijul": foto_gaijul, "por_parte": POR_PARTE}
    (pasta / "indice.js").write_text(
        "window.OMNIUS=" + json.dumps(indice, ensure_ascii=False, separators=(",", ":")) + ";", encoding="utf-8")
    arquivo = pasta / "autos.html"
    arquivo.write_text(_HTML, encoding="utf-8")
    return arquivo


_HTML = r"""<!doctype html>
<html lang="pt-BR">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Omnius: painel dos autos</title>
<style>
:root{
  --bg:#f6f6f3;--painel:#fff;--texto:#1d1d1b;--suave:#6b6b66;--borda:#e2e1dc;--cab:#efeee9;
  --alta:#e3f4e6;--alta-i:#1f8a3b;--media:#fdf5d8;--media-i:#a67c00;--baixa:#fde9d9;--baixa-i:#c25a0a;
  --conflito:#fbe0e0;--conflito-i:#c62828;
  --e-igual:#dff3e4;--e-diverge:#fadcdc;--e-so-coletado:#dbe9fc;--e-so-gaijul:#efefec;--e-texto:#ece4f8;--e-marcador:#f6efd9;--e-nao-coletado:transparent;
  --e-igual-f:#2e8b4f;--e-diverge-f:#d23c3c;--e-so-coletado-f:#2f6fd6;--e-so-gaijul-f:#9a9a94;--e-texto-f:#7b5cc4;--e-marcador-f:#b08a1e;--e-nao-coletado-f:#c9c8c2;
  --vz1:#f1f0ec;--vz2:#e4e3dd;
  --ok:#2e9d58;--ressalva:#e0a21b;--falha:#d64545;--pend:#cfcec8;--na:#ecebe6;
  --dica:#232320;--dica-t:#f4f4f0;--realce:#2f6fd6;
}
@media (prefers-color-scheme: dark){:root:not([data-theme="light"]){
  --bg:#151514;--painel:#1d1d1b;--texto:#e9e8e3;--suave:#9b9a93;--borda:#33322e;--cab:#252522;
  --alta:#173322;--alta-i:#5fd17f;--media:#3a3216;--media-i:#e8c34a;--baixa:#3d2614;--baixa-i:#f29a52;
  --conflito:#3f1b1b;--conflito-i:#ff7b7b;
  --e-igual:#163322;--e-diverge:#431c1c;--e-so-coletado:#16294a;--e-so-gaijul:#262624;--e-texto:#2c2340;--e-marcador:#3a321a;
  --e-igual-f:#5fd17f;--e-diverge-f:#ff7b7b;--e-so-coletado-f:#7aa7ff;--e-so-gaijul-f:#77766f;--e-texto-f:#b59cf0;--e-marcador-f:#e8c34a;--e-nao-coletado-f:#4a4945;
  --vz1:#1d1d1b;--vz2:#2a2a27;
  --ok:#4cc27a;--ressalva:#f0b73a;--falha:#ff6b6b;--pend:#4a4945;--na:#2b2b28;
  --dica:#f1f0ea;--dica-t:#1d1d1b;--realce:#7aa7ff;}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--texto);font:13px/1.4 system-ui,-apple-system,"Segoe UI",sans-serif;height:100vh;display:flex;flex-direction:column}
header{padding:12px 16px 10px;border-bottom:1px solid var(--borda);background:var(--painel);display:flex;flex-direction:column;gap:10px}
.topo{display:flex;flex-wrap:wrap;gap:10px 18px;align-items:center;justify-content:space-between}
h1{font-size:16px;margin:0}
.sub{color:var(--suave);font-size:12px}
.ctl{display:flex;flex-wrap:wrap;gap:8px;align-items:center}
input[type=search],select{font:inherit;padding:5px 8px;border:1px solid var(--borda);border-radius:6px;background:var(--bg);color:var(--texto)}
input[type=search]{width:230px}
button{font:inherit;padding:5px 10px;border:1px solid var(--borda);border-radius:6px;background:var(--bg);color:var(--texto);cursor:pointer}
button:disabled{opacity:.4;cursor:default}
button.liga{border-color:var(--realce);color:var(--realce);font-weight:600}
.chip{display:inline-flex;gap:6px;align-items:center;padding:3px 8px;border-radius:12px;background:var(--realce);color:#fff;font-size:12px}
.chip b{cursor:pointer}
/* funil */
.funil{display:grid;grid-template-columns:repeat(4,minmax(150px,1fr));gap:10px}
.etapa{background:var(--bg);border:1px solid var(--borda);border-radius:8px;padding:7px 9px}
.etapa .t{display:flex;justify-content:space-between;font-size:12px;margin-bottom:5px}
.etapa .t b{font-size:13px}
.barra{display:flex;height:10px;border-radius:5px;overflow:hidden;background:var(--na)}
.barra i{display:block;height:100%;cursor:pointer;transition:filter .15s}
.barra i:hover{filter:brightness(1.15)}
.barra i.sel{outline:2px solid var(--texto);outline-offset:-2px}
.leg{display:flex;flex-wrap:wrap;gap:2px 9px;margin-top:5px;font-size:11px;color:var(--suave)}
.leg span{cursor:pointer;white-space:nowrap}
.leg span::before{content:"";display:inline-block;width:8px;height:8px;border-radius:2px;margin-right:4px;background:var(--c)}
.leg span.sel{color:var(--texto);font-weight:600}
.s-o{--c:var(--ok);background:var(--ok)} .s-w{--c:var(--ressalva);background:var(--ressalva)}
.s-x{--c:var(--falha);background:var(--falha)} .s-p{--c:var(--pend);background:var(--pend)} .s-v{--c:var(--na);background:var(--na)}
.leg span{background:none}
.linha2{display:flex;flex-wrap:wrap;gap:8px 16px;align-items:center}
.legenda{display:flex;flex-wrap:wrap;gap:5px 8px;font-size:12px}
.legenda span{display:inline-flex;gap:4px;align-items:center;padding:2px 8px;border-radius:10px}
.legenda .fl{cursor:pointer;border:1px solid transparent}
.legenda .fl:hover{border-color:var(--suave)}
.legenda .fl.sel{border-color:var(--texto);outline:2px solid var(--realce);outline-offset:1px}
#tabela td.vz{background:repeating-linear-gradient(135deg,var(--vz1) 0 6px,var(--vz2) 6px 12px)}
.amostra-vz{display:inline-block;width:14px;height:10px;border-radius:2px;
  background:repeating-linear-gradient(135deg,var(--vz1) 0 3px,var(--vz2) 3px 6px)}
.grupos label{font-size:12px;margin-right:8px;white-space:nowrap}
/* encontros */
#encontros{display:none;max-height:42vh;overflow:auto;border:1px solid var(--borda);border-radius:8px;background:var(--painel)}
#encontros.aberto{display:block}
#encontros table{width:100%}
#encontros td,#encontros th{padding:3px 8px;border-bottom:1px solid var(--borda);font-size:12px;text-align:right;white-space:nowrap}
#encontros td:first-child,#encontros th:first-child{text-align:left}
#encontros td.n{cursor:pointer}
#encontros td.n:hover{outline:1px solid var(--realce)}
#encontros tr.g th{background:var(--cab);text-align:left;font-size:11px;text-transform:uppercase;color:var(--suave)}
#encontros tr.total td{font-weight:700}
/* tabela */
#caixa{overflow:auto;flex:1}
#tabela{border-collapse:separate;border-spacing:0;font-size:12px}
#tabela th,#tabela td{border-right:1px solid var(--borda);border-bottom:1px solid var(--borda);padding:4px 7px;text-align:left;vertical-align:top}
#tabela thead th{position:sticky;background:var(--cab);z-index:2;white-space:nowrap}
#tabela thead tr:first-child th{top:0;font-size:11px;color:var(--suave);text-transform:uppercase;letter-spacing:.03em;height:24px}
#tabela thead tr:nth-child(2) th{top:24px}
#tabela .fixa{position:sticky;left:0;z-index:3;background:var(--painel);min-width:132px}
#tabela thead th.fixa{z-index:4;background:var(--cab)}
#tabela td{background:var(--painel);max-width:260px;min-width:98px}
td .v{display:block;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;max-width:240px}
td .gj{display:block;font-size:11px;color:var(--e-diverge-f);overflow:hidden;text-overflow:ellipsis;white-space:nowrap;max-width:240px}
td .gj::before{content:"GAIJUL: ";opacity:.7}
td .so{font-style:italic;color:var(--suave)}
td.n-a{background:var(--alta)} td.n-m{background:var(--media)} td.n-b{background:var(--baixa)} td.n-c{background:var(--conflito)}
td.e-i{background:var(--e-igual);box-shadow:inset 3px 0 var(--e-igual-f)}
td.e-d{background:var(--e-diverge);box-shadow:inset 3px 0 var(--e-diverge-f)}
td.e-s{background:var(--e-so-coletado);box-shadow:inset 3px 0 var(--e-so-coletado-f)}
td.e-g{background:var(--e-so-gaijul);box-shadow:inset 3px 0 var(--e-so-gaijul-f)}
td.e-t{background:var(--e-texto);box-shadow:inset 3px 0 var(--e-texto-f)}
td.e-k{background:var(--e-marcador);box-shadow:inset 3px 0 var(--e-marcador-f)}
td.e-n{box-shadow:inset 3px 0 var(--e-nao-coletado-f)}
td .i{float:right;margin-left:6px;font-size:11px;font-weight:700}
.i-a{color:var(--alta-i)} .i-m{color:var(--media-i)} .i-b{color:var(--baixa-i)} .i-c{color:var(--conflito-i)}
td.cel{cursor:help}
.chave{font-weight:600}
/* trilho de etapas na célula do auto */
.trilho{display:flex;gap:3px;margin-top:4px}
.trilho i{display:block;width:22px;height:5px;border-radius:3px}
#tabela tr.l td{height:44px;overflow:hidden}
#tabela td.esp{padding:0;border:0;background:transparent}
#dica a{color:inherit;text-decoration:underline}
#dica .fonte{margin-top:6px}
#dica .sug{font-style:italic}
#dica button{font:inherit;font-size:12px;padding:2px 8px;margin-top:4px}
#dica input{font:inherit;font-size:12px;padding:2px 6px;margin-top:4px;width:200px}
#tabela td.conf-ok{outline:2px solid var(--ok);outline-offset:-2px}
#tabela td.conf-x{outline:2px solid var(--falha);outline-offset:-2px}
#dica{position:fixed;z-index:10;max-width:520px;max-height:80vh;overflow:auto;background:var(--dica);color:var(--dica-t);border-radius:8px;padding:10px 12px;font-size:12px;box-shadow:0 6px 24px rgba(0,0,0,.25);display:none;pointer-events:none}
#dica.fixa{pointer-events:auto;user-select:text}
#dica h4{margin:0 0 6px;font-size:12px}
#dica .f{margin-top:7px;padding-top:7px;border-top:1px solid rgba(127,127,127,.35)}
#dica .t{opacity:.85;font-style:italic;margin-top:3px;word-break:break-word}
#dica .meta{opacity:.75;font-size:11px}
#dica .nota{margin-top:4px;font-weight:600}
#dica .et{display:flex;gap:6px;align-items:center;margin:2px 0}
#dica .et i{width:18px;height:6px;border-radius:3px;display:inline-block}
footer{padding:6px 16px;font-size:12px;color:var(--suave);display:flex;gap:10px;align-items:center;flex-wrap:wrap;border-top:1px solid var(--borda);background:var(--painel)}
/* correções propostas (locais) por cima das células */
:root{--pr:#8a3ffc;--pr-f:#f3ecff}
@media (prefers-color-scheme: dark){:root:not([data-theme="light"]){--pr:#be95ff;--pr-f:#2a1d45}}
#tabela td.pr{position:relative;outline:2px dashed var(--pr);outline-offset:-3px}
#tabela td.pr::after{content:"";position:absolute;top:0;right:0;border-style:solid;border-width:0 10px 10px 0;border-color:transparent var(--pr) transparent transparent}
td .prv{display:block;font-size:11px;font-weight:600;color:var(--pr);overflow:hidden;text-overflow:ellipsis;white-space:nowrap;max-width:240px}
td .prv::before{content:"→ "}
td.pr.vz{background:var(--pr-f)}
.bd{display:inline-block;margin-left:5px;padding:0 5px;border-radius:8px;font-size:10px;font-weight:700;color:#fff;background:var(--pr);vertical-align:1px}
.bd-x{background:var(--falha)}
tr.des .chave{text-decoration:line-through;opacity:.7}
#tabela td.cursor{box-shadow:inset 0 0 0 2px var(--realce)!important}
#tabela tr.alvo td{animation:pisca 1.2s ease-out}
@keyframes pisca{from{background:color-mix(in srgb,var(--realce) 35%,transparent)}}
.ctl.nav{gap:6px}
.ctl.nav input[type=search]{width:170px}
.grupo-btn{display:inline-flex}
.grupo-btn button{border-radius:0}
.grupo-btn button:first-child{border-radius:6px 0 0 6px}
.grupo-btn button:last-child{border-radius:0 6px 6px 0;margin-left:-1px}
#dica .corr{border-left:3px solid var(--pr);padding-left:8px}
#dica .corr .de{text-decoration:line-through;opacity:.7}
#ajuda{position:fixed;inset:0;background:rgba(0,0,0,.45);display:none;align-items:center;justify-content:center;z-index:20}
#ajuda.aberto{display:flex}
#ajuda>div{background:var(--painel);color:var(--texto);border-radius:10px;padding:16px 20px;max-width:520px;box-shadow:0 8px 30px rgba(0,0,0,.3)}
#ajuda table{border-collapse:collapse;font-size:13px}
#ajuda td{padding:3px 10px 3px 0;vertical-align:top}
kbd{font:11px ui-monospace,monospace;padding:1px 5px;border:1px solid var(--borda);border-bottom-width:2px;border-radius:4px;background:var(--bg)}
@media (max-width:760px){.funil{grid-template-columns:repeat(2,1fr)} input[type=search]{width:100%}}
</style>
</head>
<body>
<header>
  <div class="topo">
    <div><h1>Omnius: painel dos autos</h1><div class="sub" id="sub"></div></div>
    <div class="ctl">
      <input type="search" id="busca" placeholder="Buscar chave, processo, autuado…">
      <select id="fonte">
        <option value="">Todas as fontes</option>
        <option value="coletado">Com algo coletado</option>
        <option value="leitura">Com leitura (Claude ou gabarito)</option>
        <option value="regex">Só regex</option>
        <option value="nada">Nada coletado ainda</option>
      </select>
      <select id="filtro">
        <option value="">Todos os autos</option>
        <option value="conflito">Fontes em conflito</option>
        <option value="diverge">Diverge do GAIJUL em algum campo</option>
        <option value="completa">Completa o GAIJUL em algum campo</option>
        <option value="j1">Com julgamento de 1ª coletado</option>
        <option value="j2">Com julgamento de 2ª coletado</option>
      </select>
      <button id="comparar">Comparar com GAIJUL</button>
      <button id="verEncontros">Tipos de encontro</button>
      <button id="exportarConf" disabled>Exportar conferência (0)</button>
    </div>
  </div>
  <div class="ctl nav">
    <select id="corr" title="Correções propostas (só locais, não aplicadas no GAIJUL)"></select>
    <button id="verCorr" title="Mostrar ou esconder as correções por cima das células">Correções: visíveis</button>
    <span class="grupo-btn"><button id="corrAnt" title="Correção anterior (P)">◀</button><button id="corrProx" title="Próxima correção (N)">correção ▶</button></span>
    <input type="search" id="colBusca" placeholder="Filtrar colunas…" title="Mostra só as colunas cujo nome contém o texto">
    <select id="ordem" title="Ordem das linhas">
      <option value="">Ordem: chave</option>
      <option value="processo">Ordem: processo</option>
      <option value="autuado">Ordem: autuado</option>
      <option value="corr">Ordem: correções primeiro</option>
      <option value="diverge">Ordem: mais divergências</option>
    </select>
    <input type="search" id="irLinha" placeholder="Ir para linha nº" style="width:120px" title="Número da linha na lista filtrada">
    <button id="exportarLista" title="Baixa as linhas filtradas (com as correções propostas) em CSV">Exportar lista</button>
    <button id="verAtalhos" title="Atalhos de teclado (?)">?</button>
  </div>
  <div class="funil" id="funil"></div>
  <div id="encontros"></div>
  <div class="linha2">
    <div class="legenda" id="legenda"></div>
    <div class="grupos" id="grupos"></div>
    <div id="chips"></div>
  </div>
</header>
<div id="caixa"><table id="tabela"><thead></thead><tbody></tbody></table></div>
<footer>
  <span id="resumo"></span>
  <span id="posCursor"></span>
  <span>· passe o mouse para ver a origem; clique para fixar a janela (Esc fecha) · <kbd>?</kbd> atalhos</span>
</footer>
<div id="dica"></div>
<div id="ajuda"><div>
  <h3 style="margin:0 0 8px">Atalhos</h3>
  <table>
    <tr><td><kbd>↑</kbd> <kbd>↓</kbd> <kbd>←</kbd> <kbd>→</kbd></td><td>move o cursor entre as células</td></tr>
    <tr><td><kbd>Enter</kbd></td><td>abre o cartão da célula do cursor</td></tr>
    <tr><td><kbd>Esc</kbd></td><td>fecha o cartão ou esta ajuda</td></tr>
    <tr><td><kbd>PgUp</kbd> <kbd>PgDn</kbd> <kbd>Home</kbd> <kbd>End</kbd></td><td>pula uma tela, o início ou o fim da lista</td></tr>
    <tr><td><kbd>N</kbd> / <kbd>P</kbd></td><td>próxima / anterior linha com correção proposta</td></tr>
    <tr><td><kbd>D</kbd></td><td>próxima célula que diverge do GAIJUL na linha (e nas seguintes)</td></tr>
    <tr><td><kbd>/</kbd></td><td>vai para a busca</td></tr>
    <tr><td><kbd>C</kbd></td><td>vai para o filtro de colunas</td></tr>
    <tr><td><kbd>G</kbd></td><td>ir para a linha nº</td></tr>
    <tr><td><kbd>?</kbd></td><td>esta ajuda</td></tr>
  </table>
  <p class="sub" style="margin:10px 0 0">Endereço com <code>#CHAVE</code> (ex.: autos.html#012052-A) abre já buscando o auto. No cartão, “Copiar link” copia esse endereço.</p>
</div></div>
<script src="indice.js"></script>
<script>
const D = window.OMNIUS, C = D.colunas, L = D.linhas, NC = C.length;
const ICONE = {a:'✔', m:'●', b:'▲', c:'✖'};
const NIVEL = {a:'confiança alta', m:'confiança média', b:'confiança baixa / deduzido', c:'conflito entre fontes'};
const ENC = {i:'igual', d:'diverge', s:'só coletado', g:'só GAIJUL', t:'texto diferente', k:'marcador do GAIJUL', n:'não coletado ainda'};
const ENC_ORDEM = ['i','d','s','g','t','k'];
const ENC_COR = {i:'igual', d:'diverge', s:'so-coletado', g:'so-gaijul', t:'texto', k:'marcador', n:'nao-coletado'};
const ETAPAS = [
  {nome:'Árvore', cod:{o:'ok', x:'não encontrado / erro', p:'pendente'}},
  {nome:'Documentos', cod:{o:'baixados', w:'baixados com ressalva', p:'na fila', v:'sem peça útil / —'}},
  {nome:'Processado', cod:{o:'processado', w:'desatualizado', p:'falta processar', v:'—'}},
  {nome:'Leitura', cod:{o:'lida (Claude/gabarito)', p:'só regex', v:'—'}},
];
const esc = s => String(s ?? '').replace(/[&<>"]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const fmt = n => n.toLocaleString('pt-BR');
const ler = (k, d) => { try { const v = localStorage.getItem(k); return v === null ? d : JSON.parse(v); } catch (e) { return d; } };
const guardar = (k, v) => { try { localStorage.setItem(k, JSON.stringify(v)); } catch (e) {} };

const grupos = [...new Set(C.map(c => c.grupo))];
let visiveis = new Set(ler('omnius-painel-grupos', grupos).filter(g => grupos.includes(g)));
let comparar = ler('omnius-painel-comparar', true);
let filtroPar = null, filtroLeg = null, filtradas = L, fixada = false, filtroEtapa = null, filtroEnc = null;
// Correções propostas (dados/tratamento, só locais): l[7] = ações, l[8] = {p: {coluna: [proposto, atual]}, i: itens}.
let mostrarCorr = ler('omnius-painel-correcoes', true), colFiltro = '', cursor = null;  // cursor: [linha filtrada, posição da coluna; -1 = chave]
const ACAO = {r: 're-chavear (termo sem auto)', x: 'desativar', t: 'recebe termo', a: 'alterar série', n: 'corrigir número', o: 'anotar número impresso', p: 'processo errado (conferir)'};
const ACAO_CURTA = {r: 're-chavear', x: 'desativar', t: '+ termo', a: 'série', n: 'número', o: 'anotar', p: 'processo'};
const prop = (l, i) => mostrarCorr && l[8] ? l[8].p[i] : undefined;
const ordenar = new Intl.Collator('pt-BR', {sensitivity: 'base'}).compare;
const iCol = id => C.findIndex(c => c.id === id);
const iJ1 = iCol('j1.resultado'), iJ2 = iCol('j2.resultado');
const nivel = (l, i) => l[4][2 * i], enc = (l, i) => l[4][2 * i + 1];
L.forEach(l => { l.busca = (l[0] + ' ' + l[1] + ' ' + l[2]).toLowerCase(); });

// --- partes carregadas sob demanda ---
const partes = {}, pedidas = {};
window.OMNIUS_PARTE = (k, linhas) => { partes[k] = linhas; };
function parte(k) {
  if (partes[k]) return Promise.resolve();
  if (!pedidas[k]) pedidas[k] = new Promise((ok, falha) => {
    const s = document.createElement('script');
    s.src = 'partes/' + String(k).padStart(4, '0') + '.js';
    s.onload = ok; s.onerror = falha; document.head.appendChild(s);
  });
  return pedidas[k];
}
const posicao = new Map(L.map((l, n) => [l, n]));
const detalhe = l => { const n = posicao.get(l); return (partes[Math.floor(n / D.por_parte)] || [])[n % D.por_parte]; };

// --- cabeçalho: funil, legenda, grupos ---
document.getElementById('sub').textContent =
  `Gerado em ${D.gerado} · ${fmt(L.length)} autos · GAIJUL: foto de ${D.gaijul} (só leitura) · valores como estão no SEI`;

function desenharFunil() {
  document.getElementById('funil').innerHTML = ETAPAS.map((e, k) => {
    const n = {}; L.forEach(l => { const c = l[3][k]; n[c] = (n[c] || 0) + 1; });
    const feito = (n.o || 0) + (n.w || 0);
    const segs = Object.keys(e.cod).filter(c => n[c]);
    return `<div class="etapa"><div class="t"><span>${k + 1}. ${e.nome}</span><b>${fmt(feito)}</b></div>` +
      `<div class="barra">${segs.map(c => `<i class="s-${c} ${filtroEtapa && filtroEtapa[0] === k && filtroEtapa[1] === c ? 'sel' : ''}" style="width:${100 * n[c] / L.length}%" data-k="${k}" data-c="${c}" title="${esc(e.cod[c])}: ${fmt(n[c])}"></i>`).join('')}</div>` +
      `<div class="leg">${segs.map(c => `<span class="s-${c} ${filtroEtapa && filtroEtapa[0] === k && filtroEtapa[1] === c ? 'sel' : ''}" data-k="${k}" data-c="${c}">${esc(e.cod[c])} ${fmt(n[c])}</span>`).join('')}</div></div>`;
  }).join('');
  document.querySelectorAll('#funil [data-k]').forEach(el => el.onclick = () => {
    const alvo = [+el.dataset.k, el.dataset.c];
    filtroEtapa = filtroEtapa && filtroEtapa[0] === alvo[0] && filtroEtapa[1] === alvo[1] ? null : alvo;
    desenharFunil(); filtrar();
  });
}

function desenharLegenda() {
  const btn = document.getElementById('comparar');
  btn.textContent = comparar ? 'Comparação com GAIJUL: ligada' : 'Comparação com GAIJUL: desligada';
  btn.classList.toggle('liga', comparar);
  document.getElementById('verEncontros').style.display = comparar ? '' : 'none';
  if (!comparar) document.getElementById('encontros').classList.remove('aberto');
  // Cada etiqueta filtra os autos que têm ao menos uma célula daquele tipo (clique de novo desliga).
  const chip = (tipo, cod, estilo, corpo) =>
    `<span class="fl ${filtroLeg && filtroLeg[0] === tipo && filtroLeg[1] === cod ? 'sel' : ''}" data-t="${tipo}" data-c="${cod}" style="${estilo}" title="Filtrar autos com células assim">${corpo}</span>`;
  const conf = (fundo) => [['a', '✔', 'alta'], ['m', '●', 'média'], ['b', '▲', 'baixa/deduzido'], ['c', '✖', 'conflito']]
    .map(([c, ic, nome]) => chip('n', c, fundo ? `background:var(--${{a: 'alta', m: 'media', b: 'baixa', c: 'conflito'}[c]})` : '',
                                 `<b class="i-${c}">${ic}</b> ${nome}`)).join('');
  const vazio = chip('v', '_', '', '<i class="amostra-vz"></i> vazio');
  document.getElementById('legenda').innerHTML = comparar
    ? ENC_ORDEM.concat('n').map(e => chip('e', e, `background:var(--e-${ENC_COR[e]});box-shadow:inset 3px 0 var(--e-${ENC_COR[e]}-f)`, ENC[e])).join('') +
      vazio + '<span>· ícone = confiança:</span>' + conf(false)
    : conf(true) + vazio;
  document.querySelectorAll('#legenda .fl').forEach(el => el.onclick = () => {
    const alvo = [el.dataset.t, el.dataset.c];
    filtroLeg = filtroLeg && filtroLeg[0] === alvo[0] && filtroLeg[1] === alvo[1] ? null : alvo;
    desenharLegenda(); filtrar();
  });
}

function desenharCorr() {
  const n = {}; let tot = 0;
  L.forEach(l => { if (l[7]) { tot++; for (const a of l[7]) n[a] = (n[a] || 0) + 1; } });
  const sel = document.getElementById('corr'), v = sel.value;
  sel.innerHTML = `<option value="">Correções: todas as linhas</option><option value="com">Com correção proposta (${fmt(tot)})</option>` +
    Object.keys(ACAO).filter(a => n[a]).map(a => `<option value="${a}">· ${ACAO[a]} (${fmt(n[a])})</option>`).join('') +
    '<option value="sem">Sem correção</option>';
  sel.value = v;
  const btn = document.getElementById('verCorr');
  btn.textContent = 'Correções: ' + (mostrarCorr ? 'visíveis' : 'ocultas');
  btn.classList.toggle('liga', mostrarCorr);
  ['corr', 'verCorr', 'corrAnt', 'corrProx'].forEach(id => document.getElementById(id).disabled = !tot);
}

function desenharGrupos() {
  document.getElementById('grupos').innerHTML = grupos.map(g =>
    `<label><input type="checkbox" data-g="${esc(g)}" ${visiveis.has(g) ? 'checked' : ''}> ${esc(g)}</label>`).join('');
  document.querySelectorAll('#grupos input').forEach(ch => ch.onchange = () => {
    ch.checked ? visiveis.add(ch.dataset.g) : visiveis.delete(ch.dataset.g);
    guardar('omnius-painel-grupos', [...visiveis]); desenhar();
  });
}

// --- tipos de encontro ---
function desenharEncontros() {
  const base = L.filter(l => l[5]);
  const cont = C.map(() => ({})), total = {};
  base.forEach(l => { for (let i = 0; i < NC; i++) { const e = enc(l, i); if (e !== '_' && e !== 'n') { cont[i][e] = (cont[i][e] || 0) + 1; total[e] = (total[e] || 0) + 1; } } });
  const max = Math.max(1, ...cont.flatMap(c => Object.values(c)));
  const tom = (e, v) => `background:color-mix(in srgb, var(--e-${ENC_COR[e]}-f) ${Math.round(8 + 40 * v / max)}%, transparent)`;
  let h = `<table><thead><tr><th>Campo (${fmt(base.length)} autos com coleta)</th>${ENC_ORDEM.map(e => `<th>${ENC[e]}</th>`).join('')}</tr></thead><tbody>`;
  h += `<tr class="total"><td>Todos os campos</td>${ENC_ORDEM.map(e => `<td>${fmt(total[e] || 0)}</td>`).join('')}</tr>`;
  let grupo = '';
  C.forEach((c, i) => {
    if (!Object.keys(cont[i]).length) return;
    if (c.grupo !== grupo) { grupo = c.grupo; h += `<tr class="g"><th colspan="${ENC_ORDEM.length + 1}">${esc(grupo)}</th></tr>`; }
    const soma = Object.values(cont[i]).reduce((a, b) => a + b, 0);
    h += `<tr><td>${esc(c.rotulo)}</td>${ENC_ORDEM.map(e => { const v = cont[i][e] || 0;
      return v ? `<td class="n" data-i="${i}" data-e="${e}" style="${tom(e, v)}" title="${Math.round(100 * v / soma)}% do campo">${fmt(v)}</td>` : '<td></td>'; }).join('')}</tr>`;
  });
  const caixa = document.getElementById('encontros');
  caixa.innerHTML = h + '</tbody></table>';
  caixa.querySelectorAll('td.n').forEach(td => td.onclick = () => {
    filtroEnc = [+td.dataset.i, td.dataset.e]; filtrar();
  });
}

function desenharChips() {
  const chips = [];
  if (filtroPar !== null) { const [i, a, b, q] = D.pares[filtroPar]; chips.push(`<span class="chip">${esc(C[i].rotulo)}: "${esc(a)}" × GAIJUL "${esc(b)}" (${fmt(q)}) <b data-x="par">✕</b></span>`); }
  if (filtroEnc) chips.push(`<span class="chip">${esc(C[filtroEnc[0]].grupo)} · ${esc(C[filtroEnc[0]].rotulo)}: ${ENC[filtroEnc[1]]} <b data-x="enc">✕</b></span>`);
  if (filtroEtapa) chips.push(`<span class="chip">${ETAPAS[filtroEtapa[0]].nome}: ${esc(ETAPAS[filtroEtapa[0]].cod[filtroEtapa[1]])} <b data-x="etapa">✕</b></span>`);
  document.getElementById('chips').innerHTML = chips.join(' ');
  document.querySelectorAll('#chips b').forEach(b => b.onclick = () => {
    if (b.dataset.x === 'par') filtroPar = null;
    else if (b.dataset.x === 'enc') filtroEnc = null; else { filtroEtapa = null; desenharFunil(); }
    filtrar();
  });
}

// --- filtro e tabela ---
function temCelula(l, [tipo, cod]) {
  const cols = colsAtuais.length ? colsAtuais : C.map((c, i) => [c, i]);
  for (const [, i] of cols) {
    const n = nivel(l, i), e = enc(l, i);
    if (tipo === 'e' && e === cod) return true;
    if (tipo === 'n' && n === cod) return true;
    if (tipo === 'v' && n === '_' && (!comparar || e === '_')) return true;
  }
  return false;
}

function filtrar() {
  const q = document.getElementById('busca').value.trim().toLowerCase();
  const fonte = document.getElementById('fonte').value, f = document.getElementById('filtro').value;
  const fc = document.getElementById('corr').value;
  filtradas = L.filter(l => {
    if (q && !l.busca.includes(q)) return false;
    const leitura = /[cgh]/.test(l[5]);
    if (fonte === 'coletado' && !l[5]) return false;
    if (fonte === 'leitura' && !leitura) return false;
    if (fonte === 'regex' && (leitura || !l[5])) return false;
    if (fonte === 'nada' && l[5]) return false;
    if (f === 'conflito' && !/c/.test(l[4].replace(/(.)./g, '$1'))) return false;
    if (f === 'diverge' && !/d/.test(l[4].replace(/.(.)/g, '$1'))) return false;
    if (f === 'completa' && !/s/.test(l[4].replace(/.(.)/g, '$1'))) return false;
    if (f === 'j1' && nivel(l, iJ1) === '_') return false;
    if (f === 'j2' && nivel(l, iJ2) === '_') return false;
    if (filtroEtapa && l[3][filtroEtapa[0]] !== filtroEtapa[1]) return false;
    if (filtroEnc && enc(l, filtroEnc[0]) !== filtroEnc[1]) return false;
    if (filtroLeg && !temCelula(l, filtroLeg)) return false;
    if (filtroPar !== null && !(l[6] || []).includes(filtroPar)) return false;
    if (fc === 'com' && !l[7]) return false;
    if (fc === 'sem' && l[7]) return false;
    if (fc.length === 1 && !l[7].includes(fc)) return false;
    return true;
  });
  const ord = document.getElementById('ordem').value;
  if (ord === 'processo') filtradas.sort((a, b) => ordenar(a[1], b[1]));
  else if (ord === 'autuado') filtradas.sort((a, b) => (!a[2]) - (!b[2]) || ordenar(a[2], b[2]));
  else if (ord === 'corr') filtradas.sort((a, b) => (!a[7]) - (!b[7]));
  else if (ord === 'diverge') {
    filtradas.forEach(l => { if (l.nd === undefined) l.nd = (l[4].replace(/.(.)/g, '$1').match(/d/g) || []).length; });
    filtradas.sort((a, b) => b.nd - a.nd);
  }
  cursor = null;
  document.getElementById('caixa').scrollTop = 0; desenharChips(); desenhar();
}

// Uma página só, com rolagem virtual: só as linhas visíveis (e uma folga) viram
// HTML; espaçadores em cima e embaixo dão a altura total da tabela.
const ALT = 44, FOLGA = 20;
let geracao = 0, colsAtuais = [];
function desenhar() {
  colsAtuais = C.map((c, i) => [c, i]).filter(([c]) => visiveis.has(c.grupo) &&
    (!colFiltro || (c.rotulo + ' ' + c.campo + ' ' + c.grupo).toLowerCase().includes(colFiltro)));
  const porGrupo = [];
  colsAtuais.forEach(([c]) => { const u = porGrupo[porGrupo.length - 1]; u && u[0] === c.grupo ? u[1]++ : porGrupo.push([c.grupo, 1]); });
  document.querySelector('#tabela thead').innerHTML =
    `<tr><th class="fixa"></th>${porGrupo.map(([g, n]) => `<th colspan="${n}">${esc(g)}</th>`).join('')}</tr>` +
    `<tr><th class="fixa">Auto</th>${colsAtuais.map(([c]) => `<th title="${esc(c.campo)}">${esc(c.rotulo)}</th>`).join('')}</tr>`;
  document.getElementById('resumo').textContent = `${fmt(filtradas.length)} de ${fmt(L.length)} autos`;
  renderizar();
}

function linhaHTML(l, idx) {
  const det = detalhe(l);
  const cur = p => cursor && cursor[0] === idx && cursor[1] === p ? ' cursor' : '';
  const tds = colsAtuais.map(([c, i], p) => {
    const n = nivel(l, i), e = enc(l, i), v = det ? det.c[i] : null, pr = prop(l, i);
    const icone = n !== '_' ? `<span class="i i-${n}">${ICONE[n]}</span>` : '';
    const txt = k => det ? esc(v ? v[k] : '') : '…';
    const attrs = `data-l="${idx}" data-i="${i}" data-p="${p}"`;
    const prv = pr ? `<span class="prv">${esc(pr[0])}</span>` : '';
    const vazio = comparar ? n === '_' && e === '_' : n === '_';
    if (vazio && !pr) return `<td class="vz${cur(p)}" data-l="${idx}" data-p="${p}"></td>`;
    if (vazio) return `<td class="cel vz pr${cur(p)}" ${attrs}>${prv}</td>`;
    if (!comparar)
      return `<td class="cel n-${n}${pr ? ' pr' : ''}${cur(p)}" ${attrs}>${icone}<span class="v">${txt(0)}</span>${prv}</td>`;
    let corpo;
    if (e === 'g' || e === 'n' || e === 'k') corpo = `<span class="v so">${txt(3)}</span>`;
    else corpo = `<span class="v">${txt(0)}</span>` + (e === 'd' && !pr ? `<span class="gj">${txt(3)}</span>` : '');
    const cf = conferidos[l[0] + '|' + C[i].id], mc = cf ? ` conf-${cf.ok ? 'ok' : 'x'}` : '';
    return `<td class="cel e-${e}${mc}${pr ? ' pr' : ''}${cur(p)}" ${attrs}>${icone}${corpo}${prv}</td>`;
  }).join('');
  const trilho = l[3].split('').map(s => `<i class="s-${s}"></i>`).join('');
  const bds = mostrarCorr && l[7] ? [...l[7]].map(a => `<span class="bd${a === 'x' ? ' bd-x' : ''}">${ACAO_CURTA[a]}</span>`).join('') : '';
  const cls = 'l' + (mostrarCorr && l[7].includes('x') ? ' des' : '') + (alvo === l ? ' alvo' : '');
  return `<tr class="${cls}"><td class="fixa cel${cur(-1)}" data-l="${idx}" data-i="-1" data-p="-1"><span class="chave">${esc(l[0])}</span>${bds}<span class="trilho">${trilho}</span></td>${tds}</tr>`;
}

function janela() {
  const caixa = document.getElementById('caixa');
  const ini = Math.max(0, Math.floor(caixa.scrollTop / ALT) - FOLGA);
  const fim = Math.min(filtradas.length, ini + Math.ceil(caixa.clientHeight / ALT) + 2 * FOLGA);
  return [ini, fim];
}

function pintar(ini, fim) {
  const n = colsAtuais.length + 1;
  document.querySelector('#tabela tbody').innerHTML =
    `<tr style="height:${ini * ALT}px"><td colspan="${n}" class="esp"></td></tr>` +
    filtradas.slice(ini, fim).map((l, k) => linhaHTML(l, ini + k)).join('') +
    `<tr style="height:${(filtradas.length - fim) * ALT}px"><td colspan="${n}" class="esp"></td></tr>`;
}

async function renderizar() {
  const minha = ++geracao;
  const [ini, fim] = janela();
  pintar(ini, fim);
  const faltam = [...new Set(filtradas.slice(ini, fim).map(l => Math.floor(posicao.get(l) / D.por_parte)))]
    .filter(k => !partes[k]);
  if (!faltam.length) return;
  await Promise.all(faltam.map(k => parte(k).catch(() => {})));
  if (minha === geracao) pintar(ini, fim);
}

let pedido = 0;
document.getElementById('caixa').addEventListener('scroll', () => {
  if (fixada) soltar();
  cancelAnimationFrame(pedido);
  pedido = requestAnimationFrame(renderizar);
});
window.addEventListener('resize', () => { cancelAnimationFrame(pedido); pedido = requestAnimationFrame(renderizar); });

const EXPLICA_NIVEL = {
  a: 'Achado por regra de fórmula fixa (rótulo de formulário, dispositivo padrão "DECIDO pela...", cabeçalho, título da árvore) ou confirmado por duas fontes. Regras que concordam ≥95% com o GAIJUL também ficam aqui.',
  m: 'Achado por palavra-chave ou frase menos padronizada. Costuma estar certo, mas vale conferir no documento.',
  b: 'Evidência fraca ou valor deduzido de outro campo pouco seguro. Conferir antes de usar.',
  c: 'As fontes discordam entre si, ou o número do auto no documento não é o da chave do GAIJUL.',
};
const EXPLICA_ENC = {
  i: 'O valor coletado é o mesmo do GAIJUL (comparando a forma padronizada: GR 4 = GR4, EIJAI = EJUNI).',
  d: 'O GAIJUL tem outro valor. Pode ser erro do GAIJUL, convenção diferente (ex.: GAIJUL grava HOMOLOGADO mesmo com multa reduzida) ou erro da coleta: veja o trecho.',
  s: 'O GAIJUL está vazio e a coleta achou: é o que dá para completar no GAIJUL.',
  g: 'O GAIJUL tem e a coleta não achou. Em geral a peça está restrita, só em imagem (sem OCR) ou não foi baixada.',
  t: 'Texto livre diferente (descrição, observação): só para ler lado a lado.',
  k: 'O GAIJUL tem só um marcador (EM JULGAMENTO / DECISÃO RECORRIDA), não um resultado.',
  n: 'O processo ainda não foi processado; o valor mostrado é o do GAIJUL.',
};
const pasta = l => `../documentos/${encodeURIComponent(l[1])}/`;

function sugestao(n, e, v) {
  if (n === 'c') return 'Abra os documentos do processo e confira o número do auto e o dispositivo da decisão.';
  if (comparar && e === 'd') return 'Compare o trecho com o valor do GAIJUL; se o trecho é o dispositivo da decisão, o GAIJUL provavelmente está desatualizado ou usa outra convenção.';
  if (comparar && e === 'g') return 'Se o processo tem peça restrita ou só imagem, o valor do GAIJUL pode ser o único disponível.';
  if (n === 'm' || n === 'b') return 'Conferir no documento citado abaixo.';
  return '';
}

const STATUS_PECA = {ok: 'tem texto', ok_ocr: 'tem texto (OCR)', sem_texto: 'só imagem, OCR pendente',
  ocr_vazio: 'imagem ilegível no OCR', restrito: 'restrita: não abre em nenhuma unidade', grande: 'maior que 10 MB, não baixada',
  erro: 'erro no download', casca: 'vazia (casca)'};
const PECAS_JULG = ['julgamento_1a', 'julgamento_2a', 'decisao_recurso', 'decisao_outra', 'resumo', 'prescricao', 'digitalizacao'];
const PECAS_AUTO = ['auto_infracao', 'relatorio_circunstanciado', 'parecer', 'resumo', 'julgamento_1a', 'digitalizacao'];
function motivoFalta(c, det) {
  const cats = c.grupo.startsWith('Julgamento') ? PECAS_JULG : PECAS_AUTO;
  const todas = (det.pecas || []).filter(p => cats.includes(p[2]));
  const ps = todas.filter(p => p[2] !== 'digitalizacao'), dig = todas.filter(p => p[2] === 'digitalizacao');
  const resumoDig = dig.length ? `<div class="meta">· ${dig.length} peça(s) do volume digitalizado de papel: ` +
    Object.entries(dig.reduce((o, p) => (o[STATUS_PECA[p[3]] || p[3]] = (o[STATUS_PECA[p[3]] || p[3]] || 0) + 1, o), {}))
      .map(([k, q]) => `${q} ${k}`).join(', ') + '</div>' : '';
  if (!ps.length && dig.length) return '<div>Só há o volume digitalizado de papel; o dado, se existir, está nas páginas dele.</div>' + resumoDig;
  if (!ps.length) return '<div>Nenhuma peça desse tipo foi baixada: na árvore do processo não há decisão, Resumo, auto ou relatório com esse dado (ou o processo não foi encontrado).</div>';
  const temTexto = ps.some(p => p[3] === 'ok' || p[3] === 'ok_ocr');
  return `<div>${temTexto ? 'Há peça com texto: a regra ainda não reconhece o valor (candidato a leitura e regra nova).' :
    'Nenhuma peça útil tem texto legível.'}</div>` +
    ps.slice(0, 8).map(p => `<div class="meta">· ${esc(p[1])}${p[0] ? ' (SEI ' + esc(p[0]) + ')' : ''}: <b>${esc(STATUS_PECA[p[3]] || p[3])}</b></div>`).join('') + resumoDig;
}

// Conferência humana: fica no navegador e sai num CSV.
const CHAVE_CONF = 'omnius-painel-conferencia';
let conferidos = ler(CHAVE_CONF, {});
function marcar(l, i, ok) {
  const v = (detalhe(l) || {c: {}}).c[i] || ['', '', [], ''];
  const k = l[0] + '|' + C[i].id;
  const valor = document.getElementById('valorCerto')?.value || '';
  if (conferidos[k] && conferidos[k].ok === ok && !valor) delete conferidos[k];
  else conferidos[k] = {ok, valor, coletado: v[0], gaijul: v[3], processo: l[1], quando: new Date().toISOString()};
  guardar(CHAVE_CONF, conferidos); atualizarConf(); renderizar();
}
function atualizarConf() {
  const n = Object.keys(conferidos).length;
  document.getElementById('exportarConf').textContent = `Exportar conferência (${n})`;
  document.getElementById('exportarConf').disabled = !n;
}
function exportarConf() {
  const linhas = [['chave_ai', 'processo', 'coluna', 'situacao', 'valor_correto', 'coletado', 'gaijul', 'quando']];
  for (const [k, r] of Object.entries(conferidos)) {
    const [chave, col] = k.split('|');
    linhas.push([chave, r.processo, col, r.ok ? 'certo' : 'errado', r.valor, r.coletado, r.gaijul, r.quando]);
  }
  baixarCSV(linhas, 'conferencia-painel.csv');
}

function conteudoDica(td) {
  const l = filtradas[+td.dataset.l], det = detalhe(l) || {c: {}, obs: [], and: []}, i = +td.dataset.i;
  if (i < 0) {
    const et = ETAPAS.map((e, k) => `<div class="et"><i class="s-${l[3][k]}"></i>${esc(det.and[k] || e.nome)}</div>`).join('');
    let cont = {a: 0, m: 0, b: 0, c: 0, d: 0, s: 0, g: 0};
    for (let k = 0; k < NC; k++) { const n = nivel(l, k), e = enc(l, k); if (cont[n] !== undefined) cont[n]++; if ('dsg'.includes(e) && e !== '_') cont[e]++; }
    return `<h4>Auto ${esc(l[0])}</h4><div class="meta">Processo ${esc(l[1])} · fontes: ${esc(l[5].split('').map(x => ({r: 'regex', c: 'leitura Claude', g: 'gabarito', h: 'leitura Haiku'})[x]).join(', ') || 'nenhuma ainda')}</div>` +
      `<div class="f"><b>Andamento da coleta</b>${et}</div>` +
      `<div class="f"><b>Resumo dos campos</b><div>✔ ${cont.a} alta · ● ${cont.m} média · ▲ ${cont.b} baixa · ✖ ${cont.c} conflito</div>` +
      (comparar ? `<div>contra o GAIJUL: ${cont.d} divergem · ${cont.s} completam · ${cont.g} só no GAIJUL</div>` : '') + `</div>` +
      secaoCorr(l, -1) +
      (det.obs.length ? `<div class="f"><b>Observações da leitura</b>${det.obs.map(o => `<div>${esc(o)}</div>`).join('')}</div>` : '') +
      `<div class="f"><a href="${pasta(l)}" target="_blank">Abrir os documentos baixados do processo</a> · ` +
      `<a href="#" data-copiar="${esc(l[0])}">Copiar link deste auto</a></div>`;
  }
  const c = C[i], v = det.c[i] || ['', '', [], ''], n = nivel(l, i), e = enc(l, i);
  let h = `<h4>${esc(c.rotulo)} <span class="meta">· ${esc(c.grupo)} · coluna ${esc(c.campo)} do GAIJUL</span></h4>`;
  if (c.ajuda) h += `<div class="meta">${esc(c.ajuda)}</div>`;
  h += secaoCorr(l, i);
  h += `<div class="f"><b>Valor coletado:</b> ${esc(v[0] || '—')}`;
  if (n !== '_') h += `<div><b class="i-${n}">${ICONE[n]}</b> <b>${NIVEL[n]}</b> — ${EXPLICA_NIVEL[n]}</div>`;
  else h += `<div>A coleta não achou este campo.</div>`;
  h += `</div>`;
  if (comparar && e !== '_') h += `<div class="f"><b>GAIJUL:</b> ${esc(v[3] || '—')} · <b>${ENC[e]}</b><div>${EXPLICA_ENC[e]}</div></div>`;
  if (comparar && e === 'd' && v[5] >= 0 && D.pares[v[5]]) {
    const [, colet, gaij, qtd] = D.pares[v[5]];
    h += `<div class="f"><b>Padrão:</b> esta mesma divergência (coletado "${esc(colet)}" × GAIJUL "${esc(gaij)}") aparece em <b>${fmt(qtd)}</b> autos. ` +
      (qtd > 20 ? 'Muitos casos iguais sugerem convenção ou regra sistemática, não erro isolado. ' : '') +
      `<a href="#" data-par="${v[5]}">Filtrar estes autos</a></div>`;
  }
  if (v[4] >= 0 && D.regras[v[4]]) {
    const [tipo, , igual, diverge] = D.regras[v[4]], tot = igual + diverge;
    h += `<div class="f"><b>Como foi achado:</b> ${esc(tipo)}, confiança ${NIVEL[n].replace('confiança ', '')}. ` +
      (tot >= 20 ? `Valores achados assim, neste campo, concordam com o GAIJUL em <b>${Math.round(100 * igual / tot)}%</b> dos ${fmt(tot)} casos em que o GAIJUL tem o campo.` :
                   'Poucos casos com o GAIJUL preenchido para medir a concordância.') + `</div>`;
  }
  if (n === '_') h += `<div class="f"><b>Por que falta</b>${motivoFalta(c, det)}</div>`;
  if (v[1]) h += `<div class="nota">${esc(v[1])}</div>`;
  if (v[2].length) {
    h += `<div class="f"><b>De onde veio</b></div>`;
    for (const [fonte, valor, sei, titulo, trecho, conf, ded] of v[2]) {
      const onde = ded ? 'deduzido de outro campo' : titulo === 'Resumo' ? 'Resumo processual (COARR)' :
        titulo === 'texto' ? 'texto das peças do processo' : (titulo || 'título da árvore do processo');
      h += `<div class="fonte"><b>${esc(fonte)}</b>: ${esc(valor)}` +
        `<div class="meta">${sei ? 'documento SEI ' + esc(sei) + ' · ' : ''}${esc(onde)}${conf ? ' · evidência ' + esc(conf) : ''}</div>` +
        (trecho ? `<div class="t">“${esc(trecho)}”</div>` : '') + `</div>`;
    }
  }
  const sug = sugestao(n, e, v);
  if (sug) h += `<div class="f sug">💡 ${esc(sug)}</div>`;
  const k = l[0] + '|' + c.id, cf = conferidos[k];
  h += `<div class="f conf"><b>Conferência:</b> ${cf ? (cf.ok ? '✔ marcado como certo' : '✖ marcado como errado') + (cf.valor ? ' · correto: ' + esc(cf.valor) : '') : 'não conferido'}` +
    (fixada ? `<div><button data-ok="1">✔ Certo</button> <button data-ok="0">✖ Errado</button> ` +
              `<input id="valorCerto" placeholder="valor correto (opcional)" value="${esc(cf?.valor || '')}"></div>` :
              `<div class="meta">Clique na célula para fixar este cartão e marcar a conferência.</div>`) + `</div>`;
  h += `<div class="f"><a href="${pasta(l)}" target="_blank">Abrir os documentos baixados do processo ${esc(l[1])}</a></div>`;
  return h;
}

function secaoCorr(l, i) {
  if (!l[8]) return '';
  const p = i >= 0 ? l[8].p[i] : null;
  if (i >= 0 && !p) return '';
  let h = `<div class="f corr"><b>Correção proposta</b> <span class="meta">· firmeza alta · só local, não aplicada no GAIJUL</span>`;
  const linha = (rot, v) => `<div>${rot}<span class="de">${esc(v[1] || '—')}</span> → <b>${esc(v[0])}</b></div>`;
  h += p ? linha('', p) : Object.entries(l[8].p).map(([k, v]) => linha(esc(C[k].rotulo) + ': ', v)).join('');
  for (const [a, regra, motivo, destino, sei, titulo, trecho] of l[8].i) {
    h += `<div class="fonte"><b>${esc(ACAO[a])}</b> <span class="meta">· regra ${esc(regra)}</span><div>${esc(motivo)}</div>` +
      `<div class="meta">${sei ? 'documento SEI ' + esc(sei) + ' · ' : ''}${esc(titulo || 'texto das peças do processo')}</div>` +
      (trecho ? `<div class="t">“${esc(trecho)}”</div>` : '') +
      (destino && porChave.has(destino) ? `<div><a href="#" data-ir="${esc(destino)}">Ir para ${esc(destino)}</a></div>` : '') + `</div>`;
  }
  return h + '</div>';
}
const porChave = new Map(L.map(l => [l[0], l]));

const dica = document.getElementById('dica');
function posicionar(ev) {
  const r = dica.getBoundingClientRect();
  let x = ev.clientX + 14, y = ev.clientY + 14;
  if (x + r.width > innerWidth - 8) x = Math.max(8, ev.clientX - r.width - 14);
  if (y + r.height > innerHeight - 8) y = Math.max(8, innerHeight - r.height - 8);
  dica.style.left = x + 'px'; dica.style.top = y + 'px';
}
const tbody = document.querySelector('#tabela tbody');
tbody.addEventListener('mouseover', ev => {
  if (fixada) return;
  const td = ev.target.closest('td.cel'); if (!td) return;
  dica.innerHTML = conteudoDica(td); dica.style.display = 'block'; posicionar(ev);
});
tbody.addEventListener('mousemove', ev => { if (!fixada && dica.style.display === 'block') posicionar(ev); });
tbody.addEventListener('mouseout', ev => { if (!fixada && !ev.relatedTarget?.closest?.('td.cel')) dica.style.display = 'none'; });
tbody.addEventListener('click', ev => {
  const alguma = ev.target.closest('td[data-p]');
  if (alguma) moverCursor(+alguma.dataset.l, +alguma.dataset.p, false);
  const td = ev.target.closest('td.cel'); if (!td) return;
  fixada = true; ultimaCelula = td;
  dica.innerHTML = conteudoDica(td); dica.style.display = 'block'; posicionar(ev);
  dica.classList.add('fixa'); ev.stopPropagation();
});
dica.addEventListener('click', ev => {
  const ir = ev.target.closest('a[data-ir]');
  if (ir) { ev.preventDefault(); soltar(); irPara(ir.dataset.ir); return; }
  const cp = ev.target.closest('a[data-copiar]');
  if (cp) {
    ev.preventDefault();
    const url = location.href.split('#')[0] + '#' + encodeURIComponent(cp.dataset.copiar);
    navigator.clipboard?.writeText(url).then(() => { cp.textContent = 'Link copiado'; }, () => prompt('Link deste auto:', url));
    return;
  }
  const a = ev.target.closest('a[data-par]');
  if (a) { ev.preventDefault(); filtroPar = +a.dataset.par; soltar(); filtrar(); return; }
  const b = ev.target.closest('button[data-ok]');
  if (b && ultimaCelula) { marcar(filtradas[+ultimaCelula.dataset.l], +ultimaCelula.dataset.i, b.dataset.ok === '1');
                           dica.innerHTML = conteudoDica(ultimaCelula); }
});
let ultimaCelula = null;
function soltar() { fixada = false; dica.classList.remove('fixa'); dica.style.display = 'none'; }
document.addEventListener('click', ev => { if (fixada && !dica.contains(ev.target)) soltar(); });
// --- navegação: cursor, atalhos, saltos ---
let alvo = null;
function moverCursor(n, p, rolar = true) {
  if (!filtradas.length) return;
  n = Math.max(0, Math.min(filtradas.length - 1, n));
  p = Math.max(-1, Math.min(colsAtuais.length - 1, p));
  cursor = [n, p];
  const c = p >= 0 ? colsAtuais[p][0] : null;
  document.getElementById('posCursor').textContent =
    `· linha ${fmt(n + 1)} de ${fmt(filtradas.length)}: ${filtradas[n][0]}${c ? ' · ' + c.grupo + ' › ' + c.rotulo : ''}`;
  if (rolar) {
    const caixa = document.getElementById('caixa'), cab = document.querySelector('#tabela thead').offsetHeight;
    const topo = n * ALT, util = caixa.clientHeight - cab;
    if (topo < caixa.scrollTop || topo + ALT > caixa.scrollTop + util) caixa.scrollTop = Math.max(0, topo - util / 3);
    const [ini, fim] = janela(); pintar(ini, fim); renderizar();
  }
  document.querySelectorAll('#tabela td.cursor').forEach(td => td.classList.remove('cursor'));
  const td = document.querySelector(`#tabela td[data-l="${n}"][data-p="${p}"]`);
  if (td) {
    td.classList.add('cursor');
    if (rolar) {
      const caixa = document.getElementById('caixa'), r = td.getBoundingClientRect(), rc = caixa.getBoundingClientRect();
      const fixa = document.querySelector('#tabela th.fixa').offsetWidth;
      if (p >= 0 && r.left < rc.left + fixa) caixa.scrollLeft -= rc.left + fixa - r.left + 8;
      else if (r.right > rc.right) caixa.scrollLeft += r.right - rc.right + 8;
    }
  }
}
function irPara(chave) {
  let n = filtradas.findIndex(l => l[0] === chave);
  if (n < 0) {  // fora do filtro atual: limpa os filtros e busca a chave
    document.getElementById('busca').value = chave;
    ['fonte', 'filtro', 'corr'].forEach(id => document.getElementById(id).value = '');
    filtroPar = filtroLeg = filtroEtapa = filtroEnc = null; desenharFunil(); desenharLegenda(); filtrar();
    n = filtradas.findIndex(l => l[0] === chave);
  }
  if (n >= 0) { alvo = filtradas[n]; moverCursor(n, cursor ? cursor[1] : -1); }
}
function linhaRef() { return cursor ? cursor[0] : Math.floor(document.getElementById('caixa').scrollTop / ALT); }
function saltarCorr(passo) {
  const tot = filtradas.length, ini = cursor ? cursor[0] : linhaRef() - (passo > 0 ? 1 : 0);
  for (let k = 1; k <= tot; k++) {
    const n = ((ini + passo * k) % tot + tot) % tot;
    if (filtradas[n][7]) {
      const ps = Object.keys(filtradas[n][8].p).map(Number);
      const pos = colsAtuais.findIndex(([, i]) => ps.includes(i));
      alvo = filtradas[n]; moverCursor(n, pos); return;
    }
  }
}
function saltarDiverge() {
  if (!comparar) return;
  const [n0, p0] = cursor || [linhaRef(), -1];
  for (let n = n0; n < filtradas.length; n++)
    for (let p = n === n0 ? p0 + 1 : 0; p < colsAtuais.length; p++)
      if (enc(filtradas[n], colsAtuais[p][1]) === 'd') { moverCursor(n, p); return; }
}
function abrirCursor() {
  const td = document.querySelector('#tabela td.cursor.cel'); if (!td) return;
  const r = td.getBoundingClientRect();
  fixada = true; ultimaCelula = td;
  dica.innerHTML = conteudoDica(td); dica.style.display = 'block'; dica.classList.add('fixa');
  posicionar({clientX: r.right, clientY: r.top});
}
const ajuda = document.getElementById('ajuda');
ajuda.onclick = () => ajuda.classList.remove('aberto');
document.getElementById('verAtalhos').onclick = () => ajuda.classList.add('aberto');
document.addEventListener('keydown', ev => {
  if (ev.key === 'Escape') { soltar(); ajuda.classList.remove('aberto'); if (ev.target.blur) ev.target.blur(); return; }
  if (ev.target.closest('input, select, textarea') || ev.ctrlKey || ev.metaKey || ev.altKey) return;
  const [n, p] = cursor || [linhaRef(), -1], tela = Math.max(1, Math.floor(document.getElementById('caixa').clientHeight / ALT) - 2);
  const acoes = {
    ArrowDown: () => moverCursor(n + 1, p), ArrowUp: () => moverCursor(n - 1, p),
    ArrowRight: () => moverCursor(n, p + 1), ArrowLeft: () => moverCursor(n, p - 1),
    PageDown: () => moverCursor(n + tela, p), PageUp: () => moverCursor(n - tela, p),
    Home: () => moverCursor(0, p), End: () => moverCursor(filtradas.length - 1, p),
    Enter: abrirCursor, n: () => saltarCorr(1), p: () => saltarCorr(-1), d: saltarDiverge,
    '/': () => document.getElementById('busca').focus(), c: () => document.getElementById('colBusca').focus(),
    g: () => document.getElementById('irLinha').focus(), '?': () => ajuda.classList.add('aberto'),
  };
  const f = acoes[ev.key] || acoes[ev.key.toLowerCase()];
  if (f) { ev.preventDefault(); if (fixada && ev.key !== 'Enter') soltar(); f(); }
});

function baixarCSV(linhas, nome) {
  const csv = linhas.map(l => l.map(x => '"' + String(x ?? '').replace(/"/g, '""') + '"').join(';')).join('\r\n');
  const a = document.createElement('a');
  a.href = URL.createObjectURL(new Blob(['\ufeff' + csv], {type: 'text/csv'}));
  a.download = nome; a.click();
}
function exportarLista() {
  const linhas = [['linha', 'chave_ai', 'processo', 'autuado', 'correcao', 'motivo', 'coluna', 'atual', 'proposto']];
  filtradas.forEach((l, n) => {
    const base = [n + 1, l[0], l[1], l[2], [...(l[7] || '')].map(a => ACAO[a]).join(' + '), l[8] ? l[8].i.map(x => x[2]).join(' | ') : ''];
    const ps = l[8] ? Object.entries(l[8].p) : [];
    if (!ps.length) linhas.push([...base, '', '', '']);
    ps.forEach(([k, v]) => linhas.push([...base, C[k].id, v[1], v[0]]));
  });
  baixarCSV(linhas, 'autos-filtrados.csv');
}

let espera;
document.getElementById('busca').oninput = () => { clearTimeout(espera); espera = setTimeout(filtrar, 200); };
document.getElementById('fonte').onchange = filtrar;
document.getElementById('filtro').onchange = filtrar;
document.getElementById('comparar').onclick = () => {
  comparar = !comparar; guardar('omnius-painel-comparar', comparar);
  if (!comparar) filtroEnc = null;
  filtroLeg = null;
  desenharLegenda(); filtrar();
};
document.getElementById('verEncontros').onclick = () => {
  const caixa = document.getElementById('encontros');
  if (!caixa.classList.contains('aberto') && !caixa.innerHTML) desenharEncontros();
  caixa.classList.toggle('aberto');
};
document.getElementById('exportarConf').onclick = exportarConf;
document.getElementById('exportarLista').onclick = exportarLista;
document.getElementById('corr').onchange = filtrar;
document.getElementById('ordem').onchange = filtrar;
document.getElementById('verCorr').onclick = () => {
  mostrarCorr = !mostrarCorr; guardar('omnius-painel-correcoes', mostrarCorr); desenharCorr(); renderizar();
};
document.getElementById('corrProx').onclick = () => saltarCorr(1);
document.getElementById('corrAnt').onclick = () => saltarCorr(-1);
document.getElementById('colBusca').oninput = ev => {
  clearTimeout(espera); espera = setTimeout(() => { colFiltro = ev.target.value.trim().toLowerCase(); cursor = null; desenhar(); }, 150);
};
document.getElementById('irLinha').onkeydown = ev => {
  if (ev.key === 'Enter') { const n = parseInt(ev.target.value, 10); if (n > 0) { moverCursor(n - 1, cursor ? cursor[1] : -1); ev.target.blur(); } }
};
function pelaUrl() {
  const chave = decodeURIComponent(location.hash.slice(1));
  if (chave && porChave.has(chave)) irPara(chave);
}
window.addEventListener('hashchange', pelaUrl);
atualizarConf();
desenharFunil(); desenharLegenda(); desenharGrupos(); desenharCorr(); filtrar(); pelaUrl();
</script>
</body>
</html>
"""
