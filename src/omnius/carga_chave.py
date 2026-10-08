"""Carga das correções da chave do auto no GAIJUL (lote 1 da rodada 2).

Transforma as correções aceitas (chave.correcao) numa migração SQL do GAIJUL, no
padrão de lá (db/NN_*.sql: transação única, auditoria com origem MIGRACAO,
flags reconciliadas no fim). As operações vão numa tabela temporária, uma linha
por operação, para a migração ser conferível e idempotente: cada UPDATE confere
que o auto ainda está como estava na foto (chave e não removido).

O que cada ação faz no GAIJUL:

    anotar      acrescenta o número impresso no SEI à observação do auto
    numero      troca número (e série/origem, se for o caso): erro de digitação
    serie       troca só a série
    rechavear   termo sem auto: vira o registro interno INT-SEM-AI-<hash>, com o termo
    desativar   duplicata, termo ou notificação cadastrados como auto: os termos,
                sanções, conciliações e os julgamentos de instância que o destino não
                tem passam para o destino; o processo também, se o destino não tiver;
                depois, remoção lógica com o motivo e o documento SEI
    termo       acrescenta um termo a um auto (ON CONFLICT: não duplica)

Correção de processo errado não entra: vai para a lista de pendências.
"""
from __future__ import annotations

import csv
import re
from collections import defaultdict
from pathlib import Path


COLUNAS = ["ordem", "acao", "auto_id", "chave_atual", "numero_novo", "muda_serie", "serie_nova", "origem_nova",
           "destino_auto_id", "termo_tipo", "termo_codigo", "termo_data", "observacao_nova", "motivo"]


def _q(v) -> str:
    if v is None:
        return "NULL"
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, int):
        return str(v)
    return "'" + str(v).replace("'", "''") + "'"


_TIPOS = [("apreens", "APREENSAO"), ("embarg", "EMBARGO"), ("demol", "DEMOLICAO"), ("destrui", "DESTRUICAO"),
          ("inutiliz", "DESTRUICAO"), ("destina", "DESTRUICAO"), ("guarda", "GUARDA"), ("deposit", "GUARDA"),
          ("fiscaliz", "FISCALIZACAO"), ("multa", "MULTA")]


def tipo_termo(texto) -> str | None:
    """Tipo do termo no vocabulário do GAIJUL (ck_tipo_termo), a partir do texto do leitor."""
    import unicodedata
    t = "".join(c for c in unicodedata.normalize("NFKD", str(texto or "")) if not unicodedata.combining(c)).lower()
    return next((v for k, v in _TIPOS if k in t), None)


def _motivo(c: dict) -> str:
    ev = c.get("evidencia") or {}
    sei = f" (SEI {ev['sei']})" if ev.get("sei") else ""
    texto = re.sub(r"\s+", " ", c.get("motivo") or "").strip()
    return (f"Omnius, lote 1 da chave{sei}: {texto}")[:900]


def planejar(correcoes: list[dict], autos: dict[str, dict], chaves_existentes: set[str]) -> tuple[list[dict], list[dict]]:
    """Operações para a migração e as correções que não puderam virar operação (com o motivo).

    chaves_existentes: chave_ai_norm de todos os autos do GAIJUL, removidos inclusive
    (a UNIQUE vale para eles também)."""
    ops, recusadas = [], []
    usadas = set(chaves_existentes)
    rechave = defaultdict(list)
    for c in correcoes:
        if c["acao"] == "rechavear":
            rechave[c["destino"]].append(c)

    def op(**k):
        ops.append({**{x: None for x in COLUNAS}, "ordem": len(ops) + 1, **k})

    for c in correcoes:
        a = autos.get(c["chave_ai"])
        if a is None:
            recusadas.append({**c, "recusa": "auto não está entre os ativos do GAIJUL"})
            continue
        m, acao = c["mudancas"], c["acao"]
        base = {"auto_id": a["auto_id"], "chave_atual": a["chave_ai"], "motivo": _motivo(c)}
        if acao == "anotar":
            op(acao="anotar", observacao_nova=m["auto.observacao"][1], **base)
        elif acao in ("numero", "alterar"):
            numero = m.get("auto.numero_ai", [None, a["numero_ai"]])[1]
            serie = m["auto.serie"][1] if "auto.serie" in m else a["serie"]
            nova = re.sub(r"[^0-9A-Z]", "", f"{numero}{serie or ''}".upper())
            if nova in usadas:
                recusadas.append({**c, "recusa": f"a chave nova {numero}{'-' + serie if serie else ''} já existe no GAIJUL"
                                                 " (talvez seja duplicata, não troca de número)"})
                continue
            usadas.discard(re.sub(r"[^0-9A-Z]", "", a["chave_ai"].upper()))
            usadas.add(nova)
            op(acao="numero" if "auto.numero_ai" in m else "serie", numero_novo=numero,
               muda_serie="auto.serie" in m, serie_nova=serie,
               origem_nova=m["auto.origem"][1] if "auto.origem" in m else None, **base)
        elif acao == "rechavear":
            grupo = rechave[c["destino"]]
            if c is not grupo[0]:
                continue  # os demais do mesmo processo entram como desativar logo abaixo
            nova = re.sub(r"[^0-9A-Z]", "", c["destino"].upper())
            if nova in usadas:
                recusadas.append({**c, "recusa": f"o registro interno {c['destino']} já existe"})
                continue
            usadas.add(nova)
            obs = (a.get("observacao") or "")
            termos = [t for g in grupo for t in g["mudancas"]["termos"][1]]
            codigos = ", ".join(f"{(t.get('tipo_termo') or '?').lower()} {t.get('codigo')}" for t in termos)
            nota = (f"Registro interno: termos sem auto de infração no processo SEI {a['processo']} ({codigos}). "
                    f"Não é número oficial de auto. Códigos originais: {' / '.join(g['chave_ai'] for g in grupo)}. "
                    "Fonte: Omnius (tratamento da chave).")
            op(acao="rechavear", numero_novo=c["destino"], muda_serie=True, serie_nova=None,
               observacao_nova=(obs + "\n" if obs else "") + nota, **base)
            for t in termos:
                if tipo_termo(t.get("tipo_termo")) and t.get("codigo"):
                    op(acao="termo", auto_id=a["auto_id"], chave_atual=c["destino"], termo_tipo=tipo_termo(t["tipo_termo"]),
                       termo_codigo=t["codigo"], termo_data=t.get("emitido_em"), motivo=base["motivo"])
            for g in grupo[1:]:
                b = autos.get(g["chave_ai"])
                if b:
                    op(acao="desativar", auto_id=b["auto_id"], chave_atual=b["chave_ai"],
                       destino_auto_id=a["auto_id"], motivo=_motivo(g))
        elif acao == "desativar":
            destino = autos.get(c.get("destino") or "")
            if destino is None or destino["auto_id"] == a["auto_id"]:
                recusadas.append({**c, "recusa": f"o registro de destino {c.get('destino')} não está ativo no GAIJUL:"
                                                 " desativar perderia julgamentos e termos"})
                continue
            op(acao="desativar", destino_auto_id=destino["auto_id"], **base)
        elif acao == "receber_termo":
            novo = m["termos"][1][-1]
            op(acao="termo", auto_id=a["auto_id"], chave_atual=a["chave_ai"], termo_tipo=tipo_termo(novo.get("tipo_termo")),
               termo_codigo=novo.get("codigo"), termo_data=novo.get("emitido_em"), motivo=base["motivo"])
        else:
            recusadas.append({**c, "recusa": f"ação {acao} fica para conferência (não entra na carga)"})
    # termos depois das desativações (o termo pode estar vindo do registro desativado)
    ops.sort(key=lambda o: ({"anotar": 0, "numero": 1, "serie": 1, "rechavear": 2, "desativar": 3, "termo": 4}[o["acao"]],
                            o["ordem"]))
    for i, o in enumerate(ops, 1):
        o["ordem"] = i
    return ops, recusadas


def sql(ops: list[dict], numero: str, data_foto: str) -> str:
    valores = ",\n".join("(" + ", ".join(_q(o[c]) for c in COLUNAS) + ")" for o in ops)
    usuario = f"matfm (migração db/{numero}: chave do auto conferida no SEI pelo Omnius)"
    return f"""-- Chave do auto conferida no SEI (Omnius, lote 1 da rodada 2)
--
--     docker compose exec -T db psql -U postgres -d icmbio -v ON_ERROR_STOP=1 < db/{numero}_chave_auto_omnius.sql
--
-- Número e série são a chave do auto. O Omnius cruzou os {len({o['auto_id'] for o in ops})} autos abaixo com o
-- processo no SEI (imagem do auto, decisões, Resumo, títulos da árvore), em leituras
-- independentes (Opus e Haiku) e revisão Opus, sobre a foto do GAIJUL de {data_foto}.
-- Regra (decisão de 08/10/2026): a chave fica com o ID que o GAIJUL já tem; só erro de
-- digitação e duplicata mudam a chave; o número impresso no SEI vai para a observação.
--
-- Cada operação confere que o auto ainda tem a chave da foto e não foi removido;
-- o que mudou desde então fica de fora (NOTICE no fim). Auditoria com origem MIGRACAO.
\\set ON_ERROR_STOP on
SET search_path = fiscalizacao, public;
BEGIN;
SELECT fn_flags_bloquear();

CREATE TEMP TABLE omnius_op (
    ordem int PRIMARY KEY, acao text NOT NULL, auto_id bigint NOT NULL, chave_atual text NOT NULL,
    numero_novo text, muda_serie boolean, serie_nova text, origem_nova text, destino_auto_id bigint,
    termo_tipo text, termo_codigo text, termo_data date, observacao_nova text, motivo text
) ON COMMIT DROP;

INSERT INTO omnius_op ({", ".join(COLUNAS)}) VALUES
{valores};

DO $$
DECLARE n_anot int; n_num int; n_rech int; n_des int; n_termo int; n_julg int; fora int; ids bigint[];
BEGIN
    PERFORM set_config('app.auditoria_origem', 'MIGRACAO', true);
    PERFORM set_config('app.usuario', {_q(usuario)}, true);

    -- só vale para o auto que ainda está como na foto
    CREATE TEMP TABLE omnius_ok ON COMMIT DROP AS
    SELECT o.* FROM omnius_op o JOIN auto_infracao a ON a.auto_id = o.auto_id
     WHERE a.removido_em IS NULL AND (a.chave_ai = o.chave_atual OR o.acao = 'termo');
    SELECT count(*) INTO fora FROM omnius_op WHERE ordem NOT IN (SELECT ordem FROM omnius_ok);

    UPDATE auto_infracao a SET observacao = o.observacao_nova
      FROM omnius_ok o WHERE o.acao = 'anotar' AND a.auto_id = o.auto_id;
    GET DIAGNOSTICS n_anot = ROW_COUNT;

    UPDATE auto_infracao a
       SET numero_ai = o.numero_novo,
           serie = CASE WHEN o.muda_serie THEN o.serie_nova ELSE a.serie END,
           origem = coalesce(o.origem_nova, a.origem)
      FROM omnius_ok o WHERE o.acao IN ('numero', 'serie') AND a.auto_id = o.auto_id;
    GET DIAGNOSTICS n_num = ROW_COUNT;

    UPDATE auto_infracao a SET numero_ai = o.numero_novo, serie = NULL, observacao = o.observacao_nova
      FROM omnius_ok o WHERE o.acao = 'rechavear' AND a.auto_id = o.auto_id;
    GET DIAGNOSTICS n_rech = ROW_COUNT;

    -- desativar: o que o registro que sai tem e o destino não tem passa para o destino
    UPDATE termo t SET auto_id = o.destino_auto_id
      FROM omnius_ok o WHERE o.acao = 'desativar' AND o.destino_auto_id IS NOT NULL AND t.auto_id = o.auto_id;
    INSERT INTO auto_sancao (auto_id, sancao)
    SELECT o.destino_auto_id, s.sancao FROM omnius_ok o JOIN auto_sancao s ON s.auto_id = o.auto_id
     WHERE o.acao = 'desativar' AND o.destino_auto_id IS NOT NULL
    ON CONFLICT DO NOTHING;
    UPDATE conciliacao c SET auto_id = o.destino_auto_id
      FROM omnius_ok o WHERE o.acao = 'desativar' AND o.destino_auto_id IS NOT NULL AND c.auto_id = o.auto_id;
    UPDATE julgamento j SET auto_id = o.destino_auto_id
      FROM omnius_ok o
     WHERE o.acao = 'desativar' AND o.destino_auto_id IS NOT NULL AND j.auto_id = o.auto_id
       AND NOT EXISTS (SELECT 1 FROM julgamento d WHERE d.auto_id = o.destino_auto_id AND d.instancia = j.instancia);
    GET DIAGNOSTICS n_julg = ROW_COUNT;
    UPDATE auto_infracao d SET processo = a.processo
      FROM omnius_ok o JOIN auto_infracao a ON a.auto_id = o.auto_id
     WHERE o.acao = 'desativar' AND d.auto_id = o.destino_auto_id
       AND coalesce(d.processo, '') = '' AND coalesce(a.processo, '') <> '';
    UPDATE auto_infracao a SET removido_em = now(), removido_por = 'matfm', motivo_remocao = o.motivo
      FROM omnius_ok o WHERE o.acao = 'desativar' AND a.auto_id = o.auto_id;
    GET DIAGNOSTICS n_des = ROW_COUNT;

    INSERT INTO termo (auto_id, tipo_termo, codigo, emitido_em)
    SELECT o.auto_id, o.termo_tipo, o.termo_codigo, o.termo_data FROM omnius_ok o
     WHERE o.acao = 'termo' AND o.termo_tipo IS NOT NULL AND o.termo_codigo IS NOT NULL
    ON CONFLICT DO NOTHING;
    GET DIAGNOSTICS n_termo = ROW_COUNT;

    RAISE NOTICE '{numero}: % anotação(ões), % número/série, % registro(s) interno(s), % desativado(s) '
                 '(% julgamento(s) transferido(s)), % termo(s) novo(s), % operação(ões) fora (auto mudou desde a foto)',
                 n_anot, n_num, n_rech, n_des, n_julg, n_termo, fora;

    SELECT array_agg(DISTINCT x) INTO ids FROM (
        SELECT auto_id AS x FROM omnius_ok UNION SELECT destino_auto_id FROM omnius_ok WHERE destino_auto_id IS NOT NULL) s;
    PERFORM fn_flags_conciliar(coalesce(ids, '{{}}'));
    PERFORM set_config('app.auditoria_origem', '', true);
    PERFORM set_config('app.usuario', '', true);
END $$;

COMMIT;

\\echo ''
\\echo '=== {numero}: julgamentos que ficaram em autos removidos por esta migração (conferir) ==='
SELECT a.chave_ai, j.instancia, j.resultado, j.data_julgamento
  FROM julgamento j JOIN auto_infracao a USING (auto_id)
 WHERE a.removido_em IS NOT NULL AND a.motivo_remocao LIKE 'Omnius, lote 1 da chave%'
 ORDER BY 1, 2;
"""


def gravar_csv(linhas: list[dict], arquivo: Path, colunas: list[str]) -> None:
    with arquivo.open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=colunas, delimiter=";", extrasaction="ignore")
        w.writeheader()
        w.writerows(linhas)
