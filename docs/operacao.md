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
| v5, rodadas r1 a r16 (ciclo de metas, abaixo) | — | — | 96% / 62% (gabarito + ~200 lidos) |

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

## Ciclo de metas (completude e confiança)

Meta: completude acima de 90% e confiança alta acima de 95%, com prioridade em
julgamento e autoria (datas, resultado, unidade, situação das medidas, autuado,
documento, data de lavratura). `omnius metas --rodada <nome>` mede tudo, mostra
os piores campos e grava o histórico em `dados/extracao/metas.csv`.

Cada rodada:
1. Escolher os campos com mais falta ou mais confiança média.
2. Amostrar 8 a 16 autos e ler com agentes **Sonnet**, de 2 a 4 por vez, em lotes
   de 4 autos (`dados/extracao/claude/padroes-loteN.md`). Lotes pequenos não
   estouram o limite de uso.
3. Transformar os padrões em regra, com teste. A confiança alta só vale para
   fórmula fixa (dispositivo "DECIDO pela...", cabeçalho, rótulo de formulário,
   título da árvore) ou para regra que concorda 95% ou mais com o GAIJUL (n ≥ 50).
4. `processar --refazer`, `regex --referencia ambos` e `metas`. Se a precisão
   cair, desfazer. Commit com o placar.

O que mais rendeu, em ordem:
- dispositivo como fonte do resultado;
- `INTERESSADO: nome (CPF)` do cabeçalho para a autoria;
- "Julgamento **em** 1a instância" no Resumo;
- fórmulas fixas da 2ª instância da Presidência;
- validação do nome do autuado (888 nomes malformados).

Tipos de amostra para leitura:
- campos que faltam ou estão médios;
- julgamentos perdidos (há peça com texto e a regex não achou);
- resultados suspeitos (ANULADO, CANCELADO ou PRESCRITO de confiança média);
- divergências com o GAIJUL: o agente vê os dois valores e decide pelo
  documento se a regex errou, se o GAIJUL errou ou se é convenção.

Teto atual:
- ~1,6 mil decisões restritas e ~0,6 mil processos sem decisão na árvore;
- autos só com digitalização dependem do OCR;
- abaixo de ~1 ponto de ganho por rodada, as alavancas são dados (OCR, peças), não regex.

**Cuidado ao editar `pistas.py` por script:** em strings Python que não são raw, a sequência barra-b vira o caractere de controle 0x08, que nunca casa. Isso aconteceu duas vezes. Usar strings raw e conferir, no Git Bash, com `grep -cP '[\x00-\x08]' src/omnius/pistas.py`, que deve dar 0.

## Leitura em massa pelo Haiku

`dados/extracao/haiku/` guarda um registro por auto lido por agentes Haiku 5.5.
Cada agente lê lotes de 8 autos, 8 agentes por leva, seguindo
`dados/extracao/haiku/instrucoes.md`. A leitura Haiku entra no painel e no placar
como fonte própria, abaixo das leituras do Claude e acima da regex. O custo fica em
~19 mil tokens por auto.

Prioridades da fila:
1. Autos em que a regex não acha julgamento, mas o GAIJUL indica que houve.
2. Autos sem julgamento nem na regex nem no GAIJUL.
3. Autos sem julgamento nem autoria em lugar nenhum.

Rendimento por grupo:

| Grupo | Autos lidos | Ganharam julgamento | Ganharam autoria |
|---|---|---|---|
| 1 | 120 | 87 (73%) | — |
| 2 | 64 | 48 (75%) | — |
| 3 | 64 | 22 (34%) | 52 (81%) |

Regras que entraram nas instruções durante as levas:
- prescrição da execução fiscal (dívida ativa, PGF/Sapiens) não é prescrição
  administrativa;
- minuta não assinada não é julgamento;
- 2ª instância que revoga a 1ª tem o resultado "JULGAMENTOS ANULADOS";
- o CNPJ 08.829.974/0001-04 é do ICMBio e nunca é documento do autuado;
- não usar git.

Na consolidação, `prescrito` vindo da dívida ativa e julgamentos tirados de minuta
foram retirados, com nota em `observacoes`.

## Quarentena: pesquisa que abre outro processo

Com número inexistente, a pesquisa rápida do SEI às vezes abre outro processo que
cita o número. O 02303.019190/2026-05, por exemplo, voltou para 25 pesquisas.
`ClienteSEI.abrir_processo` agora só aceita a árvore se o protocolo for o número
pesquisado.

Os 88 processos afetados ficaram como `nao_encontrado`. Árvore, documentos,
pacotes e registros deles foram movidos para `dados/quarentena/`, com backup das
linhas do banco em `backup-88-processos.json`.

## OCR e Docker

- `omnius ocr --paralelo N --lista arquivo` faz o OCR só dos processos da lista,
  com as peças que decidem primeiro. PDF que continua sem texto fica `ocr_vazio`.
- O Docker Desktop tem 4 GB (`~/.wslconfig`, `memory=4GB`). Cada OCR de
  digitalização usa de 0,7 a 1,5 GB, então caberiam no máximo 4 contêineres. Com
  12 GB e 10 contêineres o motor caiu por falta de memória.
- Ao matar o Docker à força fica um socket velho em
  `%LOCALAPPDATA%\docker-secrets-engine\engine.sock` que impede o Docker de subir.
  Renomear a pasta resolve; não usar "reset to factory defaults".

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
- **Uma página só**, com rolagem virtual: só as linhas visíveis viram HTML.
- **Etiquetas da legenda filtram:** encontro, confiança ou vazio. Célula sem nada
  coletado nem no GAIJUL fica hachurada.
- **Cartão ao passar o mouse** (o clique fixa):
  - o que o campo guarda;
  - o que o nível de confiança e o encontro querem dizer;
  - de onde veio o valor (documento SEI, peça, trecho do dispositivo);
  - por que falta (peças do processo e o status de cada uma);
  - quantos autos têm a mesma divergência, com link para filtrar;
  - quanto aquele tipo de peça concorda com o GAIJUL;
  - conferência certo/errado/valor correto, salva no navegador e exportada em
    CSV.
- **Correções propostas** (de `omnius correcoes`, ver abaixo):
  - a célula com correção ganha contorno tracejado roxo e uma linha "→ valor
    proposto"; a chave ganha uma etiqueta (re-chavear, desativar, + termo, série);
  - o cartão mostra o valor atual riscado, o proposto, a regra, o motivo e o
    trecho do SEI, com link para o auto de destino;
  - "Correções: visíveis/ocultas" liga e desliga a sobreposição; o seletor filtra
    por tipo de ação; ◀ ▶ (ou N e P) pulam entre as linhas com correção.
- **Navegação:** cursor por teclado (setas, PgUp/PgDn, Home/End, Enter abre o
  cartão, D pula para a próxima divergência), filtro de colunas pelo nome, ordem
  (processo, autuado, correções primeiro, mais divergências), "Ir para linha nº",
  "Exportar lista" (as linhas filtradas, com as correções, em CSV) e link direto
  para um auto com `#CHAVE` no endereço. `?` mostra os atalhos.
- Gere de novo depois de cada `processar` e de cada `correcoes`.

## Tratamento: correções do número do auto

`omnius correcoes` (~5 min) cruza número, série e origem dos autos da última foto
do GAIJUL com a árvore e o texto do SEI. Grava só as correções de firmeza alta em
`dados/tratamento/correcoes-ai.json` e `.csv`. **Nada é gravado no GAIJUL**: é uma
proposta local, que o painel mostra por cima das células. As regras estão em
[`correcoes.py`](../src/omnius/correcoes.py):

- **Termo cadastrado como auto** (auto eletrônico): o código só aparece no SEI como
  termo (título "Termo de Apreensão X" ou, no texto, sempre depois de "termo de").
  - Termo já ligado a outro auto do GAIJUL, ou o auto do processo está no GAIJUL:
    **desativar** (e o termo vai para esse auto, se ainda não estiver lá).
  - Sem auto no processo: os termos se **agrupam por processo** num registro
    interno só, `INT-SEM-AI-<hash do processo>`, com todos os termos da árvore que
    não são de outro registro. É a convenção do GAIJUL para termo sem auto, porque
    o número do auto é a chave. O primeiro registro do grupo é re-chaveado; os
    demais são desativados, e os julgamentos vão para o registro interno.
  - Processo com documento de auto sem número legível no título: nada, conferir.
- **Notificação cadastrada como auto** (papel): o número só aparece como
  "Notificação:" no formulário de outro auto do GAIJUL no mesmo processo:
  **desativar**.
- **Série:** o cabeçalho de uma decisão traz o mesmo número com outra série,
  nenhuma peça traz a série do GAIJUL e a nova não é de outro auto: **alterar**.

Primeira rodada (foto de 07/10/2026): 456 re-chaveamentos (cada um num processo
diferente, reunindo 667 termos), 8 desativações, 1 termo transferido e 4 séries. Ficaram de fora, por exigirem conferência: troca de
número sugerida pela coleta, confusão O/0 e I/1, série sem cabeçalho e números que
não aparecem no SEI.

## Lote 1 da rodada 2: chave do auto (2026-10-08)

Número e série são a chave do GAIJUL. Fluxo (código em
[`chave.py`](../src/omnius/chave.py), [`leitura_chave.py`](../src/omnius/leitura_chave.py),
[`carga_chave.py`](../src/omnius/carga_chave.py) e
[`scripts/fechar_chave.py`](../scripts/fechar_chave.py)):

1. **Dossiê** de todos os autos ativos (árvore + texto do SEI): 76% confirmados;
   1.526 processos suspeitos viram casos em `dados/tratamento/chave/casos/`, com as
   imagens dos autos e termos já extraídas.
2. **Leituras** ([`leitura-chave.md`](leitura-chave.md)): agentes Opus (288
   processos), Haiku 5.5 pela Batches API (todos) e revisão
   ([`revisao-chave.md`](revisao-chave.md)) pelo Opus na API (276) e por agentes
   Haiku (773 prioritários).
3. **Regra da chave** (decisão de 08/10): fica o ID que o GAIJUL tem (AI-e); só
   erro de digitação e duplicata mudam a chave; o número impresso vai para a
   observação.
4. **Travas**: duas leituras concordando; impresso que é só outra grafia vai para
   conferência; duplicata entre códigos distintos e processo errado ficam fora da
   carga.
5. **Carga**: SQL de carga ensaiado numa cópia do banco local (207 desativados,
   77 julgamentos transferidos, 206 números/séries corrigidos, 375 `INT-SEM-AI`,
   416 termos, 50 anotações) e **não aplicado**. Carga e correção de dados do
   GAIJUL ficam fora do git, no `gaijul-arquivo`
   (`2026-10-08-omnius-chave/carga_chave_auto_omnius.sql`), não em `db/`, que só
   guarda migração de esquema; o SQL traz dado pessoal.

Saídas em `dados/tratamento/chave/fechamento/`: `aprovacao.csv`,
`pendencias-chave.csv` (550 para o servidor ambiental), `autos-novos-sei.csv`
(181 autos citados no SEI que faltam no GAIJUL) e `quadro.json`.

## Fim da rodada 1 de coleta (2026-10-07)

| Placar (`metas.csv`) | Completude | Confiança alta |
|---|---|---|
| Geral | 60,2% | 88,8% |
| Prioridade (julgamento e autoria) | 76,7% | 89,2% |

Precisão de 96% contra o gabarito e as leituras.

- Autos com coleta: 38.217 de 39.426.
- Leituras: gabarito (46), Claude (~200) e Haiku (248).
- Contra o GAIJUL, no painel final:
  - 402,5 mil campos iguais;
  - 89,7 mil que completam o GAIJUL;
  - 34,9 mil divergentes;
  - 358 mil que só o GAIJUL tem.

Teto da coleta por texto:
- peças restritas, com ~1,6 mil decisões;
- processos sem decisão na árvore, ~0,6 mil;
- autos de papel manuscritos, que ficam ilegíveis no OCR.

A próxima etapa é o tratamento dos dados (padronização e conferência), descrito na
nota do Obsidian. Esta documentação cobre só a coleta.

## Convenções já adotadas

- **`processo_decisao`** sempre nulo. O nº SEI da decisão vai no começo da
  `observacao` do julgamento e, na prescrição, também em
  `numero_decisao_prescricao`.
- **Resultados novos:**
  - HOMOLOGADO PARCIALMENTE (reduz a multa ou cancela parte das sanções);
  - HOMOLOGADO MAJORADO (aumenta a multa).
- **`extras`** desligado.
- **`valor_multa` do auto:** o valor original lavrado (decisão de 2026-10-07), não o
  convalidado pelo Despacho Saneador; o valor fixado na decisão vai no julgamento.
- **Valores como estão no documento:** a coleta grava o que o SEI diz, só
  organizado na estrutura do GAIJUL. Unidade julgadora ("EIJAI", "GERÊNCIA
  REGIONAL 4", "Coordenação Regional 8 - Colegiado") e nome da UC ficam literais;
  a padronização para o vocabulário do GAIJUL é uma etapa posterior.
- **Reconsideração** (Decisão de Recurso da autoridade de 1ª): não é julgamento de
  2ª.
