# Omnius

Crawler e scraper de dados do SEI (Sistema Eletrônico de Informações) do ICMBio:
navega pelos processos e documentos e extrai os dados para uso em análises e
em outros sistemas do ICMBio.

> [!CAUTION]
> **Só a unidade CIAM, sem exceção.** Abrir um auto no SEI dispara para a unidade
> o alerta de que alguém abriu o processo. O Omnius nunca abre processo nem baixa
> documento em outra unidade: a sigla é fixa no código (`UNIDADE_PERMITIDA` em
> [`src/omnius/sei.py`](src/omnius/sei.py)), a troca para outra unidade é
> recusada e o `.env` que pedir outra para a execução. Documento restrito na CIAM
> fica `restrito`; não se tenta outra unidade para abri-lo.

## Situação

Primeira etapa: para cada processo dos autos do GAIJUL, pesquisar no SEI e gravar
a árvore de documentos, já com uma classificação preliminar pelo título (decisões
de 1ª e 2ª instância, recurso, trânsito em julgado, embargo, digitalização). Depois
vêm o download das decisões, o OCR das digitalizações e a extração dos campos.

A coleta é por HTTP simples, sem navegador. O caminho pelas telas do SEI está em
[`docs/reconhecimento-sei.md`](docs/reconhecimento-sei.md).

## Ambiente local

Requer Python 3.12+ e [uv](https://docs.astral.sh/uv/). As variáveis ficam no
`.env`, fora do git, gerado a partir do 1Password (item `omnius`, cofre
`Desenvolvimento`, seção `dev`):

```powershell
montar-env.ps1
uv sync
```

O `.env.example` lista as variáveis esperadas, sem valores. O login do SEI
(`SEI_USUARIO`, `SEI_SENHA`) é de quem supervisiona a coleta; a lista de processos
sai do Postgres local do GAIJUL (`GAIJUL_DATABASE_URL`, só leitura).

## Uso

```powershell
uv run omnius login                         # testa o login e a troca para a CIAM
uv run omnius arvore --limite 200 --aleatorio
uv run omnius arvore --numero 02127.003124/2024-21
uv run omnius arvore --refazer erro         # tenta de novo os que deram erro
uv run omnius arvore --limite 0 --paralelo 12   # todos, com 12 sessões do SEI
uv run omnius reprocessar                   # relê as árvores guardadas, sem ir ao SEI
uv run omnius validar                       # relatório em dados/relatorios/
```

### Amostra, documentos e gabarito

```powershell
uv run omnius amostra       # sorteia 50 autos estratificados e exporta o GAIJUL deles
uv run omnius arvore --amostra
uv run omnius documentos    # baixa os documentos-chave e extrai o texto
uv run omnius ocr           # OCR (Docker, ocrmypdf) dos PDFs só com imagem
uv run omnius gabarito      # valida os JSON do gabarito (dados/gabarito/)
uv run omnius comparar      # gabarito x GAIJUL, campo a campo
uv run omnius conferencia   # página HTML para conferir o gabarito à mão
```

A conferência fica em `dados/comparacao/conferencia.html`. Abre direto do disco
ou pelo servidor local `conferencia` do `.claude/launch.json` (só em 127.0.0.1,
porque os dados são do processo). As respostas ficam no navegador; o botão
"Exportar respostas" gera o CSV.

- **Dataset:** um registro por auto, com as colunas da `vw_auto_completo` do GAIJUL
  ([`src/omnius/esquema.py`](src/omnius/esquema.py)) e a evidência de cada campo.
  As regras de preenchimento estão em [`docs/gabarito.md`](docs/gabarito.md).
- **Documentos baixados:** ficam em `dados/documentos/<processo>/`, com o original,
  o `.txt` e um `indice.json` da árvore.
- **Acesso restrito:** documento que a CIAM não pode abrir fica com status
  `restrito`. Não se tenta outra unidade.
- **OCR:** precisa do Docker e da imagem `jbarlow83/ocrmypdf`.

- A coleta retoma de onde parou: o estado fica em `dados/omnius.sqlite3`, e só os
  processos pendentes voltam ao SEI.
- Se a sessão cair, o login é refeito sozinho.
- Uma rodada para depois de 5 erros seguidos (`--max-erros-seguidos`).
- Entre requisições há uma pausa de 0,2 s (`OMNIUS_PAUSA`).
- Cada processo vira uma linha na tela e um evento em `logs/omnius-AAAA-MM-DD.jsonl`.
- O HTML bruto da árvore fica em `dados/brutos/arvore/<processo>.json.gz`, para
  reprocessar sem voltar ao SEI.

## Testes

```powershell
uv run pytest
```

Os testes usam páginas sintéticas no formato do SEI, com dados fictícios.

## Dados

O SEI tem dado pessoal (nomes, CPF, endereços). Nada do que o crawler baixa
entra no git: as pastas de saída estão no `.gitignore`.
