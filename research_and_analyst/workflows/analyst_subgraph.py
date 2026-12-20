"""LangGraph subgraph for an individual research analyst's search and claim extraction."""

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
from research_and_analyst.workflows.batching import token_batches
from research_and_analyst.workflows.state import AnalystState, ResearchContext


def research_turn(state: AnalystState, runtime: Runtime[ResearchContext]):
    """Generate search queries, retrieve evidence and extract claims in token-aware batches."""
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
    previous_queries = state.get("queries", [])
    queries = results.queries[: ctx.budget.limits.queries_per_turn]
    sources, attempted = retrieve_sources(queries, sources, previous_queries, ctx)

    mode = state.get("branch_mode", "standard")
    selected = select_passages(
        sources,
        " ".join(assignment["questions"] + state["focus_questions"]),
        maximum=20 if mode == "deep" else 10,
        characters={"quick": 3200, "standard": 6500, "deep": 13000}[mode],
    )
    passages = {p["id"]: p for p in state.get("branch_passages", [])}
    new_passages = [p for p in selected if p["id"] not in passages]
    claims = {
        " ".join(claim["statement"].casefold().split()): claim.copy()
        for claim in prior.get("claims", [])
    }
    open_questions = []
    batch_count = 0

    def payload(group):
        return {"analyst": assignment, "passages": group}

    for batch in token_batches(
        new_passages,
        lambda group: ctx.model.fits_payload("analyst", Findings, payload(group)),
    ):
        findings = ctx.model.ask("analyst", Findings, payload(batch), ctx.budget)
        batch_count += 1
        available = {p["id"] for p in batch}
        for claim in findings.claims:
            references = sorted(available.intersection(claim.evidence_ids))
            if references:
                key = " ".join(claim.statement.casefold().split())
                current = claims.setdefault(
                    key, {"statement": claim.statement, "evidence_ids": []}
                )
                current["evidence_ids"] = list(
                    dict.fromkeys(current["evidence_ids"] + references)
                )[:8]
        passages.update({p["id"]: p for p in batch})
        open_questions.extend(findings.open_questions)
    if not batch_count:
        open_questions = prior.get("open_questions", assignment["questions"])
    return {
        "turn": turn,
        "activity": {
            "role": assignment["role"],
            "queries": attempted[len(previous_queries) :],
            "sources": len(sources),
            "evidence_batches": batch_count,
        },
        "queries": attempted,
        "branch_sources": sources,
        "branch_passages": list(passages.values()),
        "branch_findings": {
            "claims": list(claims.values()),
            "open_questions": list(dict.fromkeys(open_questions))[:6],
        },
    }


def retrieve_sources(queries, sources, previous_queries, ctx):
    """Search new queries, merge unique evidence and record each search outcome."""
    attempted = list(previous_queries)
    for raw in queries:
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
    return sources, attempted


def route_turn(state: AnalystState, runtime: Runtime[ResearchContext]):
    """Continue research if unanswered questions and analyst turns remain."""
    remaining = state["turn"] < runtime.context.budget.limits.interview_turns
    gaps = state["branch_findings"]["open_questions"]
    return "research_turn" if remaining and gaps else "publish"


def publish(state: AnalystState):
    """Return the analyst's sources, passages, claims and activity to the main graph."""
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
    """Build the analyst subgraph with research, conditional iteration and publishing."""
    builder = StateGraph(AnalystState, context_schema=ResearchContext)
    builder.add_node("research_turn", research_turn)
    builder.add_node("publish", publish)
    builder.add_edge(START, "research_turn")
    builder.add_conditional_edges(
        "research_turn", route_turn, ["research_turn", "publish"]
    )
    builder.add_edge("publish", END)
    return builder.compile()
