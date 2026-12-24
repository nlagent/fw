"""
oracle_query.py — Padrões de Consulta Oracular (NL-Agent Framework)

Implementa padrões de invocação que maximizam a precisão das consultas
a oráculos epistêmicos (LLMs/LRMs), conforme seção 4.3.2 da dissertação.

Definição 4 (Oráculo Epistêmico):
    O = ⟨D, Q, R, φ⟩ onde:
    D = domínio de conhecimento
    Q = consultas admissíveis
    R = respostas possíveis
    φ: Q → R = função de resposta

Propriedades:
    (O1) Consistência: φ(q) não contradiz conhecimento prévio
    (O2) Completude Parcial: ∃q ∈ Q tal que φ(q) = ⊥
    (O3) Opacidade: mecanismo interno de φ não é observável

Autor: Framework NL-Agent, 2026
"""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass, field
from enum import Enum
from typing import Any


# ---------------------------------------------------------------------------
# Tipos
# ---------------------------------------------------------------------------

class OracleType(Enum):
    """Tipos de oráculo conforme taxonomia (seção 4.1.2)."""
    FIRST_ORDER = "first_order"    # Consultas factuais diretas
    SECOND_ORDER = "second_order"  # Sobre conhecimento de outros agentes
    HIGHER_ORDER = "higher_order"  # Meta-epistêmico


class OracleRole(Enum):
    """Papel funcional do oráculo na mediação (seção 4.2.1)."""
    SEMANTIC = "semantic"          # Preservação de significado
    ONTOLOGICAL = "ontological"    # Tradução de conceitos
    PRAGMATIC = "pragmatic"        # Adaptação contextual


class OracleUnavailableError(RuntimeError):
    """Não há oráculo configurado para responder à consulta."""


class ModelTier(Enum):
    """
    Classificação do modelo conforme a dualidade LLM/LRM.
    System 1 = rápido, intuitivo (LLM)
    System 2 = lento, deliberativo (LRM)
    """
    SYSTEM_1_LLM = "llm"   # GPT-4o, Gemini Flash — tradução, resumo
    SYSTEM_2_LRM = "lrm"   # o1, R1, Gemini Pro — compliance, cálculos


@dataclass
class OracleResponse:
    """Resposta estruturada de um oráculo epistêmico."""
    answer: str
    confidence: float                       # 0.0 a 1.0
    sources: list[str] = field(default_factory=list)
    caveats: list[str] = field(default_factory=list)
    oracle_type: OracleType = OracleType.FIRST_ORDER
    model_tier: ModelTier = ModelTier.SYSTEM_1_LLM
    latency_ms: float = 0.0
    simulated: bool = False  # resposta fictícia, pedida com simulate=True
    degraded: bool = False  # pedia LRM, mas quem respondeu foi o LLM

    @property
    def is_high_confidence(self) -> bool:
        """Confiança alta vinda de um oráculo real e adequado à tarefa."""
        return self.confidence >= 0.85 and not (self.simulated or self.degraded)

    @property
    def requires_human_review(self) -> bool:
        """Baixa confiança, simulação ou modelo abaixo do pedido."""
        return self.confidence < 0.70 or self.simulated or self.degraded


@dataclass
class SemanticAlignmentQuery:
    """Consulta de alinhamento semântico entre protocolos."""
    source_protocol: str
    source_concept: str
    source_definition: str
    target_protocol: str
    target_concept: str
    constraints: list[str] = field(default_factory=list)


@dataclass
class AlignmentResponse:
    """Resposta de alinhamento semântico."""
    relation: str        # ≡, ⊑, ⊒, ⊥
    confidence: float
    mapping: dict[str, str] = field(default_factory=dict)
    semantic_gaps: list[dict[str, str]] = field(default_factory=list)
    simulated: bool = False


# ---------------------------------------------------------------------------
# Roteamento e leitura das respostas
# ---------------------------------------------------------------------------

# Casa palavras inteiras ou radicais no início da palavra: "leitura" não é
# "lei" e "rotatividade" não é "rota".
_LRM_PATTERN = re.compile(
    r"\b(?:leis?|i?lega(?:l\w*|is)|rotas?|fundeb|pdde|pnae)\b"
    r"|\b(?:calcul|cálcul|orçament|compliance|otimiz|nutricional|audit|verific"
    r"|consistên|inconsistên)\w*"
)

_RELATIONS = {
    "≡": "≡",
    "⊑": "⊑",
    "⊒": "⊒",
    "⊥": "⊥",
    "equivalent": "≡",
    "subsumes": "⊑",
    "superclass": "⊒",
    "disjoint": "⊥",
}


def _extract_json(raw: Any, required_key: str) -> dict[str, Any] | None:
    """Acha o primeiro objeto JSON com ``required_key``, mesmo cercado de texto."""
    if not isinstance(raw, str):
        return None
    text = re.sub(r"<think>.*?</think>", "", raw, flags=re.DOTALL)
    decoder = json.JSONDecoder()
    for match in re.finditer(r"\{", text):
        try:
            data, _ = decoder.raw_decode(text, match.start())
        except json.JSONDecodeError:
            continue
        if isinstance(data, dict) and required_key in data:
            return data
    return None


def _valid_confidence(value: Any) -> float | None:
    """Devolve a confiança em [0, 1] ou ``None`` se o valor não servir."""
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) and 0.0 <= number <= 1.0 else None


def _text_list(value: Any) -> list[str]:
    """Normaliza ``sources`` e ``caveats`` para lista de textos."""
    if value is None:
        return []
    items = value if isinstance(value, list) else [value]
    return [str(item) for item in items]


# ---------------------------------------------------------------------------
# Motor de Consulta Oracular
# ---------------------------------------------------------------------------

class OracleQuery:
    """
    Consulta oracular com contexto e restrições.

    Implementa o padrão de Consulta Estruturada com Contexto (seção 4.3.2).
    Roteia automaticamente para o tipo de oráculo adequado conforme a
    Heurística de Roteamento (seção 7.1.3).

    Args:
        llm_endpoint: endpoint do oráculo semântico (LLM), com ``generate``
        lrm_endpoint: endpoint do oráculo raciocinador (LRM), com ``generate``
        simulate: se verdadeiro, responde com dados fictícios quando não há
            endpoint. Sem isso, a consulta falha.
    """

    def __init__(
        self,
        llm_endpoint: Any = None,
        lrm_endpoint: Any = None,
        simulate: bool = False,
    ) -> None:
        for endpoint in (llm_endpoint, lrm_endpoint):
            if endpoint is not None and not callable(
                getattr(endpoint, "generate", None)
            ):
                raise TypeError("endpoint de oráculo precisa ter o método generate")
        self.llm = llm_endpoint
        self.lrm = lrm_endpoint
        self.simulate = simulate

    # -----------------------------------------------------------------------
    # Consulta genérica com contexto
    # -----------------------------------------------------------------------

    def query_with_context(
        self,
        question: str,
        context: str,
        constraints: list[str] | None = None,
        oracle_type: OracleType = OracleType.FIRST_ORDER,
    ) -> OracleResponse:
        """
        Consulta oracular com contexto e restrições.

        Args:
            question: Pergunta em linguagem natural
            context: Conhecimento prévio relevante
            constraints: Restrições sobre a resposta
            oracle_type: Tipo de consulta (1ª, 2ª ou superior)

        Returns:
            OracleResponse com resposta estruturada e metadados epistêmicos
        """
        constraints = constraints or []

        # Heurística de Roteamento: determinar o modelo adequado
        wanted = self._classify_task(question, constraints)
        prompt = self._construct_prompt(question, context, constraints)

        endpoint, tier = self._select_endpoint(wanted)
        if endpoint is None:
            raw = self._simulate_response(question)
        else:
            raw = self._invoke_oracle(endpoint, prompt)

        response = self._parse_response(raw, oracle_type, tier)
        response.simulated = endpoint is None
        if wanted == ModelTier.SYSTEM_2_LRM and tier == ModelTier.SYSTEM_1_LLM:
            response.degraded = True
            response.caveats.append("LRM indisponível: respondido pelo LLM")
        return response

    # -----------------------------------------------------------------------
    # Consulta de alinhamento semântico
    # -----------------------------------------------------------------------

    def query_alignment(self, query: SemanticAlignmentQuery) -> AlignmentResponse:
        """
        Consulta oracular para alinhamento semântico entre protocolos.

        Implementa o Protocolo de Consulta Oracular (seção 4.2.2).
        """
        prompt = self._construct_alignment_prompt(query)

        endpoint, _ = self._select_endpoint(ModelTier.SYSTEM_1_LLM)
        if endpoint is None:
            raw = self._simulate_alignment()
        else:
            raw = self._invoke_oracle(endpoint, prompt)

        response = self._parse_alignment(raw)
        response.simulated = endpoint is None
        return response

    # -----------------------------------------------------------------------
    # Métodos Internos
    # -----------------------------------------------------------------------

    def _classify_task(
        self, question: str, constraints: list[str]
    ) -> ModelTier:
        """
        Heurística de Roteamento LLM/LRM (seção 7.1.3).

        Classifica a tarefa para direcionar ao tipo de oráculo adequado:
        - LLM: tradução, resumo, formatação
        - LRM: cálculos, compliance, otimização
        """
        lrm_keywords = [
            "calcul", "orçament", "fundeb", "pdde", "compliance",
            "otimiz", "rota", "nutricional", "pnae", "lei", "legal",
            "audit", "verific", "consistên",
        ]

        text = " ".join([question, *constraints]).lower()
        if _LRM_PATTERN.search(text):
            return ModelTier.SYSTEM_2_LRM

        return ModelTier.SYSTEM_1_LLM

    def _select_endpoint(self, wanted: ModelTier) -> tuple[Any, ModelTier]:
        """
        Escolhe o endpoint e informa o nível de quem vai de fato responder.

        Sem o nível pedido, usa o outro. Sem nenhum, só prossegue no modo de
        simulação (endpoint ``None``).
        """
        options = [
            (self.llm, ModelTier.SYSTEM_1_LLM),
            (self.lrm, ModelTier.SYSTEM_2_LRM),
        ]
        if wanted == ModelTier.SYSTEM_2_LRM:
            options.reverse()
        for endpoint, tier in options:
            if endpoint is not None:
                return endpoint, tier
        if self.simulate:
            return None, wanted
        raise OracleUnavailableError("nenhum oráculo configurado")

    def _construct_prompt(
        self, question: str, context: str, constraints: list[str]
    ) -> str:
        """Constrói prompt estruturado para consulta oracular."""
        constraints_text = "\n".join(f"  - {c}" for c in constraints) if constraints else "  (nenhuma)"

        return f"""Contexto:
{context}

Pergunta:
{question}

Restrições:
{constraints_text}
  - Responder apenas com base no contexto fornecido
  - Indicar nível de confiança (0-1)
  - Citar fontes quando aplicável

Formato de resposta (JSON):
{{
  "answer": "...",
  "confidence": 0.X,
  "sources": [...],
  "caveats": [...]
}}"""

    def _construct_alignment_prompt(self, query: SemanticAlignmentQuery) -> str:
        """Constrói prompt para consulta de alinhamento semântico."""
        return f"""Alinhe semanticamente os conceitos entre protocolos:

Origem:
  Protocolo: {query.source_protocol}
  Conceito: {query.source_concept}
  Definição: {query.source_definition}

Destino:
  Protocolo: {query.target_protocol}
  Conceito: {query.target_concept}

Restrições: {', '.join(query.constraints) if query.constraints else 'nenhuma'}

Determine:
1. Relação semântica (≡ equivalente, ⊑ subsume, ⊒ superclasse, ⊥ disjunto)
2. Mapeamento de campos
3. Lacunas semânticas e resoluções propostas

Responda em JSON."""

    def _invoke_oracle(self, endpoint: Any, prompt: str) -> str:
        """Invoca o oráculo (LLM ou LRM) com o prompt construído."""
        return str(endpoint.generate(prompt))

    def _simulate_response(self, question: str) -> str:
        """Resposta fictícia, com confiança zero."""
        return json.dumps({
            "answer": f"[Resposta simulada para: {question[:80]}...]",
            "confidence": 0.0,
            "sources": [],
            "caveats": ["Oráculo não conectado — resposta simulada"],
        })

    def _simulate_alignment(self) -> str:
        """Alinhamento fictício: não afirma correspondência nenhuma."""
        return json.dumps({
            "relation": "⊥",
            "confidence": 0.0,
            "mapping": {},
            "semantic_gaps": [
                {"gap": "oráculo não conectado", "resolution": "nenhuma"}
            ],
        })

    def _parse_response(
        self, raw: str, oracle_type: OracleType, model_tier: ModelTier
    ) -> OracleResponse:
        """Parseia resposta do oráculo; o que for inválido vale confiança 0."""
        data = _extract_json(raw, "answer")
        if data is None:
            return OracleResponse(
                answer=raw,
                confidence=0.0,
                caveats=["Parse falhou"],
                oracle_type=oracle_type,
                model_tier=model_tier,
            )

        answer = data["answer"]
        if not isinstance(answer, str):
            answer = json.dumps(answer, ensure_ascii=False)
        caveats = _text_list(data.get("caveats"))
        confidence = _valid_confidence(data.get("confidence"))
        if confidence is None:
            confidence = 0.0
            caveats.append("Confiança ausente ou inválida")

        return OracleResponse(
            answer=answer,
            confidence=confidence,
            sources=_text_list(data.get("sources")),
            caveats=caveats,
            oracle_type=oracle_type,
            model_tier=model_tier,
        )

    def _parse_alignment(self, raw: str) -> AlignmentResponse:
        """Parseia resposta de alinhamento; o que for inválido vale ⊥."""
        data = _extract_json(raw, "relation") or {}
        relation = _RELATIONS.get(str(data.get("relation", "⊥")).strip().lower(), "⊥")
        confidence = _valid_confidence(data.get("confidence"))
        mapping = data.get("mapping")
        gaps = data.get("semantic_gaps")

        return AlignmentResponse(
            relation=relation,
            confidence=0.0 if confidence is None else confidence,
            mapping=mapping if isinstance(mapping, dict) else {},
            semantic_gaps=gaps if isinstance(gaps, list) else [],
        )


# ---------------------------------------------------------------------------
# Demonstração
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    oracle = OracleQuery(simulate=True)

    print("=" * 60)
    print("  CONSULTA ORACULAR — Demonstração")
    print("=" * 60)

    # Consulta factual (1ª Ordem → LLM)
    r1 = oracle.query_with_context(
        question="Qual é o status atual do protocolo A2A?",
        context="A2A é um protocolo peer-to-peer desenvolvido pela Google.",
        oracle_type=OracleType.FIRST_ORDER,
    )
    print(f"\n  [1ª Ordem | {r1.model_tier.value}] Confiança: {r1.confidence:.0%}")
    print(f"  Resposta: {r1.answer[:80]}...")

    # Consulta de compliance (→ LRM)
    r2 = oracle.query_with_context(
        question="Esta despesa viola a regra de 70% do FUNDEB?",
        context="Despesa de R$ 150.000 em material didático. Orçamento total: R$ 200.000.",
        constraints=["Verificar conformidade com Lei do FUNDEB"],
        oracle_type=OracleType.FIRST_ORDER,
    )
    print(f"\n  [Compliance | {r2.model_tier.value}] Confiança: {r2.confidence:.0%}")
    print(f"  Resposta: {r2.answer[:80]}...")

    # Alinhamento semântico
    align = oracle.query_alignment(SemanticAlignmentQuery(
        source_protocol="MCP",
        source_concept="tool",
        source_definition="An executable capability exposed by a server",
        target_protocol="A2A",
        target_concept="skill",
        constraints=["preserve_semantics", "maintain_composability"],
    ))
    print(f"\n  [Alinhamento] Relação: {align.relation} | Confiança: {align.confidence:.0%}")
    print(f"  Mapeamento: {align.mapping}")
    print()
