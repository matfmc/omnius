# Omnius

Crawler do SEI (Sistema Eletrônico de Informações) do ICMBio: navega pelos
processos, grava a árvore de documentos, baixa as peças que interessam e extrai o
texto (com OCR quando o PDF é só imagem). O primeiro alvo são os processos dos
autos de infração do GAIJUL.

A coleta é por HTTP simples, sem navegador. O caminho pelas telas do SEI está em
[`docs/reconhecimento-sei.md`](docs/reconhecimento-sei.md).

O app só coleta. O tratamento do que foi coletado (regex, leituras, painel,
correções e cargas para o GAIJUL) é trabalho à parte; o das rodadas 1 e 2 está
documentado em `C:\Users\matfm\ICMBio\gaijul-arquivo\2026-10-08-omnius-tratamento\`,
com o código na tag `tratamento-2026-10-08`.

## Pipeline

| Etapa | Comando | Saída |
|---|---|---|
| 1. Árvore de cada processo | `omnius arvore --limite 0 --paralelo 48` | índice dos documentos em `dados/omnius.sqlite3`, HTML bruto em `dados/brutos/` |
| 2. Documentos selecionados | `omnius documentos --todos --sem-digitalizacao --paralelo 24 --limite-mb 10` | `dados/documentos/<processo>/` |
| 3. OCR dos PDFs só com imagem | `omnius ocr` | `.txt` ao lado do PDF |

O passo a passo da operação, com os limites medidos do SEI, está em
[`docs/operacao.md`](docs/operacao.md).

## Ambiente local

O projeto fica em `D:\ICMBio\omnius`, porque os dados ocupam centenas de GB.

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
| `arvore` | Pesquisa os processos e grava a árvore (`--paralelo`, `--refazer erro`, `--numero`) |
| `reprocessar` | Relê as árvores guardadas, sem ir ao SEI, depois de mudar a leitura ou a classificação |
| `validar` | Relatório da coleta das árvores em `dados/relatorios/` |
| `documentos` | Baixa as peças selecionadas (`--todos`, `--lista`, `--sem-digitalizacao`, `--limite-mb`, `--paralelo`) |
| `ocr` | OCR em Docker dos PDFs sem texto |

## Testes

```powershell
uv run pytest
```

Os testes usam páginas sintéticas no formato do SEI, com dados fictícios.
