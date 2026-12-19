import os

import pytest
from test_research_graph import limits

from research_and_analyst.agents.model_gateway import Budget, ModelGateway
from research_and_analyst.config.settings import Settings
from research_and_analyst.schemas.research import QuerySet
from research_and_analyst.utils.model_loader import ModelLoader


@pytest.mark.skipif(
    os.getenv("RUN_LIVE_RESEARCH_TEST") != "1",
    reason="Opt in to one bounded provider smoke test",
)
def test_live_structured_output():
    settings = Settings()
    configured = ModelLoader(settings)
    name = configured.profile_for(agent="queries")
    profile = configured.catalog.llm[name]
    assert (
        profile.input_usd_per_million is not None
        and profile.output_usd_per_million is not None
    )
    assert profile.max_output_tokens <= 2048
    configured.catalog.llm[name] = profile.model_copy(update={"fallback": None})
    guard = Budget(
        limits(
            max_tokens=5000,
            max_cost_usd=float(os.environ.get("LIVE_RESEARCH_MAX_USD", "0.05")),
        )
    )
    result = ModelGateway(configured).ask(
        "queries",
        QuerySet,
        {"questions": ["What is a public library?"], "query_count": 1},
        guard,
    )
    assert result.queries
