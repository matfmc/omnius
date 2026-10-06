# Regras de preenchimento do dataset

Como transformar os documentos de um processo do SEI em um registro por auto de
infração, no esquema de [`src/omnius/esquema.py`](../src/omnius/esquema.py) (as
colunas da `vw_auto_completo` do GAIJUL). Valem para o gabarito, feito com leitura
humana ou do Claude Code, e para a extração automática (regex + LLM).

## Fonte

- **Só os documentos do pacote do processo** (`dados/documentos/<processo>/`): o
  `indice.json` lista a árvore inteira, e os `.txt` têm o texto dos documentos
  baixados (HTML convertido, PDF com texto ou OCR, marcado `=== página N ===`).
- **Não consultar o GAIJUL.** O gabarito mede o que o SEI diz; a comparação com o
  GAIJUL vem depois.
- Documento com status `restrito` não foi lido: registrar em `observacoes` se ele
  provavelmente tem o que falta (ex.: "a decisão de 1ª está em documento restrito").
- **Nunca inventar.** Sem evidência, o campo fica `null`.

## Um registro por auto

O registro é do auto indicado (`numero_ai`). Num processo com vários autos, só
entra o que se refere a esse auto.

## Auto de infração

| Campo | Regra |
|---|---|
| `numero_ai`, `serie` | Como no auto: "024809-A" vira `numero_ai` "024809" e `serie` "A". Auto eletrônico (ex.: "K6V50CCO") não tem série. |
| `autuado`, `tipo_documento`, `documento` | Nome como está no auto; CPF/CNPJ **só dígitos**. |
| `data_lavratura` | Data da lavratura do auto. |
| `valor_multa` | Valor lavrado, número: "R$ 5.000,00" vira 5000.0. |
| `artigo_1`, `artigo_2` | Enquadramento no Decreto 6.514/2008 no formato do GAIJUL: `ART-91`. O principal em `artigo_1`; o subsidiário em `artigo_2`. Lei 9.605/98 sozinha não entra. |
| `nome_uc` | Nome da unidade de conservação por extenso, em maiúsculas. |
| `processo` | Número do processo, só dígitos. |
| `embargo`, `apreensao`, `demolicao`, `destruicao`, `guarda`, `multa` | `true` se a sanção ou medida foi aplicada no auto (no auto ou nos termos lavrados com ele). `false` só se o auto ou o parecer disser que não houve, com a caixa "Não" marcada ou texto; caixa em branco sem mais nada, `null`. |

Quando o OCR estiver ilegível num ponto decisivo (valor, artigo, data, caixa
marcada), vale ler a imagem da página no PDF original. A evidência diz "(leitura da
imagem)".

## Julgamentos

### Quem é cada instância

- **1ª instância:** decisão da autoridade julgadora de primeira instância, que é o
  Gerente Regional (GR1 a GR5) ou a EJUNI. Títulos típicos:
  - "Julgamento - 1ª Instância";
  - "Decisão de Julgamento 1º Instancia";
  - "Termo de Julgamento".

  Processos antigos podem ter outra autoridade (colegiado, coordenação regional):
  copiar o nome e explicar em `observacoes`.
- **2ª instância:** decisão da Presidência do ICMBio ou da DIMAN (Diretoria de
  Criação e Manejo de Unidades de Conservação) sobre o recurso. Títulos típicos:
  - "Decisão de Julgamento em 2° instância";
  - "Decisão" assinada pelo Presidente ou pelo Diretor.
- **"Decisão de Recurso" assinada pela autoridade de 1ª não é julgamento de 2ª.**
  É o juízo de reconsideração, que mantém ou reforma a decisão e encaminha o
  recurso à 2ª instância. Se reformar a decisão de 1ª, registrar em `observacoes`.
- **Minuta, Proposta, Relatório Circunstanciado e Parecer não são decisão.** Servem
  de apoio e para preencher o que a decisão assinada não diz. Se só houver a minuta,
  preencher com `confianca` "baixa" e dizer isso em `observacoes`.
- **O Resumo da Coordenação de Arrecadação** tem a tabela de fase processual (data
  do julgamento, GR, valor julgado, artigo, nº SEI da decisão). É boa evidência,
  mas a decisão assinada prevalece. Divergência entre os dois vai para
  `observacoes`.

### Campos por instância (`_1a` e `_2a`)

| Campo | Regra |
|---|---|
| `julgamento_1a` / `julgamento_2a` | Um valor de `RESULTADOS` (abaixo). |
| `data_julg_*` | Data da **assinatura da autoridade julgadora** na decisão, e não a da minuta, da notificação ou da publicação. Com vários signatários, vale a última assinatura. |
| `unidade_julg_1a` | `GR1`…`GR5` ou `EJUNI` ("Gerente Regional 4 - Sudeste" vira `GR4`). Autoridade anterior às GRs: forma curta da Coordenação Regional, `CR8`, ou `CR8 Colegiado` quando foi colegiado; o nome completo vai em `observacoes`. |
| `unidade_julg_2a` | `Presidência do ICMBio` ou `Diretoria de Criação e Manejo de Unidades de Conservação`. |
| `artigo_1_julg_*`, `artigo_2_julg_*` | Só se a decisão **mudou** o enquadramento do auto; se manteve, `null`. |
| `valor_multa_julg_*` | Só se a decisão fixou valor diferente do lavrado (multa anulada = 0). Se manteve, `null`. |
| `sit_embargo_*`, `sit_apreensao_*` | O que a decisão fez com a medida, em `SITUACOES_MEDIDA`. "Homologamos o embargo" vira `MANTIDO`; o embargo levantado vira `LEVANTADO`. Decisão que não trata da medida: `null`. |
| `processo_decisao_*` | Número do processo (só dígitos) em que o documento da decisão foi encontrado. Pode ser o próprio processo ou um anexado. |
| `sei_julg_1a`, `sei_julg_2a` | Nº SEI do documento da decisão. Decisão de papel que só existe dentro de um volume digitalizado: nº SEI do volume, com a página na evidência. |

**Decisão de reconsideração que muda o resultado** (ex.: a autoridade de 1ª cancela
o auto ao analisar o recurso): o resultado de 1ª continua o da decisão original, e
a mudança vai para `observacoes`, com o nº SEI do documento.

### Resultados (`RESULTADOS`, vocabulário do GAIJUL)

| Resultado | Quando usar |
|---|---|
| `HOMOLOGADO` | A decisão homologa ou mantém o auto e as sanções. |
| `HOMOLOGADO PARCIALMENTE` | Mantém o auto, mas cancela parte das sanções ou reduz a multa. |
| `ANULADO` | O auto é anulado (vício formal etc.). |
| `CANCELADO` | O auto é cancelado. |
| `PRESCRITO` | A decisão reconhece a prescrição. Preencher também os campos de prescrição. |
| `MULTA CONVERTIDA EM ADVERTÊNCIA`, `ADVERTÊNCIA` | Conforme o texto da decisão. |
| `CONCILIAÇÃO FRUTÍFERA`, `CONCILIAÇÃO INFRUTÍFERA` | Resultado da audiência de conciliação, quando é ela que encerra a fase. |
| `ADESÃO À SOLUÇÃO LEGAL` | Quando há adesão à solução legal. |
| `RECURSO INADMITIDO` | Na 2ª, quando o recurso não é conhecido (intempestivo etc.). |
| `DESERTA`, `EXTINÇÃO DE PUNIBILIDADE`, `AUTO SUBSTITUÍDO`, `JULGAMENTOS ANULADOS`, `SUSPENSO`, `SUSPENSO POR DECISÃO JUDICIAL` | Quando o texto disser isso. |
| `EM JULGAMENTO`, `DECISÃO RECORRIDA` | Marcadores do GAIJUL: **não usar**. Sem decisão encontrada, o campo fica `null`. |

## Prescrição e fim do processo

| Campo | Regra |
|---|---|
| `prescrito` | `true` se algum documento reconhece a prescrição (pretensão punitiva ou intercorrente). |
| `data_decisao_prescricao` | Data da assinatura da decisão que a reconheceu. |
| `numero_decisao_prescricao` | Nº SEI desse documento. |
| `data_transito_julgado` | A data em que a decisão transitou em julgado, como a certidão informa, e não a data de assinatura da certidão. Se houver mais de uma certidão, vale a última. |

## Evidências e observações

- **Uma evidência por campo preenchido:** `campo`, `sei` e `titulo` do documento,
  `pagina` (quando o documento é PDF) e o `trecho` literal e curto (até ~300
  caracteres) que sustenta o valor.
- **`confianca` de cada evidência:**
  - `alta`: o documento diz literalmente;
  - `media`: exige interpretação (ex.: inferir o resultado do dispositivo);
  - `baixa`: veio de minuta, de OCR ruim ou de documento indireto.
- **`observacoes`:** conflitos entre documentos, o que falta e onde provavelmente
  está, e casos fora das regras.
- **`fontes_lidas`:** nº SEI de todos os documentos lidos.

## Formato

- Datas em `AAAA-MM-DD`.
- Valores como número, com ponto decimal.
- Um arquivo JSON por auto, validado pelo modelo `Registro`
  (`uv run omnius gabarito` confere todos).
