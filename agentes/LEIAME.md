# Agentes de extração

Definições para modelos preencherem um auto de infração na estrutura do GAIJUL,
a partir das peças do processo baixadas pelo omnius (`dados/documentos/<processo>/`).

| Arquivo | O que é |
|---|---|
| `gaijul-registro.schema.json` | JSON Schema (draft 2020-12) de um auto: `auto`, `termos`, `julgamentos` e `observacoes`. Espelha as tabelas `auto_infracao`, `termo` e `julgamento`, sem campo novo. |
| `extrator-gaijul.agent.yaml` | Agente no formato do template *structured-extractor* (Haiku 5.5, effort low), com as regras de preenchimento no `system`. |

## Regras principais

- **Fontes:** só Auto de Infração, Relatório de Fiscalização, Resumo da COARR e
  Decisões. Fonte ausente é anotada em `observacoes`.
- **Prioridade (`x-prioridade`):** 1 identificação do auto, 2 termos, 3 julgamentos.
- **Coleta literal:** todas as chaves são obrigatórias e o valor não encontrado é
  `null`. A padronização (UC, unidade julgadora, vocabulários) vem depois.
- `processo_decisao` não entra no schema: fica sempre nulo no GAIJUL.

As regras completas, com histórico, estão no gabarito do tratamento:
`C:\Users\matfm\ICMBio\gaijul-arquivo\2026-10-08-omnius-tratamento\docs\gabarito.md`.

## Validar uma saída

```powershell
uv run --with jsonschema python -c "import json,sys,jsonschema; jsonschema.Draft202012Validator(json.load(open('agentes/gaijul-registro.schema.json',encoding='utf-8'))).validate(json.load(open(sys.argv[1],encoding='utf-8'))); print('ok')" saida.json
```
