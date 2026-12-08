# Decisão de julgamento de primeira instância no SEI

Guia da inclusão de decisões pelo Omnius (`incluir-documento`). É o único comando que
escreve no SEI; os demais só leem e baixam.

## Caminho validado

1. Entre no SEI pela caixa em que o documento deve ser criado. No piloto, a caixa foi
   **EI CT Itaituba**.
2. Abra o processo pelo número completo. Na barra de ações do processo, selecione
   **Incluir Documento** e depois **Exibir todos os tipos**.
3. Selecione **Decisão de Julgamento 1º Instancia**, que é o rótulo na lista do ICMBio.
4. Em **Gerar Documento**, confira o processo e o nível de acesso indicado para a rodada.
   No piloto, usou-se **Público**. O primeiro **Salvar** cria o documento interno e
   atribui a numeração. A partir desse ponto, retome pela decisão na árvore.
5. No documento criado, abra **Editar Conteúdo**. Na janela do editor, use a seção
   **Corpo do Documento** e preserve o título numerado do modelo. Preencha a tabela de
   identificação e insira o texto no parágrafo abaixo dela.
6. Use **Salvar** no editor. Reabra o documento na árvore para conferir o número no
   título, a correspondência com o processo, o texto e a formatação.

O piloto criou uma decisão numerada no título (ex.: `2/2026`), com o identificador SEI
entre parênteses na árvore. Foi salva sem assinatura. A geração ou exportação do PDF pelo
SEI ainda precisa ser testada.

## Como preparar o conteúdo

- Use a decisão de exemplo como referência de estrutura e formatação. Associe cada minuta
  ao seu processo pelo número completo.
- Confira os termos na árvore e leia a descrição no próprio termo. Em documento
  digitalizado, confira a imagem. Use o relatório de fiscalização ou o auto de infração
  para confirmar dados quando necessário.
- Preencha a tabela com os dados aplicáveis. No piloto, o rótulo do campo **AUTO DE
  INFRAÇÃO** virou **TERMO DE EMBARGO**, com o código do termo, e o dispositivo tratou da
  homologação do embargo.
- Use **negrito** na identificação dos termos e da equipe julgadora. Use *itálico* em toda
  descrição citada. Mantenha o relato restrito aos termos e às informações necessárias à
  decisão.
- O DOCX consolidado serve como fonte de consulta. A extração automática das minutas do
  DOCX ainda está pendente.

## Instruções de preenchimento (referência)

O preenchimento que funcionou no piloto, com a tabela e a formatação acima, está em
[`scripts/referencia/preencher-decisao-1a-instancia.cjs`](../scripts/referencia/preencher-decisao-1a-instancia.cjs).
O `--gravar` segue os mesmos passos, em Python (`src/omnius/inclusao.py`, função
`preencher`). O script fica como a receita original; o cabeçalho dele descreve cada passo.

## Entrada pelo Omnius

Na pasta do Omnius, use `--unidade` para a caixa de criação (obrigatória neste comando) e
`--tipo` para o tipo de documento. Sem `--gravar`, o comando só confere o caminho até o
formulário **Gerar Documento** e para antes de salvar.

Um processo:

```powershell
uv run omnius --unidade "EI CT Itaituba" incluir-documento --processo 99999.999999/2026-99 --tipo "Decisão de Julgamento - 1ª Instância"
```

Uma lista: `processos.txt` em UTF-8, um número por linha, com a máscara do SEI ou só os 17
dígitos. Números repetidos são recusados.

```powershell
uv run omnius --unidade "EI CT Itaituba" incluir-documento --lista processos.txt --tipo "Decisão de Julgamento - 1ª Instância"
```

Cada processo conferido ou criado, e cada erro, vai para o log do dia em `logs/` (evento
`inclusao`).

### Gravação

`--gravar --minutas PASTA` cria o documento e preenche o modelo. Requer o Microsoft Edge e
a dependência opcional (`uv sync --extra inclusao`). Informe `--acesso publico|restrito|sigiloso`
e, quando o formulário exigir, `--hipotese` com o rótulo do SEI.

A pasta tem um TXT UTF-8 por processo, nomeado pelos 17 dígitos (ex.:
`99999000001202611.txt`). O primeiro bloco é a tabela; os blocos seguintes, separados por
linha em branco, são os parágrafos:

```text
PROCESSO 99999.000001/2026-11
INTERESSADO: AUTOR NÃO IDENTIFICADO
TERMO DE EMBARGO: ABCD1234
UNIDADE DE CONSERVAÇÃO: PARQUE NACIONAL FICTÍCIO

Trata-se de processo administrativo instaurado [...] a partir do Termo de Embargo ABCD1234 [...]:

“Descrição da infração copiada do termo.”

Decide-se pela homologação do Termo de Embargo ABCD1234. [...]

Equipe de Julgamento Unificada de Primeira Instância
EJUNI/CGPRO/ICMBio
```

- A linha `PROCESSO` tem de ser a do processo do arquivo; minuta trocada é recusada antes
  de ir ao SEI. Todas as minutas do lote são lidas antes do login.
- Sem `CPF`, a tabela recebe `-------`, como no piloto.
- As linhas que começam com `TERMO` (ex.: `TERMO DE EMBARGO`, `TERMOS DE APREENSÃO`) vão
  juntas para a linha **AUTO DE INFRAÇÃO** do modelo, com o rótulo trocado. Vários códigos
  na mesma linha ficam separados por `;`.
- Linhas seguidas num mesmo bloco ficam no mesmo parágrafo, com quebra de linha.
- Formatação, pelas regras do piloto: o parágrafo que começa com aspas vai em *itálico*;
  a assinatura (`Equipe de Julgamento...`, `EJUNI/...`) vai em **negrito**; cada menção
  `Termo de <tipo> <código>` dos termos da tabela e o nome da *Equipe de Julgamento
  Unificada de Primeira Instância*, onde aparecerem, vão em **negrito**. A formatação é ligada
  e desligada durante a digitação: o editor do SEI não aceita seleção feita depois por
  JavaScript.

O número da decisão vem do modelo do SEI. Depois de salvar, o comando baixa o documento e
confere o número no título, cada valor da tabela, cada parágrafo, o itálico e o negrito.
Só então a inclusão fica `ok` no banco.

### Quando algo dá errado

Antes do primeiro **Salvar**, a tentativa fica reservada no banco (`dados/omnius.sqlite3`,
tabela `inclusao`), e a mesma combinação processo + tipo não é tentada de novo. Use sempre
a mesma pasta de dados.

O lote para no primeiro erro. Se o **Salvar** já tiver sido enviado, confira a árvore
antes de repetir.

Quando a decisão foi criada mas o preenchimento parou (o documento ficou com o modelo
vazio), rode o mesmo comando com `--retomar`. Ele abre **Editar Conteúdo** nessa decisão e
preenche, sem criar outra nem consumir outro número. Só funciona se a tentativa foi do
Omnius (reserva `em_conferencia` no banco) e se a tabela e o corpo ainda estão vazios: o
Omnius não sobrescreve o que alguém já escreveu.

Para continuar o lote, prepare uma lista só com os processos pendentes.
