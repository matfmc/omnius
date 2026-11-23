"""A configuração publicada para o painel nunca leva segredo. Dados fictícios."""
import json
from pathlib import Path

from omnius.cli import _retrato_config
from omnius.config import Config


def test_retrato_da_configuracao_nao_leva_segredo():
    cfg = Config("https://sei.exemplo", "usuario.secreto", "senha-secreta", "Caixa X", ["A", "B"],
                 "postgresql://dono:chave@servidor/banco", Path("dados"), 0.2)
    itens = _retrato_config(cfg, **{"Sessões em paralelo": 4})
    texto = json.dumps(itens, ensure_ascii=False)
    for segredo in ("usuario.secreto", "senha-secreta", "postgresql", "chave"):
        assert segredo not in texto
    assert itens["Login guardado"] == "sim" and itens["Caixa"] == "Caixa X"
    assert itens["Pausa entre requisições"] == "0,2 s" and itens["Sessões em paralelo"] == "4"
    sem_login = Config("https://sei.exemplo", "", "", "Caixa X", [], "", Path("dados"), 1)
    assert _retrato_config(sem_login)["Login guardado"].startswith("não")
