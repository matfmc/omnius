"""Esquema do dataset do Omnius: espelho das tabelas do GAIJUL (auto_infracao,
termo e julgamento), sem campos novos, para comparar e um dia corrigir o GAIJUL.

Ficam de fora só os campos de sistema (ids, *_norm, auditoria, remoção,
carga_parcial) e os derivados (ano, busca_norm). A UC vai pelo nome (casado
depois com a tabela unidades). O que o SEI informa e não cabe em campo do GAIJUL
vai para `extras`. Vale para o gabarito e para a extração (regex + LLM); cada
valor preenchido traz a evidência: documento SEI e trecho.
"""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

# Vocabulário atual do GAIJUL. Resultado novo é permitido quando nenhum descreve o
# caso (padronização depois); os marcadores EM JULGAMENTO e DECISÃO RECORRIDA não se usam.
RESULTADOS = [
    "HOMOLOGADO", "HOMOLOGADO PARCIALMENTE", "HOMOLOGADO MAJORADO", "PRESCRITO", "ANULADO", "CANCELADO",
    "ADESÃO À SOLUÇÃO LEGAL", "CONCILIAÇÃO FRUTÍFERA", "CONCILIAÇÃO INFRUTÍFERA", "DESERTA",
    "EXTINÇÃO DE PUNIBILIDADE", "MULTA CONVERTIDA EM ADVERTÊNCIA", "AUTO SUBSTITUÍDO",
    "JULGAMENTOS ANULADOS", "ADVERTÊNCIA", "SUSPENSO", "SUSPENSO POR DECISÃO JUDICIAL",
    "RECURSO INADMITIDO",
]
MARCADORES = ["EM JULGAMENTO", "DECISÃO RECORRIDA"]
SITUACOES_MEDIDA = ["LEVANTADO", "MANTIDO", "CANCELADO", "SUSPENSO", "REVOGADO", "ANULADO",
                    "DESEMBARGADO"]
# Lista fixa do editor do GAIJUL (modules/editor.py, UNIDADES_JULGADORAS).
UNIDADES_JULGADORAS = {
    1: ["GR1", "GR2", "GR3", "GR4", "GR5", "EJUNI"],
    2: ["Presidência do ICMBio", "Diretoria de Criação e Manejo de Unidades de Conservação"],
}
TIPOS_DOCUMENTO = ["CPF", "CNPJ", "PASSAPORTE", "RNM", "DOC_ESTRANGEIRO", "RG", "CNH",
                   "TITULO_ELEITOR", "CERTIDAO_NASCIMENTO", "OUTRO", "NAO_INFORMADO"]
TIPOS_TERMO = ["EMBARGO", "APREENSAO", "DEMOLICAO", "FISCALIZACAO", "DESTRUICAO", "GUARDA", "MULTA"]

Data = str  # AAAA-MM-DD


class _Base(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Auto(_Base):
    """Colunas de negócio de fiscalizacao.auto_infracao. Nulo = não encontrado."""

    numero_ai: str | None = None
    serie: str | None = Field(None, description="Uma letra")
    origem: Literal["ELETRONICO", "PAPEL"] | None = None
    conhecimento_autoria: Literal["CONHECIDA", "DESCONHECIDA"] | None = None
    autuado: str | None = None
    alcunha: str | None = Field(None, description="Apelido/nome conhecido, se diferente do nome")
    tipo_documento: Literal[tuple(TIPOS_DOCUMENTO)] | None = None  # type: ignore[valid-type]
    documento: str | None = Field(None, description="CPF/CNPJ só com dígitos")
    indicador_estrangeiro: bool | None = None
    tipo: str | None = Field(None, description="Tipo do auto como no GAIJUL, ex.: 'Multa Simples/Apreensão'")
    valor_multa: float | None = Field(None, description="Valor lavrado")
    data_lavratura: Data | None = None
    artigo_1: str | None = Field(None, description="Decreto 6.514/2008, formato 'ART-91'")
    artigo_2: str | None = None
    tipo_infracao: str | None = Field(None, description="Seção do Decreto, ex.: 'Das Infrações Contra a Fauna'")
    desc_ai: str | None = Field(None, description="Descrição da infração, como no auto")
    desc_sancao: str | None = Field(None, description="Descrição das sanções/bens, como no auto")
    nome_uc: str | None = Field(None, description="Nome da UC por extenso; casado depois com unidades.nome")
    municipio: str | None = None
    uf: str | None = None
    area_marinha: bool | None = None
    ordem_fisc: str | None = Field(None, description="Ordem de fiscalização")
    processo: str | None = Field(None, description="Processo SEI, só dígitos")
    processos_adicionais: list[str] | None = Field(None, description="Outros processos do mesmo auto, só dígitos")
    reincidente: bool | None = None
    observacao: str | None = None
    embargo: bool | None = None
    apreensao: bool | None = None
    demolicao: bool | None = None
    destruicao: bool | None = None
    guarda: bool | None = None
    multa: bool | None = None
    segredo_justica: bool | None = Field(None, description="Processo restrito ou sigiloso")
    prescrito: bool | None = None
    data_decisao_prescricao: Data | None = None
    numero_decisao_prescricao: str | None = Field(None, description="Nº do DOCUMENTO SEI da decisão de prescrição")


class Termo(_Base):
    """Linha de fiscalizacao.termo."""

    tipo_termo: Literal[tuple(TIPOS_TERMO)]  # type: ignore[valid-type]
    codigo: str
    emitido_em: Data | None = None


class Julgamento(_Base):
    """Linha de fiscalizacao.julgamento: uma por instância."""

    instancia: Literal[1, 2]
    data_julgamento: Data | None = None
    resultado: str = Field(description="Um de RESULTADOS ou, se nenhum servir, categoria nova")
    observacao: str | None = Field(None, description="Nº SEI da decisão e o dispositivo, resumido")
    unidade_julgamento: str | None = None
    artigo_1: str | None = Field(None, description="Só se a decisão mudou o enquadramento")
    artigo_2: str | None = None
    mudanca_enquadramento: str | None = Field(None, description="Justificativa do reenquadramento")
    situacao_embargo: str | None = Field(None, description="Um de SITUACOES_MEDIDA")
    situacao_apreensao: str | None = None
    valor_multa: float | None = Field(None, description="Só se a decisão fixou valor diferente do lavrado")
    processo_decisao: str | None = Field(None, description="Fica nulo: o processo já está em auto.processo")


class Extra(_Base):
    """Informação do SEI que não cabe em campo do GAIJUL."""

    assunto: Literal["transito_em_julgado", "conciliacao", "adesao_conversao", "pagamento",
                     "acao_judicial", "reconsideracao", "recurso", "divergencia_documentos",
                     "outro"]
    descricao: str
    data: Data | None = None
    sei: str | None = None


class Evidencia(_Base):
    campo: str = Field(description="Caminho: 'auto.valor_multa', 'termos[0]', "
                                   "'julgamentos[0].resultado', 'extras[0]'")
    sei: str | None = Field(None, description="Nº SEI do documento")
    titulo: str | None = None
    pagina: int | None = Field(None, description="Página, quando o documento é PDF")
    trecho: str = Field(description="Trecho curto e literal que sustenta o valor")
    confianca: Literal["alta", "media", "baixa"] = "alta"


class Registro(_Base):
    """Um auto: os dados no formato do GAIJUL, os extras e as evidências."""

    chave_ai: str
    processo_pesquisado: str
    auto: Auto
    termos: list[Termo] = []
    julgamentos: list[Julgamento] = []
    extras: list[Extra] = []
    evidencias: list[Evidencia] = []
    observacoes: str = ""
    fontes_lidas: list[str] = Field([], description="Nº SEI dos documentos lidos")


COLUNAS_AUTO = list(Auto.model_fields)
COLUNAS_JULGAMENTO = [c for c in Julgamento.model_fields if c != "instancia"]


def caminhos_preenchidos(reg: Registro) -> set[str]:
    """Os caminhos que exigem evidência (todo valor preenchido)."""
    caminhos = {f"auto.{k}" for k, v in reg.auto.model_dump().items() if v not in (None, [])}
    caminhos |= {f"termos[{i}]" for i in range(len(reg.termos))}
    caminhos |= {f"extras[{i}]" for i in range(len(reg.extras))}
    for i, j in enumerate(reg.julgamentos):
        caminhos |= {f"julgamentos[{i}].{k}" for k, v in j.model_dump().items()
                     if v is not None and k != "instancia"}
    return caminhos
