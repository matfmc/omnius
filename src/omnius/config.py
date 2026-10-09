"""Configuração lida do .env, que o montar-env.ps1 gera a partir do 1Password."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

RAIZ = Path(__file__).resolve().parents[2]


@dataclass(frozen=True)
class Config:
    sei_url: str
    sei_usuario: str
    sei_senha: str
    gaijul_dsn: str
    openrouter_chave: str
    llm_modelo: str
    dados: Path
    pausa: float

    @property
    def banco(self) -> Path:
        return self.dados / "omnius.sqlite3"

    @property
    def logs(self) -> Path:
        return RAIZ / "logs"


def carregar() -> Config:
    load_dotenv(RAIZ / ".env")
    # A unidade é fixa no código (sei.UNIDADE_PERMITIDA, só a CIAM). Um .env que peça
    # outra unidade é erro, não preferência.
    from .sei import UNIDADE_PERMITIDA
    unidade = (os.getenv("SEI_UNIDADE") or UNIDADE_PERMITIDA).strip()
    if unidade != UNIDADE_PERMITIDA:
        raise SystemExit(f"SEI_UNIDADE={unidade} no .env: o Omnius só opera na {UNIDADE_PERMITIDA}")
    if (os.getenv("SEI_UNIDADES_EXTRA") or "").strip():
        raise SystemExit("SEI_UNIDADES_EXTRA no .env: removida, o Omnius só opera na "
                         f"{UNIDADE_PERMITIDA}. Apague a variável (e o campo no 1Password)")
    return Config(
        sei_url=(os.getenv("SEI_URL") or "https://sei.icmbio.gov.br").rstrip("/"),
        sei_usuario=os.getenv("SEI_USUARIO", ""),
        sei_senha=os.getenv("SEI_SENHA", ""),
        gaijul_dsn=os.getenv("GAIJUL_DATABASE_URL", ""),
        openrouter_chave=os.getenv("OPENROUTER_API_KEY", ""),
        llm_modelo=os.getenv("LLM_MODELO", ""),
        dados=Path(os.getenv("OMNIUS_DADOS") or RAIZ / "dados"),
        pausa=float(os.getenv("OMNIUS_PAUSA") or 0.2),
    )
