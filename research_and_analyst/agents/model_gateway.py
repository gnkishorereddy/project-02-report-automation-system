import json
from collections import deque
from collections.abc import Callable
from contextlib import nullcontext
from dataclasses import dataclass, field
from threading import Lock
from time import monotonic, sleep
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


class ModelRateLimitError(ModelOutputError):
    pass


def input_tokens(role: str, schema: type[BaseModel], payload: dict) -> int:
    # Conservative UTF-8 estimate also includes instructions and the output schema.
    # Actual usage is reconciled from provider metadata after each call.
    system = f"{BASE}\n\n{PROMPTS[role]}"
    data = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    return len((system + data + json.dumps(schema.model_json_schema())).encode()) + 64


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

    def wait_for_rate_limit(self, seconds: float):
        remaining = (
            self.limits.timeout_seconds
            - self.usage.get("seconds", 0)
            - (monotonic() - self._started)
        )
        if seconds >= remaining:
            raise ResearchLimitError(
                "Model rate limit wait exceeds the remaining research time budget. Retry or use another model."
            )
        deadline = monotonic() + seconds
        while monotonic() < deadline:
            self.check()
            sleep(min(1.0, max(0.0, deadline - monotonic())))
        self.check()

    def reserve_model(self, profile: ModelConfig, input_tokens: int):
        self.check()
        reserved = input_tokens + profile.max_output_tokens
        if reserved > profile.request_token_limit:
            raise ResearchLimitError("Model request token budget exhausted")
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
        *,
        rate_limited: bool = False,
    ):
        with self._lock:
            self.usage["model_seconds"] = self.usage.get("model_seconds", 0) + duration
            if rate_limited:
                # A rejected request has no generated tokens to charge to this run.
                self.usage["tokens"] -= reservation[0]
                if reservation[1] is None:
                    self.usage["unpriced_calls"] -= 1
                else:
                    self.usage["cost_usd"] -= reservation[1]
                return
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


class RateWindow:
    """A process-local rolling minute of requests for one provider and model."""

    def __init__(self):
        self.lock = Lock()
        self.calls = deque()

    def wait_for_capacity(self, profile: ModelConfig, tokens: int, budget: Budget):
        while True:
            now = monotonic()
            while self.calls and now - self.calls[0][0] >= 60:
                self.calls.popleft()
            request_limit = profile.requests_per_minute
            token_limit = profile.tokens_per_minute
            if not self.calls or (
                (request_limit is None or len(self.calls) < request_limit)
                and (
                    token_limit is None
                    or sum(call[1] for call in self.calls) + tokens <= token_limit
                )
            ):
                return
            budget.wait_for_rate_limit(60 - (now - self.calls[0][0]))


_rate_windows: dict[tuple[str, str], RateWindow] = {}
_rate_windows_lock = Lock()


class ModelGateway:
    def __init__(self, loader: ModelLoader):
        self.loader = loader
        self._groq_lock = Lock()

    def fits_payload(self, role: str, schema: type[BaseModel], payload: dict) -> bool:
        preferred = self.loader.profile_for(agent=role)
        profile = self.loader.catalog.llm[preferred]
        profiles = [profile]
        if profile.fallback:
            profiles.append(self.loader.catalog.llm[profile.fallback])
        estimated = input_tokens(role, schema, payload)
        return all(
            estimated + model.max_output_tokens <= model.request_token_limit
            for model in profiles
        )

    def ask(self, role: str, schema: type[T], payload: dict, budget: Budget) -> T:
        preferred = self.loader.profile_for(agent=role)
        profile = self.loader.catalog.llm[preferred]
        fallback = profile.fallback
        attempts = [preferred, fallback or preferred]
        system = f"{BASE}\n\n{PROMPTS[role]}"
        data = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        estimated_input = input_tokens(role, schema, payload)
        last_error: Exception | None = None

        for number, name in enumerate(attempts):
            profile = self.loader.catalog.llm[name]
            window = None
            if profile.requests_per_minute or profile.tokens_per_minute:
                key = (profile.provider, profile.model_name)
                with _rate_windows_lock:
                    window = _rate_windows.setdefault(key, RateWindow())
            lock = (
                window.lock
                if window
                else self._groq_lock
                if profile.provider == "groq"
                else nullcontext()
            )
            with lock:
                model = self.loader.load_llm(profile=name, structured=True)
                if window:
                    window.wait_for_capacity(
                        profile, estimated_input + profile.max_output_tokens, budget
                    )
                reservation = budget.reserve_model(profile, estimated_input)
                start = monotonic()
                admission = [start, reservation[0]]
                if window:
                    window.calls.append(admission)
                metadata = {}
                success = False
                retry_delay = 0.0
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
                        raise ModelOutputError(
                            f"Invalid structured response for {role}"
                        )
                    parsed = schema.model_validate(result["parsed"])
                    success = True
                    return parsed
                except (
                    ValueError,
                    ModelOutputError,
                    TimeoutError,
                    ConnectionError,
                ) as exc:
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
                    if status == 429:
                        headers = getattr(getattr(exc, "response", None), "headers", {})
                        try:
                            retry_delay = max(
                                1.0, float(headers.get("retry-after", "2"))
                            )
                        except (ValueError, TypeError):
                            retry_delay = 2.0
                finally:
                    duration = monotonic() - start
                    if window:
                        if retry_delay:
                            admission[1] = 0
                        elif metadata.get("total_tokens"):
                            admission[1] = metadata["total_tokens"]
                    budget.settle_model(
                        profile,
                        reservation,
                        metadata,
                        duration,
                        rate_limited=retry_delay > 0,
                    )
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
                if retry_delay:
                    GLOBAL_LOGGER.info(
                        "Model rate limit; waiting before retry",
                        provider=profile.provider,
                        seconds=retry_delay,
                    )
                    budget.wait_for_rate_limit(retry_delay)
        if getattr(last_error, "status_code", None) == 429:
            raise ModelRateLimitError(
                f"{profile.provider} rate limit reached. Wait for the quota to reset or select another model."
            ) from last_error
        raise ModelOutputError(
            f"Model failed for {role} after {len(attempts)} attempts"
        ) from last_error
