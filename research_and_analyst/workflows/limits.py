"""Default research-mode budgets and YAML configuration overrides."""

from research_and_analyst.config.settings import Settings, read_config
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
