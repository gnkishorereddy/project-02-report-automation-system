from threading import Barrier
from types import SimpleNamespace

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from research_and_analyst.config.settings import ModelConfig
from research_and_analyst.research.evidence import make_source
from research_and_analyst.schemas.research import Limits
from research_and_analyst.utils.model_loader import Budget, ResearchLimitError
from research_and_analyst.workflows.deep_research import (
    aggregate,
    build_research_graph,
    fact_check,
    write_report,
)
from research_and_analyst.workflows.state import ResearchContext


class ResearchModel:
    def __init__(self, *, gap=False, missing_citations=False, poor_readability=False):
        self.gap = gap
        self.missing_citations = missing_citations
        self.poor_readability = poor_readability
        self.calls = []

    def fits_payload(self, role, schema, payload):
        return True

    def ask(self, role, schema, payload, budget):
        self.calls.append((role, payload))
        if role == "planner":
            output = {
                "objective": "Compare local transport",
                "scope": payload.get("human_feedback", "Two cities"),
                "questions": [
                    {
                        "question": "How reliable are city buses?",
                        "rationale": "Reliability is comparable",
                    }
                ],
                "preferred_sources": ["Transport authority"],
            }
        elif role == "analysts":
            output = {
                "analysts": [
                    {
                        "role": role,
                        "expertise": "Transport",
                        "objective": f"Investigate {role}",
                        "questions": [f"Compare {role} buses"],
                    }
                    for role in ("West", "East")
                ]
            }
        elif role == "queries":
            output = {
                "queries": [
                    payload["analyst"]["role"]
                    + (" updated" if payload["research_gaps"] else " primary")
                ]
            }
        elif role == "analyst":
            output = {
                "claims": [
                    {
                        "statement": "The service includes local buses.",
                        "evidence_ids": [
                            passage["id"] for passage in payload["passages"]
                        ]
                        + ["fabricated"],
                    }
                ],
                "open_questions": [],
            }
        elif role == "critic":
            first = sum(stage == "critic" for stage, _ in self.calls) == 1
            output = {
                "missing_questions": ["Check West timetable"]
                if self.gap and first
                else [],
                "possible_contradictions": [],
            }
        elif role == "fact_check":
            output = {
                "reviews": [
                    {
                        "claim_id": claim["id"],
                        "status": "supported",
                        "supporting_ids": ["missing"]
                        if self.missing_citations
                        else claim["evidence_ids"],
                        "conflicting_ids": [],
                        "explanation": "Public timetable",
                    }
                    for claim in payload["claims"]
                ]
            }
        elif role == "writer":
            output = {
                "title": "Transport study",
                "sections": [
                    {
                        "title": "Service patterns",
                        "claim_ids": [c["id"] for c in payload["claims"]] + ["invalid"],
                    }
                ],
            }
        elif role == "reviewer":
            output = {
                "relevance": 0.9,
                "completeness": 0.9,
                "readability": 0.5 if self.poor_readability else 0.9,
                "issues": ["Improve section titles"] if self.poor_readability else [],
            }
        return schema.model_validate(output)


class OfflineSearch:
    def __init__(self, *, parallel=False, fails=False):
        self.barrier = Barrier(2, timeout=5) if parallel else None
        self.fails = fails

    def search(self, query, max_results=4):
        if self.barrier and "primary" in query:
            self.barrier.wait()
        if self.fails:
            raise ConnectionError("offline")
        publisher = "transport.gov" if query.startswith("West") else "transport.org"
        return [
            make_source(
                f"https://{publisher}/{query.replace(' ', '-')}",
                "Public timetable",
                f"{query}: The service includes local buses. Service operates every day with city buses.",
            ).model_dump()
        ]


def limits(**changes):
    return Limits.model_validate(
        {
            "analysts": 2,
            "iterations": 2,
            "interview_turns": 1,
            "queries_per_turn": 1,
            "tool_calls": 6,
            "graph_steps": 36,
            "max_tokens": 90000,
            "timeout_seconds": 60,
            "revisions": 1,
        }
        | changes
    )


def invoke(*, config=None, model=None, search=None):
    config = config or limits(require_approval=False)
    graph = build_research_graph(InMemorySaver())
    thread = {
        "configurable": {"thread_id": "test"},
        "recursion_limit": config.graph_steps,
        "max_concurrency": 2,
    }
    runtime = ResearchContext(
        model or ResearchModel(), search or OfflineSearch(), Budget(config)
    )
    result = graph.invoke(
        {"topic": "Transport", "mode": "standard"}, thread, context=runtime
    )
    return graph, thread, runtime, result


def test_aggregation_keeps_first_sources_and_discards_orphaned_passages():
    first = {"id": "S1", "url": "first", "content_hash": "same"}
    duplicate = {"id": "S2", "url": "second", "content_hash": "same"}
    second = {"id": "S3", "url": "second", "content_hash": "different"}
    first_passage = {"id": "E1", "source_id": "S1", "text": "first version"}
    updated_passage = {**first_passage, "text": "updated version"}
    duplicate_passage = {"id": "E2", "source_id": "S2"}
    second_passage = {"id": "E3", "source_id": "S3"}
    state = {
        "batches": [
            {
                "sources": [first],
                "passages": [first_passage],
                "queries": ["same query"],
                "findings": {
                    "claims": [{"statement": "Bus routes", "evidence_ids": ["E1"]}]
                },
            },
            {
                "sources": [duplicate, second],
                "passages": [updated_passage, duplicate_passage, second_passage],
                "queries": ["same query", "other query"],
                "findings": {
                    "claims": [
                        {"statement": "BUS routes", "evidence_ids": ["E2", "E3", "E1"]}
                    ]
                },
            },
        ]
    }
    runtime = SimpleNamespace(context=SimpleNamespace(budget=Budget(limits())))

    result = aggregate(state, runtime)

    assert result["sources"] == [first, second]
    assert result["passages"] == [updated_passage, second_passage]
    assert result["queried"] == ["other query", "same query"]
    assert len(result["claims"]) == 1
    assert result["claims"][0]["statement"] == "Bus routes"
    assert result["claims"][0]["evidence_ids"] == ["E1", "E3"]


def test_aggregation_applies_evidence_cap_before_dropping_orphaned_passages():
    source = {"id": "S1", "url": "first", "content_hash": "hash"}
    state = {
        "batches": [{
            "sources": [source],
            "passages": [{"id": "valid", "source_id": "S1"}],
            "queries": [],
            "findings": {"claims": [
                {"statement": "Dropped", "evidence_ids": [f"missing{i}" for i in range(8)] + ["valid"]},
                {"statement": "Retained", "evidence_ids": ["valid", "valid"]},
            ]},
        }]
    }
    runtime = SimpleNamespace(context=SimpleNamespace(budget=Budget(limits())))

    claims = aggregate(state, runtime)["claims"]

    assert len(claims) == 1
    assert claims[0]["statement"] == "Retained"
    assert claims[0]["evidence_ids"] == ["valid"]


def test_parallel_research_refines_queries_and_grounded_reports():
    _, _, _, result = invoke(
        model=ResearchModel(gap=True), search=OfflineSearch(parallel=True)
    )
    assert result["iteration"] == 2
    assert result["usage"]["tool_calls"] == 4
    assert len(result["sources"]) == 4
    assert result["reviews"][0]["status"] == "supported"
    assert "fabricated" not in result["final_report"]
    assert "https://transport.gov/" in result["final_report"]
    assert result["evaluation"]["needs_review"] is False


def test_writer_merges_sections_in_order_and_rejects_claims_from_other_batches(monkeypatch):
    class BatchWriter:
        def fits_payload(self, role, schema, payload):
            return len(payload["claims"]) == 1

        def ask(self, role, schema, payload, budget):
            claim_id = payload["claims"][0]["id"]
            return schema.model_validate(
                {
                    "title": "First report" if claim_id == "A" else "Second report",
                    "sections": [
                        {
                            "title": "Routes" if claim_id == "A" else "routes",
                            "claim_ids": ["B", claim_id, claim_id, "unknown"],
                        },
                        {"title": "Empty", "claim_ids": ["unknown"]},
                    ],
                }
            )

    state = {
        "topic": "Transit",
        "plan": {"objective": "Compare public buses"},
        "claims": [{"id": key, "statement": key} for key in ("A", "B")],
        "reviews": [{"claim_id": key, "status": "supported"} for key in ("A", "B")],
    }
    expected = {
        "title": "First report",
        "sections": [{"title": "Routes", "claim_ids": ["A", "B"]}],
    }

    def render(report_state, outline):
        assert report_state is state
        assert outline.model_dump() == expected
        return "rendered report"

    monkeypatch.setattr("research_and_analyst.workflows.deep_research.render_report", render)
    runtime = SimpleNamespace(context=SimpleNamespace(model=BatchWriter(), budget=Budget(limits())))
    assert write_report(state, runtime)["final_report"] == "rendered report"


def test_small_context_batches_preserve_claims_and_cross_publisher_citations():
    class BatchModel(ResearchModel):
        def fits_payload(self, role, schema, payload):
            if role in {"analyst", "fact_check"}:
                return len(payload["passages"]) <= 1
            if role in {"critic", "writer"}:
                return len(payload["claims"]) <= 1
            return True

        def ask(self, role, schema, payload, budget):
            assert self.fits_payload(role, schema, payload)
            if role == "analyst":
                self.calls.append((role, payload))
                passage = payload["passages"][0]
                statement = (
                    "The city operates buses."
                    if "buses" in passage["text"]
                    else "The city operates trams."
                )
                return schema.model_validate(
                    {
                        "claims": [
                            {
                                "statement": statement,
                                "evidence_ids": [passage["id"], "fabricated"],
                            }
                        ],
                        "open_questions": [],
                    }
                )
            return super().ask(role, schema, payload, budget)

    class TwoSourceSearch(OfflineSearch):
        def search(self, query, max_results=4):
            publisher = "transport.gov" if query.startswith("West") else "transport.org"
            return [
                make_source(
                    f"https://{publisher}/{vehicle}",
                    "Public timetable",
                    f"{query}: The city operates {vehicle}. This transport service operates daily.",
                ).model_dump()
                for vehicle in ("buses", "trams")
            ]

    model = BatchModel()
    _, _, _, result = invoke(model=model, search=TwoSourceSearch())
    assert len(result["claims"]) == 2
    assert all(review["status"] == "supported" for review in result["reviews"])
    assert all(len(review["supporting_ids"]) == 2 for review in result["reviews"])
    assert "The city operates buses." in result["final_report"]
    assert "The city operates trams." in result["final_report"]
    assert "fabricated" not in result["final_report"]
    assert sum(role == "analyst" for role, _ in model.calls) == 4
    assert sum(role == "writer" for role, _ in model.calls) == 2


def test_fact_check_reassembles_oversized_claim_in_original_order():
    class OnePassageModel:
        def __init__(self):
            self.checked = []

        def fits_payload(self, role, schema, payload):
            return len(payload["passages"]) == 1

        def ask(self, role, schema, payload, budget):
            claim = payload["claims"][0]
            passage = payload["passages"][0]["id"]
            self.checked.append((claim["id"], passage))
            return schema.model_validate(
                {
                    "reviews": [{
                        "claim_id": claim["id"],
                        "status": "supported",
                        "supporting_ids": [passage, "unavailable"],
                        "conflicting_ids": [],
                        "explanation": f"Evidence {passage}",
                    }]
                }
            )

    state = {
        "mode": "standard",
        "claims": [
            {"id": "large", "statement": "Service exists", "evidence_ids": ["A", "B"]},
            {"id": "small", "statement": "Service runs daily", "evidence_ids": ["A"]},
        ],
        "sources": [
            {"id": "one", "publisher": "transport.gov"},
            {"id": "two", "publisher": "transit.org"},
        ],
        "passages": [
            {"id": "A", "source_id": "one", "text": "First"},
            {"id": "B", "source_id": "two", "text": "Second"},
        ],
    }
    model = OnePassageModel()
    runtime = SimpleNamespace(context=SimpleNamespace(model=model, budget=Budget(limits())))

    reviews = fact_check(state, runtime)["reviews"]

    assert model.checked == [("small", "A"), ("large", "A"), ("large", "B")]
    large, small = reviews
    assert large["claim_id"] == "large" and large["status"] == "supported"
    assert large["supporting_ids"] == ["A", "B"]
    assert large["explanation"] == "Evidence A Evidence B"
    assert small["claim_id"] == "small" and small["status"] == "partially_supported"


def test_approval_resume_applies_feedback_after_rebuilding_runtime():
    graph, thread, runtime, initial = invoke(config=limits())
    assert initial["__interrupt__"][0].value["stage"] == "plan"
    outcome = graph.invoke(
        Command(resume={"feedback": "Only compare municipal bus service"}),
        thread,
        context=runtime,
    )
    assert "Only compare municipal bus service" in outcome["final_report"]
    assert len([role for role, _ in runtime.model.calls if role == "planner"]) == 2


def test_rejection_skips_research():
    graph, thread, runtime, _ = invoke(config=limits())
    outcome = graph.invoke(
        Command(resume={"action": "reject"}), thread, context=runtime
    )
    assert outcome["rejected"]
    assert all(role != "queries" for role, _ in runtime.model.calls)


def test_failed_search_is_bounded_and_yields_an_evidence_gap():
    _, _, _, result = invoke(
        config=limits(require_approval=False, tool_calls=1),
        search=OfflineSearch(fails=True),
    )
    assert result["usage"]["tool_failures"] == 1
    assert result["iteration"] == 1
    assert "No verified claims" in result["final_report"]
    assert result["evaluation"]["needs_review"]


def test_invalid_citations_are_not_published_and_revisions_are_bounded():
    _, _, _, result = invoke(
        model=ResearchModel(missing_citations=True, poor_readability=True)
    )
    assert result["reviews"][0]["status"] == "insufficient_evidence"
    assert result["evaluation"]["needs_review"]
    assert result["revision"] == 1
    assert "https://transport" not in result["final_report"]


def test_budget_reserves_tokens_before_dispatch():
    model = ModelConfig(provider="openai", model_name="offline", max_output_tokens=3000)
    budget = Budget(limits(max_tokens=4000))
    budget.reserve_model(model, 500)
    with pytest.raises(ResearchLimitError, match="token budget"):
        budget.reserve_model(model, 500)
    with pytest.raises(ResearchLimitError, match="pricing"):
        Budget(limits(max_cost_usd=0.01)).reserve_model(model, 10)


def test_findings_review_can_request_one_more_round():
    graph, thread, runtime, initial = invoke(
        config=limits(require_approval=False, review_findings=True),
    )
    assert initial["__interrupt__"][0].value["stage"] == "findings"
    researched = graph.invoke(
        Command(
            resume={"action": "research", "feedback": "Find an independent timetable"}
        ),
        thread,
        context=runtime,
    )
    assert researched["iteration"] == 2
    assert researched["__interrupt__"][0].value["stage"] == "findings"
    completed = graph.invoke(
        Command(resume={"action": "approve"}), thread, context=runtime
    )
    assert "final_report" in completed
    assert completed["iteration"] == 2


def test_cancelled_budget_blocks_tools_and_models():
    budget = Budget(limits(), cancelled=lambda: True)
    with pytest.raises(ResearchLimitError, match="cancelled"):
        budget.reserve_tool()
    with pytest.raises(ResearchLimitError, match="cancelled"):
        budget.reserve_model(ModelConfig(provider="openai", model_name="offline"), 200)
    assert budget.usage == {}
