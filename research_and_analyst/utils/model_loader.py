"""Load LLM providers and manage model invocation, retries, and rate limits."""

import json
from collections import deque
from contextlib import nullcontext
from threading import Lock
from time import monotonic
from typing import TypeVar

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import HumanMessage, SystemMessage
from langchain_core.runnables import RunnableConfig
from langsmith import tracing_context
from pydantic import BaseModel, SecretStr

from research_and_analyst.config.settings import (
    ModelCatalog,
    ModelConfig,
    Settings,
    get_settings,
    read_config,
)
from research_and_analyst.logger import GLOBAL_LOGGER
from research_and_analyst.prompt_lib.deep_research import BASE, PROMPT_VERSION, PROMPTS

# Keep the original budget imports available to existing callers.
from research_and_analyst.workflows.limits import Budget, ResearchLimitError  # noqa: F401


def _credential(value: SecretStr | None, name: str) -> str:
    """Read a required provider secret without exposing it in error messages."""
    if value is None or not value.get_secret_value():
        raise ValueError(f"Configure {name} for the selected provider")
    return value.get_secret_value()


class ModelLoader:
    """Resolve model profiles and build only the providers a workflow requests."""

    def __init__(self, settings: Settings | None = None, *, config: dict | None = None):
        self.settings = settings or get_settings()
        if config is None:
            config = read_config(self.settings.config_path)
        self.catalog = ModelCatalog.model_validate(config)
        self._models: dict[str, BaseChatModel] = {}
        self._lock = Lock()

    def profile_for(
        self, *, agent: str | None = None, profile: str | None = None
    ) -> str:
        """Resolve an explicit model profile or the configured role-specific default."""
        name = profile or self.catalog.agent_models.get(
            agent or "", self.settings.llm_provider
        )
        if name not in self.catalog.llm:
            raise ValueError(f"Unknown model profile: {name}")
        return name

    def load_llm(
        self,
        *,
        agent: str | None = None,
        profile: str | None = None,
        structured: bool = False,
        tools: bool = False,
    ) -> BaseChatModel:
        """Validate model capabilities and lazily create or reuse the provider client."""
        name = self.profile_for(agent=agent, profile=profile)
        config = self.catalog.llm[name]
        if structured and not config.structured_output:
            raise ValueError(f"{name} is not configured for structured output")
        if tools and not config.tool_calling:
            raise ValueError(f"{name} is not configured for tool calling")
        with self._lock:
            if name not in self._models:
                self._models[name] = self._build(name)
            return self._models[name]

    def has_research_pricing(self, profile: str | None = None) -> bool:
        """Check pricing for all model profiles and fallbacks used by a research run."""
        profiles = set(self.catalog.agent_models.values())
        profiles.add(self.profile_for(profile=profile))
        for name in list(profiles):
            fallback = self.catalog.llm[name].fallback
            if fallback:
                profiles.add(fallback)
        for name in profiles:
            model = self.catalog.llm[name]
            if (
                model.input_usd_per_million is None
                or model.output_usd_per_million is None
            ):
                return False
        return True

    def _build(self, name: str) -> BaseChatModel:
        """Construct the configured LangChain chat model with provider-specific credentials."""
        config = self.catalog.llm[name]
        settings = self.settings
        common = {
            "temperature": config.temperature,
            "max_tokens": config.max_output_tokens,
        }
        timed = {"timeout": config.timeout_seconds, "max_retries": 0}
        model = config.model_name

        match config.provider:
            case "openai":
                from langchain_openai import ChatOpenAI

                return ChatOpenAI(
                    model=model,
                    api_key=_credential(settings.openai_api_key, "OPENAI_API_KEY"),
                    **common,
                    **timed,
                )
            case "azure_openai":
                from langchain_openai import AzureChatOpenAI

                if (
                    not settings.azure_openai_endpoint
                    or not settings.azure_openai_api_version
                ):
                    raise ValueError(
                        "Configure AZURE_OPENAI_ENDPOINT and AZURE_OPENAI_API_VERSION"
                    )
                return AzureChatOpenAI(
                    azure_deployment=model,
                    azure_endpoint=settings.azure_openai_endpoint,
                    api_version=settings.azure_openai_api_version,
                    api_key=_credential(
                        settings.azure_openai_api_key, "AZURE_OPENAI_API_KEY"
                    ),
                    **common,
                    **timed,
                )
            case "google":
                from langchain_google_genai import ChatGoogleGenerativeAI

                return ChatGoogleGenerativeAI(
                    model=model,
                    google_api_key=_credential(
                        settings.google_api_key, "GOOGLE_API_KEY"
                    ),
                    temperature=config.temperature,
                    max_output_tokens=config.max_output_tokens,
                    **timed,
                )
            case "groq":
                from langchain_groq import ChatGroq

                return ChatGroq(
                    model=model,
                    api_key=_credential(settings.groq_api_key, "GROQ_API_KEY"),
                    **common,
                    **timed,
                )
            case "anthropic":
                from langchain_anthropic import ChatAnthropic

                return ChatAnthropic(
                    model=model,
                    api_key=_credential(
                        settings.anthropic_api_key, "ANTHROPIC_API_KEY"
                    ),
                    **common,
                    **timed,
                )
            case "bedrock":
                from botocore.config import Config
                from langchain_aws import ChatBedrockConverse

                return ChatBedrockConverse(
                    model=model,
                    region_name=settings.aws_region,
                    config=Config(
                        connect_timeout=config.timeout_seconds,
                        read_timeout=config.timeout_seconds,
                        retries={"total_max_attempts": 1},
                    ),
                    **common,
                )


T = TypeVar("T", bound=BaseModel)


class ModelOutputError(RuntimeError):
    """Signal failure to obtain a valid structured response from a model."""


class ModelRateLimitError(ModelOutputError):
    """Signal a provider rate limit that persists after retries."""


def input_tokens(role: str, schema: type[BaseModel], payload: dict) -> int:
    # Conservative UTF-8 estimate also includes instructions and the output schema.
    # Actual usage is reconciled from provider metadata after each call.
    """Conservatively estimate input size including the prompt and output schema."""
    system = f"{BASE}\n\n{PROMPTS[role]}"
    data = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    return _input_size(system, data, schema)


def _input_size(system: str, data: str, schema: type[BaseModel]) -> int:
    """Estimate the request from the exact serialized messages and response schema."""
    return len((system + data + json.dumps(schema.model_json_schema())).encode()) + 64


class RateWindow:
    """A process-local rolling minute of requests for one provider and model."""

    def __init__(self):
        self.lock = Lock()
        self.calls = deque()

    def wait_for_capacity(self, profile: ModelConfig, tokens: int, budget: Budget):
        """Wait until the provider's rolling-minute request and token limits allow a call."""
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


def _rate_window_for(profile: ModelConfig) -> RateWindow | None:
    """Share pacing history across calls to the same provider and model."""
    if not profile.requests_per_minute and not profile.tokens_per_minute:
        return None
    key = (profile.provider, profile.model_name)
    with _rate_windows_lock:
        if key not in _rate_windows:
            _rate_windows[key] = RateWindow()
        return _rate_windows[key]


def _provider_retry_delay(error: Exception) -> float | None:
    """Return the delay before retrying, or None if the error should propagate."""
    status = getattr(error, "status_code", None)
    retryable_status = status in {408, 429, 500, 502, 503, 504}
    retryable_provider_error = type(error).__name__ in {
        "APITimeoutError",
        "APIConnectionError",
        "ServiceUnavailable",
        "DeadlineExceeded",
        "ResourceExhausted",
    }
    if not retryable_status and not retryable_provider_error:
        return None
    if status != 429:
        return 0.0
    headers = getattr(getattr(error, "response", None), "headers", {})
    try:
        return max(1.0, float(headers.get("retry-after", "2")))
    except (ValueError, TypeError):
        return 2.0


class ModelGateway:
    """Invoke structured LLM responses with budget checks, pacing and retry handling."""

    def __init__(self, loader: ModelLoader):
        self.loader = loader
        self._groq_lock = Lock()

    def fits_payload(self, role: str, schema: type[BaseModel], payload: dict) -> bool:
        """Check whether a payload fits the preferred model and its configured fallback."""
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
        """Call the selected LLM, validate its response and track usage through retries."""
        preferred = self.loader.profile_for(agent=role)
        profile = self.loader.catalog.llm[preferred]
        fallback = profile.fallback
        attempts = [preferred, fallback or preferred]
        system = f"{BASE}\n\n{PROMPTS[role]}"
        data = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        estimated_input = _input_size(system, data, schema)
        last_error: Exception | None = None

        for number, name in enumerate(attempts):
            profile = self.loader.catalog.llm[name]
            window = _rate_window_for(profile)
            if window:
                lock = window.lock
            elif profile.provider == "groq":
                lock = self._groq_lock
            else:
                lock = nullcontext()
            with lock:
                model = self.loader.load_llm(profile=name, structured=True)
                if window:
                    window.wait_for_capacity(
                        profile, estimated_input + profile.max_output_tokens, budget
                    )
                reservation = budget.reserve_model(profile, estimated_input)
                start = monotonic()
                admission = None
                if window:
                    admission = [start, reservation[0]]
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
                except Exception as exc:
                    if isinstance(exc, (ValueError, ModelOutputError, TimeoutError, ConnectionError)):
                        delay = 0.0
                    else:
                        delay = _provider_retry_delay(exc)
                    if delay is None:
                        raise
                    last_error = exc
                    retry_delay = delay
                finally:
                    duration = monotonic() - start
                    if admission is not None:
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
