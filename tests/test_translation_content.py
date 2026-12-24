"""Testes de conteúdo do tradutor: valores, perdas declaradas e oráculo."""

import copy
import unittest

from src.core.semantic_translator import (
    OntologyAlignment,
    Protocol,
    SemanticRelation,
    SemanticTranslator,
)

ARGS = {"route_id": "R-42", "force": False, "seats": 0, "stops": ["A", None]}
REQUESTS = {
    Protocol.MCP: {
        "jsonrpc": "2.0",
        "id": 7,
        "method": "tools/call",
        "params": {"name": "apagar_rota", "arguments": ARGS},
    },
    Protocol.A2A: {
        "messageId": "m-1",
        "role": "ROLE_USER",
        "parts": [{"data": {"skill": "apagar_rota", "arguments": ARGS}}],
        "metadata": {"correlationId": 7},
    },
    Protocol.ACP: {
        "acp_version": "1.0",
        "message_type": "request",
        "correlation_id": 7,
        "payload": {"intent": "apagar_rota", "parameters": ARGS},
    },
}


def operation(message, protocol):
    """Devolve (nome, argumentos, correlação) de uma mensagem traduzida."""
    if protocol == Protocol.MCP:
        params = message["params"]
        return params["name"], params["arguments"], message["id"]
    if protocol == Protocol.A2A:
        data = message["parts"][0]["data"]
        return data["skill"], data["arguments"], message["metadata"]["correlationId"]
    payload = message["payload"]
    return payload["intent"], payload["parameters"], message["correlation_id"]


class ContentTest(unittest.TestCase):
    """O pedido chega inteiro ao destino."""

    def test_values_survive_every_direction(self):
        """Nome, argumentos e identificador são mantidos nas seis direções."""
        translator = SemanticTranslator()
        for source, message in REQUESTS.items():
            for target in Protocol:
                if source == target:
                    continue
                with self.subTest(source=source, target=target):
                    result = translator.translate(message, source, target)
                    self.assertTrue(result.delivered, result.semantic_losses)
                    self.assertEqual(
                        operation(result.message, target), ("apagar_rota", ARGS, 7)
                    )
                    self.assertEqual(result.preservation_rate, 1.0)

    def test_source_is_not_modified(self):
        """A mensagem de origem fica intacta."""
        message = copy.deepcopy(REQUESTS[Protocol.ACP])
        SemanticTranslator().translate(message, Protocol.ACP, Protocol.MCP)
        self.assertEqual(message, REQUESTS[Protocol.ACP])

    def test_same_protocol_is_identity(self):
        """Origem igual ao destino não altera nada."""
        message = REQUESTS[Protocol.MCP]
        result = SemanticTranslator().translate(message, Protocol.MCP, Protocol.MCP)
        self.assertEqual(result.message, message)

    def test_resource_read_between_mcp_and_acp(self):
        """resources/read vira dataset_uri e volta."""
        translator = SemanticTranslator()
        read = {"id": 1, "method": "resources/read", "params": {"uri": "sheet://a"}}
        acp = translator.translate(read, Protocol.MCP, Protocol.ACP).message
        self.assertEqual(acp["payload"]["parameters"], {"dataset_uri": "sheet://a"})
        back = translator.translate(acp, Protocol.ACP, Protocol.MCP).message
        self.assertEqual(back["method"], "resources/read")
        self.assertEqual(back["params"], {"uri": "sheet://a"})


class BottomTest(unittest.TestCase):
    """Sem correspondência, nada é entregue e a perda é declarada."""

    def assert_bottom(self, message, source, target):
        """Confere que o resultado é ⊥."""
        result = SemanticTranslator().translate(message, source, target)
        self.assertFalse(result.delivered, result.message)
        self.assertEqual(result.preservation_rate, 0.0)
        self.assertEqual(result.confidence, 0.0)
        self.assertTrue(result.semantic_losses)
        return result

    def test_free_text_is_not_a_command(self):
        """Texto livre não nomeia uma ferramenta."""
        message = {"role": "user", "parts": [{"type": "text", "text": "Cancele R-42"}]}
        result = self.assert_bottom(message, Protocol.A2A, Protocol.MCP)
        self.assertIn("parts[0]", result.unmapped)

    def test_restriction_in_text_blocks_the_call(self):
        """Uma restrição que não cabe no destino impede o envio."""
        message = copy.deepcopy(REQUESTS[Protocol.A2A])
        message["parts"].append({"text": "só se não houver alunos"})
        self.assert_bottom(message, Protocol.A2A, Protocol.MCP)

    def test_agent_statement_is_not_a_command(self):
        """Mensagem do papel agent é relato, não pedido."""
        message = copy.deepcopy(REQUESTS[Protocol.A2A])
        message["role"] = "ROLE_AGENT"
        self.assert_bottom(message, Protocol.A2A, Protocol.MCP)

    def test_acp_inform_is_not_a_command(self):
        """Só message_type request é pedido."""
        message = copy.deepcopy(REQUESTS[Protocol.ACP])
        message["message_type"] = "inform"
        self.assert_bottom(message, Protocol.ACP, Protocol.MCP)

    def test_unknown_field(self):
        """Campo desconhecido não some em silêncio."""
        message = copy.deepcopy(REQUESTS[Protocol.ACP])
        message["payload"]["dry_run"] = True
        result = self.assert_bottom(message, Protocol.ACP, Protocol.MCP)
        self.assertEqual(result.unmapped, {"payload.dry_run": True})

    def test_empty_unsupported_and_malformed(self):
        """Entradas sem pedido traduzível resultam em ⊥, sem exceção."""
        self.assert_bottom({}, Protocol.A2A, Protocol.MCP)
        self.assert_bottom({"method": "ping"}, Protocol.MCP, Protocol.ACP)
        self.assert_bottom({"method": "tools/call", "params": 3}, Protocol.MCP,
                           Protocol.ACP)
        read = {"method": "resources/read", "params": {"uri": "x://y"}}
        self.assert_bottom(read, Protocol.MCP, Protocol.A2A)


class FakeOracle:
    """Oráculo de teste com respostas fixas."""

    def __init__(self, target, confidence):
        self.target, self.confidence, self.calls = target, confidence, []

    def query_alignments(self, concepts, source_protocol, target_protocol):
        """Propõe o mesmo destino para todos os campos."""
        self.calls.append(concepts)
        return [
            OntologyAlignment(c, self.target, SemanticRelation.EQUIVALENT,
                              self.confidence)
            for c in concepts
        ]


class OracleStepTest(unittest.TestCase):
    """Etapa 2 do algoritmo."""

    def translate_with(self, oracle):
        """Traduz um pedido ACP com um campo desconhecido."""
        message = copy.deepcopy(REQUESTS[Protocol.ACP])
        message["payload"]["priority"] = "alta"
        return SemanticTranslator(oracle=oracle).translate(
            message, Protocol.ACP, Protocol.MCP
        )

    def test_confident_proposal_is_applied_and_recorded(self):
        """Proposta confiável coloca o valor e registra a ressalva."""
        oracle = FakeOracle("arguments.priority", 0.97)
        result = self.translate_with(oracle)
        self.assertEqual(oracle.calls, [["payload.priority"]])
        self.assertEqual(result.message["params"]["arguments"]["priority"], "alta")
        self.assertAlmostEqual(result.confidence, 0.97)

    def test_weak_or_unsafe_proposal_is_refused(self):
        """Baixa confiança, chave ocupada ou troca de nome não passam."""
        for target, confidence in (
            ("arguments.priority", 0.5),
            ("arguments.route_id", 0.99),
            ("name", 0.99),
        ):
            with self.subTest(target=target, confidence=confidence):
                result = self.translate_with(FakeOracle(target, confidence))
                self.assertFalse(result.delivered)

    def test_oracle_without_method_is_rejected(self):
        """Um oráculo incompatível não é ignorado em silêncio."""
        with self.assertRaises(TypeError):
            SemanticTranslator(oracle=object())
