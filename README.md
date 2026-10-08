# Omnius

Coleta do SEI (Sistema Eletrônico de Informações) do ICMBio para completar os
autos de infração do GAIJUL: para cada processo dos autos, acha no SEI as
decisões de 1ª e 2ª instância, os termos e os dados do auto, e monta um dataset
com a mesma estrutura das tabelas do GAIJUL (`auto_infracao`, `termo`,
`julgamento`), com a evidência de cada valor.

A coleta é por HTTP simples, sem navegador. O caminho pelas telas do SEI está em
[`docs/reconhecimento-sei.md`](docs/reconhecimento-sei.md).

## Pipeline

| Etapa | Comando | Saída |
|---|---|---|
| 1. Árvore de cada processo | `omnius arvore --limite 0 --paralelo 48` | índice dos documentos em `dados/omnius.sqlite3` |
| 2. Documentos-chave | `omnius documentos --todos --sem-digitalizacao --paralelo 24 --limite-mb 10` | `dados/documentos/<processo>/` |
| 3. OCR dos PDFs só com imagem | `omnius ocr` | `.txt` ao lado do PDF |
| 4. Pacote e regex | `omnius processar --paralelo 8` | `dados/pacotes/`, `dados/extracao/regex/` |
| 5. Leitura pelo Claude Code | agentes por lote, ver [`docs/operacao.md`](docs/operacao.md) | `dados/extracao/claude/` |
| 6. Leitura em massa (Haiku) | agentes por lote, ver [`docs/operacao.md`](docs/operacao.md) | `dados/extracao/haiku/` |
| 7. Placar e painel | `omnius metas`, `omnius visualizar` | `dados/extracao/metas.csv`, `dados/visualizacao/autos.html` |

As regras de preenchimento do dataset estão em [`docs/gabarito.md`](docs/gabarito.md).
O passo a passo da operação, com os limites medidos do SEI e como medir a
extração, está em [`docs/operacao.md`](docs/operacao.md).

## Ambiente local

O projeto fica em `D:\ICMBio\omnius`, porque os dados ocupam dezenas de GB.

Requer Python 3.12+, [uv](https://docs.astral.sh/uv/) e, para o OCR, Docker com a
imagem `jbarlow83/ocrmypdf`. As variáveis ficam no `.env`, fora do git, gerado a
partir do 1Password (item `omnius`, cofre `Desenvolvimento`, seção `dev`):

```powershell
montar-env.ps1
uv sync
```

O `.env.example` lista as variáveis esperadas, sem valores:

- `SEI_USUARIO` e `SEI_SENHA`: o login do SEI é de quem supervisiona a coleta;
- `GAIJUL_DATABASE_URL`: a lista de processos sai do Postgres local do GAIJUL,
  só para leitura;
- `SEI_UNIDADE` e `SEI_UNIDADES_EXTRA`: a unidade da coleta e as unidades
  tentadas quando um documento vem restrito.

## Comandos

```powershell
uv run omnius --help
```

| Comando | Para quê |
|---|---|
| `login` | Testa o login e a troca para a unidade |
| `arvore` | Pesquisa os processos e grava a árvore (`--paralelo`, `--refazer erro`, `--amostra`) |
| `reprocessar` | Relê as árvores guardadas, sem ir ao SEI, depois de mudar a leitura ou a classificação |
| `validar` | Relatório da coleta das árvores |
| `documentos` | Baixa as peças selecionadas (`--todos`, `--sem-digitalizacao`, `--limite-mb`, `--paralelo`) |
| `ocr` | OCR em Docker dos PDFs sem texto |
| `referencias` | Exporta do GAIJUL a lista oficial de UCs |
| `pacotes` / `processar` | Monta o texto de cada processo e roda a regex |
| `amostra` | Sorteia a amostra fixa de 50 autos e exporta o GAIJUL dela |
| `gabarito` | Valida registros contra o esquema (`--pasta` para qualquer pasta) |
| `regex` | Mede a regex contra o gabarito e a leitura |
| `llm` | Extração com LLM via OpenRouter (pronta, parada por decisão) |
| `visualizar` | Painel `dados/visualizacao/autos.html`: uma linha por auto do GAIJUL, andamento da coleta, confiança de cada valor e comparação com o GAIJUL (só leitura) |
| `metas` | Placar de completude e confiança alta por campo, com o histórico das rodadas |
| `comparar` / `conferencia` | Comparação com o GAIJUL e página de conferência |
| `correcoes` | Correções locais de número, série e origem do auto (firmeza alta), mostradas no painel; nada vai para o GAIJUL |

## Testes

```powershell
uv run pytest
```

Os testes usam páginas sintéticas no formato do SEI, com dados fictícios.

## Dados

O SEI tem dado pessoal (nomes, CPF, endereços). Nada do que o crawler baixa
entra no git: `dados/` e `logs/` estão no `.gitignore`.
