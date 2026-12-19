from threading import Lock

from langchain_core.language_models import BaseChatModel
from pydantic import SecretStr

from research_and_analyst.config.settings import (
    ModelCatalog,
    Settings,
    get_settings,
    read_config,
)


def _credential(value: SecretStr | None, name: str) -> str:
    if value is None or not value.get_secret_value():
        raise ValueError(f"Configure {name} for the selected provider")
    return value.get_secret_value()


class ModelLoader:
    """Resolve model profiles and build only the providers a workflow requests."""

    def __init__(self, settings: Settings | None = None):
        self.settings = settings or get_settings()
        config = read_config(self.settings.config_path)
        self.catalog = ModelCatalog.model_validate(config)
        self._models: dict[str, BaseChatModel] = {}
        self._lock = Lock()

    def profile_for(
        self, *, agent: str | None = None, profile: str | None = None
    ) -> str:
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

    def _build(self, name: str) -> BaseChatModel:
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
