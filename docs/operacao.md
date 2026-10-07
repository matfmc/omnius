# Operação: como rodar e acompanhar a coleta

Runbook técnico. O status do trabalho e as decisões ficam na nota do Omnius no
Obsidian (`01-Trabalho/ICMBio/Omnius.md`).

## Rodar e acompanhar

- **Rodadas longas:** numa janela própria do PowerShell, com título que diga o que
  é e "NAO FECHAR":

  ```powershell
  Start-Process powershell -ArgumentList '-NoExit','-Command',"Set-Location D:\ICMBio\omnius; uv run omnius documentos --todos --sem-digitalizacao --paralelo 24 --limite-mb 10"
  ```

  Fechar a janela encerra a rodada. Clicar dentro dela pode pausar a saída; Esc
  solta.
- **Retomada:** todos os comandos retomam de onde pararam. O estado fica em
  `dados/omnius.sqlite3`, e só o que falta volta ao SEI.
- **Progresso:** cada comando mostra um resumo a cada 20 s, com andamento,
  velocidade, contagens e horário previsto.
- **Log:** cada processo vira um evento em `logs/omnius-AAAA-MM-DD.jsonl`. Para
  acompanhar de fora, ler esse arquivo. **Não** duplicar a saída da janela para
  arquivo com `Tee-Object`/`Add-Content`, nem segurar o arquivo com `tail -f`:
  no Windows o arquivo trava e a janela enche de erros.

## Limites medidos

| Etapa | Melhor configuração | Medido | Observações |
|---|---|---|---|
| Árvores | 48 sessões | ~22 processos/s | 24: 17,7/s; 56: 8,8/s; 96 travou (9 s por processo). Acima de ~48, o SEI enfileira. |
| Documentos | 24 sessões e `--limite-mb 10` | ~2,3 processos/s (~16 documentos/s) | Sem limite, PDFs de 100 a 190 MB (processos de papel inteiros) ocupavam 70% do disco e prendiam as sessões. Com 48 sessões e sem limite: 1,1/s. |
| Reprocessar árvores | `--paralelo 12` (processos do PC) | ~350 árvores/s | Só CPU, sem SEI. |
| Processar (pacote e regex) | `--paralelo 8` | ~300 processos/s | Só CPU. |

Para trocar o número de sessões, pare e reinicie com o novo `--paralelo`: a fila
monta em ~1 s. Meça por 3 minutos, descontando a partida, antes de decidir.

## Documentos restritos

O documento de acesso restrito só abre nas unidades por onde o processo passou.
O download tenta a `SEI_UNIDADE` (EJUNI) e, se vier restrito, as
`SEI_UNIDADES_EXTRA` em ordem (CIAM primeiro), e volta à EJUNI no fim. O que nenhuma
unidade abre fica com status `restrito`.

## Fase 1 e fases seguintes do download

- **Fase 1:** todas as peças selecionadas
  ([`classificar.py`](../src/omnius/classificar.py), `SELECIONADAS`) dos processos
  com alguma peça útil, os que têm decisão no título primeiro.
  - Ficam de fora os volumes digitalizados (`--sem-digitalizacao`) e todo
    documento acima de 10 MB, que recebe status `grande`.
- **Depois:**
  - OCR dos PDFs `sem_texto`;
  - digitalizações e documentos `grande` só dos processos em que faltar peça
    digital;
  - busca genérica para os processos `nao_encontrado`;
  - seguir processos anexados.

## Extração e medição

1. **Regex** ([`pistas.py`](../src/omnius/pistas.py)): o que é determinístico,
   com evidência em cada valor.
   - Fontes: títulos da árvore, formulários lidos pelo rótulo (Relatório
     Circunstanciado, Parecer, Resumo da COARR), cabeçalho e frases-modelo das
     decisões, dispositivo para o resultado.
2. **Leitura pelo Claude Code:** agentes em lotes de ~8 autos, com as instruções
   de `dados/extracao/claude/instrucoes-leitura.md` (cópia das regras abaixo). Cada
   agente:
   - lê o pacote (`dados/pacotes/<processo>.txt`) e o resultado da regex;
   - grava o registro completo em `dados/extracao/claude/<chave>.json`;
   - grava um relatório `padroes-loteN.md` com os trechos em que a regex errou ou
     não achou.

   Esses relatórios viram regras novas na regex.
3. **Medição:** `omnius regex --referencia ambos` compara a regex, campo a campo,
   com o gabarito (`dados/gabarito/`, 46 autos lidos com cuidado) e com os
   registros da leitura. Mede **precisão** (quando preenche, quanto acerta) e
   **cobertura** (do que existe, quanto achou).

| Versão da regex | Precisão (gabarito) | Cobertura (gabarito) | Precisão / cobertura (leitura) |
|---|---|---|---|
| v1 | 86% | 18% | — |
| v2 (2ª instância, Resumo, medidas, UC oficial) | 90% | 26% | — |
| v3 (padrões da leitura do lote 1) | 91% | 45% | 93% / 55% |
| v4 (lote 2: resultado pelo valor fixado, lavrado do Resumo, adesão, falsa 2ª) | — | — | 94% / 54% (gabarito + 112 lidos) |

#A partir da v3 a medição usa a forma padronizada para unidade e UC
(`avaliacao.py`, `LITERAIS`), porque a coleta grava o valor literal.

Lote 2 (`dados/extracao/lotes-leitura2.json`): 96 autos escolhidos pelos
problemas (divergência de resultado com o GAIJUL, julgamento perdido, conflito,
2ª instância, campos de confiança média). Por limite de uso, só 6 dos 12 lotes
(8, 12, 14, 15, 17, 18) foram concluídos com relatório; os outros 6 deixaram
registros parciais sem `padroes-loteN.md`. Lotes menores gastam menos: preferir
3 a 6 agentes por vez.

### Instruções para os agentes de leitura

- **Fonte:** o pacote e a regex. Os documentos brutos só quando o pacote está
  cortado num ponto decisivo.
- **PDF sem texto:** ler a imagem da página (pymupdf/pypdf num ambiente temporário,
  `uv run --no-project --with pymupdf`).
- **Rascunho:** cada agente usa a sua própria subpasta (`scratchpad\loteN`), porque
  a pasta é compartilhada.
- **Validação:** `uv run omnius gabarito --pasta D:\ICMBio\omnius\dados\extracao\claude`.

## Painel

`omnius visualizar` gera o painel `dados/visualizacao/autos.html`, aberto pelo
servidor `conferencia` do `.claude/launch.json`
(http://localhost:8765/visualizacao/autos.html). Leva ~1 min.

- **Linhas e colunas:** uma linha por auto do GAIJUL (os autos ativos com
  processo) e as colunas do GAIJUL, agrupadas em Auto, Termos e Julgamento de 1ª e
  de 2ª. O valor exibido vem do gabarito, da leitura pelo Claude Code ou da regex,
  nessa ordem, sempre literal.
- **Andamento da coleta:**
  - um trilho de 4 etapas na célula do auto: árvore, documentos, processado e
    leitura;
  - cores: verde feito, amarelo com ressalva, vermelho falhou, cinza pendente;
  - um funil no topo com o total por etapa; clicar num segmento filtra.
- **Confiança** (ícone na célula; [`visualizar.py`](../src/omnius/visualizar.py)):
  - ✔ alta: duas fontes concordam, ou a evidência é de confiança alta;
  - ● média: uma fonte só, achada por palavra-chave;
  - ▲ baixa: evidência fraca ou campo deduzido de outro;
  - ✖ conflito: as fontes discordam, ou o número do auto não é o da chave.
- **Comparação com o GAIJUL** (botão liga/desliga): a cor da célula passa a ser o
  tipo de encontro:
  - igual, diverge, só coletado (completa o GAIJUL), só GAIJUL, texto diferente,
    marcador do GAIJUL e não coletado ainda;
  - em "diverge", o valor do GAIJUL aparece embaixo;
  - o botão "Tipos de encontro" abre a tabela campo × encontro, e clicar num
    número filtra os autos.
- **Padronização só para comparar:** decide se dois valores concordam (GR 4 =
  GR4, EIJAI = EJUNI, UC pelo CNUC). O `false` padrão dos booleanos do GAIJUL não
  conta como encontro.
- **GAIJUL só lido:**
  - conexão com `default_transaction_read_only=on`, só SELECT;
  - uma foto por dia em `dados/gaijul/autos-AAAAMMDD.json`
    (`--atualizar-gaijul` tira outra);
  - com o banco fora do ar, o painel usa a última foto.
- **Carga:** `indice.js` (~7 MB) traz só os códigos de cada célula, para filtrar
  e contar. Os valores e as evidências ficam em `partes/NNNN.js` (25 autos cada),
  carregados só quando a página mostra aqueles autos.
- Gere de novo depois de cada `processar`.

## Convenções já adotadas

- **`processo_decisao`** sempre nulo. O nº SEI da decisão vai no começo da
  `observacao` do julgamento e, na prescrição, também em
  `numero_decisao_prescricao`.
- **Resultados novos:**
  - HOMOLOGADO PARCIALMENTE (reduz a multa ou cancela parte das sanções);
  - HOMOLOGADO MAJORADO (aumenta a multa).
- **`extras`** desligado.
- **Valores como estão no documento:** a coleta grava o que o SEI diz, só
  organizado na estrutura do GAIJUL. Unidade julgadora ("EIJAI", "GERÊNCIA
  REGIONAL 4", "Coordenação Regional 8 - Colegiado") e nome da UC ficam literais;
  a padronização para o vocabulário do GAIJUL é uma etapa posterior.
- **Reconsideração** (Decisão de Recurso da autoridade de 1ª): não é julgamento de
  2ª.
