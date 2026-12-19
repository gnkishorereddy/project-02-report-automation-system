from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime
from langgraph.types import Send, interrupt

from research_and_analyst.research.evidence import WORD, digest, merge_sources
from research_and_analyst.research.quality import (
    citation_coverage,
    render_report,
    validate_reviews,
)
from research_and_analyst.schemas.research import (
    AnalystTeam,
    Approval,
    FactCheck,
    ReportOutline,
    ReportReview,
    ResearchCritique,
    ResearchPlan,
)
from research_and_analyst.workflows.analyst_subgraph import build_analyst_graph
from research_and_analyst.workflows.state import ResearchContext, ResearchState


def plan_research(state: ResearchState, runtime: Runtime[ResearchContext]):
    ctx = runtime.context
    plan = ctx.model.ask(
        "planner",
        ResearchPlan,
        {
            "topic": state["topic"],
            "instructions": state.get("instructions", ""),
            "mode": state["mode"],
            "analyst_limit": ctx.budget.limits.analysts,
            "prior_plan": state.get("plan"),
            "human_feedback": state.get("feedback") or "Use the original request.",
        },
        ctx.budget,
    )
    return {"plan": plan.model_dump(), "usage": ctx.budget.snapshot()}


def assign_analysts(state: ResearchState, runtime: Runtime[ResearchContext]):
    ctx = runtime.context
    team = ctx.model.ask(
        "analysts",
        AnalystTeam,
        {
            "plan": state["plan"],
            "feedback": state.get("feedback", ""),
            "analyst_count": ctx.budget.limits.analysts,
        },
        ctx.budget,
    )
    return {
        "analysts": [
            member.model_dump()
            for member in team.analysts[: ctx.budget.limits.analysts]
        ],
        "usage": ctx.budget.snapshot(),
    }


def plan_approval(state: ResearchState, runtime: Runtime[ResearchContext]):
    ctx = runtime.context
    if not ctx.budget.limits.require_approval:
        return {}
    answer = Approval.model_validate(
        interrupt(
            {"stage": "plan", "plan": state["plan"], "analysts": state["analysts"]}
        )
    )
    if answer.action == "reject":
        return {"rejected": True, "last_decision_id": answer.decision_id}
    current = {
        "feedback": answer.feedback,
        "last_decision_id": answer.decision_id,
        "regenerate_plan": answer.action == "regenerate",
        "manual_plan": False,
    }
    if answer.plan:
        current["plan"] = answer.plan.model_dump()
        current["manual_plan"] = True
    if answer.analysts:
        current["analysts"] = [
            member.model_dump()
            for member in answer.analysts[: ctx.budget.limits.analysts]
        ]
    return current


def after_plan(state: ResearchState):
    if state.get("rejected"):
        return END
    if state.get("regenerate_plan"):
        return "plan_research"
    if state.get("feedback") and not state.get("manual_plan"):
        return "revise_plan"
    return "supervise"


def revise_plan(state: ResearchState, runtime: Runtime[ResearchContext]):
    ctx = runtime.context
    plan = ctx.model.ask(
        "planner",
        ResearchPlan,
        {
            "topic": state["topic"],
            "original_plan": state["plan"],
            "approved_analysts": state["analysts"],
            "instructions": state.get("instructions", ""),
            "human_feedback": state["feedback"],
            "mode": state["mode"],
        },
        ctx.budget,
    )
    return {"plan": plan.model_dump(), "usage": ctx.budget.snapshot()}


def supervise(state: ResearchState, runtime: Runtime[ResearchContext]):
    return {
        "iteration": state.get("iteration", 0) + 1,
        "usage": runtime.context.budget.snapshot(),
    }


def dispatch(state: ResearchState):
    gaps = state.get("critique", {}).get("missing_questions", [])
    analysts = state["analysts"]
    if state["iteration"] > 1:
        gap_terms = set(WORD.findall(" ".join(gaps).lower()))

        def relevance(assignment):
            terms = set(WORD.findall(" ".join(assignment["questions"]).lower()))
            return len(gap_terms & terms)

        analysts = sorted(analysts, key=relevance, reverse=True)[:2]
    guidance = state.get("revision_feedback") or (
        state.get("feedback") if state.get("manual_plan") else ""
    )
    focus = (
        [guidance, *gaps]
        if guidance and guidance not in {"research", "approve"}
        else gaps
    )
    return [
        Send(
            "research_analyst",
            {
                "assignment": assignment,
                "focus_questions": focus,
                "prior_claims": [
                    item["statement"] for item in state.get("claims", [])[:4]
                ],
                "branch_iteration": state["iteration"],
                "research_scope": state["plan"]["scope"],
            },
        )
        for assignment in analysts
    ]


def aggregate(state: ResearchState, runtime: Runtime[ResearchContext]):
    sources: list[dict] = []
    all_passages = {}
    all_claims = {}
    queries = []
    for batch in state["batches"]:
        sources = merge_sources(sources, batch["sources"])
        all_passages.update({item["id"]: item for item in batch["passages"]})
        queries.extend(batch["queries"])
        for claim in batch["findings"]["claims"]:
            identifier = (
                f"C-{digest(' '.join(claim['statement'].casefold().split()))[:16]}"
            )
            current = all_claims.setdefault(
                identifier, claim | {"id": identifier, "evidence_ids": []}
            )
            current["evidence_ids"] = list(
                dict.fromkeys(current["evidence_ids"] + claim["evidence_ids"])
            )[:8]
    source_ids = {source["id"] for source in sources}
    passages = {
        key: value
        for key, value in all_passages.items()
        if value["source_id"] in source_ids
    }
    claims = []
    for claim in all_claims.values():
        claim["evidence_ids"] = [
            reference for reference in claim["evidence_ids"] if reference in passages
        ]
        if claim["evidence_ids"]:
            claims.append(claim)
    claims.sort(
        key=lambda claim: (
            -len({passages[p]["source_id"] for p in claim["evidence_ids"]}),
            claim["id"],
        )
    )
    return {
        "sources": sources,
        "passages": list(passages.values()),
        "claims": claims[:20],
        "queried": sorted(set(queries)),
        "usage": runtime.context.budget.snapshot(),
    }


def critique(state: ResearchState, runtime: Runtime[ResearchContext]):
    ctx = runtime.context
    if not state["claims"]:
        result = ResearchCritique(
            missing_questions=[
                item["question"] for item in state["plan"]["questions"][:6]
            ],
            possible_contradictions=[],
        )
    else:
        result = ctx.model.ask(
            "critic",
            ResearchCritique,
            {
                "objective": state["plan"]["objective"],
                "questions": state["plan"]["questions"],
                "claims": [
                    {
                        "id": item["id"],
                        "statement": item["statement"][:300],
                        "evidence_count": len(item["evidence_ids"]),
                    }
                    for item in state["claims"]
                ],
            },
            ctx.budget,
        )
    return {"critique": result.model_dump(), "usage": ctx.budget.snapshot()}


def after_critique(state: ResearchState, runtime: Runtime[ResearchContext]):
    limits = runtime.context.budget.limits
    if (
        state["critique"]["missing_questions"]
        and state["iteration"] < limits.iterations
        and state["usage"].get("tool_calls", 0) < limits.tool_calls
    ):
        return "supervise"
    return "fact_check"


def fact_check(state: ResearchState, runtime: Runtime[ResearchContext]):
    ctx = runtime.context
    passages = {item["id"]: item for item in state["passages"]}
    adjudications = []
    claims = state["claims"]
    for offset in range(0, len(claims), 2):
        group = claims[offset : offset + 2]
        evidence = {
            key: passages[key] for claim in group for key in claim["evidence_ids"][:4]
        }
        reviewed = ctx.model.ask(
            "fact_check",
            FactCheck,
            {
                "claims": group,
                "passages": list(evidence.values()),
            },
            ctx.budget,
        )
        # Validate each batch against the evidence that was shown to the verifier.
        adjudications.extend(
            validate_reviews(
                group,
                reviewed.reviews,
                list(evidence.values()),
                state["sources"],
                cross_verify=state["mode"] != "quick",
            )
        )
    return {"reviews": adjudications, "usage": ctx.budget.snapshot()}


def findings_approval(state: ResearchState, runtime: Runtime[ResearchContext]):
    if not runtime.context.budget.limits.review_findings:
        return {}
    choice = Approval.model_validate(
        interrupt(
            {
                "stage": "findings",
                "reviews": state["reviews"],
                "claims": state["claims"],
                "open_questions": state["critique"]["missing_questions"],
            }
        )
    )
    if choice.action == "reject":
        return {"rejected": True, "last_decision_id": choice.decision_id}
    return {
        "revision_feedback": choice.feedback,
        "feedback": choice.action,
        "last_decision_id": choice.decision_id,
    }


def after_findings(state: ResearchState, runtime: Runtime[ResearchContext]):
    limits = runtime.context.budget.limits
    if state.get("rejected"):
        return END
    if (
        state.get("feedback") == "research"
        and state["iteration"] < limits.iterations
        and state["usage"].get("tool_calls", 0) < limits.tool_calls
    ):
        return "supervise"
    return "write_report"


def write_report(state: ResearchState, runtime: Runtime[ResearchContext]):
    ctx = runtime.context
    supported = {
        row["claim_id"] for row in state["reviews"] if row["status"] == "supported"
    }
    outline = (
        ctx.model.ask(
            "writer",
            ReportOutline,
            {
                "objective": state["plan"]["objective"],
                "claims": [
                    {"id": row["id"], "statement": row["statement"][:350]}
                    for row in state["claims"]
                    if row["id"] in supported
                ],
                "revision_feedback": state.get("revision_feedback", ""),
            },
            ctx.budget,
        )
        if supported
        else None
    )
    return {
        "final_report": render_report(state, outline),
        "usage": ctx.budget.snapshot(),
    }


def evaluate(state: ResearchState, runtime: Runtime[ResearchContext]):
    ctx = runtime.context
    coverage = citation_coverage(state["reviews"])
    evaluation = {
        "citation_coverage": coverage,
        "claim_count": len(state["claims"]),
        "source_count": len(state["sources"]),
        "type": "heuristic_and_reference_free",
    }
    issues = []
    if coverage < ctx.budget.limits.minimum_coverage or not state["claims"]:
        issues.append("Verified citation coverage is below the configured target.")
    if state["critique"]["missing_questions"]:
        issues.append("The research has open questions.")
    if any(review["status"] == "contradicted" for review in state["reviews"]):
        issues.append("The research contains unresolved contradictions.")
    judge_issues = []
    if state["claims"]:
        judge = ctx.model.ask(
            "reviewer",
            ReportReview,
            {
                "objective": state["plan"]["objective"],
                "report_excerpt": state["final_report"][:4500],
                "coverage": coverage,
                "open_questions": state["critique"]["missing_questions"],
            },
            ctx.budget,
        )
        evaluation.update(judge.model_dump(exclude={"issues"}))
        judge_issues = judge.issues
    evaluation.update(
        issues=issues + judge_issues, needs_review=bool(issues or judge_issues)
    )
    return {"evaluation": evaluation, "usage": ctx.budget.snapshot()}


def revision_route(state: ResearchState, runtime: Runtime[ResearchContext]):
    return (
        "revise_report"
        if state["evaluation"]["needs_review"]
        and state.get("revision", 0) < runtime.context.budget.limits.revisions
        and state["evaluation"].get("readability", 1) < 0.8
        else END
    )


def revise_report(state: ResearchState):
    return {
        "revision": state.get("revision", 0) + 1,
        "revision_feedback": " ".join(state["evaluation"]["issues"])[:1400],
    }


def build_research_graph(checkpointer):
    graph = StateGraph(ResearchState, context_schema=ResearchContext)
    nodes = (
        plan_research,
        assign_analysts,
        plan_approval,
        revise_plan,
        supervise,
        aggregate,
        critique,
        fact_check,
        findings_approval,
        write_report,
        evaluate,
        revise_report,
    )
    for node in nodes:
        graph.add_node(node)
    graph.add_node("research_analyst", build_analyst_graph())
    graph.add_edge(START, "plan_research")
    graph.add_edge("plan_research", "assign_analysts")
    graph.add_edge("assign_analysts", "plan_approval")
    graph.add_conditional_edges(
        "plan_approval", after_plan, ["plan_research", "revise_plan", "supervise", END]
    )
    graph.add_edge("revise_plan", "supervise")
    graph.add_conditional_edges("supervise", dispatch, ["research_analyst"])
    graph.add_edge("research_analyst", "aggregate")
    graph.add_edge("aggregate", "critique")
    graph.add_conditional_edges("critique", after_critique, ["supervise", "fact_check"])
    graph.add_edge("fact_check", "findings_approval")
    graph.add_conditional_edges(
        "findings_approval", after_findings, ["supervise", "write_report", END]
    )
    graph.add_edge("write_report", "evaluate")
    graph.add_conditional_edges("evaluate", revision_route, ["revise_report", END])
    graph.add_edge("revise_report", "write_report")
    return graph.compile(checkpointer=checkpointer)
