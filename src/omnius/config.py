"""Configuração lida do .env, que o montar-env.ps1 gera a partir do 1Password."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

RAIZ = Path(__file__).resolve().parents[2]
load_dotenv(RAIZ / ".env")
# Caixa (unidade do SEI) em que o Omnius navega quando nada é informado: a caixa de
# trabalho de quem usa (SEI_UNIDADE no .env); sem ela, Auto de Infração. Outra caixa só
# por escolha explícita (--unidade), e o comando avisa do risco.
UNIDADE_PADRAO = os.getenv("SEI_UNIDADE") or "Auto de Infração"


@dataclass(frozen=True)
class Config:
    sei_url: str
    sei_usuario: str
    sei_senha: str
    sei_unidade: str
    sei_unidades_extra: list[str]
    gaijul_dsn: str
    dados: Path
    pausa: float

    @property
    def banco(self) -> Path:
        return self.dados / "omnius.sqlite3"

    @property
    def logs(self) -> Path:
        return RAIZ / "logs"


def carregar(unidade: str | None = None) -> Config:
    """`unidade` (a opção --unidade) vence o SEI_UNIDADE do .env, que vence o padrão."""
    load_dotenv(RAIZ / ".env")
    return Config(
        sei_url=(os.getenv("SEI_URL") or "https://icmbio.sei.gov.br").rstrip("/"),
        sei_usuario=os.getenv("SEI_USUARIO", ""),
        sei_senha=os.getenv("SEI_SENHA", ""),
        sei_unidade=unidade or os.getenv("SEI_UNIDADE") or UNIDADE_PADRAO,
        sei_unidades_extra=[u.strip() for u in (os.getenv("SEI_UNIDADES_EXTRA") or "").split(",")
                            if u.strip()],
        gaijul_dsn=os.getenv("GAIJUL_DATABASE_URL", ""),
        dados=Path(os.getenv("OMNIUS_DADOS") or RAIZ / "dados"),
        pausa=float(os.getenv("OMNIUS_PAUSA") or 0.2),
    )
