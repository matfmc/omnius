"""Esquema do dataset do Omnius: um registro por auto, com os nomes de coluna da
vw_auto_completo do GAIJUL, para comparar e, no futuro, corrigir o GAIJUL.

Vale para o gabarito (feito à mão/Claude Code) e para a saída da extração
(regex + LLM). Cada campo preenchido traz a evidência: documento SEI e trecho.
"""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

# Vocabulário do GAIJUL (julgamento.resultado e situacao_embargo/apreensao).
RESULTADOS = [
    "HOMOLOGADO", "HOMOLOGADO PARCIALMENTE", "PRESCRITO", "ANULADO", "CANCELADO",
    "ADESÃO À SOLUÇÃO LEGAL", "DECISÃO RECORRIDA", "EM JULGAMENTO", "CONCILIAÇÃO FRUTÍFERA",
    "CONCILIAÇÃO INFRUTÍFERA", "DESERTA", "EXTINÇÃO DE PUNIBILIDADE",
    "MULTA CONVERTIDA EM ADVERTÊNCIA", "AUTO SUBSTITUÍDO", "JULGAMENTOS ANULADOS",
    "ADVERTÊNCIA", "SUSPENSO", "SUSPENSO POR DECISÃO JUDICIAL", "RECURSO INADMITIDO",
]
SITUACOES_MEDIDA = ["LEVANTADO", "MANTIDO", "CANCELADO", "SUSPENSO", "REVOGADO", "ANULADO",
                    "DESEMBARGADO"]
# Lista fixa do editor do GAIJUL (modules/editor.py, UNIDADES_JULGADORAS).
UNIDADES_JULGADORAS = {
    1: ["GR1", "GR2", "GR3", "GR4", "GR5", "EJUNI"],
    2: ["Presidência do ICMBio", "Diretoria de Criação e Manejo de Unidades de Conservação"],
}

Data = str  # AAAA-MM-DD


class Campos(BaseModel):
    """Colunas da vw_auto_completo que o SEI pode informar. Nulo = não encontrado."""

    model_config = ConfigDict(extra="forbid")

    # Auto de infração
    numero_ai: str | None = None
    serie: str | None = None
    autuado: str | None = None
    tipo_documento: Literal["CPF", "CNPJ", "RG", "RNM", "PASSAPORTE", "TITULO_ELEITOR",
                            "CERTIDAO_NASCIMENTO", "DOC_ESTRANGEIRO", "OUTRO",
                            "NAO_INFORMADO"] | None = None
    documento: str | None = Field(None, description="CPF/CNPJ só com dígitos")
    data_lavratura: Data | None = None
    valor_multa: float | None = None
    artigo_1: str | None = Field(None, description="Enquadramento principal no Decreto 6.514/2008, ex.: 'ART-91'")
    artigo_2: str | None = None
    nome_uc: str | None = None
    processo: str | None = Field(None, description="Só dígitos")
    embargo: bool | None = None
    apreensao: bool | None = None
    demolicao: bool | None = None
    destruicao: bool | None = None
    guarda: bool | None = None
    multa: bool | None = None

    # Julgamento de 1ª instância
    julgamento_1a: str | None = Field(None, description="Um de RESULTADOS")
    data_julg_1a: Data | None = None
    unidade_julg_1a: str | None = None
    artigo_1_julg_1a: str | None = None
    artigo_2_julg_1a: str | None = None
    valor_multa_julg_1a: float | None = None
    sit_embargo_1a: str | None = Field(None, description="Um de SITUACOES_MEDIDA")
    sit_apreensao_1a: str | None = None
    processo_decisao_1a: str | None = None

    # Julgamento de 2ª instância
    julgamento_2a: str | None = None
    data_julg_2a: Data | None = None
    unidade_julg_2a: str | None = None
    artigo_1_julg_2a: str | None = None
    artigo_2_julg_2a: str | None = None
    valor_multa_julg_2a: float | None = None
    sit_embargo_2a: str | None = None
    sit_apreensao_2a: str | None = None
    processo_decisao_2a: str | None = None

    # Prescrição (evento do auto)
    prescrito: bool | None = None
    data_decisao_prescricao: Data | None = None
    numero_decisao_prescricao: str | None = Field(None, description="Nº do documento SEI")

    # Além do GAIJUL: de onde saiu cada decisão e o fim do processo
    sei_julg_1a: str | None = Field(None, description="Nº SEI do documento da decisão de 1ª")
    sei_julg_2a: str | None = None
    data_transito_julgado: Data | None = None


EXTRAS = {"sei_julg_1a", "sei_julg_2a", "data_transito_julgado"}
# Campos que existem na vw_auto_completo, na ordem do esquema.
COLUNAS_GAIJUL = [c for c in Campos.model_fields if c not in EXTRAS]


class Evidencia(BaseModel):
    model_config = ConfigDict(extra="forbid")

    campo: str
    sei: str | None = Field(None, description="Nº SEI do documento")
    titulo: str | None = None
    pagina: int | None = Field(None, description="Página, quando o documento é PDF")
    trecho: str = Field(description="Trecho curto e literal que sustenta o valor")
    confianca: Literal["alta", "media", "baixa"] = "alta"


class Registro(BaseModel):
    """Um auto: os campos, as evidências e o que ficou em aberto."""

    model_config = ConfigDict(extra="forbid")

    chave_ai: str
    processo_pesquisado: str
    campos: Campos
    evidencias: list[Evidencia] = []
    observacoes: str = ""
    fontes_lidas: list[str] = Field([], description="Nº SEI dos documentos lidos")
