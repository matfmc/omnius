"""Regra fixa: o Omnius só opera na CIAM (abrir um auto avisa a unidade)."""
from pathlib import Path

import pytest

from omnius import config
from omnius.config import Config
from omnius.sei import UNIDADE_PERMITIDA, ClienteSEI, ErroSEI


def cliente(unidade: str | None) -> ClienteSEI:
    cfg = Config(sei_url="http://sei.invalido", sei_usuario="", sei_senha="", gaijul_dsn="",
                 openrouter_chave="", llm_modelo="", dados=Path("."), pausa=0)
    c = ClienteSEI(cfg)
    c.unidade_atual = unidade
    c.acao_pesquisa = "controlador.php?acao=pesquisa"
    return c


def test_unidade_permitida_e_a_ciam():
    assert UNIDADE_PERMITIDA == "CIAM"


@pytest.mark.parametrize("sigla", ["EJUNI", "DJAI", "Auto de Infração", "ciam"])
def test_troca_para_outra_unidade_e_recusada(sigla):
    c = cliente("CIAM")
    c.http.get = c.http.post = lambda *a, **k: pytest.fail("não podia ir ao SEI")
    with pytest.raises(ErroSEI, match="bloqueado"):
        c.trocar_unidade(sigla)


@pytest.mark.parametrize("unidade", ["EJUNI", None])
def test_fora_da_ciam_nada_e_aberto_nem_baixado(unidade):
    c = cliente(unidade)
    c.http.get = c.http.post = c.http.stream = lambda *a, **k: pytest.fail("não podia ir ao SEI")
    with pytest.raises(ErroSEI, match="bloqueado"):
        c.abrir_processo("02127003124202421")
    with pytest.raises(ErroSEI, match="bloqueado"):
        c.baixar("controlador.php?acao=documento_visualizar")
    with pytest.raises(ErroSEI, match="bloqueado"):
        c.baixar_ate("controlador.php?acao=documento_visualizar", 1)


def test_env_com_outra_unidade_para_a_execucao(monkeypatch):
    monkeypatch.setattr(config, "load_dotenv", lambda *a, **k: None)
    monkeypatch.setenv("SEI_UNIDADE", "EJUNI")
    with pytest.raises(SystemExit):
        config.carregar()
    monkeypatch.setenv("SEI_UNIDADE", "CIAM")
    monkeypatch.setenv("SEI_UNIDADES_EXTRA", "DJAI")
    with pytest.raises(SystemExit):
        config.carregar()
    monkeypatch.delenv("SEI_UNIDADES_EXTRA")
    config.carregar()
