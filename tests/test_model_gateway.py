from types import SimpleNamespace

import pytest
from test_research_graph import limits

from research_and_analyst.config.settings import ModelConfig
from research_and_analyst.schemas.research import Findings, QuerySet
from research_and_analyst.utils.model_loader import (
    Budget,
    ModelGateway,
    ModelRateLimitError,
    RateWindow,
    ResearchLimitError,
    input_tokens,
)
from research_and_analyst.workflows.batching import token_batches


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


def test_rate_limit_respects_retry_after(monkeypatch):
    events = []

    class RateLimit(Exception):
        status_code = 429
        response = SimpleNamespace(headers={"retry-after": "7"})

    class Model:
        def with_structured_output(self, schema, include_raw):
            return self

        def invoke(self, messages, config):
            events.append("call")
            if events == ["call"]:
                raise RateLimit()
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

    profile = ModelConfig(provider="groq", model_name="offline")
    loader = SimpleNamespace(
        catalog=SimpleNamespace(llm={"groq": profile}),
        profile_for=lambda **kw: "groq",
        load_llm=lambda **kw: Model(),
    )
    budget = Budget(limits())
    monkeypatch.setattr(
        budget, "wait_for_rate_limit", lambda seconds: events.append(seconds)
    )
    result = ModelGateway(loader).ask("queries", QuerySet, {"topic": "transit"}, budget)
    assert result.queries == ["Transit network"]
    assert events == ["call", 7, "call"]
    assert budget.usage["tokens"] == 30


def test_exhausted_provider_rate_limit_refunds_tokens_but_records_attempts(monkeypatch):
    class RateLimit(Exception):
        status_code = 429
        response = SimpleNamespace(headers={"retry-after": "0"})

    class Model:
        def with_structured_output(self, schema, include_raw):
            return self

        def invoke(self, messages, config):
            raise RateLimit()

    profile = ModelConfig(provider="groq", model_name="offline")
    loader = SimpleNamespace(
        catalog=SimpleNamespace(llm={"groq": profile}),
        profile_for=lambda **kw: "groq",
        load_llm=lambda **kw: Model(),
    )
    waits = []
    budget = Budget(limits())
    monkeypatch.setattr(budget, "wait_for_rate_limit", waits.append)

    with pytest.raises(ModelRateLimitError, match="groq rate limit reached") as error:
        ModelGateway(loader).ask("queries", QuerySet, {"topic": "transit"}, budget)

    assert isinstance(error.value.__cause__, RateLimit)
    assert waits == [1.0, 1.0]
    assert budget.usage["tokens"] == 0
    assert budget.usage["model_calls"] == 2
    usage = budget.usage["model_breakdown"]["queries:groq:offline"]
    assert usage["retries"] == 1 and usage["failures"] == 2


def test_provider_permission_error_is_recorded_without_retry():
    calls = []

    class PermissionDenied(Exception):
        status_code = 403

    class Model:
        def with_structured_output(self, schema, include_raw):
            return self

        def invoke(self, messages, config):
            calls.append(config["run_name"])
            raise PermissionDenied("Model access denied")

    profile = ModelConfig(provider="openai", model_name="offline")
    loader = SimpleNamespace(
        catalog=SimpleNamespace(llm={"openai": profile}),
        profile_for=lambda **kw: "openai",
        load_llm=lambda **kw: Model(),
    )
    budget = Budget(limits())
    with pytest.raises(PermissionDenied, match="Model access denied"):
        ModelGateway(loader).ask("queries", QuerySet, {"topic": "transit"}, budget)
    assert calls == ["queries"]
    assert budget.usage["model_calls"] == 1


def test_rate_limit_wait_respects_research_time_budget():
    budget = Budget(limits())
    with pytest.raises(ResearchLimitError, match="remaining research time budget"):
        budget.wait_for_rate_limit(budget.limits.timeout_seconds + 1)


def test_batches_fit_the_configured_model_request_limit():
    passages = [
        {"id": str(i), "source_id": "source", "text": "x" * 500} for i in range(4)
    ]

    def payload(group):
        return {"analyst": "Transport analyst", "passages": group}

    capacity = input_tokens("analyst", Findings, payload(passages[:2])) + 256
    profile = ModelConfig(
        provider="groq",
        model_name="offline",
        context_window=16000,
        max_output_tokens=256,
        tokens_per_minute=capacity,
    )
    loader = SimpleNamespace(
        catalog=SimpleNamespace(llm={"groq": profile}), profile_for=lambda **kw: "groq"
    )
    gateway = ModelGateway(loader)
    groups = list(
        token_batches(
            passages,
            lambda group: gateway.fits_payload("analyst", Findings, payload(group)),
        )
    )
    assert [len(group) for group in groups] == [2, 2]
    assert [passage for group in groups for passage in group] == passages
    assert not gateway.fits_payload("analyst", Findings, payload(passages))


def test_batching_preserves_fit_checks_and_rejects_an_oversized_item():
    checks = []

    def fits(group):
        checks.append(group.copy())
        return sum(group) <= 4

    assert token_batches([1, 2, 4, 1], fits, maximum=2) == [[1, 2], [4], [1]]
    assert checks == [[1], [1, 2], [4], [4, 1], [1]]
    with pytest.raises(ResearchLimitError, match="A single research item exceeds"):
        token_batches([5], fits)


def test_rate_window_is_shared_only_by_paced_calls_to_the_same_model(monkeypatch):
    from research_and_analyst.utils import model_loader

    monkeypatch.setattr(model_loader, "_rate_windows", {})
    profile = ModelConfig(provider="groq", model_name="offline", requests_per_minute=10)
    same_model = ModelConfig(provider="groq", model_name="offline", tokens_per_minute=8000)
    unpaced = ModelConfig(provider="groq", model_name="offline")
    other_model = ModelConfig(provider="groq", model_name="different", requests_per_minute=10)

    window = model_loader._rate_window_for(profile)
    assert window is not None
    assert model_loader._rate_window_for(same_model) is window
    assert model_loader._rate_window_for(unpaced) is None
    assert model_loader._rate_window_for(other_model) is not window


def test_rolling_minute_token_window_waits_for_capacity(monkeypatch):
    from research_and_analyst.utils import model_loader

    clock = [100.0]
    monkeypatch.setattr(model_loader, "monotonic", lambda: clock[0])
    window = RateWindow()
    window.calls.append([100.0, 6000])
    profile = ModelConfig(
        provider="groq",
        model_name="offline",
        tokens_per_minute=8000,
        requests_per_minute=10,
    )
    waits = []

    def wait(seconds):
        waits.append(seconds)
        clock[0] += seconds

    budget = SimpleNamespace(wait_for_rate_limit=wait)
    window.wait_for_capacity(profile, 3000, budget)
    assert waits == [60.0]
    assert not window.calls
