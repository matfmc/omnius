# Regras de preenchimento do dataset

Como transformar os documentos de um processo do SEI em um registro por auto de
infração, no formato das tabelas do GAIJUL: `auto_infracao`, `termo` e
`julgamento` ([`src/omnius/esquema.py`](../src/omnius/esquema.py)). Não há campo
novo. O que o SEI informa e não cabe num campo do GAIJUL vai para `extras`. Valem
para o gabarito, feito com leitura humana ou do Claude Code, e para a extração
automática (regex + LLM).

## Fonte

- **Só os documentos do pacote do processo** (`dados/documentos/<processo>/`): o
  `indice.json` lista a árvore inteira, e os `.txt` têm o texto dos documentos
  baixados (HTML convertido, PDF com texto ou OCR, marcado `=== página N ===`). O
  campo `unidade` diz qual unidade do SEI abriu o documento.
- **Não consultar o GAIJUL.** O gabarito mede o que o SEI diz; a comparação vem
  depois.
- **Documento `restrito`, `erro` ou `sem_texto`:** não foi lido. Registrar em
  `observacoes` se ele provavelmente tem o que falta.
- **OCR ilegível em ponto decisivo** (valor, artigo, data, caixa marcada): ler a
  imagem da página no PDF original. A evidência diz "(leitura da imagem)".
- **Nunca inventar.** Sem evidência, o campo fica `null`.

## Um registro por auto

O registro é do auto indicado (`numero_ai`). Num processo com vários autos, só
entra o que se refere a esse auto.

## `auto` (tabela auto_infracao)

| Campo | Regra |
|---|---|
| `numero_ai`, `serie` | Como no auto: "024809-A" vira `numero_ai` "024809" e `serie` "A". Auto eletrônico (ex.: "K6V50CCO") não tem série. |
| `origem` | `ELETRONICO` (auto digital, código alfanumérico) ou `PAPEL` (formulário preenchido à mão ou datilografado). |
| `conhecimento_autoria` | `DESCONHECIDA` quando o auto diz autor desconhecido; senão `CONHECIDA`. |
| `autuado`, `alcunha` | Nome como está no auto. `alcunha` só se o documento trouxer apelido ou nome conhecido diferente do nome. |
| `tipo_documento`, `documento` | `CPF`, `CNPJ`, `RG`, `CNH`, `PASSAPORTE`, `RNM`, `DOC_ESTRANGEIRO`, `TITULO_ELEITOR`, `CERTIDAO_NASCIMENTO`, `OUTRO` ou `NAO_INFORMADO`. CPF/CNPJ **só dígitos**. |
| `indicador_estrangeiro` | `true` se o autuado é estrangeiro (documento estrangeiro, nacionalidade). |
| `tipo` | O tipo do auto no formato do GAIJUL, que junta as sanções com "/": `Multa Simples`, `Multa Simples/Apreensão`, `Advertência`, `Multa Diária` etc. |
| `valor_multa` | Valor **original lavrado** no auto, número: "R$ 5.000,00" vira 5000.0. Não o valor convalidado pelo Despacho Saneador (ex.: em dobro pelo art. 93) nem o fixado no julgamento: esses vão no julgamento. |
| `data_lavratura` | Data da lavratura do auto. |
| `artigo_1`, `artigo_2` | Enquadramento no Decreto 6.514/2008, formato `ART-91`. O principal em `artigo_1`; o subsidiário em `artigo_2`. Artigo de outra norma não entra. |
| `tipo_infracao` | A seção do Decreto 6.514/2008 a que o artigo principal pertence, como no GAIJUL: "Das Infrações Contra a Fauna", "Das Infrações Contra a Flora", "Das Infrações Cometidas Exclusivamente em Unidades de Conservação" etc. Só se o documento disser, ou se o artigo for inequívoco. |
| `desc_ai` | A descrição da infração como está no auto, literal. |
| `desc_sancao` | A descrição das sanções e bens ("Ficam apreendidos: …") como está no auto, literal. |
| `nome_uc` | Nome da unidade de conservação **como escrito no documento** ("Parna Chapada dos Veadeiros", "PARQUE NACIONAL DE CAPARAÓ"). O casamento com o nome oficial do CNUC fica para a padronização. |
| `municipio`, `uf` | Município e UF do local da infração. |
| `area_marinha` | `true` se a infração foi no mar (mar territorial, águas jurisdicionais, atol), fora de município. |
| `ordem_fisc` | Número da ordem de fiscalização (ex.: "AM076781", "595165"). |
| `processo` | Número do processo, só dígitos. |
| `processos_adicionais` | Outros processos do **mesmo auto**, só dígitos (ex.: processo anterior, físico, apensado). |
| `reincidente` | `true` só se a decisão ou o relatório afirmar reincidência do autuado. |
| `observacao` | Fatos relevantes do auto que não cabem em outro campo (ex.: "auto duplicado com 0Z6VQRLU"). |
| `embargo`, `apreensao`, `demolicao`, `destruicao`, `guarda`, `multa` | `true` se a sanção ou medida foi aplicada no auto (no auto ou nos termos lavrados com ele). `false` só se o auto ou o parecer disser que não houve, com a caixa "Não" marcada ou texto. Caixa em branco sem mais nada: `null`. |
| `segredo_justica` | `true` se o processo for restrito ou sigiloso. |
| `prescrito` | `true` se algum documento reconhece a prescrição. |
| `data_decisao_prescricao` | Data da assinatura da decisão que a reconheceu. |
| `numero_decisao_prescricao` | **Nº SEI do documento** dessa decisão. |

## `termos` (tabela termo)

- **Um item por termo lavrado com o auto:** embargo, apreensão, demolição,
  destruição/inutilização, guarda, fiscalização ou multa.
- **`tipo_termo`:** `EMBARGO`, `APREENSAO`, `DEMOLICAO`, `FISCALIZACAO`,
  `DESTRUICAO`, `GUARDA` ou `MULTA`.
- **`codigo`:** o número ou código do termo, como está nele (ex.: "MYJGDXQ7",
  "02242-A"). O número do relatório de fiscalização não é termo de fiscalização.
- **`emitido_em`:** data de emissão do termo, quando houver.

## `julgamentos` (tabela julgamento)

Um item por instância julgada, `instancia` 1 ou 2.

### Quem é cada instância

- **1ª instância:** decisão da autoridade julgadora de primeira instância, que é o
  Gerente Regional (GR1 a GR5) ou a EJUNI. Títulos típicos:
  - "Julgamento - 1ª Instância";
  - "Decisão de Julgamento 1º Instancia";
  - "Termo de Julgamento".

  Antes das GRs, julgava a Coordenação Regional (CR) ou o colegiado dela.
- **2ª instância:** decisão da Presidência do ICMBio ou da DIMAN (Diretoria de
  Criação e Manejo de Unidades de Conservação) sobre o recurso. Títulos típicos:
  - "Decisão de Julgamento em 2° instância";
  - "Decisão" assinada pelo Presidente ou pelo Diretor.
- **"Decisão de Recurso" assinada pela autoridade de 1ª não é julgamento de 2ª.**
  É o juízo de reconsideração. Se ela mudar o resultado (ex.: cancela o auto), o
  julgamento de 1ª continua o da decisão original e a mudança vai, com o nº SEI,
  na `observacao` desse julgamento.
- **Minuta, Proposta, Relatório Circunstanciado e Parecer não são decisão.** Servem
  de apoio. Se só houver a minuta, preencher com `confianca` "baixa" e dizer isso
  na `observacao`.
- **O Resumo da Coordenação de Arrecadação** traz data, GR, valor julgado, artigo e
  nº SEI da decisão. É boa evidência, mas a decisão assinada prevalece.
  Divergência entre os dois vai para as `observacoes` do registro.

### Campos

| Campo | Regra |
|---|---|
| `resultado` | Um valor de `RESULTADOS` (abaixo). Se nenhum descrever o caso, **pode criar uma categoria nova**, em maiúsculas e curta, no mesmo padrão (ex.: `HOMOLOGADO MAJORADO`), explicada na `observacao`; a padronização vem depois. `EM JULGAMENTO` e `DECISÃO RECORRIDA` são marcadores do GAIJUL: **não usar**. Sem decisão encontrada, não há julgamento daquela instância. |
| `data_julgamento` | Data da **assinatura da autoridade julgadora** na decisão, e não a da minuta, da notificação ou da publicação. Com vários signatários, vale a última assinatura. Decisão de papel: a data escrita nela. |
| `observacao` | Começa com `Decisão SEI nº <nº> (<título>)`, ou `Volume SEI nº <nº>, p. <página>` quando a decisão está dentro de um volume digitalizado. Depois, o dispositivo em uma ou duas frases. É aqui que fica o nº do documento da decisão. |
| `unidade_julgamento` | A unidade julgadora **como escrita no documento** ("GERÊNCIA REGIONAL 4", "GR 3", "EIJAI", "Coordenação Regional 8 - Colegiado de Julgamento", "PRESIDÊNCIA"). Não converter para o vocabulário do GAIJUL (`GR4`, `EJUNI`, `Presidência do ICMBio`): a padronização vem depois da coleta. |
| `artigo_1`, `artigo_2` | Só se a decisão **mudou** o enquadramento do auto (formato `ART-66`); se manteve, `null`. |
| `mudanca_enquadramento` | A justificativa do reenquadramento, quando houver. |
| `situacao_embargo`, `situacao_apreensao` | O que a decisão fez com a medida, em `SITUACOES_MEDIDA`. "Homologamos o embargo" vira `MANTIDO`; o embargo levantado vira `LEVANTADO`. Decisão que não trata da medida: `null`. |
| `valor_multa` | Só se a decisão fixou valor diferente do lavrado (multa anulada = 0). Se manteve, `null`. |
| `processo_decisao` | **Sempre `null`.** O processo já está em `auto.processo`; o nº do documento vai na `observacao`. |

### Resultados (`RESULTADOS`, vocabulário do GAIJUL)

| Resultado | Quando usar |
|---|---|
| `HOMOLOGADO` | A decisão homologa ou mantém o auto e as sanções, sem mudar a multa. |
| `HOMOLOGADO PARCIALMENTE` | Mantém o auto, mas cancela parte das sanções ou reduz a multa (inclusive quando a redução veio de despacho saneador adotado pela decisão). |
| `HOMOLOGADO MAJORADO` | Mantém o auto e aumenta a multa (agravante, reincidência, dobro do art. 93, art. 129). |
| `ANULADO` | O auto é anulado. |
| `CANCELADO` | O auto é cancelado. |
| `PRESCRITO` | A decisão reconhece a prescrição. Preencher também os campos de prescrição do auto. |
| `MULTA CONVERTIDA EM ADVERTÊNCIA`, `ADVERTÊNCIA` | Conforme o texto da decisão. |
| `CONCILIAÇÃO FRUTÍFERA`, `CONCILIAÇÃO INFRUTÍFERA`, `ADESÃO À SOLUÇÃO LEGAL` | Quando é isso que encerra a fase. |
| `RECURSO INADMITIDO` | Na 2ª, quando o recurso não é conhecido (intempestivo etc.). |
| `DESERTA`, `EXTINÇÃO DE PUNIBILIDADE`, `AUTO SUBSTITUÍDO`, `JULGAMENTOS ANULADOS`, `SUSPENSO`, `SUSPENSO POR DECISÃO JUDICIAL` | Quando o texto disser isso. |

## `extras` (sem campo no GAIJUL): desligado por enquanto

**Não preencher `extras` nesta fase** (`"extras": []`), para economizar leitura. A
coleta fica só na estrutura do GAIJUL. Fatos que mudam a leitura de um campo
(reconsideração que cancela, divergência entre documentos) vão, em uma frase, na
`observacao` do julgamento ou nas `observacoes` do registro.

Quando for religado, cada item terá `assunto`, `descricao` curta, `data` e `sei`.
Assuntos:

| Assunto | O que registrar |
|---|---|
| `transito_em_julgado` | A data em que a decisão transitou em julgado, como a certidão informa, e não a data de assinatura da certidão. |
| `conciliacao` | Audiência e resultado. |
| `adesao_conversao` | Adesão à solução legal, conversão da multa, termo de compromisso. |
| `pagamento` | Pagamento, parcelamento, quitação, inscrição em dívida ativa ou CADIN. |
| `acao_judicial` | Processo judicial, liminar, sentença. |
| `reconsideracao` | Decisão de reconsideração da autoridade de 1ª, e o efeito dela. |
| `recurso` | Recurso apresentado, prazo, intempestividade. |
| `divergencia_documentos` | Documentos que se contradizem (datas, valores, nomes). |
| `outro` | Qualquer outra informação útil. |

## Evidências e observações

- **Uma evidência por valor preenchido.** O `campo` é o caminho do valor:
  - `auto.valor_multa`;
  - `termos[0]`;
  - `julgamentos[0].resultado`;
  - `extras[2]`.
- **Conteúdo da evidência:** `sei` e `titulo` do documento, `pagina` (quando o
  documento é PDF) e o `trecho` literal e curto (até ~300 caracteres) que sustenta
  o valor.
- **`confianca` de cada evidência:**
  - `alta`: o documento diz literalmente;
  - `media`: exige interpretação;
  - `baixa`: veio de minuta, de OCR ruim ou de documento indireto.
- **`observacoes`** (do registro): conflitos, o que falta e onde provavelmente
  está, e casos fora das regras.
- **`fontes_lidas`:** nº SEI de todos os documentos lidos.

## Formato

- Datas em `AAAA-MM-DD`.
- Valores como número, com ponto decimal.
- Um arquivo JSON por auto, validado pelo modelo `Registro`
  (`uv run omnius gabarito` confere todos e aponta valor sem evidência).
