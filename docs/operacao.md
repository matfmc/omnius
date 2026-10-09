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

## Depois da coleta

O tratamento dos dados coletados (regex, leituras por agentes, painel, metas,
correções da chave e ETL para o GAIJUL) foi feito ad hoc nas rodadas 1 e 2 e saiu
do app em 2026-10-08. O código está na tag `tratamento-2026-10-08`, a documentação
em `C:\Users\matfm\ICMBio\gaijul-arquivo\2026-10-08-omnius-tratamento` e os dados continuam em `dados/`.
