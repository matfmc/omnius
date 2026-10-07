"""Página HTML com o dataset coletado: uma linha por auto, as colunas do GAIJUL.

Junta, para cada auto, o que cada fonte achou (gabarito e leitura pelo Claude
Code, que são leituras cuidadosas, e a regex) e dá a cada célula um nível de
confiança, mostrado com cor e ícone. Ao passar o mouse, a célula mostra de onde
veio o valor (documento SEI e trecho) e o que as outras fontes acharam.

Níveis:
    alta      duas fontes concordam, ou uma fonte com evidência de confiança alta
              (leitura ou formulário lido pelo rótulo)
    media     uma fonte só, com evidência de confiança média (palavra-chave,
              cabeçalho, data por extenso)
    baixa     evidência de confiança baixa, ou campo deduzido de outro (origem pelo
              formato do número, sanção pelo termo, seção pelo artigo)
    conflito  as fontes discordam, ou o número do auto não é o da chave

Os valores ficam como coletados (literais); a comparação entre fontes usa uma
forma padronizada só para decidir se concordam.
"""
from __future__ import annotations

import json
import re
import unicodedata
from pathlib import Path

from .comparar import TEXTO_LIVRE
from .comparar import normalizar as normalizar_campo
from .conferencia import ROTULOS
from .esquema import COLUNAS_AUTO, COLUNAS_JULGAMENTO
from .pistas import canonizar_uc

FONTES = ("gabarito", "claude", "regex")  # ordem de preferência do valor exibido
NOME_FONTE = {"gabarito": "gabarito", "claude": "leitura Claude", "regex": "regex"}
CAMPOS_JULGAMENTO = [c for c in COLUNAS_JULGAMENTO if c != "processo_decisao"]
TRECHO_MAX = 240


def colunas() -> list[dict]:
    cols = [{"id": f"auto.{c}", "grupo": "Auto de infração", "rotulo": ROTULOS.get(c, c), "campo": c}
            for c in COLUNAS_AUTO]
    cols.append({"id": "termos", "grupo": "Termos", "rotulo": "Termos", "campo": "termos"})
    for inst in (1, 2):
        cols += [{"id": f"j{inst}.{c}", "grupo": f"Julgamento {inst}ª instância",
                  "rotulo": ROTULOS.get(c, c), "campo": c} for c in CAMPOS_JULGAMENTO]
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


def comparavel(campo: str, valor):
    """Forma padronizada só para comparar fontes (não é o valor gravado)."""
    if valor is None or valor == "" or valor == []:
        return None
    if campo == "unidade_julgamento":
        return _unidade_padrao(str(valor))
    if campo == "nome_uc":
        return normalizar_campo(campo, canonizar_uc(str(valor)) or str(valor))
    if campo == "termos":
        return tuple(sorted(f"{t['tipo_termo']} {normalizar_campo('codigo', t['codigo'])}" for t in valor))
    return normalizar_campo(campo, valor)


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
    """{coluna: (valor, [caminhos de evidência])} de um registro."""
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
    presentes = {f: a for f, a in achados.items() if a[0] not in (None, "", [])}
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
        nivel = "baixa" if _deduzido(ev) else conf
        if len(presentes) > 1:
            nota = "Texto diferente entre as fontes; vale o da leitura."
    if col["id"] == "auto.numero_ai":
        numero = _ident(str(valor))
        if not _ident(re.sub(r"-X\d+$", "", chave_ai)).startswith(numero):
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
    return [_exibir(campo, valor), nivel, nota, detalhes]


def montar(pastas: dict[str, Path], arquivo_registro) -> dict:
    """pastas: {fonte: pasta com um JSON por auto}."""
    registros: dict[str, dict[str, dict]] = {}
    for fonte, pasta in pastas.items():
        for f in pasta.glob("*.json"):
            try:
                reg = json.loads(f.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, UnicodeDecodeError):
                continue
            if isinstance(reg, dict) and "chave_ai" in reg and "auto" in reg:
                registros.setdefault(reg["chave_ai"], {})[fonte] = reg
    cols = colunas()
    linhas = []
    for chave in sorted(registros):
        regs = registros[chave]
        valores = {f: _valores(r) for f, r in regs.items()}
        evs = {f: _evidencias(r) for f, r in regs.items()}
        celulas = {}
        for i, col in enumerate(cols):
            achados = {}
            for f in regs:
                v, caminhos = valores[f].get(col["id"], (None, []))
                ev = next((evs[f][c] for c in caminhos if c in evs[f]), None)
                achados[f] = (v, ev)
            c = celula(col, achados, chave)
            if c:
                celulas[i] = c
        qualquer = next(iter(regs.values()))
        obs = [f"{NOME_FONTE[f]}: {r['observacoes']}" for f, r in regs.items() if r.get("observacoes")]
        linhas.append({"chave": chave, "processo": qualquer.get("processo_pesquisado", ""),
                       "fontes": [f for f in FONTES if f in regs], "obs": obs, "c": celulas})
    return {"colunas": cols, "linhas": linhas}


def gerar_html(dados: dict, gerado_em: str) -> str:
    corpo = json.dumps(dados, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    return _HTML.replace("__GERADO__", gerado_em).replace("__DADOS__", corpo)


_HTML = r"""<!doctype html>
<html lang="pt-BR">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Omnius: autos coletados</title>
<style>
:root{
  --bg:#f7f7f5;--painel:#fff;--texto:#1d1d1b;--suave:#6b6b66;--borda:#e2e1dc;--cab:#efeee9;
  --alta:#e3f4e6;--alta-i:#1f8a3b;--media:#fdf5d8;--media-i:#a67c00;--baixa:#fde9d9;--baixa-i:#c25a0a;
  --conflito:#fbe0e0;--conflito-i:#c62828;--dica:#232320;--dica-t:#f4f4f0;--realce:#2f6fd6;
}
@media (prefers-color-scheme: dark){:root:not([data-theme="light"]){
  --bg:#161615;--painel:#1e1e1c;--texto:#e9e8e3;--suave:#9b9a93;--borda:#33322e;--cab:#262623;
  --alta:#173322;--alta-i:#5fd17f;--media:#3a3216;--media-i:#e8c34a;--baixa:#3d2614;--baixa-i:#f29a52;
  --conflito:#3f1b1b;--conflito-i:#ff7b7b;--dica:#f1f0ea;--dica-t:#1d1d1b;--realce:#7aa7ff;}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--texto);font:13px/1.4 system-ui,-apple-system,"Segoe UI",sans-serif}
header{padding:12px 16px;display:flex;flex-wrap:wrap;gap:10px 18px;align-items:center;border-bottom:1px solid var(--borda);background:var(--painel)}
h1{font-size:16px;margin:0}
.sub{color:var(--suave);font-size:12px}
.ctl{display:flex;flex-wrap:wrap;gap:8px;align-items:center}
input[type=search],select{font:inherit;padding:5px 8px;border:1px solid var(--borda);border-radius:6px;background:var(--bg);color:var(--texto)}
input[type=search]{width:240px}
button{font:inherit;padding:5px 10px;border:1px solid var(--borda);border-radius:6px;background:var(--bg);color:var(--texto);cursor:pointer}
button:disabled{opacity:.4;cursor:default}
.legenda{display:flex;flex-wrap:wrap;gap:6px 12px;font-size:12px}
.legenda span{display:inline-flex;gap:4px;align-items:center;padding:2px 8px;border-radius:10px}
.grupos label{font-size:12px;margin-right:8px;white-space:nowrap}
#caixa{overflow:auto;height:calc(100vh - 118px)}
table{border-collapse:separate;border-spacing:0;font-size:12px}
th,td{border-right:1px solid var(--borda);border-bottom:1px solid var(--borda);padding:4px 7px;text-align:left;vertical-align:top}
thead th{position:sticky;background:var(--cab);z-index:2;white-space:nowrap}
thead tr:first-child th{top:0;font-size:11px;color:var(--suave);text-transform:uppercase;letter-spacing:.03em}
thead tr:nth-child(2) th{top:24px}
th.fixa,td.fixa{position:sticky;left:0;z-index:3;background:var(--painel);min-width:120px}
thead th.fixa{z-index:4;background:var(--cab)}
td{background:var(--painel);max-width:260px;min-width:98px}
td .v{display:block;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;max-width:240px}
td.n-alta{background:var(--alta)} td.n-media{background:var(--media)}
td.n-baixa{background:var(--baixa)} td.n-conflito{background:var(--conflito)}
td .i{float:right;margin-left:6px;font-size:11px;font-weight:700}
.n-alta .i,.i-alta{color:var(--alta-i)} .n-media .i,.i-media{color:var(--media-i)}
.n-baixa .i,.i-baixa{color:var(--baixa-i)} .n-conflito .i,.i-conflito{color:var(--conflito-i)}
td.cel{cursor:help}
.chave{font-weight:600}
.fontes{display:block;font-size:10px;color:var(--suave)}
#dica{position:fixed;z-index:10;max-width:460px;background:var(--dica);color:var(--dica-t);border-radius:8px;padding:10px 12px;font-size:12px;box-shadow:0 6px 24px rgba(0,0,0,.25);display:none;pointer-events:none}
#dica.fixa{pointer-events:auto}
#dica h4{margin:0 0 6px;font-size:12px}
#dica .f{margin-top:7px;padding-top:7px;border-top:1px solid rgba(127,127,127,.35)}
#dica .t{opacity:.85;font-style:italic;margin-top:3px;word-break:break-word}
#dica .meta{opacity:.75;font-size:11px}
#dica .nota{margin-top:4px;font-weight:600}
footer{padding:6px 16px;font-size:12px;color:var(--suave);display:flex;gap:10px;align-items:center;flex-wrap:wrap}
</style>
</head>
<body>
<header>
  <div><h1>Omnius: autos coletados</h1><div class="sub">Gerado em __GERADO__ · uma linha por auto, colunas do GAIJUL · valores como estão no SEI</div></div>
  <div class="ctl">
    <input type="search" id="busca" placeholder="Buscar chave, processo, autuado…">
    <select id="fonte">
      <option value="">Todas as fontes</option>
      <option value="leitura">Com leitura (Claude ou gabarito)</option>
      <option value="regex">Só regex</option>
    </select>
    <select id="filtro">
      <option value="">Todos os autos</option>
      <option value="conflito">Com conflito</option>
      <option value="j1">Com julgamento de 1ª</option>
      <option value="j2">Com julgamento de 2ª</option>
      <option value="semj">Sem julgamento achado</option>
    </select>
  </div>
  <div class="legenda">
    <span style="background:var(--alta)"><b class="i-alta">✔</b> alta</span>
    <span style="background:var(--media)"><b class="i-media">●</b> média</span>
    <span style="background:var(--baixa)"><b class="i-baixa">▲</b> baixa / deduzido</span>
    <span style="background:var(--conflito)"><b class="i-conflito">✖</b> conflito</span>
    <span>vazio: não achado</span>
  </div>
  <div class="grupos" id="grupos"></div>
</header>
<div id="caixa"><table id="tabela"><thead></thead><tbody></tbody></table></div>
<footer>
  <button id="ant">◀</button><span id="pag"></span><button id="prox">▶</button>
  <span id="resumo"></span>
  <span>· passe o mouse numa célula para ver a origem; clique para fixar a janela (Esc fecha)</span>
</footer>
<div id="dica"></div>
<script id="dados" type="application/json">__DADOS__</script>
<script>
const D = JSON.parse(document.getElementById('dados').textContent);
const ICONE = {alta:'✔', media:'●', baixa:'▲', conflito:'✖'};
const NOME_NIVEL = {alta:'confiança alta', media:'confiança média', baixa:'confiança baixa', conflito:'conflito'};
const POR_PAGINA = 100;
const grupos = [...new Set(D.colunas.map(c => c.grupo))];
let visiveis = new Set(grupos);
try { const g = JSON.parse(localStorage.getItem('omnius-vis-grupos')); if (g) visiveis = new Set(g.filter(x => grupos.includes(x))); } catch (e) {}
let pagina = 0, filtradas = D.linhas, fixada = false;
const esc = s => String(s ?? '').replace(/[&<>"]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const idx = id => D.colunas.findIndex(c => c.id === id);
const iAutuado = idx('auto.autuado'), iJ1 = idx('j1.resultado'), iJ2 = idx('j2.resultado');
D.linhas.forEach(l => {
  l.busca = (l.chave + ' ' + l.processo + ' ' + ((l.c[iAutuado] || [''])[0])).toLowerCase();
  l.conflito = Object.values(l.c).some(c => c[1] === 'conflito');
});

function montarGrupos() {
  document.getElementById('grupos').innerHTML = grupos.map(g =>
    `<label><input type="checkbox" data-g="${esc(g)}" ${visiveis.has(g) ? 'checked' : ''}> ${esc(g)}</label>`).join('');
  document.querySelectorAll('#grupos input').forEach(ch => ch.onchange = () => {
    ch.checked ? visiveis.add(ch.dataset.g) : visiveis.delete(ch.dataset.g);
    try { localStorage.setItem('omnius-vis-grupos', JSON.stringify([...visiveis])); } catch (e) {}
    desenhar();
  });
}

function filtrar() {
  const q = document.getElementById('busca').value.trim().toLowerCase();
  const fonte = document.getElementById('fonte').value, f = document.getElementById('filtro').value;
  filtradas = D.linhas.filter(l => {
    if (q && !l.busca.includes(q)) return false;
    const leitura = l.fontes.includes('claude') || l.fontes.includes('gabarito');
    if (fonte === 'leitura' && !leitura) return false;
    if (fonte === 'regex' && leitura) return false;
    if (f === 'conflito' && !l.conflito) return false;
    if (f === 'j1' && !l.c[iJ1]) return false;
    if (f === 'j2' && !l.c[iJ2]) return false;
    if (f === 'semj' && (l.c[iJ1] || l.c[iJ2])) return false;
    return true;
  });
  pagina = 0;
  desenhar();
}

function desenhar() {
  const cols = D.colunas.map((c, i) => [c, i]).filter(([c]) => visiveis.has(c.grupo));
  const porGrupo = [];
  cols.forEach(([c]) => { const u = porGrupo[porGrupo.length - 1]; u && u[0] === c.grupo ? u[1]++ : porGrupo.push([c.grupo, 1]); });
  document.querySelector('#tabela thead').innerHTML =
    `<tr><th class="fixa"></th>${porGrupo.map(([g, n]) => `<th colspan="${n}">${esc(g)}</th>`).join('')}</tr>` +
    `<tr><th class="fixa">Auto</th>${cols.map(([c]) => `<th title="${esc(c.campo)}">${esc(c.rotulo)}</th>`).join('')}</tr>`;
  const ini = pagina * POR_PAGINA, linhas = filtradas.slice(ini, ini + POR_PAGINA);
  document.querySelector('#tabela tbody').innerHTML = linhas.map((l, k) => {
    const tds = cols.map(([c, i]) => {
      const v = l.c[i];
      if (!v) return '<td></td>';
      return `<td class="cel n-${v[1]}" data-l="${ini + k}" data-i="${i}"><span class="i">${ICONE[v[1]]}</span><span class="v">${esc(v[0])}</span></td>`;
    }).join('');
    return `<tr><td class="fixa cel" data-l="${ini + k}" data-i="-1"><span class="chave">${esc(l.chave)}</span><span class="fontes">${esc(l.fontes.join(' · '))}</span></td>${tds}</tr>`;
  }).join('');
  const total = Math.max(1, Math.ceil(filtradas.length / POR_PAGINA));
  document.getElementById('pag').textContent = `página ${pagina + 1} de ${total}`;
  document.getElementById('ant').disabled = pagina === 0;
  document.getElementById('prox').disabled = pagina >= total - 1;
  document.getElementById('resumo').textContent =
    `${filtradas.length.toLocaleString('pt-BR')} de ${D.linhas.length.toLocaleString('pt-BR')} autos`;
}

function conteudoDica(td) {
  const linha = filtradas[+td.dataset.l];
  const i = +td.dataset.i;
  if (i < 0) {
    return `<h4>${esc(linha.chave)}</h4><div class="meta">Processo ${esc(linha.processo)} · fontes: ${esc(linha.fontes.join(', '))}</div>` +
      (linha.obs.length ? linha.obs.map(o => `<div class="f">${esc(o)}</div>`).join('') : '<div class="f">Sem observações da leitura.</div>');
  }
  const c = D.colunas[i], v = linha.c[i];
  let h = `<h4>${esc(c.grupo)} · ${esc(c.rotulo)} <span class="meta">(${esc(c.campo)})</span></h4>` +
    `<div><b class="i-${v[1]}">${ICONE[v[1]]}</b> ${NOME_NIVEL[v[1]]}</div>`;
  if (v[2]) h += `<div class="nota">${esc(v[2])}</div>`;
  for (const [fonte, valor, sei, titulo, trecho, conf, ded] of v[3]) {
    h += `<div class="f"><b>${esc(fonte)}</b>: ${esc(valor)}` +
      `<div class="meta">${sei ? 'SEI ' + esc(sei) + ' · ' : ''}${esc(titulo)}${conf ? ' · evidência ' + esc(conf) : ''}${ded ? ' · deduzido de outro campo' : ''}</div>` +
      (trecho ? `<div class="t">“${esc(trecho)}”</div>` : '') + `</div>`;
  }
  return h;
}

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
  const td = ev.target.closest('td.cel'); if (!td) return;
  dica.innerHTML = conteudoDica(td); dica.style.display = 'block'; posicionar(ev);
  fixada = true; dica.classList.add('fixa'); ev.stopPropagation();
});
function soltar() { fixada = false; dica.classList.remove('fixa'); dica.style.display = 'none'; }
document.addEventListener('click', ev => { if (fixada && !dica.contains(ev.target)) soltar(); });
document.addEventListener('keydown', ev => { if (ev.key === 'Escape') soltar(); });

let espera;
document.getElementById('busca').oninput = () => { clearTimeout(espera); espera = setTimeout(filtrar, 200); };
document.getElementById('fonte').onchange = filtrar;
document.getElementById('filtro').onchange = filtrar;
document.getElementById('ant').onclick = () => { pagina--; desenhar(); document.getElementById('caixa').scrollTop = 0; };
document.getElementById('prox').onclick = () => { pagina++; desenhar(); document.getElementById('caixa').scrollTop = 0; };
montarGrupos();
filtrar();
</script>
</body>
</html>
"""
