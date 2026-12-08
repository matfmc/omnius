# Omnius

Crawler do SEI (Sistema Eletrônico de Informações) do ICMBio: navega pelos
processos, grava a árvore de documentos, baixa as peças que interessam e extrai o
texto (com OCR quando o PDF é só imagem). O primeiro alvo são os processos dos
autos de infração do GAIJUL.

A coleta é por HTTP simples, sem navegador. O caminho pelas telas do SEI está em
[`docs/reconhecimento-sei.md`](docs/reconhecimento-sei.md).

O app coleta; a exceção é `incluir-documento`, que cria documentos internos (ver
[Inclusão de documentos](#inclusão-de-documentos-internos)). O tratamento do que foi coletado (regex, leituras, painel,
correções e cargas para o GAIJUL) é trabalho à parte; o das rodadas 1 e 2 está
documentado fora deste repositório, com o código na tag `tratamento-2026-10-08`.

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
- `SEI_UNIDADE` e `SEI_UNIDADES_EXTRA`: a caixa (unidade) da coleta e as unidades
  tentadas quando um documento vem restrito.

Sem login no `.env`, os comandos que vão ao SEI pedem usuário e senha na janela a
quem supervisiona, e não gravam o que foi digitado.

## Caixa em uso

O Omnius navega no SEI por uma caixa (unidade). O padrão é a caixa de trabalho de quem usa,
`SEI_UNIDADE` no `.env` (sem ela, **Auto de Infração**). Outra caixa só por escolha
explícita, com `--unidade` antes do comando:

```powershell
uv run omnius --unidade "EI CT Itaituba" caixa
```

Todo comando que vai ao SEI mostra a caixa em uso na primeira linha e a grava no log.
Fora da padrão ele avisa: o que a sessão vê e consegue abrir muda com a caixa.

**Aviso: o Omnius simula uma pessoa navegando.** Ele usa o login de quem supervisiona e pede ao
SEI as mesmas telas que essa pessoa abriria: login, troca de caixa, Controle de Processos, árvore,
andamentos e download dos documentos. Tudo o que acontece quando uma pessoa navega naquele
processo também acontece com o Omnius. O acesso fica registrado em nome dela, o processo pode
ficar como visualizado na caixa usada, e caixas com automatizações (distribuição automática,
controle de prazo, filas que andam quando o processo é aberto) podem reagir e gerar conflitos.
Ele não assina nem tramita. Só `incluir-documento --gravar` inclui e edita documento; os demais
comandos só leem e baixam. Antes de rodar numa caixa com automatização, combine com a equipe dela.

## Comandos

```powershell
uv run omnius --help
```

| Comando | Para quê |
|---|---|
| `config` | Mostra a configuração em vigor, sem segredos, e a publica para o painel web |
| `login` | Testa o login e a troca para a caixa em uso |
| `caixa` | Lista os processos abertos na caixa (Controle de Processos), sem abrir nenhum; `--eventos` dá a saída em JSONL |
| `arvore` | Pesquisa os processos e grava a árvore (`--paralelo`, `--refazer erro`, `--numero`, `--lista arquivo`, `--resumido`) |
| `historico` | Abre cada processo de `--lista` e guarda o histórico completo, os andamentos (`--paralelo`, `--refazer`) |
| `reprocessar` | Relê as árvores guardadas, sem ir ao SEI, depois de mudar a leitura ou a classificação |
| `validar` | Relatório da coleta das árvores em `dados/relatorios/` |
| `documentos` | Baixa documentos (`--todos`, `--lista`, `--sem-digitalizacao`, `--limite-mb`, `--paralelo`, `--selecao gaijul\|tudo`, `--sem-unidades-extra`, `--resumido`) |
| `ocr` | OCR em Docker dos PDFs sem texto |
| `incluir-documento` | Confere a inclusão de um documento interno por processo (`--tipo`, `--processo`, `--lista`); com `--gravar --minutas`, cria e preenche. Exige `--unidade` |

## Lista de uma caixa

`omnius caixa` percorre as páginas do Controle de Processos da caixa em uso e grava a
lista em `dados/caixas/<caixa>/processos-<data-hora>.json` e o HTML bruto em
`dados/brutos/controle/`. A sessão fica travada nessa tela: qualquer outro pedido,
inclusive abrir um processo, é recusado antes de sair para a rede. No fim, o total lido
tem de bater com o que o SEI declara; se não bater, o comando sai com código 2.

A tela precisa estar em "Visualização detalhada" e "Ver todos os processos". São
preferências do usuário no SEI, e o Omnius não as muda: ele para e avisa.

## Acompanhamento ao vivo

Os comandos `caixa`, `arvore` e `documentos` contam o andamento no diário
(`logs/eventos-<data>.jsonl`, pelo `src/omnius/diario.py`), que o painel web
[Corrin](https://github.com/matfmc/corrin) lê para mostrar a rodada numa página, só de
leitura. Sem o painel, nada muda: o diário é só mais um arquivo de log.

No painel o Omnius é o **motor**: não tem cartão de andamento, e sim uma faixa com a
configuração em vigor. Todo comando que vai ao SEI (e o `omnius config`) grava
`logs/motor.json` com a configuração geral, sem segredos: do login, só se está guardado.
Quando um agente o chama, o trabalho aparece no cartão do agente.

Na janela, `omnius caixa` mostra uma linha só, que se atualiza a cada página; `omnius arvore
--resumido` faz o mesmo por processo e deixa na janela só erros e não encontrados.

`omnius arvore --lista arquivo` coleta os processos de um arquivo (um por linha) e é
retomável: o que já tem árvore não volta ao SEI. Em 23/11/2026, 1.983 processos pela caixa
Auto de Infração, com 8 sessões, levaram 4 min 32 s (~7 processos/s). Quatro das oito sessões
tiveram o primeiro login recusado ("navegador precisa ser atualizado") e entraram na segunda
tentativa; os 4 processos que ficaram com erro vieram ao rodar de novo.

## Testes

```powershell
uv run pytest
```

Os testes usam páginas sintéticas no formato do SEI, com dados fictícios.

## Inclusão de documentos internos

`omnius incluir-documento` cria um documento interno (no piloto, a Decisão de Julgamento de
1ª instância) em cada processo de uma lista. Sem `--gravar`, só confere o caminho até o
formulário Gerar Documento e para antes de salvar:

```powershell
uv run omnius --unidade "EI CT Itaituba" incluir-documento --lista processos.txt --tipo "Decisão de Julgamento - 1ª Instância"
```

A caixa vem sempre de `--unidade`, nunca da padrão. Com `--gravar --minutas PASTA`
(requer `uv sync --extra inclusao` e o Microsoft Edge), cria o documento e preenche a
tabela e o corpo do modelo com a minuta de cada processo. A minuta chega com a formatação
marcada (`**negrito**`, `*itálico*`): as regras da decisão ficam no Agamemnon, que gera as
minutas, e o Omnius só executa e confere. A tentativa fica reservada no banco antes do Salvar, para
não criar documento repetido, e cada resultado vai para o log.

O caminho no SEI, a preparação das minutas, a gravação e o que fazer quando algo falha estão
no [guia de inclusão de decisões](docs/inclusao-decisoes-sei.md). As instruções de
preenchimento da decisão validadas no piloto ficam em
[`scripts/referencia/`](scripts/referencia/preencher-decisao-1a-instancia.cjs).
