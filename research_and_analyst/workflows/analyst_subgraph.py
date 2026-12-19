from time import monotonic

from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime

from research_and_analyst.logger import GLOBAL_LOGGER
from research_and_analyst.research.evidence import (
    merge_sources,
    redact,
    select_passages,
)
from research_and_analyst.schemas.research import Findings, QuerySet
from research_and_analyst.workflows.state import AnalystState, ResearchContext


def research_turn(state: AnalystState, runtime: Runtime[ResearchContext]):
    ctx = runtime.context
    turn = state.get("turn", 0) + 1
    assignment = state["assignment"]
    prior = state.get("branch_findings", {})
    results = ctx.model.ask(
        "queries",
        QuerySet,
        {
            "analyst": assignment,
            "research_gaps": state["focus_questions"],
            "prior_claims": state["prior_claims"][:4],
            "research_scope": state["research_scope"],
            "previous_queries": state.get("queries", []),
            "open_questions": prior.get("open_questions", []),
            "query_count": ctx.budget.limits.queries_per_turn,
            "turn": turn,
        },
        ctx.budget,
    )
    sources = state.get("branch_sources", ctx.supplied_sources)
    attempted = list(state.get("queries", []))
    for raw in results.queries[: ctx.budget.limits.queries_per_turn]:
        query = redact(raw)
        if query != raw or not ctx.reserve_query(query):
            continue
        attempted.append(query)
        start = monotonic()
        success = False
        try:
            sources = merge_sources(sources, ctx.search.search(query))
            success = True
        except Exception as exc:  # noqa: BLE001 - one unavailable search must not discard evidence
            GLOBAL_LOGGER.warning(
                "Research search failed", error_type=type(exc).__name__
            )
        finally:
            ctx.budget.record_tool(monotonic() - start, success)
    passages = select_passages(
        sources, " ".join(assignment["questions"] + state["focus_questions"])
    )
    if passages:
        findings = ctx.model.ask(
            "analyst",
            Findings,
            {"analyst": assignment, "passages": passages},
            ctx.budget,
        )
    else:
        findings = Findings(claims=[], open_questions=assignment["questions"])
    available = {p["id"] for p in passages}
    validated = []
    for claim in findings.claims:
        references = sorted(available.intersection(claim.evidence_ids))
        if references:
            validated.append(claim.model_copy(update={"evidence_ids": references}))
    return {
        "turn": turn,
        "activity": {
            "role": assignment["role"],
            "queries": attempted[len(state.get("queries", [])) :],
            "sources": len(sources),
        },
        "queries": attempted,
        "branch_sources": sources,
        "branch_passages": passages,
        "branch_findings": Findings(
            claims=validated, open_questions=findings.open_questions
        ).model_dump(),
    }


def route_turn(state: AnalystState, runtime: Runtime[ResearchContext]):
    remaining = state["turn"] < runtime.context.budget.limits.interview_turns
    gaps = state["branch_findings"]["open_questions"]
    return "research_turn" if remaining and gaps else "publish"


def publish(state: AnalystState):
    return {
        "batches": [
            {
                "analyst": state["assignment"]["role"],
                "iteration": state["branch_iteration"],
                "sources": [
                    {key: value for key, value in source.items() if key != "text"}
                    for source in state["branch_sources"]
                ],
                "passages": state["branch_passages"],
                "findings": state["branch_findings"],
                "queries": state["queries"],
            }
        ]
    }


def build_analyst_graph():
    builder = StateGraph(AnalystState, context_schema=ResearchContext)
    builder.add_node("research_turn", research_turn)
    builder.add_node("publish", publish)
    builder.add_edge(START, "research_turn")
    builder.add_conditional_edges(
        "research_turn", route_turn, ["research_turn", "publish"]
    )
    builder.add_edge("publish", END)
    return builder.compile()
