"""Shared database queries for users and owned research sessions."""

from sqlalchemy import select
from sqlalchemy.orm import Session

from research_and_analyst.database.models import ResearchRun, User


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
