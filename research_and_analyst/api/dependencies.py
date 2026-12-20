"""Shared FastAPI dependencies for database sessions, ownership checks and job dispatch."""

from typing import Annotated
from uuid import UUID

from fastapi import Depends, HTTPException, Request
from sqlalchemy.orm import Session

from research_and_analyst.database.models import ReportVersion
from research_and_analyst.database.repository import owned_run


def get_db(request: Request):
    """Open a database session for the lifetime of an API request."""
    with request.app.state.sessions() as db:
        yield db


Database = Annotated[Session, Depends(get_db)]


def get_owned_run(db: Session, user_id: int, run_id: UUID | str, *, lock=False):
    """Load a research session owned by the current user or return HTTP 404."""
    run = owned_run(db, user_id, str(run_id), lock=lock)
    if run is None:
        raise HTTPException(404, "Research session not found")
    return run


def get_owned_report_version(
    db: Session, user_id: int, run_id: UUID, version_id: UUID, *, lock=False
):
    """Check ownership of both the research session and its requested report version."""
    run = get_owned_run(db, user_id, run_id, lock=lock)
    version = db.get(ReportVersion, str(version_id))
    if not version or version.run_id != run.id:
        raise HTTPException(404, "Report version not found.")
    return run, version


def queue_job(request: Request, db: Session, job):
    """Commit the pending job before notifying the background worker."""
    db.commit()
    request.app.state.dispatch(job.id)
