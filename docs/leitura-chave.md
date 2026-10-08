# Leitura da chave do auto (lote 1 da rodada 2)

Instruções para os agentes que conferem número e série dos autos suspeitos.
Cada caso é um processo SEI. O arquivo do caso está em
`dados/tratamento/chave/casos/<processo>.json` e traz:

- `autos_em_analise`: as chaves do GAIJUL a decidir;
- `autos_do_processo_no_gaijul`: todos os autos do GAIJUL nesse processo, com
  número, série, origem, autuado, CPF/CNPJ, data, valor, termos, quantos
  julgamentos têm e a situação apontada pelo dossiê automático;
- `gemeos_no_gaijul`: outros registros do GAIJUL com a mesma chave a menos de
  O/0 e I/1 (eletrônico) ou com o mesmo número e série (papel);
- `mesmo_autuado_em_outros_processos`: autos do mesmo autuado, a até 60 dias;
- `codigos_citados_no_sei`: cada código que o processo cita depois de "auto de
  infração", de "termo de ..." ou de "notificação", com as contagens (em título
  da árvore e no texto) e até 3 trechos;
- `documentos`: a árvore inteira, com o caminho do PDF/HTML e do texto das
  peças baixadas;
- `imagens`: as imagens já extraídas das 2 primeiras páginas dos PDFs de auto,
  termo e notificação (JPG/PNG). Leia-as direto com Read: nesta máquina o Read
  não abre página de PDF (falta o pdftoppm). Auto eletrônico gerado pelo sistema
  costuma não ter imagem: o texto dele é confiável.

## O que decidir

Para cada chave de `autos_em_analise`, qual é o número e a série corretos do auto
de infração, ou se o registro não é um auto.

Fontes, da mais forte para a mais fraca:

1. **O próprio auto de infração**: o PDF do documento "Auto de Infração ..." da
   árvore. Leia a **imagem** da página (Read no PDF, `pages: "1"`): o OCR desses
   formulários costuma sair ilegível. No auto eletrônico, o número fica no
   cabeçalho ("AUTO DE INFRAÇÃO MULTA Número XXXXXXXX"). No auto de papel, o
   número impresso e a série ficam no canto superior.
2. Cabeçalho das decisões, Resumo (COARR) e Relatório Circunstanciado
   ("AUTO DE INFRAÇÃO: 013685-B").
3. Título do documento na árvore. É digitado à mão e às vezes tem erro.
4. Demais citações no texto.

Cuidados:

- **O, 0, I e 1 são todos válidos** no número eletrônico (8 caracteres). Só a
  imagem do auto, ou a concordância das peças, decide a grafia. Não troque por
  "parecer mais provável".
- No papel, as **séries A e B são sequências diferentes**: `028411-A` e
  `028411-B` podem ser dois autos distintos. Não troque a série sem ver o
  número com a outra série atribuído a este autuado e a esta infração.
- Um processo pode ter **vários autos** (vários autuados, ou auto e termos).
  Antes de dizer que o número do GAIJUL está errado, confira se o auto citado
  no SEI não é outro registro do GAIJUL (veja `autos_do_processo_no_gaijul` e os
  gêmeos).
- **Termos** (apreensão, embargo, destruição, demolição, depósito/guarda) têm
  código no mesmo formato do auto e foram cadastrados como auto por integrações
  antigas. Se o código é de um termo, diga de qual auto ele é: o auto do mesmo
  processo, ou, se o processo não tem auto, o do mesmo autuado e data em outro
  processo (`mesmo_autuado_em_outros_processos`). Se nenhum, é termo sem auto.
- **Registros `INT-SEM-AI-...`** são internos do GAIJUL: termos sem auto. Procure
  na árvore e no texto se existe auto de infração para aqueles termos (pelo
  processo, ou pelo autuado e data).
- `007752-A-X1` e `007752-A-X2` são dois autos legítimos que os sistemas
  emitiram com o mesmo número; só confirme.
- Gêmeos O/0 e I/1 são quase sempre o **mesmo auto cadastrado duas vezes**
  (mesmo processo, autuado e data). Diga qual grafia é a do auto e qual registro
  é a duplicata.
- Não invente. Sem evidência suficiente, decisão `indeterminado`, explicando o
  que falta. Isso vai para um servidor ambiental conferir.
- Não abra o GAIJUL nem a internet: só os arquivos do caso.
- Arquivos temporários só numa subpasta sua do scratchpad (ex.: `lote012`):
  outros agentes rodam em paralelo na mesma pasta.
- Duplicata em que o registro que sai tem julgamento, valor ou termo que o
  outro não tem: diga isso na `justificativa` (os dados precisam passar para o
  registro que fica).


## Regra da chave (decisão do Matheus, 2026-10-08)

- **A chave do GAIJUL fica**, mesmo quando é o ID do sistema AI-e e o SEI traz
  outro código impresso no auto (mesmo autuado, data e valor), e mesmo quando o
  auto é de papel e o GAIJUL guarda o código eletrônico ("CMX03T8K (Original:
  013002/B)"). Nesses casos a decisão é `manter`, com o número impresso em
  `numero_impresso` (só anotado na observação do auto).
- Só se corrige o número quando é **erro de digitação** do mesmo código: O/0,
  I/1, um caractere trocado, dois invertidos, um a mais ou a menos, ou a série.
- Duplicata: se um registro tem o ID do AI-e e o outro o número impresso do mesmo
  auto, fica o do ID do AI-e.

## Saída

Um JSON por caso em `dados/tratamento/chave/leitura/<rodada>/<processo>.json`:

```json
{
  "processo": "02126001277202444",
  "decisoes": [
    {
      "chave_ai": "0O5YR5LT",
      "decisao": "duplicata",
      "numero_correto": "O05YR5LT",
      "serie_correta": null,
      "registro_que_fica": "O05YR5LT",
      "auto_destino": null,
      "termo": null,
      "confianca": "alta",
      "evidencias": [
        {"sei": "18268107", "titulo": "Auto de Infração O05YR5LY", "pagina": 1,
         "trecho": "AUTO DE INFRAÇÃO MULTA Número O05YR5LT (imagem)"}
      ],
      "justificativa": "A imagem do auto traz O05YR5LT; 6 peças citam O05YR5LT; o título tem erro (LY)."
    }
  ],
  "autos_no_sei_fora_do_gaijul": [
    {"numero": "...", "serie": null, "autuado": "...", "sei": "...", "trecho": "..."}
  ],
  "observacoes": ""
}
```

`decisao` é uma de:

| decisao | quando | campos |
|---|---|---|
| `manter` | o número e a série do GAIJUL estão certos | — |
| `corrigir_numero` | o auto é este, mas o número certo é outro | `numero_correto` |
| `corrigir_serie` | só a série está errada | `serie_correta` |
| `duplicata` | o registro repete outro auto do GAIJUL | `registro_que_fica` (chave), `numero_correto` |
| `termo_de_auto` | o registro é um termo de um auto | `termo` {tipo_termo, codigo}, `auto_destino` (chave do GAIJUL ou número citado no SEI) |
| `termo_sem_auto` | o registro é termo e não há auto | `termo` {tipo_termo, codigo} |
| `notificacao` | o número é de notificação de outro auto | `auto_destino` |
| `processo_errado` | o auto não é deste processo | `observacao` com o processo certo, se achado |
| `indeterminado` | a evidência não basta | `justificativa` com o que falta |

`confianca`:

- **alta**: a imagem do auto, ou duas fontes independentes, sustentam a
  decisão;
- **media**: uma fonte clara só;
- **baixa**: indício.

Cada decisão diferente de `manter` precisa de pelo menos uma evidência com SEI e
trecho literal.
