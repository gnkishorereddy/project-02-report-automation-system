from datetime import UTC, datetime, timedelta
from hashlib import sha256
from secrets import token_urlsafe

from sqlalchemy import select
from sqlalchemy.orm import Session

from research_and_analyst.database.models import LoginSession, ResearchRun, User


def find_user(db: Session, username: str) -> User | None:
    return db.scalar(select(User).where(User.username == username))


def create_login_session(db: Session, user_id: int, lifetime_seconds: int) -> str:
    token = token_urlsafe(32)
    db.add(
        LoginSession(
            token_hash=sha256(token.encode()).hexdigest(),
            user_id=user_id,
            expires_at=datetime.now(UTC) + timedelta(seconds=lifetime_seconds),
        )
    )
    return token


def login_user(db: Session, token: str) -> User | None:
    statement = (
        select(User)
        .join(LoginSession)
        .where(
            LoginSession.token_hash == sha256(token.encode()).hexdigest(),
            LoginSession.expires_at > datetime.now(UTC),
        )
    )
    return db.scalar(statement)


def owned_run(
    db: Session, user_id: int, run_id: str, *, lock: bool = False
) -> ResearchRun | None:
    statement = select(ResearchRun).where(
        ResearchRun.id == run_id,
        ResearchRun.user_id == user_id,
        ResearchRun.deleted_at.is_(None),
    )
    return db.scalar(statement.with_for_update() if lock else statement)
