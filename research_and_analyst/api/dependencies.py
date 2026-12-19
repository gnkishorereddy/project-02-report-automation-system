from typing import Annotated
from uuid import UUID

from fastapi import Depends, HTTPException, Request
from sqlalchemy.orm import Session

from research_and_analyst.database.repository import login_user, owned_run


def get_db(request: Request):
    with request.app.state.sessions() as db:
        yield db


Database = Annotated[Session, Depends(get_db)]


def legacy_user(request: Request, db: Database):
    token = request.cookies.get("session_id")
    return login_user(db, token) if token else None


def get_owned_run(db: Session, user_id: int, run_id: UUID | str, *, lock=False):
    run = owned_run(db, user_id, str(run_id), lock=lock)
    if run is None:
        raise HTTPException(404, "Research session not found")
    return run


def queue_job(request: Request, db: Session, job):
    db.commit()
    request.app.state.dispatch(job.id)
