"""Research-mode limits, configuration overrides, and shared budget accounting."""

from collections.abc import Callable
from dataclasses import dataclass, field
from threading import Lock
from time import monotonic, sleep

from research_and_analyst.config.settings import ModelConfig, Settings, read_config
from research_and_analyst.schemas.research import Limits, Mode

MODE_LIMITS = {
    Mode.QUICK: Limits(
        analysts=1,
        iterations=1,
        interview_turns=1,
        queries_per_turn=2,
        tool_calls=2,
        graph_steps=30,
        max_tokens=30000,
        timeout_seconds=120,
        revisions=0,
    ),
    Mode.STANDARD: Limits(
        analysts=3,
        iterations=2,
        interview_turns=1,
        queries_per_turn=2,
        tool_calls=12,
        graph_steps=40,
        max_tokens=90000,
        timeout_seconds=300,
        revisions=1,
    ),
    Mode.DEEP: Limits(
        analysts=4,
        iterations=3,
        interview_turns=2,
        queries_per_turn=2,
        tool_calls=36,
        graph_steps=60,
        max_tokens=230000,
        timeout_seconds=600,
        revisions=2,
        review_findings=True,
    ),
}


def get_limits(settings: Settings, mode: Mode, *, config: dict | None = None) -> Limits:
    """Return validated limits for a research mode, including configured overrides."""
    if config is None:
        config = read_config(settings.config_path)
    overrides = config.get("research_modes", {}).get(mode.value, {})
    return Limits.model_validate(MODE_LIMITS[mode].model_dump() | overrides)


class ResearchLimitError(RuntimeError):
    """Signal that a research resource or time limit has been reached."""


@dataclass
class Budget:
    """Track and enforce shared research resource budgets across workflow nodes."""

    limits: Limits
    usage: dict = field(default_factory=dict)
    cancelled: Callable[[], bool] | None = None
    _lock: Lock = field(default_factory=Lock)
    _started: float = field(default_factory=monotonic)

    def check(self):
        """Stop execution when cancellation or the time budget is reached."""
        if self.cancelled and self.cancelled():
            raise ResearchLimitError("Research cancelled")
        if (
            self.usage.get("seconds", 0) + monotonic() - self._started
            >= self.limits.timeout_seconds
        ):
            raise ResearchLimitError("Research time budget exhausted")

    def wait_for_rate_limit(self, seconds: float):
        """Wait for capacity while checking cancellation and the remaining deadline."""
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
        """Reserve request tokens and estimated cost before calling a model."""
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
        """Calculate the estimated model cost using configured token prices."""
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
        """Reconcile reserved usage with observed tokens and provider rejection outcomes."""
        reserved_tokens, reserved_cost = reservation
        with self._lock:
            self.usage["model_seconds"] = self.usage.get("model_seconds", 0) + duration
            if rate_limited:
                # A rejected request has no generated tokens to charge to this run.
                self.usage["tokens"] -= reserved_tokens
                if reserved_cost is None:
                    self.usage["unpriced_calls"] -= 1
                else:
                    self.usage["cost_usd"] -= reserved_cost
                return
            if not metadata or not metadata.get("total_tokens"):
                return
            input_tokens = metadata.get("input_tokens", 0)
            output_tokens = metadata.get("output_tokens", 0)
            self.usage["tokens"] += metadata["total_tokens"] - reserved_tokens
            self.usage["input_tokens"] = (
                self.usage.get("input_tokens", 0) + input_tokens
            )
            self.usage["output_tokens"] = (
                self.usage.get("output_tokens", 0) + output_tokens
            )
            if reserved_cost is not None:
                self.usage["cost_usd"] += (
                    self.cost(profile, input_tokens, output_tokens) - reserved_cost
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
        """Record provider and role-level calls, retries, failures and timing."""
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
        """Reserve a search call within the tool-call budget."""
        self.check()
        with self._lock:
            calls = self.usage.get("tool_calls", 0)
            if calls >= self.limits.tool_calls:
                return False
            self.usage["tool_calls"] = calls + 1
            return True

    def record_tool(self, duration: float, success: bool):
        """Record the outcome and duration of a search operation."""
        with self._lock:
            self.usage["tool_seconds"] = self.usage.get("tool_seconds", 0) + duration
            key = "tool_successes" if success else "tool_failures"
            self.usage[key] = self.usage.get(key, 0) + 1

    def snapshot(self) -> dict:
        """Return a thread-safe copy of the current resource usage."""
        with self._lock:
            breakdown = {
                key: entry.copy()
                for key, entry in self.usage.get("model_breakdown", {}).items()
            }
            return self.usage | {
                "seconds": self.usage.get("seconds", 0) + monotonic() - self._started,
                "model_breakdown": breakdown,
            }
