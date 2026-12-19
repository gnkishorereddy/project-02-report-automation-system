import json
from collections.abc import Callable
from dataclasses import dataclass, field
from threading import Lock
from time import monotonic
from typing import TypeVar

from langchain_core.messages import HumanMessage, SystemMessage
from langchain_core.runnables import RunnableConfig
from langsmith import tracing_context
from pydantic import BaseModel

from research_and_analyst.config.settings import ModelConfig
from research_and_analyst.logger import GLOBAL_LOGGER
from research_and_analyst.prompt_lib.deep_research import BASE, PROMPT_VERSION, PROMPTS
from research_and_analyst.schemas.research import Limits
from research_and_analyst.utils.model_loader import ModelLoader

T = TypeVar("T", bound=BaseModel)


class ResearchLimitError(RuntimeError):
    pass


class ModelOutputError(RuntimeError):
    pass


@dataclass
class Budget:
    limits: Limits
    usage: dict = field(default_factory=dict)
    cancelled: Callable[[], bool] | None = None
    _lock: Lock = field(default_factory=Lock)
    _started: float = field(default_factory=monotonic)

    def check(self):
        if self.cancelled and self.cancelled():
            raise ResearchLimitError("Research cancelled")
        if (
            self.usage.get("seconds", 0) + monotonic() - self._started
            >= self.limits.timeout_seconds
        ):
            raise ResearchLimitError("Research time budget exhausted")

    def reserve_model(self, profile: ModelConfig, input_tokens: int):
        self.check()
        reserved = input_tokens + profile.max_output_tokens
        if reserved > profile.context_window:
            raise ResearchLimitError("Model context budget exhausted")
        known_price = (
            profile.input_usd_per_million is not None
            and profile.output_usd_per_million is not None
        )
        cost = (
            self.cost(profile, input_tokens, profile.max_output_tokens)
            if known_price
            else None
        )
        with self._lock:
            if self.usage.get("tokens", 0) + reserved > self.limits.max_tokens:
                raise ResearchLimitError("Research token budget exhausted")
            cap = self.limits.max_cost_usd
            if cap is not None and (
                cost is None or self.usage.get("cost_usd", 0) + cost > cap
            ):
                raise ResearchLimitError(
                    "Model pricing is missing or research cost budget exhausted"
                )
            self.usage["tokens"] = self.usage.get("tokens", 0) + reserved
            self.usage["model_calls"] = self.usage.get("model_calls", 0) + 1
            self.usage["unpriced_calls"] = self.usage.get("unpriced_calls", 0) + int(
                cost is None
            )
            if cost is not None:
                self.usage["cost_usd"] = self.usage.get("cost_usd", 0) + cost
        return reserved, cost

    @staticmethod
    def cost(profile: ModelConfig, input_tokens: int, output_tokens: int) -> float:
        return (
            input_tokens * (profile.input_usd_per_million or 0)
            + output_tokens * (profile.output_usd_per_million or 0)
        ) / 1_000_000

    def settle_model(
        self,
        profile: ModelConfig,
        reservation: tuple[int, float | None],
        metadata: dict,
        duration: float,
    ):
        with self._lock:
            self.usage["model_seconds"] = self.usage.get("model_seconds", 0) + duration
            if not metadata or not metadata.get("total_tokens"):
                return
            input_tokens = metadata.get("input_tokens", 0)
            output_tokens = metadata.get("output_tokens", 0)
            self.usage["tokens"] += metadata["total_tokens"] - reservation[0]
            self.usage["input_tokens"] = (
                self.usage.get("input_tokens", 0) + input_tokens
            )
            self.usage["output_tokens"] = (
                self.usage.get("output_tokens", 0) + output_tokens
            )
            if reservation[1] is not None:
                self.usage["cost_usd"] += (
                    self.cost(profile, input_tokens, output_tokens) - reservation[1]
                )

    def record_model(
        self,
        role: str,
        profile: ModelConfig,
        *,
        retry: bool,
        success: bool,
        duration: float,
        metadata: dict,
    ):
        with self._lock:
            breakdown = self.usage.setdefault("model_breakdown", {})
            key = f"{role}:{profile.provider}:{profile.model_name}"
            entry = breakdown.setdefault(
                key,
                {"calls": 0, "retries": 0, "failures": 0, "seconds": 0.0, "tokens": 0},
            )
            entry["calls"] += 1
            entry["retries"] += int(retry)
            entry["failures"] += int(not success)
            entry["seconds"] += duration
            entry["tokens"] += metadata.get("total_tokens", 0)

    def reserve_tool(self):
        self.check()
        with self._lock:
            calls = self.usage.get("tool_calls", 0)
            if calls >= self.limits.tool_calls:
                return False
            self.usage["tool_calls"] = calls + 1
            return True

    def record_tool(self, duration: float, success: bool):
        with self._lock:
            self.usage["tool_seconds"] = self.usage.get("tool_seconds", 0) + duration
            key = "tool_successes" if success else "tool_failures"
            self.usage[key] = self.usage.get(key, 0) + 1

    def snapshot(self) -> dict:
        with self._lock:
            breakdown = {
                key: entry.copy()
                for key, entry in self.usage.get("model_breakdown", {}).items()
            }
            return self.usage | {
                "seconds": self.usage.get("seconds", 0) + monotonic() - self._started,
                "model_breakdown": breakdown,
            }


class ModelGateway:
    def __init__(self, loader: ModelLoader):
        self.loader = loader

    def ask(self, role: str, schema: type[T], payload: dict, budget: Budget) -> T:
        preferred = self.loader.profile_for(agent=role)
        profile = self.loader.catalog.llm[preferred]
        fallback = profile.fallback
        attempts = [preferred, fallback or preferred]
        system = f"{BASE}\n\n{PROMPTS[role]}"
        data = json.dumps(payload, ensure_ascii=False)
        estimated_input = (
            len((system + data + json.dumps(schema.model_json_schema())).encode()) + 64
        )
        last_error: Exception | None = None

        for number, name in enumerate(attempts):
            profile = self.loader.catalog.llm[name]
            model = self.loader.load_llm(profile=name, structured=True)
            reservation = budget.reserve_model(profile, estimated_input)
            start = monotonic()
            metadata = {}
            success = False
            try:
                with tracing_context(enabled=False):
                    result = model.with_structured_output(
                        schema, include_raw=True
                    ).invoke(
                        [SystemMessage(content=system), HumanMessage(content=data)],
                        config=RunnableConfig(
                            run_name=role,
                            metadata={
                                "provider": profile.provider,
                                "model": profile.model_name,
                                "prompt_version": PROMPT_VERSION,
                            },
                        ),
                    )
                metadata = getattr(result["raw"], "usage_metadata", None) or {}
                if result["parsing_error"] or result["parsed"] is None:
                    raise ModelOutputError(f"Invalid structured response for {role}")
                parsed = schema.model_validate(result["parsed"])
                success = True
                return parsed
            except (ValueError, ModelOutputError, TimeoutError, ConnectionError) as exc:
                last_error = exc
            except Exception as exc:
                status = getattr(exc, "status_code", None)
                if status not in {408, 429, 500, 502, 503, 504} and type(
                    exc
                ).__name__ not in {
                    "APITimeoutError",
                    "APIConnectionError",
                    "ServiceUnavailable",
                    "DeadlineExceeded",
                    "ResourceExhausted",
                }:
                    raise
                last_error = exc
            finally:
                duration = monotonic() - start
                budget.settle_model(profile, reservation, metadata, duration)
                budget.record_model(
                    role,
                    profile,
                    retry=number > 0,
                    success=success,
                    duration=duration,
                    metadata=metadata,
                )
                GLOBAL_LOGGER.info(
                    "Model call finished",
                    role=role,
                    provider=profile.provider,
                    model=profile.model_name,
                    success=success,
                    retry=number,
                    duration_seconds=round(duration, 3),
                    tokens=metadata.get("total_tokens"),
                    prompt_version=PROMPT_VERSION,
                )
        raise ModelOutputError(
            f"Model failed for {role} after {len(attempts)} attempts"
        ) from last_error
