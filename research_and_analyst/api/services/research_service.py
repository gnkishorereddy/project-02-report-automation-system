"""Create research sessions and manage their background job lifecycle."""

from datetime import UTC, datetime
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from research_and_analyst.api.models.request_models import ResearchRequest
from research_and_analyst.config.settings import Settings
from research_and_analyst.database.models import (
    ReportVersion,
    ResearchJob,
    ResearchProject,
    ResearchRun,
)
from research_and_analyst.research.evidence import redact
from research_and_analyst.schemas.research import Approval, Limits
from research_and_analyst.utils.model_loader import ModelLoader
from research_and_analyst.workflows.limits import get_limits


class ResearchConflict(ValueError):
    """Identify an operation that is invalid for the current research state."""


def add_job(
    db: Session, run: ResearchRun, action: str, payload: dict | None = None
) -> ResearchJob:
    """Create a pending job and clear the research session's previous error."""
    run.status = "pending"
    run.error = None
    job = ResearchJob(
        id=str(uuid4()),
        run_id=run.id,
        action=action,
        payload=payload or {},
        status="pending",
    )
    db.add(job)
    return job


def create_research(
    db: Session, settings: Settings, user_id: int, request: ResearchRequest
):
    """Validate project ownership, model selection and budgets before queuing research."""
    if request.project_id:
        project = db.get(ResearchProject, request.project_id)
        if not project or project.user_id != user_id:
            raise LookupError("Project not found")
    if request.model_profile:
        ModelLoader(settings).profile_for(profile=request.model_profile)
    limits = get_limits(settings, request.mode)
    adjustments = request.model_dump(
        include={
            "analysts",
            "iterations",
            "timeout_seconds",
            "max_tokens",
            "max_cost_usd",
        },
        exclude_none=True,
    )
    for field, value in adjustments.items():
        configured = getattr(limits, field)
        if field != "analysts" and configured is not None and value > configured:
            raise ValueError(
                f"{field} exceeds the limit for {request.mode.value} research."
            )
    limits = Limits.model_validate(limits.model_dump() | adjustments)
    if limits.max_cost_usd is not None:
        validate_model_pricing(settings, request.model_profile)
    instructions = request.instructions
    if request.source_preferences:
        instructions += f"\nPreferred sources: {request.source_preferences}"
    run = ResearchRun(
        id=str(uuid4()),
        user_id=user_id,
        topic=redact(request.topic),
        instructions=redact(instructions),
        mode=request.mode.value,
        model_profile=request.model_profile or settings.llm_provider,
        project_id=request.project_id,
        status="pending",
        limits=limits.model_dump(),
        stage="planning",
    )
    db.add(run)
    db.flush()
    return run, add_job(db, run, "start")


def validate_model_pricing(settings: Settings, selected_profile: str | None):
    """Require configured prices for every model that can be used by a budgeted run."""
    loader = ModelLoader(
        settings.model_copy(
            update={"llm_provider": selected_profile or settings.llm_provider}
        )
    )
    profiles = set(loader.catalog.agent_models.values())
    profiles.add(loader.profile_for())
    for name in list(profiles):
        fallback = loader.catalog.llm[name].fallback
        if fallback:
            profiles.add(fallback)
    for name in profiles:
        profile = loader.catalog.llm[name]
        if (
            profile.input_usd_per_million is None
            or profile.output_usd_per_million is None
        ):
            raise ValueError("Configure model pricing before setting a cost budget.")


def continue_research(db: Session, run: ResearchRun, approval: Approval):
    """Validate human feedback and queue a resume operation for a paused workflow."""
    if run.status != "awaiting_feedback":
        raise ResearchConflict("This research session is not awaiting feedback.")
    stage = (run.approval or {}).get("stage")
    if approval.action == "regenerate" and stage != "plan":
        raise ResearchConflict("Plan regeneration is available during plan review.")
    if approval.analysts and len(approval.analysts) > (run.limits or {}).get(
        "analysts", 6
    ):
        raise ResearchConflict("Analyst edits exceed the analyst limit for this run.")
    if stage != "plan" and (approval.plan or approval.analysts):
        raise ResearchConflict(
            "Plan and analyst edits are only accepted at plan approval."
        )
    if approval.action == "research" and stage == "findings":
        limit = run.limits or {}
        rounds_used = (run.progress or {}).get("iteration", 0)
        searches_used = (run.usage or {}).get("tool_calls", 0)
        if rounds_used >= limit.get("iterations", 0) or searches_used >= limit.get(
            "tool_calls", 0
        ):
            raise ResearchConflict(
                "The research round or search budget is exhausted. Review the current findings to continue."
            )
    payload = approval.model_dump()
    payload["feedback"] = redact(approval.feedback)
    return add_job(db, run, "resume", payload)


def request_revision(db: Session, run: ResearchRun, feedback: str):
    """Queue a report revision for a completed research session."""
    if run.status != "completed":
        raise ResearchConflict(
            "A finished report is required before requesting revisions."
        )
    run.stage = "revise_report"
    return add_job(db, run, "revise", {"feedback": redact(feedback)})


def retry_research(db: Session, run: ResearchRun):
    """Reset the latest failed job so the background worker can retry it."""
    if run.status != "failed":
        raise ResearchConflict("Only failed research can be retried.")
    job = db.scalar(
        select(ResearchJob)
        .where(ResearchJob.run_id == run.id, ResearchJob.status == "failed")
        .order_by(ResearchJob.updated_at.desc())
    )
    if job is None:
        raise ResearchConflict("No failed job is available.")
    job.status, job.attempts, job.updated_at = "pending", 0, datetime.now(UTC)
    run.status, run.error = "pending", None
    if job.action == "revise":
        run.stage = "revise_report"
    return job


def cancel_research(db: Session, run: ResearchRun):
    """Mark an active run and its waiting jobs as cancelled."""
    if run.status not in {"pending", "queued", "running", "awaiting_feedback"}:
        raise ResearchConflict("This research session has already finished.")
    run.status, run.stage, run.approval = "cancelled", "cancelled", None
    for job in db.scalars(
        select(ResearchJob).where(
            ResearchJob.run_id == run.id, ResearchJob.status.in_(["pending", "queued"])
        )
    ):
        job.status = "cancelled"


def list_versions(db: Session, run_id: str):
    """Return generated report versions in descending version order."""
    return db.scalars(
        select(ReportVersion)
        .where(ReportVersion.run_id == run_id)
        .order_by(ReportVersion.version.desc())
    ).all()
