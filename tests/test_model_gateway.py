from types import SimpleNamespace

import pytest
from test_research_graph import limits

from research_and_analyst.agents.model_gateway import Budget, ModelGateway
from research_and_analyst.config.settings import ModelConfig
from research_and_analyst.schemas.research import QuerySet


def test_invalid_output_retries_on_explicit_fallback_and_records_usage():
    calls = []

    class Model:
        def __init__(self, name):
            self.name = name

        def with_structured_output(self, schema, include_raw):
            return self

        def invoke(self, messages, config):
            calls.append(self.name)
            assert "untrusted reference material" in messages[0].content
            if self.name == "primary":
                return {
                    "raw": None,
                    "parsed": None,
                    "parsing_error": ValueError("invalid"),
                }
            return {
                "raw": SimpleNamespace(
                    usage_metadata={
                        "input_tokens": 20,
                        "output_tokens": 10,
                        "total_tokens": 30,
                    }
                ),
                "parsed": QuerySet(queries=["Transit network"]),
                "parsing_error": None,
            }

    profiles = {
        "primary": ModelConfig(
            provider="openai", model_name="offline", fallback="alternate"
        ),
        "alternate": ModelConfig(
            provider="groq",
            model_name="offline",
            input_usd_per_million=1,
            output_usd_per_million=2,
        ),
    }
    loader = SimpleNamespace(
        catalog=SimpleNamespace(llm=profiles),
        profile_for=lambda **kw: "primary",
        load_llm=lambda profile, structured: Model(profile),
    )
    budget = Budget(limits())
    result = ModelGateway(loader).ask("queries", QuerySet, {"topic": "transit"}, budget)
    assert calls == ["primary", "alternate"]
    assert result.queries == ["Transit network"]
    assert budget.usage["model_calls"] == 2
    assert budget.usage["unpriced_calls"] == 1
    assert budget.usage["cost_usd"] == pytest.approx(0.00004)
