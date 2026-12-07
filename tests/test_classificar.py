import pytest

from omnius.classificar import classificar, sem_numero
from omnius.sei import formatar_processo


@pytest.mark.parametrize("titulo, categoria", [
    ("Julgamento - 1ª Instância 439 (021499055)", "julgamento_1a"),
    ("Termo de Julgamento - 1ª Instância 71 (1051815)", "julgamento_1a"),
    ("Decisão de Julgamento 1º Instancia 611 (023127437)", "julgamento_1a"),
    ("Decisão de Julgamento em 2° instância 20 (023346793)", "julgamento_2a"),
    ("Proposta de Decisão Julgamento – 1ª Instância 021499053", "minuta_ou_proposta"),
    ("Minuta de Decisão de Julgamento em 2° instância 59 (022915726)", "minuta_ou_proposta"),
    ("Decisão de Recurso 80 (021678550)", "decisao_recurso"),
    ("Certidão de Trânsito em Julgado - 2° instância 023914008", "transito_em_julgado"),
    ("Certidão Trânsito em Julgado 1ª Instância 10254904", "transito_em_julgado"),
    ("Decisão 73 (19519899)", "decisao_outra"),
    ("Decisão da Presidencia 167 (023000001)", "julgamento_2a"),
    ("JULGAMENTO - INSTÂNCIA 12 (023000002)", "julgamento_1a"),
    ("Despacho Decisório 5 (4719088)", "decisao_outra"),
    ("Termo de Embargo S46YPORR (19165517)", "embargo"),
    ("Requerimento Requerimento de baixa de embargo (021445380)", "embargo"),
    ("Dossiê Sapiens- Prescrito (022525692)", "prescricao"),
    ("Digitalização de Processo A. I. N° 010111-A (0801021)", "digitalizacao"),
    ("Termo de Encerramento de Trâmite Físico 0281444", "digitalizacao"),
    ("Despacho Interlocutório 19259513", None),
    ("Relatório Circunstanciado - 1ª Instância 20946026", "relatorio_circunstanciado"),
    ("Resumo 11243266", "resumo"),
    ("Parecer Instrutório Recursal 6834600", "parecer"),
    ("Ata 14/2016 - COLEGIADO DE AUTO DE INFRAÇÃO - CR9 (0275676)", "ata_julgamento"),
    ("Intimação de Julgamento 1ª Instância via DOU", "publicacao_julgamento"),
    ("Termo de Conciliação Ambiental 16679942", "conciliacao"),
    ("Auto de Infração K6V50CCO (19165515)", "auto_infracao"),
    ("Anexo Multa  PFX5G8DC (13603459)", "auto_infracao"),
    ("Planilha Consolidação de Débito- abril/2026 (023208079)", "planilha_debito"),
    ("Ofício 334 (024247043)", None),
    ("Despacho Saneador 146 (13181324)", "despacho_saneador"),
    ("Requerimento Adesão a Solução Legal (021000001)", "adesao_conversao"),
    ("Termo de Compromisso de conversão (021000002)", "adesao_conversao"),
    ("Certidão de Quitação (021000003)", "quitacao_pagamento"),
    ("Relatório de Pagamento - SISGRU (2016-2018) (3624565)", "quitacao_pagamento"),
    ("Decisão Judicial - Transação Penal (1995285)", "sentenca_judicial"),
    ("Sentença ação penal (021000004)", "sentenca_judicial"),
    ("Relatório de Fiscalização - Parte I (4800910)", "relatorio_fiscalizacao"),
    ("Relatório relatorio de fiscalização parte I e II (0005248)", "relatorio_fiscalizacao"),
    ("Ofício de comunicação da decisão (021000005)", "decisao_outra"),
    ("Notificação de Decisão (021000006)", "publicacao_julgamento"),
])
def test_classificar(titulo, categoria):
    assert classificar(titulo) == categoria


def test_sem_numero():
    assert sem_numero("Julgamento - 1ª Instância 439 (021499055)") == "Julgamento - 1ª Instância"
    assert sem_numero("Despacho Interlocutório 023898669") == "Despacho Interlocutório"
    assert sem_numero("Ofício 334 (024247043)") == "Ofício"


def test_formatar_processo():
    assert formatar_processo("99999000001202600") == "99999.000001/2026-00"
    assert formatar_processo("99999.000001/2026-00") == "99999.000001/2026-00"
    assert formatar_processo("123456789012345") == "123456789012345"
