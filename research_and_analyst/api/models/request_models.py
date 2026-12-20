from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator

from research_and_analyst.schemas.research import Mode, ShortText


class Credentials(BaseModel):
    username: str = Field(min_length=3, max_length=120)
    password: str = Field(min_length=6, max_length=256)

    @field_validator("username")
    @classmethod
    def normalize_username(cls, value):
        value = value.strip()
        if len(value) < 3:
            raise ValueError("Username must have at least three characters")
        return value


class ProfileUpdate(BaseModel):
    email: str | None = Field(
        default=None, max_length=254, pattern=r"^[^\s@]+@[^\s@]+\.[^\s@]+$"
    )

    @field_validator("email", mode="before")
    @classmethod
    def normalize_email(cls, value):
        if isinstance(value, str):
            return value.strip() or None
        return value


class Registration(Credentials, ProfileUpdate):
    pass


class ResearchRequest(BaseModel):
    topic: ShortText
    instructions: str = Field(default="", max_length=2000)
    mode: Mode = Mode.STANDARD
    model_profile: str | None = Field(default=None, max_length=100)
    project_id: str | None = Field(default=None, max_length=36)
    analysts: int | None = Field(default=None, ge=1, le=6)
    iterations: int | None = Field(default=None, ge=1, le=4)
    timeout_seconds: int | None = Field(default=None, ge=15, le=3600)
    max_tokens: int | None = Field(default=None, ge=4000, le=500000)
    max_cost_usd: float | None = Field(default=None, gt=0)
    source_preferences: str = Field(default="", max_length=500)


class RevisionRequest(BaseModel):
    feedback: ShortText


class ResearchTitleRequest(BaseModel):
    title: ShortText


class ProjectRequest(BaseModel):
    name: str = Field(min_length=1, max_length=150)


class RunView(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    topic: str
    title: str | None = None
    mode: Mode
    status: str
    stage: str | None
    error: str | None
    approval: dict | None
    progress: dict | None
    evaluation: dict | None
    usage: dict | None
    project_id: str | None
    created_at: datetime
    updated_at: datetime
    model_profile: str | None = None
    limits: dict | None = None
    report_count: int = 0
    report_available: bool | None = None
    latest_report_approved_at: datetime | None = None
    latest_evaluation_approved_at: datetime | None = None
    approved_report_count: int = 0
    latest_approved_report_id: str | None = None


class AccountView(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    username: str
    email: str | None = None
    photo: str | None = None
