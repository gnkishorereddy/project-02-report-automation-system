from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.exc import IntegrityError

from research_and_analyst.api.dependencies import (
    Database,
    get_owned_run,
    legacy_user,
    queue_job,
)
from research_and_analyst.api.models.request_models import ResearchRequest
from research_and_analyst.api.security import rate_limit
from research_and_analyst.api.services.report_service import (
    continue_research,
    create_research,
    list_versions,
)
from research_and_analyst.database.db_config import hash_password, verify_password
from research_and_analyst.database.models import User
from research_and_analyst.database.repository import create_login_session, find_user
from research_and_analyst.schemas.research import Approval, Mode

router = APIRouter()
SESSION_SECONDS = 8 * 60 * 60
CurrentUser = Annotated[User | None, Depends(legacy_user)]


def render(request: Request, template: str, **context):
    return request.app.state.templates.TemplateResponse(request, template, context)


@router.get("/", response_class=HTMLResponse)
def show_login(request: Request):
    if request.app.state.frontend_available:
        return RedirectResponse("/app/", status_code=303)
    return render(request, "login.html")


@router.post("/login", response_class=HTMLResponse)
def login(
    request: Request,
    db: Database,
    username: Annotated[str, Form(max_length=120)],
    password: Annotated[str, Form(max_length=256)],
):
    rate_limit(request, "auth", request.app.state.settings.auth_rate_per_minute)
    user = find_user(db, username)
    if user and verify_password(password, user.password):
        token = create_login_session(db, user.id, SESSION_SECONDS)
        db.commit()
        response = RedirectResponse("/dashboard", status_code=303)
        response.set_cookie(
            "session_id",
            token,
            max_age=SESSION_SECONDS,
            httponly=True,
            secure=request.app.state.settings.cookie_secure,
            samesite="lax",
        )
        return response
    return render(request, "login.html", error="Invalid username or password")


@router.get("/signup", response_class=HTMLResponse)
def show_signup(request: Request):
    if request.app.state.frontend_available:
        return RedirectResponse("/app/register", status_code=303)
    return render(request, "signup.html")


@router.post("/signup", response_class=HTMLResponse)
def signup(
    request: Request,
    db: Database,
    username: Annotated[str, Form(min_length=3, max_length=120)],
    password: Annotated[str, Form(min_length=6, max_length=72)],
):
    rate_limit(request, "auth", request.app.state.settings.auth_rate_per_minute)
    if len(password.encode()) > 72:
        return render(
            request,
            "signup.html",
            error="Choose a password with at most 72 UTF-8 bytes.",
        )
    db.add(User(username=username, password=hash_password(password)))
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        return render(request, "signup.html", error="Username already exists")
    return RedirectResponse("/", status_code=303)


@router.get("/dashboard", response_class=HTMLResponse)
def dashboard(request: Request, user: CurrentUser):
    if request.app.state.frontend_available:
        return RedirectResponse("/app/", status_code=303)
    if user is None:
        return RedirectResponse("/", status_code=303)
    return render(request, "dashboard.html", user=user.username)


@router.post("/generate_report")
def generate_report(
    request: Request,
    db: Database,
    user: CurrentUser,
    topic: Annotated[str, Form(min_length=1, max_length=300)],
    mode: Annotated[Mode, Form()] = Mode.STANDARD,
):
    if user is None:
        return RedirectResponse("/", status_code=303)
    run, job = create_research(
        db, request.app.state.settings, user.id, ResearchRequest(topic=topic, mode=mode)
    )
    queue_job(request, db, job)
    return RedirectResponse(f"/report/{run.id}", status_code=303)


@router.get("/report/{run_id}", response_class=HTMLResponse)
def report_progress(request: Request, db: Database, user: CurrentUser, run_id: UUID):
    if user is None:
        return RedirectResponse("/", status_code=303)
    run = get_owned_run(db, user.id, run_id)
    versions = list_versions(db, run.id)
    return render(
        request,
        "report_progress.html",
        run=run,
        report=versions[0] if versions else None,
    )


@router.post("/submit_feedback")
def submit_feedback(
    request: Request,
    db: Database,
    user: CurrentUser,
    thread_id: Annotated[UUID, Form()],
    feedback: Annotated[str, Form(max_length=2000)] = "",
):
    if user is None:
        return RedirectResponse("/", status_code=303)
    run = get_owned_run(db, user.id, thread_id, lock=True)
    queue_job(request, db, continue_research(db, run, Approval(feedback=feedback)))
    return RedirectResponse(f"/report/{run.id}", status_code=303)
