# Revisão da chave pelo Opus (lote 1 da rodada 2)

O Haiku 5.5 leu os casos pela API e propôs uma decisão por chave
(`dados/tratamento/chave/leitura/haiku/<processo>.json`). Em parte dos casos
também há a leitura de um agente Opus (`leitura/a/<processo>.json`). A revisão
confere essas propostas no próprio SEI e corrige o que estiver errado.

Siga as regras de [`leitura-chave.md`](leitura-chave.md): as fontes, os cuidados,
o formato da saída e o vocabulário de `decisao`. Além delas:

- Leia o caso e as peças como numa leitura nova. **A proposta do Haiku é uma
  pista, não uma fonte**: confira cada evidência citada (SEI, trecho, imagem) e
  procure a que falta.
- Quando houver duas leituras que discordam, diga qual está certa e por quê, na
  `justificativa`.
- Mantenha a decisão do Haiku só se você mesmo achar a evidência que a
  sustenta. Se a evidência não basta, a decisão é `indeterminado`, mesmo que o
  Haiku tenha dado `alta`.
- Acrescente `"revisao": "confirma"`, `"corrige"` ou `"indeterminado"` em cada
  decisão, comparando com a proposta do Haiku.

Saída: um JSON por caso em
`dados/tratamento/chave/leitura/opus-rev/<processo>.json` (revisão pela API) ou `leitura/haiku-rev/<processo>.json` (revisão por agente), conforme o pedido.

**Só grave os arquivos dos processos do seu lote**, um por um, pelo nome exato.
Nunca use curinga (`*.json`) para ler e regravar a pasta de saída: outros agentes
gravam nela ao mesmo tempo.
