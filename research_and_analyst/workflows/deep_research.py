"""Main LangGraph research pipeline from planning to evaluation and revision."""

from itertools import chain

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
    MAX_REPORT_SECTIONS,
    MAX_SECTION_CLAIMS,
    AnalystTeam,
    Approval,
    ClaimReview,
    ClaimStatus,
    FactCheck,
    ReportOutline,
    ReportReview,
    ResearchCritique,
    ResearchPlan,
)
from research_and_analyst.workflows.analyst_subgraph import build_analyst_graph
from research_and_analyst.workflows.batching import token_batches
from research_and_analyst.workflows.state import ResearchContext, ResearchState


def plan_research(state: ResearchState, runtime: Runtime[ResearchContext]):
    """Generate a structured research plan from the topic and optional feedback."""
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
    """Create a team of specialist analysts within the configured limit."""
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
    """Pause for human plan approval when required and apply reviewed edits."""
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
    """Route the approved, rejected, revised or regenerated research plan."""
    if state.get("rejected"):
        return END
    if state.get("regenerate_plan"):
        return "plan_research"
    if state.get("feedback") and not state.get("manual_plan"):
        return "revise_plan"
    return "supervise"


def revise_plan(state: ResearchState, runtime: Runtime[ResearchContext]):
    """Refine the research plan using human feedback."""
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
    """Increment the research round and capture resource usage."""
    return {
        "iteration": state.get("iteration", 0) + 1,
        "usage": runtime.context.budget.snapshot(),
    }


def dispatch(state: ResearchState):
    """Send analyst assignments to parallel subgraph branches, focusing on research gaps."""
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
                "branch_mode": state["mode"],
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
    """Merge analyst evidence and claims into the shared research state."""
    batches = state["batches"]
    sources = merge_sources([], chain.from_iterable(batch["sources"] for batch in batches))
    all_passages = {}
    all_claims: dict[str, tuple[dict, dict[str, None]]] = {}
    queries = set()
    for batch in batches:
        all_passages.update((item["id"], item) for item in batch["passages"])
        queries.update(batch["queries"])
        for claim in batch["findings"]["claims"]:
            identifier = (
                f"C-{digest(' '.join(claim['statement'].casefold().split()))[:16]}"
            )
            if identifier not in all_claims:
                all_claims[identifier] = (claim | {"id": identifier}, {})
            _, references = all_claims[identifier]
            for reference in claim["evidence_ids"]:
                if len(references) == 8:
                    break
                references[reference] = None
    source_ids = {source["id"] for source in sources}
    passages = {
        key: value
        for key, value in all_passages.items()
        if value["source_id"] in source_ids
    }
    claims = []
    for claim, references in all_claims.values():
        evidence = [reference for reference in references if reference in passages]
        if evidence:
            claims.append(claim | {"evidence_ids": evidence})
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
        "queried": sorted(queries),
        "usage": runtime.context.budget.snapshot(),
    }


def critique(state: ResearchState, runtime: Runtime[ResearchContext]):
    """Identify missing coverage and possible contradictions in the collected findings."""
    ctx = runtime.context
    if not state["claims"]:
        result = ResearchCritique(
            missing_questions=[
                item["question"] for item in state["plan"]["questions"][:6]
            ],
            possible_contradictions=[],
        )
    else:
        claims = [
            {
                "id": item["id"],
                "statement": item["statement"][:300],
                "evidence_count": len(item["evidence_ids"]),
            }
            for item in state["claims"]
        ]

        def payload(group):
            return {
                "objective": state["plan"]["objective"],
                "questions": state["plan"]["questions"],
                "claims": group,
            }

        # Preserve a global view when compact claim previews fit one request.
        for length in (150, 75):
            if ctx.model.fits_payload("critic", ResearchCritique, payload(claims)):
                break
            claims = [
                item | {"statement": item["statement"][:length]} for item in claims
            ]
        reviews = [
            ctx.model.ask("critic", ResearchCritique, payload(group), ctx.budget)
            for group in token_batches(
                claims,
                lambda group: ctx.model.fits_payload(
                    "critic", ResearchCritique, payload(group)
                ),
            )
        ]
        # Preserve possible gaps conservatively when several batches are needed.
        missing = list(
            dict.fromkeys(
                question for review in reviews for question in review.missing_questions
            )
        )[:6]
        result = ResearchCritique(
            missing_questions=missing,
            possible_contradictions=list(
                dict.fromkeys(
                    item
                    for review in reviews
                    for item in review.possible_contradictions
                )
            )[:6],
        )
    return {"critique": result.model_dump(), "usage": ctx.budget.snapshot()}


def after_critique(state: ResearchState, runtime: Runtime[ResearchContext]):
    """Start another research round when gaps and budgets allow it, otherwise verify claims."""
    limits = runtime.context.budget.limits
    if not state["critique"]["missing_questions"]:
        return "fact_check"
    if state["iteration"] >= limits.iterations:
        return "fact_check"
    if state["usage"].get("tool_calls", 0) >= limits.tool_calls:
        return "fact_check"
    return "supervise"


def fact_check(state: ResearchState, runtime: Runtime[ResearchContext]):
    """Verify claims against cited passages in bounded batches and validate verdicts."""
    ctx = runtime.context
    passages = {item["id"]: item for item in state["passages"]}
    by_claim = {}
    claims = state["claims"]
    cross_verify = state["mode"] != "quick"

    def evidence_for(group: list[dict]) -> list[dict]:
        return list(
            {
                key: passages[key]
                for claim in group
                for key in claim["evidence_ids"][:4]
            }.values()
        )

    def payload(group: list[dict]) -> dict:
        return {"claims": group, "passages": evidence_for(group)}

    def fits(group: list[dict]) -> bool:
        return ctx.model.fits_payload("fact_check", FactCheck, payload(group))

    regular_claims = []
    oversized_claims = []
    for claim in claims:
        if fits([claim]):
            regular_claims.append(claim)
        else:
            oversized_claims.append(claim)

    for group in token_batches(regular_claims, fits, maximum=2):
        request = payload(group)
        reviewed = ctx.model.ask("fact_check", FactCheck, request, ctx.budget)
        for verdict in validate_reviews(
            group,
            reviewed.reviews,
            request["passages"],
            state["sources"],
            cross_verify=cross_verify,
        ):
            by_claim[verdict["claim_id"]] = verdict

    for claim in oversized_claims:
        (verdict,) = verify_large_claim(
            claim, evidence_for([claim]), state["sources"], cross_verify, ctx
        )
        by_claim[verdict["claim_id"]] = verdict

    return {
        "reviews": [by_claim[claim["id"]] for claim in claims],
        "usage": ctx.budget.snapshot(),
    }


def verify_large_claim(
    claim: dict,
    evidence: list[dict],
    sources: list[dict],
    cross_verify: bool,
    ctx: ResearchContext,
) -> list[dict]:
    """Verify evidence in smaller batches when a single claim exceeds the model limit."""
    support = {}
    conflicts = {}
    statuses = set()
    explanations = []

    def partial_payload(group):
        return {
            "claims": [claim | {"evidence_ids": [p["id"] for p in group]}],
            "passages": group,
        }

    for group in token_batches(
        evidence,
        lambda group: ctx.model.fits_payload(
            "fact_check", FactCheck, partial_payload(group)
        ),
    ):
        reviewed = ctx.model.ask(
            "fact_check", FactCheck, partial_payload(group), ctx.budget
        )
        (verdict,) = validate_reviews(
            [claim], reviewed.reviews, group, sources, cross_verify=False
        )
        support.update(dict.fromkeys(verdict["supporting_ids"]))
        conflicts.update(dict.fromkeys(verdict["conflicting_ids"]))
        statuses.add(verdict["status"])
        explanations.append(verdict["explanation"])
    supporting = list(support)[:8]
    conflicting = list(conflicts)[:8]
    if conflicting:
        status = ClaimStatus.CONTRADICTED
    elif supporting and ClaimStatus.SUPPORTED in statuses:
        status = ClaimStatus.SUPPORTED
    elif supporting:
        status = ClaimStatus.PARTIAL
    elif statuses == {ClaimStatus.UNSUPPORTED}:
        status = ClaimStatus.UNSUPPORTED
    else:
        status = ClaimStatus.INSUFFICIENT
    combined = ClaimReview(
        claim_id=claim["id"],
        status=status,
        supporting_ids=supporting,
        conflicting_ids=conflicting,
        explanation=" ".join(explanations)[:1400] or "No evidence assessment was returned.",
    )
    return validate_reviews(
        [claim], [combined], evidence, sources, cross_verify=cross_verify
    )


def findings_approval(state: ResearchState, runtime: Runtime[ResearchContext]):
    """Pause for human findings review when configured."""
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
    """Continue research, write the report or end based on the review decision."""
    limits = runtime.context.budget.limits
    if state.get("rejected"):
        return END
    if state.get("feedback") != "research":
        return "write_report"
    if state["iteration"] >= limits.iterations:
        return "write_report"
    if state["usage"].get("tool_calls", 0) >= limits.tool_calls:
        return "write_report"
    return "supervise"


def write_report(state: ResearchState, runtime: Runtime[ResearchContext]):
    """Generate a structured outline and render the report using verified evidence."""
    ctx = runtime.context
    supported = {
        row["claim_id"] for row in state["reviews"] if row["status"] == "supported"
    }
    claims = [
        {"id": row["id"], "statement": row["statement"][:350]}
        for row in state["claims"]
        if row["id"] in supported
    ]

    def payload(group):
        return {
            "objective": state["plan"]["objective"],
            "claims": group,
            "revision_feedback": state.get("revision_feedback", ""),
        }

    title = state["topic"]
    sections: dict[str, tuple[str, dict[str, None]]] = {}
    for group in token_batches(
        claims,
        lambda group: ctx.model.fits_payload("writer", ReportOutline, payload(group)),
    ):
        fragment = ctx.model.ask("writer", ReportOutline, payload(group), ctx.budget)
        if not sections:
            title = fragment.title
        allowed = {claim["id"] for claim in group}
        for section in fragment.sections:
            key = section.title.casefold().strip()
            _, claim_ids = sections.setdefault(key, (section.title, {}))
            for claim_id in section.claim_ids:
                if len(claim_ids) >= MAX_SECTION_CLAIMS:
                    break
                if claim_id in allowed:
                    claim_ids[claim_id] = None
    combined_sections = [
        {"title": section_title, "claim_ids": list(claim_ids)}
        for section_title, claim_ids in sections.values()
        if claim_ids
    ][:MAX_REPORT_SECTIONS]
    outline = None
    if combined_sections:
        outline = ReportOutline.model_validate({"title": title, "sections": combined_sections})
    return {
        "final_report": render_report(state, outline),
        "usage": ctx.budget.snapshot(),
    }


def evaluate(state: ResearchState, runtime: Runtime[ResearchContext]):
    """Calculate citation coverage and request LLM relevance, completeness and readability scores."""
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
    if state["claims"]:
        excerpt = state["final_report"][:4500]
        payload = {
            "objective": state["plan"]["objective"],
            "report_excerpt": excerpt,
            "coverage": coverage,
            "open_questions": state["critique"]["missing_questions"],
        }
        while excerpt and not ctx.model.fits_payload("reviewer", ReportReview, payload):
            excerpt = excerpt[: len(excerpt) // 2]
            payload["report_excerpt"] = excerpt
        judge = ctx.model.ask(
            "reviewer",
            ReportReview,
            payload,
            ctx.budget,
        )
        evaluation.update(judge.model_dump(exclude={"issues"}))
        issues.extend(judge.issues)
    evaluation.update(issues=issues, needs_review=bool(issues))
    return {"evaluation": evaluation, "usage": ctx.budget.snapshot()}


def revision_route(state: ResearchState, runtime: Runtime[ResearchContext]):
    """Decide whether a bounded automatic report revision is required."""
    return (
        "revise_report"
        if state["evaluation"]["needs_review"]
        and state.get("revision", 0) < runtime.context.budget.limits.revisions
        and state["evaluation"].get("readability", 1) < 0.8
        else END
    )


def revise_report(state: ResearchState):
    """Combine review findings with revision instructions for the writer."""
    feedback = "\n".join(
        filter(
            None,
            [
                state.get("revision_feedback", ""),
                " ".join(state["evaluation"]["issues"]),
            ],
        )
    )
    return {
        "revision": state.get("revision", 0) + 1,
        "revision_feedback": feedback[:1400],
    }


def build_research_graph(checkpointer):
    """Connect workflow nodes, conditional routes and the persistent checkpointer."""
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
