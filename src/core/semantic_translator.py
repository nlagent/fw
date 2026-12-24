"""
semantic_translator.py — Algoritmo de Tradução Semântica (NL-Agent Framework)

Implementação de referência do Algoritmo 5.1 descrito na seção 5.2 da dissertação.
Traduz pedidos entre MCP, A2A e ACP.

Regras de segurança da tradução:
    1. Os valores da mensagem de origem são transportados sem alteração.
    2. Se algo não tiver correspondência no destino (⊥), nada é entregue:
       ``message`` fica vazia e a perda é declarada. Um pedido nunca segue
       incompleto.
    3. Só pedidos são traduzidos. Uma resposta ou um relato não vira comando.

``preservation_rate`` mede o transporte estrutural dos campos, não a
preservação do significado, que exige avaliação separada.

Autor: Framework NL-Agent, 2026
"""

from __future__ import annotations

import copy
import uuid
from dataclasses import dataclass, field
from enum import Enum
from typing import Any

# ---------------------------------------------------------------------------
# Tipos e Estruturas de Dados
# ---------------------------------------------------------------------------


class Protocol(Enum):
    """Protocolos suportados pelo framework."""

    MCP = "mcp"
    A2A = "a2a"
    ACP = "acp"


class AlignmentType(Enum):
    """Tipos de alinhamento ontológico."""

    DIRECT = "direct"  # Correspondência direta (1:1)
    COMPOSITE = "composite"  # Decomposição e tradução de componentes
    APPROXIMATE = "approximate"  # Aproximação com aviso de perda semântica


class SemanticRelation(Enum):
    """Relações semânticas entre entidades ontológicas."""

    EQUIVALENT = "≡"  # Equivalência
    SUBSUMES = "⊑"  # Subsunção (é subconjunto de)
    SUPERCLASS = "⊒"  # Superclasse (contém)
    DISJOINT = "⊥"  # Disjunção (incompatível)


@dataclass
class OntologyAlignment:
    """Correspondência entre entidades de ontologias distintas (Definição 3)."""

    source_entity: str
    target_entity: str
    relation: SemanticRelation
    confidence: float  # c ∈ [0, 1]
    is_direct: bool = True
    is_composite: bool = False

    @property
    def is_approximate(self) -> bool:
        """Indica alinhamento que não é direto nem composto."""
        return not self.is_direct and not self.is_composite


@dataclass
class SemanticStructure:
    """Forma intermediária de um pedido, independente de protocolo."""

    operation: str = ""  # "tool_call" ou "resource_read"
    name: str = ""  # nome da ferramenta/skill ou URI do recurso
    arguments: dict[str, Any] = field(default_factory=dict)
    context: dict[str, Any] = field(default_factory=dict)
    correlation_id: Any = None
    unmapped: dict[str, Any] = field(default_factory=dict)  # caminho -> valor
    blocker: str = ""  # motivo que impede a tradução
    notes: list[str] = field(default_factory=list)


@dataclass
class SemanticLoss:
    """Registro de perda semântica durante tradução."""

    concept: str
    gap_description: str
    resolution: str
    residual_loss: float  # 0.0 = sem perda, 1.0 = perda total


@dataclass
class TranslationResult:
    """Resultado completo de uma tradução semântica."""

    message: dict[str, Any]
    source_protocol: Protocol
    target_protocol: Protocol
    semantic_losses: list[SemanticLoss]
    confidence: float
    translation_log: list[str] = field(default_factory=list)
    unmapped: dict[str, Any] = field(default_factory=dict)

    @property
    def delivered(self) -> bool:
        """Indica se há mensagem a enviar ao destino."""
        return bool(self.message)

    @property
    def has_losses(self) -> bool:
        """Indica se alguma perda ou ressalva foi registrada."""
        return len(self.semantic_losses) > 0

    @property
    def preservation_rate(self) -> float:
        """Taxa de transporte estrutural (0.0 quando nada é entregue)."""
        if not self.delivered:
            return 0.0
        if not self.semantic_losses:
            return 1.0
        avg_loss = sum(sl.residual_loss for sl in self.semantic_losses) / len(
            self.semantic_losses
        )
        return 1.0 - avg_loss


# ---------------------------------------------------------------------------
# Verificação da mensagem de destino
# ---------------------------------------------------------------------------


class NaturalLogicReasoner:
    """Confere os campos obrigatórios da mensagem traduzida (etapa 4)."""

    def is_consistent(self, message: dict[str, Any], protocol: Protocol) -> bool:
        """Verifica se a mensagem tem o mínimo exigido pelo protocolo."""
        if protocol == Protocol.MCP:
            params = message.get("params", {})
            return bool(message.get("method")) and bool(
                params.get("name") or params.get("uri")
            )
        if protocol == Protocol.A2A:
            return bool(message.get("role")) and bool(message.get("parts"))
        return bool(message.get("payload", {}).get("intent"))


# ---------------------------------------------------------------------------
# Extração: protocolo de origem -> forma intermediária
# ---------------------------------------------------------------------------


def _keep_unknown(
    structure: SemanticStructure,
    data: dict[str, Any],
    known: set[str],
    prefix: str = "",
) -> None:
    """Guarda em ``unmapped`` todo campo que o extrator não conhece."""
    for key, value in data.items():
        if key not in known:
            structure.unmapped[f"{prefix}{key}"] = value


def _as_dict(structure: SemanticStructure, value: Any, path: str) -> dict[str, Any]:
    """Devolve o objeto em ``value``; outro tipo vai para ``unmapped``."""
    if value is None:
        return {}
    if isinstance(value, dict):
        return value
    structure.unmapped[path] = value
    return {}


def _extract_mcp(message: dict[str, Any], out: SemanticStructure) -> None:
    _keep_unknown(out, message, {"jsonrpc", "id", "method", "params"})
    out.correlation_id = message.get("id")
    method = message.get("method")
    params = _as_dict(out, message.get("params"), "params")

    if method == "tools/call":
        out.operation = "tool_call"
        name_key = "name"
        _keep_unknown(out, params, {"name", "arguments", "_meta"}, "params.")
        out.arguments = dict(
            _as_dict(out, params.get("arguments"), "params.arguments")
        )
    elif method == "resources/read":
        out.operation = "resource_read"
        name_key = "uri"
        _keep_unknown(out, params, {"uri", "_meta"}, "params.")
    else:
        out.blocker = f"método MCP sem correspondência: {method!r}"
        _keep_unknown(out, params, set(), "params.")
        return

    name = params.get(name_key)
    if isinstance(name, str) and name:
        out.name = name
    else:
        out.blocker = f"params.{name_key} ausente ou inválido"

    meta = _as_dict(out, params.get("_meta"), "params._meta")
    _keep_unknown(out, meta, {"context"}, "params._meta.")
    out.context = dict(_as_dict(out, meta.get("context"), "params._meta.context"))


def _extract_a2a(message: dict[str, Any], out: SemanticStructure) -> None:
    _keep_unknown(
        out,
        message,
        {"kind", "messageId", "role", "parts", "contextId", "taskId", "metadata"},
    )
    if message.get("role") not in ("user", "ROLE_USER"):
        out.blocker = (
            "só mensagem do papel 'user' é um pedido; "
            f"papel recebido: {message.get('role')!r}"
        )

    metadata = _as_dict(out, message.get("metadata"), "metadata")
    _keep_unknown(out, metadata, {"correlationId", "context"}, "metadata.")
    out.context = dict(_as_dict(out, metadata.get("context"), "metadata.context"))
    if "contextId" in message:
        out.context["contextId"] = message["contextId"]
    out.correlation_id = metadata.get("correlationId")
    if "taskId" in message:
        if out.correlation_id is None:
            out.correlation_id = message["taskId"]
            out.notes.append(
                "taskId segue como identificador de correlação; "
                "deixa de referenciar a tarefa"
            )
        else:
            out.unmapped["taskId"] = message["taskId"]

    parts = message.get("parts")
    if not isinstance(parts, list):
        out.unmapped["parts"] = parts
        parts = []
    for index, part in enumerate(parts):
        data = part.get("data") if isinstance(part, dict) else None
        is_call = (
            not out.operation
            and isinstance(data, dict)
            and isinstance(data.get("skill"), str)
            and bool(data["skill"])
        )
        if not is_call:
            out.unmapped[f"parts[{index}]"] = part
            continue
        out.operation = "tool_call"
        out.name = data["skill"]
        path = f"parts[{index}].data"
        out.arguments = dict(
            _as_dict(out, data.get("arguments"), f"{path}.arguments")
        )
        _keep_unknown(out, data, {"skill", "arguments"}, f"{path}.")
        known = {"data", "type", "kind"}
        if part.get("mediaType") == "application/json":
            known.add("mediaType")
        _keep_unknown(out, part, known, f"parts[{index}].")

    if not out.operation and not out.blocker:
        out.blocker = "nenhuma parte nomeia a skill pedida (data.skill)"


def _extract_acp(message: dict[str, Any], out: SemanticStructure) -> None:
    _keep_unknown(
        out, message, {"acp_version", "message_type", "payload", "correlation_id"}
    )
    out.correlation_id = message.get("correlation_id")
    message_type = message.get("message_type", "request")
    if message_type != "request":
        out.blocker = f"só 'request' é um pedido; tipo recebido: {message_type!r}"

    payload = _as_dict(out, message.get("payload"), "payload")
    _keep_unknown(out, payload, {"intent", "parameters", "context"}, "payload.")
    parameters = dict(
        _as_dict(out, payload.get("parameters"), "payload.parameters")
    )
    out.context = dict(_as_dict(out, payload.get("context"), "payload.context"))

    intent = payload.get("intent")
    if not isinstance(intent, str) or not intent:
        out.blocker = out.blocker or "payload.intent ausente ou inválido"
        _keep_unknown(out, parameters, set(), "payload.parameters.")
    elif intent == "resources/read":
        out.operation = "resource_read"
        uri = parameters.pop("dataset_uri", None)
        _keep_unknown(out, parameters, set(), "payload.parameters.")
        if isinstance(uri, str) and uri:
            out.name = uri
        else:
            out.blocker = "payload.parameters.dataset_uri ausente"
    else:
        out.operation = "tool_call"
        out.name = intent
        out.arguments = parameters


_EXTRACTORS = {
    Protocol.MCP: _extract_mcp,
    Protocol.A2A: _extract_a2a,
    Protocol.ACP: _extract_acp,
}


# ---------------------------------------------------------------------------
# Tradutor Semântico Principal
# ---------------------------------------------------------------------------


class SemanticTranslator:
    """
    Tradutor semântico central do framework NL-Agent.

    Implementa o Algoritmo 5.1 (Tradução Semântica) com 5 etapas:
    1. EXTRAIR — Análise semântica da mensagem de origem
    2. IDENTIFICAR — Consulta oracular para campos sem correspondência fixa
    3. TRANSFORMAR — Composição no formato do destino
    4. VALIDAR — Verificação dos campos obrigatórios
    5. RETORNAR — Mensagem traduzida com metadados

    Parâmetros:
        oracle: objeto com ``query_alignments(concepts, source_protocol,
            target_protocol)`` que devolve ``OntologyAlignment``. O alvo de
            cada alinhamento é ``arguments.<nome>`` ou ``context.<nome>``.
        ontology_registry: registro de ontologias por protocolo (ainda não usado)
        min_confidence: confiança mínima para aplicar uma proposta do oráculo
    """

    def __init__(
        self,
        oracle: Any = None,
        ontology_registry: dict[str, Any] | None = None,
        min_confidence: float = 0.95,
    ) -> None:
        if oracle is not None and not callable(
            getattr(oracle, "query_alignments", None)
        ):
            raise TypeError("oracle precisa ter o método query_alignments")
        self.oracle = oracle
        self.ontology = ontology_registry or {}
        self.min_confidence = min_confidence
        self.nl_reasoner = NaturalLogicReasoner()

    # -----------------------------------------------------------------------
    # API Pública
    # -----------------------------------------------------------------------

    def translate(
        self,
        message: dict[str, Any],
        source_protocol: Protocol,
        target_protocol: Protocol,
    ) -> TranslationResult:
        """
        Traduz um pedido entre protocolos, sem alterar a mensagem de origem.

        Args:
            message: Mensagem no formato do protocolo de origem
            source_protocol: Protocolo de origem (MCP, A2A ou ACP)
            target_protocol: Protocolo de destino

        Returns:
            TranslationResult. Se ``delivered`` for falso, nada deve ser enviado.
        """
        message = copy.deepcopy(message)
        log = [f"[1/5] Extraindo semântica de {source_protocol.value}"]

        if not isinstance(message, dict) or not message:
            structure = SemanticStructure(blocker="mensagem vazia ou inválida")
        elif source_protocol == target_protocol:
            log.append("[5/5] Mesmo protocolo: mensagem mantida")
            return TranslationResult(
                message, source_protocol, target_protocol, [], 1.0, log
            )
        else:
            structure = self._extract_semantics(message, source_protocol)

        log.append(f"[2/5] Buscando correspondências → {target_protocol.value}")
        losses, confidence = self._query_alignments(
            structure, source_protocol, target_protocol, log
        )

        log.append("[3/5] Compondo a mensagem de destino")
        if target_protocol == Protocol.A2A and structure.operation == "resource_read":
            structure.blocker = structure.blocker or "A2A não tem leitura de recurso"

        translated: dict[str, Any] = {}
        if not structure.blocker and not structure.unmapped:
            translated = self._compose(structure, target_protocol)
            log.append("[4/5] Validando campos obrigatórios do destino")
            if not self.nl_reasoner.is_consistent(translated, target_protocol):
                structure.blocker = "mensagem de destino incompleta"
                translated = {}

        for note in structure.notes:
            losses.append(SemanticLoss("estrutura", note, "valor transportado", 0.0))

        if not translated:
            confidence = 0.0
            if structure.blocker:
                losses.append(
                    SemanticLoss("mensagem", structure.blocker, "não entregue", 1.0)
                )
            for path in structure.unmapped:
                losses.append(
                    SemanticLoss(
                        path, f"'{path}' sem correspondência (⊥)", "não entregue", 1.0
                    )
                )
            log.append("[5/5] ⊥: nada foi entregue")
        else:
            log.append("[5/5] Tradução concluída")

        return TranslationResult(
            message=translated,
            source_protocol=source_protocol,
            target_protocol=target_protocol,
            semantic_losses=losses,
            confidence=confidence,
            translation_log=log,
            unmapped=structure.unmapped,
        )

    # -----------------------------------------------------------------------
    # Métodos Internos
    # -----------------------------------------------------------------------

    def _extract_semantics(
        self, message: dict[str, Any], protocol: Protocol
    ) -> SemanticStructure:
        """Etapa 1: Extrai a forma intermediária, com os valores."""
        structure = SemanticStructure()
        _EXTRACTORS[protocol](message, structure)
        return structure

    def _query_alignments(
        self,
        structure: SemanticStructure,
        source_protocol: Protocol,
        target_protocol: Protocol,
        log: list[str],
    ) -> tuple[list[SemanticLoss], float]:
        """
        Etapa 2: pede ao oráculo destino para os campos sem correspondência.

        Uma proposta só é aplicada se for de equivalência, tiver confiança
        suficiente e apontar para uma chave livre de ``arguments`` ou
        ``context``. O nome da operação nunca é alterado pelo oráculo.
        """
        losses: list[SemanticLoss] = []
        confidence = 1.0
        if self.oracle is None or not structure.unmapped or structure.blocker:
            return losses, confidence

        proposals = self.oracle.query_alignments(
            list(structure.unmapped), source_protocol, target_protocol
        )
        slots = {"arguments": structure.arguments, "context": structure.context}
        for alignment in proposals:
            slot_name, _, key = alignment.target_entity.partition(".")
            slot = slots.get(slot_name)
            if (
                alignment.source_entity not in structure.unmapped
                or alignment.relation is not SemanticRelation.EQUIVALENT
                or not self.min_confidence <= alignment.confidence <= 1.0
                or slot is None
                or not key
                or key in slot
            ):
                continue
            slot[key] = structure.unmapped.pop(alignment.source_entity)
            confidence = min(confidence, alignment.confidence)
            losses.append(
                SemanticLoss(
                    alignment.source_entity,
                    "correspondência proposta pelo oráculo",
                    f"transportado em {alignment.target_entity}",
                    1.0 - alignment.confidence,
                )
            )
            log.append(
                f"  ◐ Oráculo: {alignment.source_entity} → {alignment.target_entity}"
            )
        return losses, confidence

    def _compose(
        self, structure: SemanticStructure, target_protocol: Protocol
    ) -> dict[str, Any]:
        """Etapa 3: compõe o pedido no formato do protocolo de destino."""
        context = dict(structure.context)
        correlation_id = structure.correlation_id
        is_read = structure.operation == "resource_read"

        if target_protocol == Protocol.MCP:
            params: dict[str, Any] = (
                {"uri": structure.name}
                if is_read
                else {"name": structure.name, "arguments": structure.arguments}
            )
            if context:
                params["_meta"] = {"context": context}
                structure.notes.append(
                    "MCP não tem campo de contexto; segue em _meta, "
                    "que o servidor pode ignorar"
                )
            return {
                "jsonrpc": "2.0",
                "id": str(uuid.uuid4()) if correlation_id is None else correlation_id,
                "method": "resources/read" if is_read else "tools/call",
                "params": params,
            }

        if target_protocol == Protocol.A2A:
            structure.notes.append(
                "A2A não tem campo para nomear a skill; nome e argumentos seguem "
                "em parts[0].data (convenção deste framework)"
            )
            message: dict[str, Any] = {
                "messageId": str(uuid.uuid4()),
                "role": "ROLE_USER",
                "parts": [
                    {
                        "data": {
                            "skill": structure.name,
                            "arguments": structure.arguments,
                        }
                    }
                ],
            }
            if "contextId" in context:
                message["contextId"] = context.pop("contextId")
            metadata: dict[str, Any] = {}
            if correlation_id is not None:
                metadata["correlationId"] = correlation_id
            if context:
                metadata["context"] = context
            if metadata:
                message["metadata"] = metadata
            return message

        acp: dict[str, Any] = {
            "acp_version": "1.0",
            "message_type": "request",
            "payload": {
                "intent": "resources/read" if is_read else structure.name,
                "parameters": (
                    {"dataset_uri": structure.name} if is_read else structure.arguments
                ),
                "context": context,
            },
        }
        if correlation_id is not None:
            acp["correlation_id"] = correlation_id
        return acp


# ---------------------------------------------------------------------------
# Ponto de entrada para demonstração
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    translator = SemanticTranslator()

    # Exemplo: Traduzir mensagem MCP → A2A
    mcp_message = {
        "jsonrpc": "2.0",
        "method": "tools/call",
        "params": {
            "name": "semantic_search",
            "arguments": {"query": "protocolos multi-agente", "limit": 10},
        },
        "id": 1,
    }

    result = translator.translate(mcp_message, Protocol.MCP, Protocol.A2A)

    print("=" * 60)
    print("  TRADUÇÃO SEMÂNTICA: MCP → A2A")
    print("=" * 60)
    print(f"\n  Entregue: {result.delivered}")
    print(f"  Mensagem: {result.message}")
    print(f"  Transporte estrutural: {result.preservation_rate:.2%}")
    print("\n  Log de tradução:")
    for entry in result.translation_log:
        print(f"    {entry}")
    print()
