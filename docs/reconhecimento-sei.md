# Reconhecimento do SEI do ICMBio

Mapa de como o Omnius chega aos dados em `sei.icmbio.gov.br`, levantado em
06/10/2026 com um usuário na unidade EJUNI (antes da regra de só usar a CIAM). Os exemplos usam números fictícios:
nada aqui identifica processo, autuado ou servidor.

## Conclusão

Tudo é alcançável por HTTP simples, com os cookies de uma sessão logada. Não
precisa de navegador automatizado nem de API: as páginas montam a árvore do
processo num array JavaScript fácil de ler por expressão regular.

## Sessão

- **Login:** `POST /sip/login.php?sigla_orgao_sistema=ICMBio&sigla_sistema=SEI&infra_url=L3NlaS8=`
  com `txtUsuario`, `pwdSenha`, `selOrgao=0` (ICMBio), `hdnAcao=2` e
  `hdnInfraPrefixoCookie`. Usuário e senha em texto, sem captcha nem segundo fator.
- **Links amarrados à sessão:** todo link do SEI carrega `infra_sistema`,
  `infra_unidade_atual` e `infra_hash`. O hash é calculado pelo servidor, então
  não se monta URL na mão: o crawler sempre segue os links que as páginas devolvem.
  Ao refazer o login, recomeça do processo atual.
- **Unidade:** a coleta roda **só na CIAM**. Abrir um auto (`procedimento_trabalhar`)
  dispara para a unidade atual o alerta de que alguém abriu o processo, então
  nenhuma outra unidade é usada (ver o aviso no README). O login cai na unidade
  padrão do usuário; antes de qualquer pesquisa o cliente troca para a CIAM com
  `GET acao=infra_trocar_unidade` (link `#lnkInfraUnidade` do topo) e `POST` no
  formulário `frmInfraSelecaoUnidade` com `selInfraUnidades=<id da unidade>`.
- **Codificação:** as páginas vêm em ISO-8859-1.

## Caminho de um processo

| Passo | Requisição | Tempo medido |
|---|---|---|
| Pesquisa | `POST` no `action` do formulário `frmProtocoloPesquisaRapida` com `txtPesquisaRapida=99999.999999/9999-99` | ~0,2 s |
| Processo | A pesquisa responde direto com `acao=procedimento_trabalhar`, com dois iframes: `ifrArvore` e `ifrVisualizacao` | |
| Árvore | `GET` no `src` do `ifrArvore` (`acao=procedimento_visualizar`) | ~0,3 s |
| Pastas | Um `POST` por pasta não carregada | ~0,2 s cada |
| Documento | `GET` no `src` do nó | ~0,15 s |

Processo não encontrado: a pesquisa devolve a tela de pesquisa avançada (título
`SEI - Pesquisa`), sem `ifrArvore`.

### Árvore

O HTML da árvore declara os nós assim:

```js
Nos[8] = new infraArvoreNo("DOCUMENTO","<id_documento>","PASTA4","<link>","ifrVisualizacao",
  "Julgamento - 1ª Instância 999 (099999999)","<tooltip>","svg/documento_interno.svg?11", ...);
Nos[8].src = 'controlador.php?acao=documento_visualizar&...&id_documento=<id>&...';
Nos[8].assinatura = '...';
```

- Argumentos usados: tipo (`PROCESSO`, `DOCUMENTO`, `PASTA`, `AGUARDE`), id, nó pai,
  link, alvo, título, tooltip e ícone.
- O ícone diz a natureza do documento: `documento_interno` (gerado no SEI, sai em
  HTML), `documento_pdf` (externo), `documento_formulario2`, `documento_email`,
  `documento_zip`, `documento_rar`, `documento_imagem`, `documento_cancelado`.
- `src` é o link do conteúdo.

### Pastas

Os processos vêm em pastas de 20 documentos. Só a última vem carregada; as outras
têm um nó `AGUARDE` e são declaradas assim:

```js
Pastas[1]['link'] = 'controlador.php?acao=procedimento_paginar&...&no_pai=PASTA1&pagina_hash=...';
Pastas[1]['protocolos'] = '<id>,<id>,...';
```

Para carregar a pasta, faz-se um `POST` no `link`, com `hdnPastaAtual=PASTA1` e
`hdnProtocolos=<a lista de protocolos>`. É o que o formulário `frmArvore` faz ao
clicar. A resposta traz os mesmos `Nos[...]` da pasta. Um `GET` no link devolve
corpo vazio.

### Documentos

- **Interno:** `text/html`, `Content-Disposition: inline; filename="<nº SEI>.html"`.
  Texto corrido com número do processo, número SEI, unidade, o dispositivo da
  decisão e o rodapé "Documento assinado eletronicamente por <nome>, <cargo>, em
  dd/mm/aaaa, às hh:mm".
- **Externo:** `application/pdf`, servido por `acao=documento_download_anexo`.

## O que apareceu na amostra

25 processos sorteados do GAIJUL, estratificados por ano de lavratura (2009 a 2026):

- **Encontrados:** 23 de 24 do sorteio aleatório. Os dois processos com ano 2099 no
  GAIJUL também não foram achados.
- **Tamanho:** de 5 a 86 documentos, com 2 a 6 requisições e 0,5 a 1,6 s para a
  árvore completa.
- **Títulos que identificam as decisões** (o número final varia):
  - `Julgamento - 1ª Instância`
  - `Termo de Julgamento - 1ª Instância`
  - `Decisão de Julgamento 1º Instancia`
  - `Proposta de Decisão Julgamento – 1ª Instância` (proposta, não decisão)
  - `Decisão de Recurso`
  - `Decisão de Julgamento em 2° instância`
  - `Minuta de Decisão…` (minuta, não decisão)
  - `Decisão`
  - `Certidão de Trânsito em Julgado - 2° instância`
  - `Certidão Trânsito em Julgado 1ª Instância`
  - `Termo de Embargo`
  - `Requerimento de baixa de embargo`
  - `Dossiê Sapiens- Prescrito`

  As variações de grafia (1ª/1º, °, travessão) pedem uma lista de padrões, e não um
  título fixo.
- **Processos de papel:** entram no SEI como uma "Digitalização de Processo" ou
  como o memorando de abertura em PDF, seguido do "Termo de Encerramento de Trâmite
  Físico". As decisões ficam dentro desse PDF.
  - Tamanho: 18 a 24 MB, com 70 a 170 páginas.
  - Alguns PDFs já têm camada de texto (fontes no PDF); outros são só imagem e
    precisam de OCR.

## Volume estimado

São cerca de 39 mil processos distintos no GAIJUL.

- **Árvores:** ~1 s por processo, ~11 h em sequência.
- **Decisões em HTML:** ~3 por processo, ~0,15 s cada.
- **Digitalizações:** dezenas de GB e OCR. É a etapa pesada.
