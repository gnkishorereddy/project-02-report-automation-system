import operator
from dataclasses import dataclass, field
from threading import Lock
from typing import Annotated, TypedDict

from research_and_analyst.agents.model_gateway import Budget, ModelGateway
from research_and_analyst.research.tools import SearchBackend


@dataclass
class ResearchContext:
    model: ModelGateway
    search: SearchBackend
    budget: Budget
    supplied_sources: list[dict] = field(default_factory=list)
    submitted: set[str] = field(default_factory=set)
    lock: Lock = field(default_factory=Lock)

    def reserve_query(self, query: str) -> bool:
        with self.lock:
            key = " ".join(query.casefold().split())
            if key in self.submitted or not self.budget.reserve_tool():
                return False
            self.submitted.add(key)
            return True


class AnalystState(TypedDict, total=False):
    branch_mode: str
    activity: dict
    assignment: dict
    focus_questions: list[str]
    prior_claims: list[str]
    branch_iteration: int
    research_scope: str
    turn: int
    queries: list[str]
    branch_sources: list[dict]
    branch_passages: list[dict]
    branch_findings: dict
    batches: list[dict]


class ResearchState(TypedDict, total=False):
    topic: str
    instructions: str
    mode: str
    plan: dict
    analysts: list[dict]
    feedback: str
    rejected: bool
    iteration: int
    batches: Annotated[list[dict], operator.add]
    sources: list[dict]
    passages: list[dict]
    claims: list[dict]
    critique: dict
    reviews: list[dict]
    revision: int
    revision_feedback: str
    final_report: str
    evaluation: dict
    usage: dict
    queried: list[str]
    last_decision_id: str
    manual_plan: bool
    regenerate_plan: bool
