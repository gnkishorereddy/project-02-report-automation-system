from enum import StrEnum
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

ShortText = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)
]
LongText = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1400)
]


class Structured(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Mode(StrEnum):
    QUICK = "quick"
    STANDARD = "standard"
    DEEP = "deep"


class Limits(Structured):
    analysts: int = Field(ge=1, le=6)
    iterations: int = Field(ge=1, le=4)
    interview_turns: int = Field(ge=1, le=4)
    queries_per_turn: int = Field(ge=1, le=4)
    tool_calls: int = Field(ge=1, le=100)
    graph_steps: int = Field(ge=10, le=120)
    max_tokens: int = Field(ge=4000, le=500_000)
    timeout_seconds: int = Field(ge=15, le=3600)
    revisions: int = Field(ge=0, le=3)
    max_cost_usd: float | None = Field(default=None, gt=0)
    require_approval: bool = True
    review_findings: bool = False
    minimum_coverage: float = Field(default=0.8, ge=0, le=1)


class ResearchQuestion(Structured):
    question: ShortText
    rationale: ShortText


class ResearchPlan(Structured):
    objective: ShortText
    scope: LongText
    questions: list[ResearchQuestion] = Field(min_length=1, max_length=8)
    preferred_sources: list[ShortText] = Field(max_length=8)


class AnalystAssignment(Structured):
    role: ShortText
    expertise: ShortText
    objective: ShortText
    questions: list[ShortText] = Field(min_length=1, max_length=5)


class AnalystTeam(Structured):
    analysts: list[AnalystAssignment] = Field(min_length=1, max_length=6)


class QuerySet(Structured):
    queries: list[ShortText] = Field(min_length=1, max_length=4)


class SourceRecord(Structured):
    id: str
    url: str
    title: ShortText
    content_hash: str
    retrieved_at: str
    source_type: Literal["web", "encyclopedia", "pdf", "text", "markdown", "json"]
    author: ShortText | None = None
    published_at: ShortText | None = None
    publisher: str
    text: str
    credibility_indicators: list[str] = Field(default_factory=list)


class Passage(Structured):
    id: str
    source_id: str
    text: str


class Claim(Structured):
    statement: LongText
    evidence_ids: list[str] = Field(max_length=8)


class Findings(Structured):
    claims: list[Claim] = Field(max_length=10)
    open_questions: list[ShortText] = Field(max_length=6)


class ResearchCritique(Structured):
    missing_questions: list[ShortText] = Field(max_length=6)
    possible_contradictions: list[LongText] = Field(max_length=6)


class ClaimStatus(StrEnum):
    SUPPORTED = "supported"
    PARTIAL = "partially_supported"
    UNSUPPORTED = "unsupported"
    CONTRADICTED = "contradicted"
    INSUFFICIENT = "insufficient_evidence"


class ClaimReview(Structured):
    claim_id: str
    status: ClaimStatus
    supporting_ids: list[str] = Field(max_length=8)
    conflicting_ids: list[str] = Field(max_length=8)
    explanation: LongText


class FactCheck(Structured):
    reviews: list[ClaimReview] = Field(max_length=20)


class ReportSection(Structured):
    title: ShortText
    claim_ids: list[str] = Field(max_length=20)


class ReportOutline(Structured):
    title: ShortText
    sections: list[ReportSection] = Field(min_length=1, max_length=10)


class ReportReview(Structured):
    relevance: float = Field(ge=0, le=1)
    completeness: float = Field(ge=0, le=1)
    readability: float = Field(ge=0, le=1)
    issues: list[ShortText] = Field(max_length=8)


class Approval(Structured):
    action: Literal["approve", "reject", "research", "regenerate"] = "approve"
    feedback: str = Field(default="", max_length=2000)
    plan: ResearchPlan | None = None
    analysts: list[AnalystAssignment] | None = Field(
        default=None, min_length=1, max_length=6
    )
    decision_id: str | None = None

    @model_validator(mode="after")
    def no_edits_on_rejection(self):
        if self.action == "reject" and (self.plan or self.analysts):
            raise ValueError("A rejection cannot change the research plan")
        return self
