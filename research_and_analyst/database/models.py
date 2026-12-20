"""SQLAlchemy tables and computed report metadata for persistent research data."""

from datetime import datetime

from sqlalchemy import (
    JSON,
    DateTime,
    ForeignKey,
    String,
    Text,
    UniqueConstraint,
    func,
    select,
)
from sqlalchemy.orm import (
    DeclarativeBase,
    Mapped,
    add_mapped_attribute,
    column_property,
    mapped_column,
)


class Base(DeclarativeBase):
    """Base class for all SQLAlchemy database models."""


class User(Base):
    """Store account credentials and optional profile details."""
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(120), unique=True)
    password: Mapped[str] = mapped_column(String(255))
    email: Mapped[str | None] = mapped_column(String(254))
    photo: Mapped[str | None] = mapped_column(Text)


class LoginSession(Base):
    """Store hashed refresh tokens and their expiration dates."""
    __tablename__ = "login_sessions"

    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class ResearchRun(Base):
    """Persist the state, progress, limits and results of a research session."""
    __tablename__ = "research_runs"

    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
    )
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    topic: Mapped[str] = mapped_column(String(300))
    title: Mapped[str | None] = mapped_column(String(300))
    status: Mapped[str] = mapped_column(String(32))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    instructions: Mapped[str] = mapped_column(Text, default="", server_default="")
    mode: Mapped[str] = mapped_column(
        String(12), default="standard", server_default="standard"
    )
    model_profile: Mapped[str | None] = mapped_column(String(100))
    project_id: Mapped[str | None] = mapped_column(
        ForeignKey("research_projects.id", ondelete="SET NULL"), index=True
    )
    stage: Mapped[str | None] = mapped_column(String(64))
    error: Mapped[str | None] = mapped_column(String(300))
    approval: Mapped[dict | None] = mapped_column(JSON)
    progress: Mapped[dict | None] = mapped_column(JSON)
    usage: Mapped[dict | None] = mapped_column(JSON)
    evaluation: Mapped[dict | None] = mapped_column(JSON)
    limits: Mapped[dict | None] = mapped_column(JSON)
    findings: Mapped[dict | None] = mapped_column(JSON)
    report_count: Mapped[int] = mapped_column(default=0, server_default="0")


class ResearchProject(Base):
    """Group a user's research sessions under a named project."""
    __tablename__ = "research_projects"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(150))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class ResearchJob(Base):
    """Store durable pending, running and completed background operations."""
    __tablename__ = "research_jobs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    run_id: Mapped[str] = mapped_column(
        ForeignKey("research_runs.id", ondelete="CASCADE"), index=True
    )
    action: Mapped[str] = mapped_column(String(16))
    payload: Mapped[dict] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(16), index=True)
    attempts: Mapped[int] = mapped_column(default=0)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class EvidenceRecord(Base):
    """Store a retrieved source and its evidence passages for a research run."""
    __tablename__ = "research_evidence"

    run_id: Mapped[str] = mapped_column(
        ForeignKey("research_runs.id", ondelete="CASCADE"), primary_key=True
    )
    source_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    source: Mapped[dict] = mapped_column(JSON)
    passages: Mapped[list] = mapped_column(JSON)


class ReportVersion(Base):
    """Store version metadata, evaluation and human approval timestamps."""
    __tablename__ = "report_versions"
    __table_args__ = (UniqueConstraint("run_id", "version"),)

    id: Mapped[str] = mapped_column(
        ForeignKey("research_jobs.id", ondelete="CASCADE"), primary_key=True
    )
    run_id: Mapped[str] = mapped_column(
        ForeignKey("research_runs.id", ondelete="CASCADE"), index=True
    )
    version: Mapped[int]
    evaluation: Mapped[dict] = mapped_column(JSON)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    evaluation_approved_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


add_mapped_attribute(
    ResearchRun,
    "report_available",
    column_property(
        select(ReportVersion.id)
        .where(ReportVersion.run_id == ResearchRun.id)
        .correlate_except(ReportVersion)
        .exists()
    ),
)
add_mapped_attribute(
    ResearchRun,
    "latest_report_approved_at",
    column_property(
        select(ReportVersion.approved_at)
        .where(ReportVersion.run_id == ResearchRun.id)
        .order_by(ReportVersion.version.desc())
        .limit(1)
        .correlate_except(ReportVersion)
        .scalar_subquery()
    ),
)
add_mapped_attribute(
    ResearchRun,
    "latest_evaluation_approved_at",
    column_property(
        select(ReportVersion.evaluation_approved_at)
        .where(ReportVersion.run_id == ResearchRun.id)
        .order_by(ReportVersion.version.desc())
        .limit(1)
        .correlate_except(ReportVersion)
        .scalar_subquery()
    ),
)
add_mapped_attribute(
    ResearchRun,
    "approved_report_count",
    column_property(
        select(func.count(ReportVersion.id))
        .where(
            ReportVersion.run_id == ResearchRun.id,
            ReportVersion.approved_at.is_not(None),
        )
        .correlate_except(ReportVersion)
        .scalar_subquery()
    ),
)
add_mapped_attribute(
    ResearchRun,
    "latest_approved_report_id",
    column_property(
        select(ReportVersion.id)
        .where(
            ReportVersion.run_id == ResearchRun.id,
            ReportVersion.approved_at.is_not(None),
        )
        .order_by(ReportVersion.version.desc())
        .limit(1)
        .correlate_except(ReportVersion)
        .scalar_subquery()
    ),
)
