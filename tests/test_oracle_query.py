"""Testes do OracleQuery: falhas não podem passar como sucesso."""

import unittest

from src.core.oracle_query import (
    ModelTier,
    OracleQuery,
    OracleUnavailableError,
    SemanticAlignmentQuery,
)

ALIGNMENT = SemanticAlignmentQuery("MCP", "tool", "def", "A2A", "skill")


class Endpoint:
    """Endpoint de teste que devolve um texto fixo."""

    def __init__(self, raw='{"answer": "ok", "confidence": 0.9}'):
        self.raw = raw

    def generate(self, prompt):
        """Devolve o texto configurado."""
        return self.raw


def ask(raw, question="resumo"):
    """Consulta um LLM de teste que responde ``raw``."""
    return OracleQuery(llm_endpoint=Endpoint(raw)).query_with_context(question, "c")


class AvailabilityTest(unittest.TestCase):
    """Sem oráculo, a consulta falha ou é marcada como simulada."""

    def test_no_endpoint_fails(self):
        """Não há resposta fictícia por padrão."""
        with self.assertRaises(OracleUnavailableError):
            OracleQuery().query_with_context("status?", "c")
        with self.assertRaises(OracleUnavailableError):
            OracleQuery().query_alignment(ALIGNMENT)

    def test_endpoint_without_generate_is_rejected(self):
        """Endpoint incompatível não vira simulação."""
        with self.assertRaises(TypeError):
            OracleQuery(llm_endpoint=object())

    def test_simulation_requires_review(self):
        """A simulação pedida tem confiança zero."""
        response = OracleQuery(simulate=True).query_with_context("status?", "c")
        self.assertTrue(response.simulated and response.requires_human_review)
        self.assertEqual(response.confidence, 0.0)
        alignment = OracleQuery(simulate=True).query_alignment(ALIGNMENT)
        self.assertEqual((alignment.relation, alignment.confidence), ("⊥", 0.0))

    def test_llm_answering_for_lrm_is_recorded(self):
        """O registro traz quem respondeu, e pede revisão."""
        response = ask('{"answer": "ok", "confidence": 0.99}', "cálculo do FUNDEB")
        self.assertEqual(response.model_tier, ModelTier.SYSTEM_1_LLM)
        self.assertTrue(response.degraded and response.requires_human_review)
        self.assertFalse(response.is_high_confidence)

    def test_lrm_alone_serves_simple_question(self):
        """Com só o LRM, a pergunta simples vai para ele."""
        oracle = OracleQuery(lrm_endpoint=Endpoint())
        response = oracle.query_with_context("resumo", "c")
        self.assertEqual(response.answer, "ok")
        self.assertEqual(response.model_tier, ModelTier.SYSTEM_2_LRM)
        self.assertFalse(response.simulated or response.degraded)


class ParsingTest(unittest.TestCase):
    """Respostas mal formadas não geram exceção nem confiança indevida."""

    def test_fenced_json_and_think_block(self):
        """JSON cercado de marcação ou raciocínio é lido."""
        raw = (
            '<think>{"answer": "x"}</think>'
            '```json\n{"answer":"a","confidence":0.9}```'
        )
        response = ask(raw)
        self.assertEqual((response.answer, response.confidence), ("a", 0.9))

    def test_invalid_confidence_requires_review(self):
        """Valores fora do contrato valem zero."""
        for value in ("7", "-1", "null", '"alta"', "true", "NaN"):
            with self.subTest(value=value):
                response = ask(f'{{"answer": "a", "confidence": {value}}}')
                self.assertEqual(response.confidence, 0.0)
                self.assertTrue(response.requires_human_review)

    def test_non_object_answers(self):
        """Lista ou texto solto viram falha de leitura."""
        for raw in ("[1, 2]", "sem json", ""):
            with self.subTest(raw=raw):
                response = ask(raw)
                self.assertEqual(response.confidence, 0.0)
                self.assertIn("Parse falhou", response.caveats)


class RoutingTest(unittest.TestCase):
    """Roteamento por palavras, não por pedaços de palavras."""

    def test_routing(self):
        """Casos que o casamento por substring errava."""
        oracle = OracleQuery()
        llm, lrm = ModelTier.SYSTEM_1_LLM, ModelTier.SYSTEM_2_LRM
        cases = {
            "Qual a leitura do relatório?": llm,
            "Há rotatividade de pessoal?": llm,
            "Otimizar as rotas": lrm,
            "O que diz a lei?": lrm,
            "Cálculo do orçamento": lrm,
            "Há inconsistência nos dados?": lrm,
        }
        for question, tier in cases.items():
            with self.subTest(question=question):
                self.assertEqual(oracle._classify_task(question, []), tier)
