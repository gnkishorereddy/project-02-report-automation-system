"""Shared database queries for users and owned research sessions."""

from uuid import UUID

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from research_and_analyst.database.models import (
    EvidenceRecord,
    ReportVersion,
    ResearchRun,
    User,
)
from research_and_analyst.schemas.research import Mode


def find_user(db: Session, username: str) -> User | None:
    """Find an account by its unique username."""
    return db.scalar(select(User).where(User.username == username))


def owned_run(
    db: Session, user_id: int, run_id: str, *, lock: bool = False
) -> ResearchRun | None:
    """Find an active research session owned by the specified user."""
    statement = select(ResearchRun).where(
        ResearchRun.id == run_id,
        ResearchRun.user_id == user_id,
        ResearchRun.deleted_at.is_(None),
    )
    return db.scalar(statement.with_for_update() if lock else statement)


def list_research_runs(
    db: Session,
    user_id: int,
    *,
    offset: int,
    limit: int,
    project_id: UUID | None,
    search: str,
    mode: Mode | None,
    status: str,
    collection: str,
    report_approval: str,
    sort: str,
):
    """Build and run the history query for the current user's active research."""
    query = select(ResearchRun).where(
        ResearchRun.user_id == user_id, ResearchRun.deleted_at.is_(None)
    )
    if project_id:
        query = query.where(ResearchRun.project_id == str(project_id))
    search = search.strip()
    if search:
        query = query.where(
            or_(
                ResearchRun.topic.icontains(search, autoescape=True),
                ResearchRun.title.icontains(search, autoescape=True),
            )
        )
    if mode:
        query = query.where(ResearchRun.mode == mode.value)
    if status:
        query = query.where(ResearchRun.status == status)
    if collection == "reports":
        query = query.where(
            select(ReportVersion.id)
            .where(ReportVersion.run_id == ResearchRun.id)
            .exists()
        )
        if report_approval == "approved":
            query = query.where(ResearchRun.approved_report_count > 0)
        elif report_approval == "pending":
            query = query.where(ResearchRun.latest_report_approved_at.is_(None))
    elif collection == "sources":
        query = query.where(
            select(EvidenceRecord.source_id)
            .where(EvidenceRecord.run_id == ResearchRun.id)
            .exists()
        )
    elif collection == "evaluations":
        query = query.where(
            ResearchRun.evaluation.is_not(None), ResearchRun.status == "completed"
        )
    ordering = {
        "recent": ResearchRun.created_at.desc(),
        "oldest": ResearchRun.created_at.asc(),
        "updated": ResearchRun.updated_at.desc(),
    }
    return db.scalars(
        query.order_by(ordering[sort], ResearchRun.id).offset(offset).limit(limit)
    ).all()
