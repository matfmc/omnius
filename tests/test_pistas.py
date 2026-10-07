"""Pacote e regex com textos fictícios no formato do SEI."""
from omnius import pacote, pistas
from omnius.pacote import Pacote, Peca


def test_limpar_tira_rodape_e_mantem_assinatura():
    texto = ("Decido pela homologação.\nDocumento assinado eletronicamente por\nFulana\n,\nGerente\n"
             ", em 03/06/2025, às 05:38, conforme art. 1º\n"
             "A autenticidade do documento pode ser conferida no site https://sei\n"
             "e o código CRC\n1BAE4B6B\n.\nCriado por\n123")
    limpo = pacote.limpar(texto)
    assert "autenticidade" not in limpo and "Criado por" not in limpo
    assert "em 03/06/2025" in limpo


def test_paginas_relevantes():
    paginas = "\n\n".join(f"=== página {n} ===\ntexto qualquer {n}" for n in range(1, 9))
    paginas = paginas.replace("texto qualquer 7", "decido pela homologação do auto")
    texto, cortou = pacote.paginas_relevantes(paginas)
    assert cortou and "=== página 7 ===" in texto and "=== página 1 ===" in texto
    assert "=== página 5 ===" not in texto


def test_corte_de_peca_longa_mantem_comeco_e_fim(tmp_path):
    import json as _json
    longo = "INTERESSADO: FULANO\n" + "fundamentação\n" * 3000 + "DECIDO pela homologação\nassinado em 01/02/2020"
    (tmp_path / "000-1.txt").write_text(longo, encoding="utf-8")
    (tmp_path / "indice.json").write_text(_json.dumps({"processo": "1", "documentos": [
        {"ordem": 0, "sei": "1", "titulo": "Julgamento - 1ª Instância 1", "categoria": "julgamento_1a",
         "status": "ok", "texto": "000-1.txt"}]}), encoding="utf-8")
    p = pacote.montar(tmp_path)
    assert "INTERESSADO: FULANO" in p.texto and "DECIDO pela homologação" in p.texto
    assert "trecho do meio cortado" in p.texto


def test_termos_e_ordem_da_arvore():
    arvore = [{"titulo": "Termo de Embargo S46YPORR (19165517)", "sei": "19165517"},
              {"titulo": "Termo de Embargo Nº IGIGIYOI (6909300)", "sei": "6909300"},
              {"titulo": "Evidência KML do termo de embargo S46YPORR (19165525)", "sei": "19165525"},
              {"titulo": "Termo de Apreensão (19165530)", "sei": "19165530"},
              {"titulo": "Ordem de Fiscalização DF594770 (13619499)", "sei": "13619499"},
              {"titulo": "Auto de Infração 024809-A (5134592)", "sei": "5134592"}]
    reg = pistas.extrair("024809-A", Pacote(processo="1", texto=""), arvore)
    assert [(t.tipo_termo, t.codigo) for t in reg.termos] == [("EMBARGO", "S46YPORR"), ("EMBARGO", "IGIGIYOI")]
    assert reg.auto.ordem_fisc == "DF594770"
    assert (reg.auto.numero_ai, reg.auto.serie) == ("024809", "A")


def test_resumo_e_decisao():
    resumo = ("Resumo\nUnidade de Conservação\nParque Nacional de Caparaó\nNome/razão social\nFULANO\n"
              "CPF/CNPJ\n103.749.946-84\nValor do auto lavrado\nR$ 800,00\nValor do auto julgado :\n"
              "R$           600,00\nTipicidade: Artigo do Decreto Federal nº 6.514/2008:\n91")
    decisao = ("INSTITUTO CHICO MENDES DE CONSERVAÇÃO DA BIODIVERSIDADE\nGERÊNCIA REGIONAL 4 - SUDESTE\n"
               "decide pela homologação do Auto de Infração\nDocumento assinado eletronicamente por\nFulana\n,\n"
               "Gerente Regional\n, em 13/08/2021, às 10:00")
    p = Pacote(processo="1", texto="", pecas=[
        Peca(1, "111", "Julgamento - 1ª Instância 1 (111)", "julgamento_1a", decisao),
        Peca(0, "222", "Resumo 222", "resumo", resumo)])
    reg = pistas.extrair("X", p, [])
    assert reg.auto.nome_uc == "Parque Nacional de Caparaó"  # como escrito, sem padronizar
    assert (reg.auto.documento, reg.auto.tipo_documento, reg.auto.valor_multa) == ("10374994684", "CPF", 800.0)
    (j,) = reg.julgamentos
    assert (j.resultado, j.data_julgamento, j.unidade_julgamento, j.valor_multa) == \
        ("HOMOLOGADO PARCIALMENTE", "2021-08-13", "GERÊNCIA REGIONAL 4", 600.0)
    assert j.observacao.startswith("Decisão SEI nº 111")


def test_unidade_literal():
    assert pistas.unidade_do_cabecalho("ICMBio\nEIJAI - Equipe\nDecisão", 1) == "EIJAI"
    assert pistas.unidade_do_cabecalho("ICMBio\nGR 3\nDecisão", 1) == "GR 3"
    assert pistas.unidade_do_cabecalho("Coordenação Regional 8 - Colegiado de Julgamento\n", 1) == \
        "Coordenação Regional 8 - Colegiado de Julgamento"
    assert pistas.unidade_do_cabecalho("PRESIDÊNCIA\nDecisão", 2) == "PRESIDÊNCIA"


def test_artigo_do_decreto_pula_lei_9605():
    m = pistas.artigo_do_decreto("infringiu o art. 70 da Lei 9.605/98 c/c art. 35 do Decreto 6.514/2008")
    assert m and m[1] == "35"
    assert pistas.artigo_do_decreto("art. 3º, II") is None


def test_situacao_medida():
    assert pistas.situacao_medida("Embargo: homologamos o embargo com fundamento", "embarg") == "MANTIDO"
    assert pistas.situacao_medida("determino o levantamento do embargo da área", "embarg") == "LEVANTADO"
    assert pistas.situacao_medida("a apreensão da embarcação fica cancelada", "apreens") == "CANCELADO"
    assert pistas.situacao_medida("nada sobre isso", "embarg") is None


def test_derivados():
    arvore = [{"titulo": "Auto de Infração 024809-A (5134592)", "sei": "5134592"},
              {"titulo": "Termo de Embargo S46YPORR (19165517)", "sei": "19165517"}]
    reg = pistas.extrair("024809-A", Pacote(processo="1", texto=""), arvore)
    assert reg.auto.origem == "PAPEL" and reg.auto.embargo is True


def test_resultado_por_palavras():
    assert pistas.resultado_por_palavras("reconheço a prescrição intercorrente", None, None) == "PRESCRITO"
    assert pistas.resultado_por_palavras("decido pela homologação", 1000, 2000) == "HOMOLOGADO MAJORADO"
    assert pistas.resultado_por_palavras("recurso não conhecido por intempestivo", None, None) == "RECURSO INADMITIDO"
    assert pistas.resultado_por_palavras("encaminhe-se", None, None) is None


def test_resultado_pelo_valor_fixado_e_nao_por_palavras():
    r = pistas.resultado_por_palavras
    assert r("não foram indicadas circunstâncias agravantes. Decido pela homologação.", 1000.0, None) == "HOMOLOGADO"
    assert r("homologamos o auto. Art. 93: multas aplicadas em dobro", 1000.0, None) == "HOMOLOGADO"
    assert r("x" * 50 + " homologo a multa simples minorada no valor de R$ 500,00", 1000.0, None) == \
        "HOMOLOGADO PARCIALMENTE"
    assert r("decido pelo deferimento do pedido de adesão à solução legal", 1000.0, None) == "ADESÃO À SOLUÇÃO LEGAL"


def test_unidade_ignora_destino_de_encaminhamento():
    texto = "EQUIPE REGIONAL DE INSTRUÇÃO\nPromova-se o envio do processo à Presidência do ICMBio, para Julgamento"
    assert pistas.unidade_do_cabecalho(texto, 2) is None


def test_regras_rodada3():
    assert pistas.instancia_da_peca("prescricao", "Decisão. Declaro a ocorrência da prescrição intercorrente.") == 1
    assert pistas.artigo_do_decreto("CONFORME OS ARTIGOS 30 E 101 DO DECRETO") is None
    reg = pistas.extrair("024809-A", Pacote(processo="1", texto=""),
                         [{"titulo": "Anexo Termo de Embargo OHAN0K30 (1)", "sei": "1"}])
    assert [(t.tipo_termo, t.codigo) for t in reg.termos] == [("EMBARGO", "OHAN0K30")]


def test_lavratura_pela_frase():
    p = Pacote(processo="1", texto="", pecas=[Peca(0, "1", "Parecer 1", "parecer",
               "O auto foi lavrado em 12/03/2019 contra Fulano. Os termos foram lavrados na data de 13/03/2019.")])
    assert pistas.extrair("X", p, []).auto.data_lavratura == "2019-03-12"


def test_regras_rodada6():
    dec = ("INSTITUTO CHICO MENDES\nINTERESSADO: JOÃO DA SILVA (CPF nº 123.456.789-09)\n"
           "AUTO DE INFRAÇÃO : 014506-A\nO agente tipificou o Auto de Infração lavrado no art. 91 do Decreto.\n"
           "Decido pela conversão da multa para a sanção de advertência.")
    p = Pacote(processo="1", texto="", pecas=[Peca(0, "1", "Julgamento - 1ª Instância 1", "julgamento_1a", dec)])
    reg = pistas.extrair("014506-A", p, [])
    assert (reg.auto.autuado, reg.auto.documento, reg.auto.tipo_documento) == ("JOÃO DA SILVA", "12345678909", "CPF")
    assert (reg.auto.numero_ai, reg.auto.serie, reg.auto.artigo_1) == ("014506", "A", "ART-91")
    assert reg.julgamentos[0].resultado == "MULTA CONVERTIDA EM ADVERTÊNCIA"
    assert pistas.resultado_por_palavras("Decido: julgo improcedente o Auto de Infração.", 100.0, None) == "ANULADO"


def test_resumo_julgamento_em_1a_instancia():
    resumo = "Resumo\nJulgamento em 1a instância\n07/10/2014\nCoordenação Regional n° 11"
    p = Pacote(processo="1", texto="", pecas=[Peca(0, "2", "Resumo 2", "resumo", resumo)])
    (j,) = pistas.extrair("X", p, []).julgamentos
    assert (j.instancia, j.data_julgamento, j.unidade_julgamento) == (1, "2014-10-07", "Coordenação Regional n° 11")


def test_regras_rodada7():
    assert pistas.instancia_da_peca("decisao_outra", "Decisão Nº 136/2023-GR-5/GABIN\nDecido pelo deferimento") == 1
    assert pistas.resultado_por_palavras("decido pelo deferimento do pedido de adesão na modalidade", 1.0, None) == \
        "ADESÃO À SOLUÇÃO LEGAL"
    p = Pacote(processo="1", texto="", pecas=[Peca(0, "2", "Resumo 2", "resumo", "Julgamento em 1a instância 22/02/2016")])
    assert pistas.extrair("X", p, []).julgamentos[0].data_julgamento == "2016-02-22"


def test_regras_rodada10_segunda_instancia():
    r = pistas.resultado_por_palavras
    assert r("DECIDO pela manutenção parcial da decisão", 100.0, None) == "HOMOLOGADO PARCIALMENTE"
    assert r("DECIDO pela reforma da decisão, minorando o valor da multa", 100.0, None) == "HOMOLOGADO PARCIALMENTE"
    assert r("DECIDO pela manutenção da decisão da autoridade julgadora de primeira instância", 100.0, None) == "HOMOLOGADO"


def test_resultado_so_no_dispositivo():
    r = pistas.resultado_por_palavras
    rel = "A defesa apresentou recurso requerendo ao final a nulidade do auto de infração. " * 2
    assert r(rel + "DECIDO: Homologo o Auto de Infração, mantendo a multa.", 100.0, None) == "HOMOLOGADO"
    assert r("Relatório. DECIDO: HOMOLOGAR a multa simples no valor de R$ 100,00 e CANCELAR a apreensão do veículo.",
             100.0, None) == "HOMOLOGADO"
    assert r("Preliminar: a pretensão não está consumada pela prescrição, pois o prazo prescricional quinquenal "
             "não transcorreu. DECIDO: Homologar o Auto de Infração.", 100.0, None) == "HOMOLOGADO"
    assert r("DECIDO por ANULAR o Auto de Infração, cancelando a apreensão.", 100.0, None) == "ANULADO"


def test_autuado_nao_e_rotulo_nem_icmbio():
    assert not pistas.nome_valido("CPF/CNPJ: 444.887.934-87")
    assert not pistas.nome_valido("CPF/CNPJ")
    assert not pistas.nome_valido("INSTITUTO CHICO MENDES DE CONSERVAÇÃO DA BIODIVERSIDADE")
    assert pistas.nome_valido("Jose Luiz Carnanhan")
    dec = "INTERESSADO(S): Jose Luiz Carnanhan\nDecido pela homologação do auto."
    p = Pacote(processo="1", texto="", pecas=[Peca(0, "1", "Julgamento - 1ª Instância 1", "julgamento_1a", dec)])
    assert pistas.extrair("X", p, []).auto.autuado == "Jose Luiz Carnanhan"


def test_regras_rodada15_divergencias():
    assert pistas._reais("100,000.00") == 100000.0 and pistas._reais("1.500,00") == 1500.0
    assert not pistas.nome_valido("APA CHAPADA DO ARARIPE e outros")
    assert pistas.resultado_por_palavras("DECIDO pela alteração parcial da decisão", 100.0, None) == "HOMOLOGADO PARCIALMENTE"
    p = Pacote(processo="1", texto="", pecas=[Peca(0, "1", "Parecer 1", "parecer",
               "O Auto de Infração 039008-B foi lavrado em 14/12/2021 contra outra pessoa.")])
    assert pistas.extrair("SCN6WUH0", p, []).auto.data_lavratura is None


def test_valor_multa_e_o_original_lavrado():
    rc = ("3.3. Valor da multa indicada\nR$ 1.000,00\nApós o Despacho Saneador, convalidamos o valor em dobro (art. 93).\n"
          "3.3. Valor do auto lavrado\nR$ 2.000,00 (convalidado pelo saneador)")
    p = Pacote(processo="1", texto="", pecas=[Peca(0, "1", "Parecer 1", "parecer", "O valor total da multa indicada foi de R$ 1.000,00.\n" + rc)])
    assert pistas.extrair("X", p, []).auto.valor_multa == 1000.0


def test_autuado_pelo_memorando():
    p = Pacote(processo="1", texto="", pecas=[Peca(0, "1", "Memorando 1", "digitalizacao",
               "Encaminhamos o auto de infração 012481-A, tendo como autuado o Sr. Jelson Accadrolli, para julgamento.")])
    assert pistas.extrair("012481-A", p, []).auto.autuado == "Jelson Accadrolli"
