"""Core — Módulos centrais do NL-Agent Framework.

Exporta os componentes principais:
- SemanticTranslator: Tradução semântica entre protocolos (MCP, A2A, ACP)
- NLReasoner: Motor de inferência em Lógica Natural (axiomas K1-K3)
- OracleQuery: Consultas oraculares a LLMs/LRMs
- AssertionAgent: Validação de robustez do repositório
"""

from src.core.nl_reasoner import ConsistencyLevel, ConsistencyReport, NLReasoner
from src.core.oracle_query import (
    ModelTier,
    OracleQuery,
    OracleResponse,
    OracleType,
    OracleUnavailableError,
)
from src.core.semantic_translator import Protocol, SemanticTranslator, TranslationResult

__all__ = [
    "ConsistencyLevel",
    "ConsistencyReport",
    "ModelTier",
    "NLReasoner",
    "OracleQuery",
    "OracleResponse",
    "OracleType",
    "OracleUnavailableError",
    "Protocol",
    "SemanticTranslator",
    "TranslationResult",
]
