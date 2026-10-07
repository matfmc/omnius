"""Extração por regex: o que é determinístico nos títulos e nos textos.

Sai um Registro parcial, com evidência em cada valor, que serve de linha de base
(quanto a regex acerta sozinha) e de pista para o LLM. Fontes:
  - títulos da árvore: códigos de termos, ordem de fiscalização, nº do auto;
  - Resumo da Coordenação de Arrecadação: formulário rótulo -> valor;
  - decisões: data e autor da assinatura, unidade no cabeçalho, nº SEI;
  - auto de infração: CPF/CNPJ, valor e artigo (OCR: confiança média).
O resultado do julgamento sai de palavras-chave no dispositivo, com confiança
média; a leitura fina fica para o LLM.
"""
from __future__ import annotations

import re
from datetime import datetime

from .classificar import normalizar
from .esquema import Auto, Evidencia, Julgamento, Registro, Termo
from .pacote import Pacote

_TERMO = re.compile(
    r"^Termo de (Embargo|Apreens[ãa]o|Demoli[çc][ãa]o|Destrui[çc][ãa]o|Inutiliza[çc][ãa]o|Guarda|"
    r"Dep[óo]sito)\b[^A-Za-z0-9(]*(?:N[º°o]\.?\s*)?([A-Za-z0-9][A-Za-z0-9\-]{3,})", re.I)
_TIPO_TERMO = {"embargo": "EMBARGO", "apreensao": "APREENSAO", "demolicao": "DEMOLICAO",
               "destruicao": "DESTRUICAO", "inutilizacao": "DESTRUICAO", "guarda": "GUARDA",
               "deposito": "GUARDA"}
_ORDEM = re.compile(r"^Ordem de Fiscaliza[çc][ãa]o\s+(?:N[º°o]\.?\s*)?([A-Z]{0,3}\d{4,})\b", re.I)
_AUTO_TITULO = re.compile(r"^(?:Auto de Infra[çc][ãa]o|Anexo Multa)\b\D*?(?:N[º°o]\.?\s*)?"
                          r"(\d{4,6})[\s\-/]*([A-Z])\b|^(?:Auto de Infra[çc][ãa]o|Anexo Multa)\s+([A-Z0-9]{8})\b", re.I)
_ASSINATURA = re.compile(r"assinado eletronicamente por\s+(.+?)\s*,\s*(.+?)\s*,\s*em\s+(\d{2}/\d{2}/\d{4})",
                         re.I | re.S)
_REAIS = re.compile(r"R\$\s*([\d.]+,\d{2})")
_ARTIGO = re.compile(r"\bart(?:igo)?\.?\s*(\d{2,3})\b", re.I)
_CPF = re.compile(r"\b(\d{3}\.\d{3}\.\d{3}-\d{2})\b")
_CNPJ = re.compile(r"\b(\d{2}\.\d{3}\.\d{3}/\d{4}-\d{2})\b")
_GR = re.compile(r"ger[eê]ncia regional\s*(?:n[ºo°]\s*)?(\d)|\bGR\s*-?\s*(\d)\b", re.I)


def _data_iso(dd_mm_aaaa: str) -> str | None:
    try:
        return datetime.strptime(dd_mm_aaaa, "%d/%m/%Y").date().isoformat()
    except ValueError:
        return None


def _reais(texto: str) -> float:
    return float(texto.replace(".", "").replace(",", "."))


def _trecho(texto: str, inicio: int, fim: int, folga: int = 60) -> str:
    return re.sub(r"\s+", " ", texto[max(0, inicio - folga):fim + folga]).strip()[:300]


def unidade_do_cabecalho(texto: str, instancia: int) -> str | None:
    cabeca = normalizar(texto[:800])
    if instancia == 2:
        if "diretoria de criacao e manejo" in cabeca:
            return "Diretoria de Criação e Manejo de Unidades de Conservação"
        if "presidencia" in cabeca or "gabinete da presidencia" in cabeca:
            return "Presidência do ICMBio"
        return None
    if "ejuni" in cabeca:
        return "EJUNI"
    m = _GR.search(texto[:800])
    if m:
        return f"GR{m[1] or m[2]}"
    m = re.search(r"coordena[cç][aã]o regional\s*(?:n[ºo°]\s*)?(\d+)|\bCR\s*-?\s*(\d+)\b", texto[:800], re.I)
    if m:
        return f"CR{m[1] or m[2]}"
    return None


def resultado_por_palavras(texto: str, valor_lavrado: float | None, valor_julgado: float | None) -> str | None:
    t = normalizar(texto)
    if re.search(r"prescri\w* (intercorrente|da pretensao)|reconhec\w* a prescri|declar\w* a prescri", t):
        return "PRESCRITO"
    if re.search(r"nao conhec\w* (o|do) recurso|recurso nao conhecido|intempestiv", t) and "recurso" in t:
        return "RECURSO INADMITIDO"
    if re.search(r"\bdecid\w*.{0,80}\bcancel|\bcancel\w* o auto", t):
        return "CANCELADO"
    if re.search(r"\bdecid\w*.{0,80}\banul|\banul\w* o auto", t):
        return "ANULADO"
    if "homolog" in t or "manutencao da decisao" in t or "decisao mantida" in t:
        if valor_lavrado is not None and valor_julgado is not None:
            if valor_julgado > valor_lavrado:
                return "HOMOLOGADO MAJORADO"
            if valor_julgado < valor_lavrado:
                return "HOMOLOGADO PARCIALMENTE"
        return "HOMOLOGADO"
    return None


def extrair(chave_ai: str, pacote: Pacote, arvore: list[dict]) -> Registro:
    auto: dict = {"processo": pacote.processo}
    termos: list[Termo] = []
    julgamentos: list[Julgamento] = []
    ev: list[Evidencia] = [Evidencia(campo="auto.processo", trecho=f"processo pesquisado {pacote.processo}")]

    def evid(campo: str, sei, titulo, trecho: str, confianca: str = "alta") -> None:
        ev.append(Evidencia(campo=campo, sei=sei, titulo=titulo, trecho=trecho, confianca=confianca))

    # Títulos da árvore
    vistos = set()
    for d in arvore:
        titulo = d["titulo"]
        m = _TERMO.match(titulo)
        if m and not m[2].isdigit():
            tipo = _TIPO_TERMO[normalizar(m[1])]
            if (tipo, m[2].upper()) not in vistos:
                vistos.add((tipo, m[2].upper()))
                termos.append(Termo(tipo_termo=tipo, codigo=m[2]))
                evid(f"termos[{len(termos) - 1}]", d.get("sei"), titulo, titulo, "media")
        m = _ORDEM.match(titulo)
        if m and "ordem_fisc" not in auto:
            auto["ordem_fisc"] = m[1]
            evid("auto.ordem_fisc", d.get("sei"), titulo, titulo, "media")
        m = _AUTO_TITULO.match(titulo)
        if m and "numero_ai" not in auto:
            if m[1]:
                auto["numero_ai"], auto["serie"] = m[1], m[2].upper()
                evid("auto.serie", d.get("sei"), titulo, titulo, "media")
            else:
                auto["numero_ai"] = m[3].upper()
            evid("auto.numero_ai", d.get("sei"), titulo, titulo, "media")

    # Peças: Resumo e auto primeiro (dão o valor lavrado e o julgado), decisões depois.
    valor_julgado: dict[int, float] = {}
    primeiro = {"resumo": 0, "auto_infracao": 1}
    for p in sorted(pacote.pecas, key=lambda p: primeiro.get(p.categoria, 2)):
        texto = p.texto
        if p.categoria == "resumo":
            _resumo(texto, p, auto, valor_julgado, julgamentos, evid)
        elif p.categoria == "auto_infracao":
            for rx, tipo in ((_CNPJ, "CNPJ"), (_CPF, "CPF")):
                m = rx.search(texto)
                if m and "documento" not in auto:
                    auto["documento"], auto["tipo_documento"] = re.sub(r"\D", "", m[1]), tipo
                    evid("auto.documento", p.sei, p.titulo, _trecho(texto, m.start(), m.end()), "media")
                    evid("auto.tipo_documento", p.sei, p.titulo, _trecho(texto, m.start(), m.end()), "media")
            m = _REAIS.search(texto)
            if m and "valor_multa" not in auto:
                auto["valor_multa"] = _reais(m[1])
                evid("auto.valor_multa", p.sei, p.titulo, _trecho(texto, m.start(), m.end()), "media")
            m = _ARTIGO.search(texto)
            if m and "artigo_1" not in auto:
                auto["artigo_1"] = f"ART-{int(m[1])}"
                evid("auto.artigo_1", p.sei, p.titulo, _trecho(texto, m.start(), m.end()), "baixa")
        elif p.categoria in ("julgamento_1a", "julgamento_2a"):
            instancia = 1 if p.categoria == "julgamento_1a" else 2
            if any(j.instancia == instancia for j in julgamentos):
                continue
            idx = len(julgamentos)
            assinaturas = list(_ASSINATURA.finditer(texto))
            data = _data_iso(assinaturas[-1][3]) if assinaturas else None
            unidade = unidade_do_cabecalho(texto, instancia)
            lavrado, julgado = auto.get("valor_multa"), valor_julgado.get(instancia)
            resultado = resultado_por_palavras(texto, lavrado, julgado)
            if not resultado:
                continue
            mudou_valor = julgado is not None and lavrado is not None and julgado != lavrado
            julgamentos.append(Julgamento(
                instancia=instancia, resultado=resultado, data_julgamento=data, unidade_julgamento=unidade,
                valor_multa=julgado if mudou_valor else None,
                observacao=f"Decisão SEI nº {p.sei} ({p.titulo})"))
            if mudou_valor:
                evid(f"julgamentos[{idx}].valor_multa", p.sei, "Resumo", f"Valor do auto julgado R$ {julgado}", "media")
            evid(f"julgamentos[{idx}].resultado", p.sei, p.titulo, texto[-1500:][:300], "media")
            evid(f"julgamentos[{idx}].observacao", p.sei, p.titulo, p.titulo)
            if data:
                a = assinaturas[-1]
                evid(f"julgamentos[{idx}].data_julgamento", p.sei, p.titulo, _trecho(texto, a.start(), a.end(), 0))
            if unidade:
                evid(f"julgamentos[{idx}].unidade_julgamento", p.sei, p.titulo, texto[:300], "media")

    campos_auto = {k: v for k, v in auto.items() if k in Auto.model_fields}
    return Registro(chave_ai=chave_ai, processo_pesquisado=pacote.processo, auto=Auto(**campos_auto),
                    termos=termos, julgamentos=julgamentos, evidencias=ev)


def _resumo(texto: str, p, auto: dict, valor_julgado: dict, julgamentos: list, evid) -> None:
    """Formulário do Resumo (COARR): cada rótulo numa linha e o valor na seguinte."""
    linhas = [l.strip() for l in texto.splitlines() if l.strip()]

    def depois(rotulo: str, n: int = 1) -> str | None:
        for i, l in enumerate(linhas):
            if normalizar(l).startswith(rotulo):
                return linhas[i + n] if i + n < len(linhas) else None
        return None

    uc = depois("unidade de conservacao")
    if uc and "nome_uc" not in auto:
        auto["nome_uc"] = uc.upper()
        evid("auto.nome_uc", p.sei, p.titulo, f"Unidade de Conservação {uc}")
    nome = depois("nome/razao social")
    if nome and "autuado" not in auto:
        auto["autuado"] = nome
        evid("auto.autuado", p.sei, p.titulo, f"Nome/razão social {nome}")
    doc = depois("cpf/cnpj")
    if doc and "documento" not in auto and re.sub(r"\D", "", doc):
        digitos = re.sub(r"\D", "", doc)
        auto["documento"] = digitos
        auto["tipo_documento"] = "CNPJ" if len(digitos) == 14 else "CPF"
        evid("auto.documento", p.sei, p.titulo, f"CPF/CNPJ {doc}")
        evid("auto.tipo_documento", p.sei, p.titulo, f"CPF/CNPJ {doc}")
    lavrado = depois("valor do auto lavrado")
    if lavrado and "valor_multa" not in auto and _REAIS.search(lavrado):
        auto["valor_multa"] = _reais(_REAIS.search(lavrado)[1])
        evid("auto.valor_multa", p.sei, p.titulo, f"Valor do auto lavrado {lavrado}")
    julgado = depois("valor do auto julgado")
    if julgado and _REAIS.search(julgado):
        valor_julgado[1] = _reais(_REAIS.search(julgado)[1])
    artigo = depois("tipicidade")
    if artigo and re.search(r"\d+", artigo) and "artigo_1" not in auto:
        auto["artigo_1"] = f"ART-{int(re.search(r'\d+', artigo)[0])}"
        evid("auto.artigo_1", p.sei, p.titulo, f"Tipicidade {artigo}", "media")
