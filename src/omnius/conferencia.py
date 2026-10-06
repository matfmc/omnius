"""Página HTML para a conferência humana do gabarito contra o GAIJUL.

Um arquivo só, sem dependência externa, aberto direto do disco
(dados/comparacao/conferencia.html). Para cada auto mostra, campo a campo, o
valor do SEI, o do GAIJUL, a situação e a evidência, com link para o documento
baixado. A avaliação de quem confere fica no navegador (localStorage) e sai num
CSV pelo botão "Exportar", para o Omnius ler depois.
"""
from __future__ import annotations

import json
from pathlib import Path

from .comparar import comparar
from .esquema import EXTRAS, Registro
from .sei import formatar_processo

ROTULOS = {
    "numero_ai": "Número do AI", "serie": "Série", "autuado": "Autuado",
    "tipo_documento": "Tipo de documento", "documento": "CPF/CNPJ",
    "data_lavratura": "Data da lavratura", "valor_multa": "Valor da multa (lavrado)",
    "artigo_1": "Artigo principal", "artigo_2": "Artigo subsidiário", "nome_uc": "UC",
    "processo": "Processo", "embargo": "Embargo", "apreensao": "Apreensão",
    "demolicao": "Demolição", "destruicao": "Destruição", "guarda": "Guarda", "multa": "Multa",
    "julgamento_1a": "Resultado", "data_julg_1a": "Data", "unidade_julg_1a": "Unidade julgadora",
    "artigo_1_julg_1a": "Artigo principal fixado", "artigo_2_julg_1a": "Artigo subsidiário fixado",
    "valor_multa_julg_1a": "Multa fixada", "sit_embargo_1a": "Embargo na decisão",
    "sit_apreensao_1a": "Apreensão na decisão", "processo_decisao_1a": "Processo da decisão",
    "sei_julg_1a": "Documento SEI da decisão",
    "julgamento_2a": "Resultado", "data_julg_2a": "Data", "unidade_julg_2a": "Unidade julgadora",
    "artigo_1_julg_2a": "Artigo principal fixado", "artigo_2_julg_2a": "Artigo subsidiário fixado",
    "valor_multa_julg_2a": "Multa fixada", "sit_embargo_2a": "Embargo na decisão",
    "sit_apreensao_2a": "Apreensão na decisão", "processo_decisao_2a": "Processo da decisão",
    "sei_julg_2a": "Documento SEI da decisão",
    "prescrito": "Prescrito", "data_decisao_prescricao": "Data da decisão de prescrição",
    "numero_decisao_prescricao": "Documento SEI da prescrição",
    "data_transito_julgado": "Trânsito em julgado",
}
GRUPOS = [
    ("Auto de infração", ["numero_ai", "serie", "autuado", "tipo_documento", "documento",
                          "data_lavratura", "valor_multa", "artigo_1", "artigo_2", "nome_uc",
                          "processo", "embargo", "apreensao", "demolicao", "destruicao",
                          "guarda", "multa"]),
    ("Julgamento de 1ª instância", [c for c in ROTULOS if c.endswith("_1a")]),
    ("Julgamento de 2ª instância", [c for c in ROTULOS if c.endswith("_2a")]),
    ("Prescrição e trânsito", ["prescrito", "data_decisao_prescricao",
                               "numero_decisao_prescricao", "data_transito_julgado"]),
]
# Campos que mais pesam na ordem de prioridade da conferência.
CHAVE = {"julgamento_1a", "data_julg_1a", "julgamento_2a", "data_julg_2a", "valor_multa",
         "valor_multa_julg_1a", "valor_multa_julg_2a", "prescrito", "embargo", "guarda",
         "numero_ai", "autuado", "nome_uc"}
PESO = {"diverge": 3, "so_gaijul": 2, "so_sei": 1, "marcador": 1}


def _documentos(pasta: Path) -> dict[str, dict]:
    """nº SEI -> entrada do indice.json do processo."""
    indice = pasta / "indice.json"
    if not indice.exists():
        return {}
    docs = json.loads(indice.read_text(encoding="utf-8"))["documentos"]
    return {d["sei"]: d for d in docs if d.get("sei")}


def montar(amostra: list[dict], gaijul: dict[str, dict], pasta_gabarito: Path,
           pasta_documentos: Path, arquivo_registro) -> list[dict]:
    autos = []
    for a in amostra:
        chave, numero = a["chave_ai"], a["numero"]
        base = {"chave_ai": chave, "processo": formatar_processo(numero), "estrato": a["estrato"],
                "pasta": f"../documentos/{numero}/"}
        caminho = arquivo_registro(pasta_gabarito, chave)
        if not caminho.exists():
            autos.append(base | {"sem_gabarito": True, "linhas": [], "prioridade": -1,
                                 "observacoes": "Sem gabarito: os documentos deste processo não "
                                                "abriram em nenhuma unidade do usuário (acesso restrito)."})
            continue
        reg = Registro.model_validate_json(caminho.read_text(encoding="utf-8"))
        docs = _documentos(pasta_documentos / numero)
        evid: dict[str, list] = {}
        for e in reg.evidencias:
            d = docs.get(e.sei or "")
            link = None
            if d and d.get("arquivo"):
                link = f"../documentos/{numero}/{d['arquivo']}"
                if d.get("tipo") == "pdf" and e.pagina:
                    link += f"#page={e.pagina}"
            evid.setdefault(e.campo, []).append({
                "sei": e.sei, "titulo": e.titulo or (d or {}).get("titulo"), "pagina": e.pagina,
                "trecho": e.trecho, "confianca": e.confianca, "link": link})

        linhas = [l | {"evidencias": evid.get(l["campo"], [])} for l in comparar(reg, gaijul.get(chave, {}))]
        campos = reg.campos.model_dump()
        for campo in sorted(EXTRAS):
            if campos.get(campo) is not None:
                linhas.append({"chave_ai": chave, "campo": campo, "gaijul": None, "sei": campos[campo],
                               "situacao": "extra", "evidencias": evid.get(campo, [])})
        for l in linhas:
            l.pop("chave_ai", None)
            for k in ("sei_documento", "trecho", "confianca"):
                l.pop(k, None)
        prioridade = sum(PESO.get(l["situacao"], 0) * (2 if l["campo"] in CHAVE else 1) for l in linhas)
        motivo = [ROTULOS.get(l["campo"], l["campo"]) + (" (1ª)" if l["campo"].endswith("_1a") else
                                                         " (2ª)" if l["campo"].endswith("_2a") else "")
                  for l in linhas if l["situacao"] == "diverge"]
        autos.append(base | {"sem_gabarito": False, "linhas": linhas, "prioridade": prioridade,
                             "divergencias": motivo, "observacoes": reg.observacoes,
                             "fontes": reg.fontes_lidas})
    autos.sort(key=lambda x: -x["prioridade"])
    return autos


def gerar_html(autos: list[dict], gerado_em: str) -> str:
    dados = {"autos": autos, "rotulos": ROTULOS, "grupos": GRUPOS, "gerado_em": gerado_em}
    # "</" dentro do JSON fecharia a tag <script>.
    carga = json.dumps(dados, ensure_ascii=False).replace("</", "<\\/")
    return MODELO.replace("__DADOS__", carga)


MODELO = r"""<!doctype html>
<html lang="pt-BR">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Conferência do gabarito</title>
<style>
:root {
  --fundo: #f6f7f9; --painel: #ffffff; --texto: #1d2329; --suave: #5f6b76; --linha: #e2e6ea;
  --destaque: #1f6feb; --igual: #1a7f37; --diverge: #cf222e; --so-sei: #0969da; --so-gaijul: #9a6700;
  --marcador: #6e7781; --extra: #8250df; --sel: #eaf2ff; --chip: #eef1f4;
}
@media (prefers-color-scheme: dark) {
  :root {
    --fundo: #0d1117; --painel: #161b22; --texto: #e6edf3; --suave: #8b949e; --linha: #30363d;
    --destaque: #4493f8; --igual: #3fb950; --diverge: #f85149; --so-sei: #58a6ff; --so-gaijul: #d29922;
    --marcador: #8b949e; --extra: #bc8cff; --sel: #1c2a3f; --chip: #21262d;
  }
}
* { box-sizing: border-box; }
body { margin: 0; background: var(--fundo); color: var(--texto);
  font: 14px/1.45 system-ui, -apple-system, "Segoe UI", Roboto, sans-serif; }
header { position: sticky; top: 0; z-index: 2; background: var(--painel); border-bottom: 1px solid var(--linha);
  padding: 10px 16px; display: flex; flex-wrap: wrap; gap: 10px 18px; align-items: center; }
header h1 { font-size: 16px; margin: 0; }
header .sub { color: var(--suave); font-size: 12px; }
.barra { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; margin-left: auto; }
select, button, textarea, input { font: inherit; color: inherit; }
select, button { background: var(--painel); border: 1px solid var(--linha); border-radius: 6px; padding: 5px 10px; }
button { cursor: pointer; }
button.primario { background: var(--destaque); border-color: var(--destaque); color: #fff; }
.progresso { min-width: 180px; }
.progresso .trilho { height: 6px; background: var(--chip); border-radius: 3px; overflow: hidden; margin-top: 3px; }
.progresso .feito { height: 100%; background: var(--igual); width: 0; }
main { display: grid; grid-template-columns: 300px 1fr; min-height: calc(100vh - 60px); }
nav { border-right: 1px solid var(--linha); background: var(--painel); overflow-y: auto; max-height: calc(100vh - 60px);
  position: sticky; top: 60px; }
nav .item { padding: 9px 14px; border-bottom: 1px solid var(--linha); cursor: pointer; }
nav .item:hover { background: var(--chip); }
nav .item.ativo { background: var(--sel); box-shadow: inset 3px 0 0 var(--destaque); }
nav .item .chave { font-weight: 600; font-family: ui-monospace, Consolas, monospace; }
nav .item .meta { color: var(--suave); font-size: 12px; display: flex; gap: 6px; flex-wrap: wrap; align-items: center; }
.ok-auto { color: var(--igual); font-weight: 700; }
section.detalhe { padding: 16px 20px 60px; min-width: 0; }
.cab h2 { margin: 0 0 4px; font-size: 20px; font-family: ui-monospace, Consolas, monospace; }
.cab .meta { color: var(--suave); display: flex; gap: 14px; flex-wrap: wrap; }
.cab a { color: var(--destaque); }
.caixa { background: var(--painel); border: 1px solid var(--linha); border-radius: 8px; padding: 10px 14px; margin: 12px 0; }
.caixa h3 { margin: 0 0 6px; font-size: 13px; color: var(--suave); text-transform: uppercase; letter-spacing: .03em; }
.obs { white-space: pre-wrap; }
.tag { display: inline-block; font-size: 11px; padding: 1px 7px; border-radius: 10px; background: var(--chip);
  color: var(--suave); white-space: nowrap; }
.s-igual { color: var(--igual); } .s-diverge { color: var(--diverge); } .s-so_sei { color: var(--so-sei); }
.s-so_gaijul { color: var(--so-gaijul); } .s-marcador { color: var(--marcador); } .s-extra { color: var(--extra); }
.badge { font-size: 11px; font-weight: 600; padding: 2px 8px; border-radius: 10px; border: 1px solid currentColor; white-space: nowrap; }
table { width: 100%; border-collapse: collapse; background: var(--painel); border: 1px solid var(--linha); border-radius: 8px; overflow: hidden; }
th, td { text-align: left; vertical-align: top; padding: 8px 10px; border-bottom: 1px solid var(--linha); }
th { font-size: 12px; color: var(--suave); font-weight: 600; background: var(--chip); }
td.campo { width: 170px; font-weight: 600; }
td.valor { width: 170px; word-break: break-word; }
td.valor.vazio { color: var(--suave); }
tr.diverge td.valor { background: color-mix(in srgb, var(--diverge) 8%, transparent); }
.ev { margin-bottom: 6px; }
.ev .trecho { font-style: italic; }
.ev .fonte { color: var(--suave); font-size: 12px; }
.ev a { color: var(--destaque); }
.aval { width: 220px; }
.aval .botoes { display: flex; gap: 4px; flex-wrap: wrap; }
.aval button { font-size: 12px; padding: 3px 8px; }
.aval button.on-sei { background: var(--igual); border-color: var(--igual); color: #fff; }
.aval button.on-gaijul { background: var(--so-gaijul); border-color: var(--so-gaijul); color: #fff; }
.aval button.on-nenhum { background: var(--diverge); border-color: var(--diverge); color: #fff; }
.aval button.on-nao_sei { background: var(--marcador); border-color: var(--marcador); color: #fff; }
.aval textarea { width: 100%; margin-top: 5px; min-height: 30px; resize: vertical; background: var(--fundo);
  border: 1px solid var(--linha); border-radius: 6px; padding: 4px 6px; font-size: 12px; }
h4 { margin: 18px 0 8px; font-size: 14px; }
.vazio-msg { color: var(--suave); padding: 10px 0; }
.legenda { display: flex; gap: 10px; flex-wrap: wrap; font-size: 12px; }
@media (max-width: 860px) {
  main { grid-template-columns: 1fr; }
  nav { position: static; max-height: 260px; border-right: 0; border-bottom: 1px solid var(--linha); }
  td.campo, td.valor, .aval { width: auto; }
  table, tbody, tr, td { display: block; }
  thead { display: none; }
  tr { border-bottom: 2px solid var(--linha); }
  td { border: 0; padding: 4px 10px; }
}
</style>
</head>
<body>
<header>
  <div>
    <h1>Conferência do gabarito — SEI × GAIJUL</h1>
    <div class="sub" id="sub"></div>
  </div>
  <div class="barra">
    <label>Mostrar
      <select id="filtro">
        <option value="prioritarios">com divergência ou campo novo</option>
        <option value="todos">todos os autos</option>
        <option value="pendentes">só os não conferidos</option>
        <option value="sem_gabarito">sem gabarito (restritos)</option>
      </select>
    </label>
    <label><input type="checkbox" id="iguais"> campos iguais</label>
    <div class="progresso"><span id="prog"></span><div class="trilho"><div class="feito" id="progbar"></div></div></div>
    <button class="primario" id="exportar">Exportar respostas (CSV)</button>
  </div>
</header>
<main>
  <nav id="lista"></nav>
  <section class="detalhe" id="detalhe"></section>
</main>
<script id="dados" type="application/json">__DADOS__</script>
<script>
"use strict";
const D = JSON.parse(document.getElementById("dados").textContent);
const CHAVE_LOCAL = "omnius-conferencia-v1";
const CONFERIR = new Set(["diverge", "so_sei", "so_gaijul", "marcador", "extra"]);
const NOMES = { igual: "igual", diverge: "diverge", so_sei: "só no SEI", so_gaijul: "só no GAIJUL",
  marcador: "marcador no GAIJUL", vazio: "vazio", extra: "campo novo" };
const OPCOES = [["sei", "SEI certo"], ["gaijul", "GAIJUL certo"], ["nenhum", "os dois errados"], ["nao_sei", "não sei"]];

let respostas = {};
try { respostas = JSON.parse(localStorage.getItem(CHAVE_LOCAL) || "{}"); } catch (e) { respostas = {}; }
function salvar() { try { localStorage.setItem(CHAVE_LOCAL, JSON.stringify(respostas)); } catch (e) {} }

function h(tag, attrs, ...filhos) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v == null || v === false) continue;
    if (k === "class") el.className = v;
    else if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else el.setAttribute(k, v);
  }
  for (const f of filhos.flat()) if (f != null && f !== false) el.append(f instanceof Node ? f : String(f));
  return el;
}

const MOEDA = new Intl.NumberFormat("pt-BR", { style: "currency", currency: "BRL" });
function formatar(campo, v) {
  if (v === null || v === undefined || v === "") return null;
  if (typeof v === "boolean") return v ? "Sim" : "Não";
  if (typeof v === "number" && (campo.includes("valor") || campo.includes("multa_julg"))) return MOEDA.format(v);
  if (typeof v === "string" && /^\d{4}-\d{2}-\d{2}$/.test(v)) return v.split("-").reverse().join("/");
  return String(v);
}

function linhasConferir(auto) { return auto.linhas.filter(l => CONFERIR.has(l.situacao)); }
function conferidas(auto) { return linhasConferir(auto).filter(l => (respostas[auto.chave_ai + "|" + l.campo] || {}).av).length; }

let atual = null;

function autosVisiveis() {
  const f = document.getElementById("filtro").value;
  return D.autos.filter(a => {
    if (f === "sem_gabarito") return a.sem_gabarito;
    if (a.sem_gabarito) return f === "todos";
    if (f === "prioritarios") return linhasConferir(a).length > 0;
    if (f === "pendentes") return conferidas(a) < linhasConferir(a).length;
    return true;
  });
}

function desenharLista() {
  const lista = document.getElementById("lista");
  lista.replaceChildren();
  const visiveis = autosVisiveis();
  if (!visiveis.length) lista.append(h("div", { class: "vazio-msg", style: "padding:14px" }, "Nenhum auto neste filtro."));
  for (const a of visiveis) {
    const total = linhasConferir(a).length, feitas = conferidas(a);
    const cont = {};
    for (const l of a.linhas) cont[l.situacao] = (cont[l.situacao] || 0) + 1;
    lista.append(h("div", { class: "item" + (atual === a.chave_ai ? " ativo" : ""), onclick: () => abrir(a.chave_ai) },
      h("div", { class: "chave" }, a.chave_ai, " ", total && feitas === total ? h("span", { class: "ok-auto" }, "✓") : null),
      h("div", { class: "meta" },
        h("span", {}, a.estrato.replaceAll("_", " ")),
        a.sem_gabarito ? h("span", { class: "tag" }, "restrito") : null,
        cont.diverge ? h("span", { class: "s-diverge" }, cont.diverge + " diverge") : null,
        cont.so_sei ? h("span", { class: "s-so_sei" }, cont.so_sei + " só SEI") : null,
        cont.extra ? h("span", { class: "s-extra" }, cont.extra + " novo") : null,
        total ? h("span", {}, feitas + "/" + total) : null)));
  }
}

function avaliacao(auto, l) {
  const k = auto.chave_ai + "|" + l.campo;
  const r = respostas[k] || {};
  const botoes = OPCOES.filter(([v]) => l.situacao !== "extra" || v === "sei" || v === "nao_sei" || v === "nenhum")
    .map(([v, rot]) => h("button", { class: r.av === v ? "on-" + v : "", title: rot,
      onclick: () => { respostas[k] = { ...(respostas[k] || {}), av: r.av === v ? null : v, em: new Date().toISOString() };
        salvar(); desenharDetalhe(); desenharLista(); atualizarProgresso(); } }, rot));
  const nota = h("textarea", { placeholder: "comentário / valor correto" });
  nota.value = r.nota || "";
  nota.addEventListener("change", () => { respostas[k] = { ...(respostas[k] || {}), nota: nota.value, em: new Date().toISOString() }; salvar(); });
  return h("td", { class: "aval" }, h("div", { class: "botoes" }, botoes), nota);
}

function evidencias(l) {
  if (!l.evidencias.length) return h("span", { class: "vazio-msg" }, "—");
  return l.evidencias.map(e => h("div", { class: "ev" },
    h("div", { class: "trecho" }, "“" + e.trecho + "”"),
    h("div", { class: "fonte" },
      e.link ? h("a", { href: e.link, target: "_blank" }, "SEI " + (e.sei || "?")) : "SEI " + (e.sei || "?"),
      e.titulo ? " · " + e.titulo : "", e.pagina ? " · p. " + e.pagina : "", " · confiança " + e.confianca)));
}

function desenharDetalhe() {
  const alvo = document.getElementById("detalhe");
  alvo.replaceChildren();
  const a = D.autos.find(x => x.chave_ai === atual);
  if (!a) { alvo.append(h("p", { class: "vazio-msg" }, "Escolha um auto na lista.")); return; }
  const mostrarIguais = document.getElementById("iguais").checked;
  alvo.append(h("div", { class: "cab" },
    h("h2", {}, a.chave_ai),
    h("div", { class: "meta" },
      h("span", {}, "Processo " + a.processo),
      h("span", {}, "Estrato: " + a.estrato.replaceAll("_", " ")),
      h("a", { href: a.pasta, target: "_blank" }, "abrir pasta dos documentos"))));
  if (a.divergencias && a.divergencias.length)
    alvo.append(h("div", { class: "caixa" }, h("h3", {}, "Divergências"), a.divergencias.join(" · ")));
  if (a.observacoes)
    alvo.append(h("div", { class: "caixa" }, h("h3", {}, "Observações do gabarito"), h("div", { class: "obs" }, a.observacoes)));
  if (a.sem_gabarito) return;

  const legenda = h("div", { class: "legenda" }, Object.entries(NOMES).filter(([k]) => k !== "vazio")
    .map(([k, v]) => h("span", { class: "badge s-" + k }, v)));
  alvo.append(legenda);
  const porCampo = Object.fromEntries(a.linhas.map(l => [l.campo, l]));
  for (const [titulo, campos] of D.grupos) {
    const linhas = campos.map(c => porCampo[c]).filter(l => l && l.situacao !== "vazio" && (mostrarIguais || l.situacao !== "igual"));
    if (!linhas.length) continue;
    alvo.append(h("h4", {}, titulo));
    alvo.append(h("table", {},
      h("thead", {}, h("tr", {}, h("th", {}, "Campo"), h("th", {}, "SEI (gabarito)"), h("th", {}, "GAIJUL"),
        h("th", {}, "Situação"), h("th", {}, "Evidência"), h("th", {}, "Sua avaliação"))),
      h("tbody", {}, linhas.map(l => {
        const s = formatar(l.campo, l.sei), g = formatar(l.campo, l.gaijul);
        return h("tr", { class: l.situacao },
          h("td", { class: "campo" }, D.rotulos[l.campo] || l.campo),
          h("td", { class: "valor" + (s ? "" : " vazio") }, s || "—"),
          h("td", { class: "valor" + (g ? "" : " vazio") }, g || "—"),
          h("td", {}, h("span", { class: "badge s-" + l.situacao }, NOMES[l.situacao])),
          h("td", {}, evidencias(l)),
          CONFERIR.has(l.situacao) ? avaliacao(a, l) : h("td", {}, ""));
      }))));
  }
  const kGeral = a.chave_ai + "|_auto";
  const geral = h("textarea", { placeholder: "observação geral sobre este auto", style: "width:100%;min-height:60px" });
  geral.value = (respostas[kGeral] || {}).nota || "";
  geral.addEventListener("change", () => { respostas[kGeral] = { nota: geral.value, em: new Date().toISOString() }; salvar(); });
  alvo.append(h("div", { class: "caixa" }, h("h3", {}, "Observação geral"), geral));
}

function abrir(chave) { atual = chave; desenharLista(); desenharDetalhe(); window.scrollTo(0, 0); }

function atualizarProgresso() {
  let total = 0, feitas = 0;
  for (const a of D.autos) { total += linhasConferir(a).length; feitas += conferidas(a); }
  document.getElementById("prog").textContent = feitas + " de " + total + " campos conferidos";
  document.getElementById("progbar").style.width = (total ? 100 * feitas / total : 0) + "%";
}

function csv(v) { const s = v == null ? "" : String(v); return /[;"\n]/.test(s) ? '"' + s.replaceAll('"', '""') + '"' : s; }
document.getElementById("exportar").addEventListener("click", () => {
  const cab = ["chave_ai", "processo", "campo", "sei", "gaijul", "situacao", "avaliacao", "comentario", "em"];
  const linhas = [cab.join(";")];
  for (const a of D.autos) {
    for (const l of a.linhas) {
      const r = respostas[a.chave_ai + "|" + l.campo];
      if (!r || (!r.av && !r.nota)) continue;
      linhas.push([a.chave_ai, a.processo, l.campo, l.sei, l.gaijul, l.situacao, r.av || "", r.nota || "", r.em || ""].map(csv).join(";"));
    }
    const g = respostas[a.chave_ai + "|_auto"];
    if (g && g.nota) linhas.push([a.chave_ai, a.processo, "_auto", "", "", "", "", g.nota, g.em || ""].map(csv).join(";"));
  }
  const blob = new Blob(["﻿" + linhas.join("\n")], { type: "text/csv;charset=utf-8" });
  const link = h("a", { href: URL.createObjectURL(blob), download: "conferencia-respostas.csv" });
  document.body.append(link); link.click(); link.remove();
});

document.getElementById("filtro").addEventListener("change", () => { desenharLista(); });
document.getElementById("iguais").addEventListener("change", desenharDetalhe);
document.getElementById("sub").textContent = D.autos.length + " autos da amostra · gerado em " + D.gerado_em +
  " · respostas ficam salvas neste navegador; exporte o CSV ao terminar";
atualizarProgresso();
desenharLista();
const primeiro = autosVisiveis()[0];
if (primeiro) abrir(primeiro.chave_ai); else desenharDetalhe();
</script>
</body>
</html>
"""
