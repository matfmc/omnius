"""Inclusão de documentos: lote, nomes de tipo, reserva e numeração. Dados fictícios."""
import pytest

from omnius.estado import Banco
from omnius.inclusao import ErroSEI, chave, ler_lote, numero_decisao


def test_nome_do_tipo_ignora_acento_e_ordinal():
    assert chave("Decisão de Julgamento - 1ª Instância") == chave("Decisão de Julgamento 1º Instancia")
    assert chave("Minuta de Julgamento - 1ª Instância") != chave("Decisão de Julgamento 1º Instancia")


def test_minuta_associada_pelo_numero(tmp_path):
    lista = tmp_path / "lista.txt"
    lista.write_text("12345.000002/2026-01\n\n12345000001202602\n", encoding="utf-8-sig")
    (tmp_path / "12345000001202602.txt").write_text("Texto A", encoding="utf-8")
    (tmp_path / "12345000002202601.txt").write_text("Texto B", encoding="utf-8")
    assert ler_lote([], lista, tmp_path) == {"12345.000002/2026-01": "Texto B",
                                             "12345.000001/2026-02": "Texto A"}
    with pytest.raises(ErroSEI, match="repetido"):
        ler_lote(["12345000002202601"], lista, tmp_path)
    with pytest.raises(ErroSEI, match="inválido"):
        ler_lote(["123"], None, None)


def test_minuta_vazia_e_recusada(tmp_path):
    (tmp_path / "12345000001202602.txt").write_text("  \n", encoding="utf-8")
    with pytest.raises(ErroSEI, match="vazia"):
        ler_lote(["12345000001202602"], None, tmp_path)


def test_reserva_persiste_entre_execucoes(tmp_path):
    caminho = tmp_path / "omnius.sqlite3"
    primeira = Banco(caminho)
    assert primeira.reservar_inclusao("12345000001202602", "5", "Caixa X")
    primeira.fechar()
    segunda = Banco(caminho)
    assert not segunda.reservar_inclusao("12345000001202602", "5", "Caixa X")
    assert segunda.reservar_inclusao("12345000001202602", "6", "Caixa X")   # outro tipo
    segunda.concluir_inclusao("12345000001202602", "5", "Decisão 1/2026 (123)")
    assert segunda.con.execute("SELECT estado, documento FROM inclusao WHERE serie = '5'").fetchone() == \
        ("ok", "Decisão 1/2026 (123)")
    segunda.fechar()


def test_numero_da_decisao_no_titulo():
    assert numero_decisao("DECISÃO DE JULGAMENTO - 1ª INSTÂNCIA Nº 123/2026 ICMBIO") == "123/2026"
    with pytest.raises(ErroSEI):
        numero_decisao("Documento SEI nº 12345678")
