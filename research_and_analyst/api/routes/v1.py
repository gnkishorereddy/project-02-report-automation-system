"""Version one HTTP API used by the React research workbench."""

import json
from base64 import b64encode
from datetime import UTC, datetime
from hashlib import sha256
from io import BytesIO
from typing import Annotated, Literal
from uuid import UUID, uuid4

import anyio
from fastapi import APIRouter, Form, HTTPException, Query, Request, Response, UploadFile
from fastapi.responses import FileResponse, StreamingResponse
from PIL import Image, ImageOps, UnidentifiedImageError
from sqlalchemy import delete, or_, select
from sqlalchemy.exc import IntegrityError

from research_and_analyst.api.dependencies import Database, get_owned_run, queue_job
from research_and_analyst.api.models.request_models import (
    AccountView,
    Credentials,
    ProfileUpdate,
    ProjectRequest,
    Registration,
    ResearchRequest,
    ResearchTitleRequest,
    RevisionRequest,
    RunView,
)
from research_and_analyst.api.security import (
    ACCESS,
    REFRESH,
    REFRESH_PATH,
    ApiUser,
    issue_tokens,
    rate_limit,
    refresh_session,
)
from research_and_analyst.api.services.research_service import (
    cancel_research,
    continue_research,
    create_research,
    list_versions,
    request_revision,
    retry_research,
)
from research_and_analyst.database.db_config import hash_password, verify_password
from research_and_analyst.database.models import (
    EvidenceRecord,
    LoginSession,
    ReportVersion,
    ResearchJob,
    ResearchProject,
    ResearchRun,
    User,
)
from research_and_analyst.database.repository import find_user, owned_run
from research_and_analyst.reporting.storage import ReportStorage
from research_and_analyst.research.evidence import digest, make_source, select_passages
from research_and_analyst.research.parsers import MAX_BYTES, parse_document
from research_and_analyst.schemas.research import Approval, Mode
from research_and_analyst.utils.model_loader import ModelLoader
from research_and_analyst.workflows.limits import get_limits

router = APIRouter(prefix="/api/v1")
PAGE = Annotated[int, Query(ge=0, le=10000)]
SIZE = Annotated[int, Query(ge=1, le=100)]


@router.post("/auth/register", response_model=AccountView, status_code=201)
def register(
    request: Request, response: Response, db: Database, credentials: Registration
):
    """Create an account and issue authentication cookies."""
    rate_limit(request, "auth", request.app.state.settings.auth_rate_per_minute)
    if len(credentials.password.encode()) > 72:
        raise HTTPException(422, "Use at most 72 UTF-8 bytes in a password.")
    user = User(
        username=credentials.username,
        password=hash_password(credentials.password),
        email=credentials.email,
    )
    db.add(user)
    try:
        db.flush()
        issue_tokens(request, response, db, user)
        db.commit()
    except IntegrityError as exc:
        raise HTTPException(409, "Username already exists.") from exc
    return AccountView.model_validate(user)


@router.post("/auth/login", response_model=AccountView)
def login(request: Request, response: Response, db: Database, credentials: Credentials):
    """Verify credentials and establish a JWT session."""
    rate_limit(request, "auth", request.app.state.settings.auth_rate_per_minute)
    user = find_user(db, credentials.username)
    if not user or not verify_password(credentials.password, user.password):
        raise HTTPException(401, "Invalid username or password.")
    issue_tokens(request, response, db, user)
    db.commit()
    return AccountView.model_validate(user)


@router.post("/auth/refresh", response_model=AccountView)
def refresh(request: Request, response: Response, db: Database):
    """Rotate a valid refresh token and renew the session."""
    rate_limit(request, "refresh", request.app.state.settings.auth_rate_per_minute)
    return AccountView.model_validate(refresh_session(request, response, db))


@router.post("/auth/logout", status_code=204)
def logout(request: Request, db: Database):
    """Revoke the refresh session and clear authentication cookies."""
    if token := request.cookies.get(REFRESH):
        db.execute(
            delete(LoginSession).where(
                LoginSession.token_hash == sha256(token.encode()).hexdigest()
            )
        )
        db.commit()
    response = Response(status_code=204)
    response.delete_cookie(ACCESS)
    response.delete_cookie(REFRESH, path=REFRESH_PATH)
    return response


@router.get("/auth/me", response_model=AccountView)
def me(user: ApiUser):
    """Return the authenticated account profile."""
    return AccountView.model_validate(user)


@router.patch("/auth/me", response_model=AccountView)
def update_profile(db: Database, user: ApiUser, body: ProfileUpdate):
    """Save changes to the current account email address."""
    if "email" in body.model_fields_set:
        user.email = body.email
    db.commit()
    return AccountView.model_validate(user)


@router.put("/auth/me/photo", response_model=AccountView)
def upload_photo(db: Database, user: ApiUser, photo: UploadFile):
    """Validate, resize and save a profile photo for the current account."""
    limit = 5 * 1024 * 1024
    content = photo.file.read(limit + 1)
    if len(content) > limit:
        raise HTTPException(413, "Profile photo must be 5 MB or smaller.")
    try:
        with Image.open(BytesIO(content), formats=["JPEG", "PNG", "WEBP"]) as image:
            if image.width * image.height > 16_000_000:
                raise HTTPException(422, "Profile photo dimensions are too large.")
            avatar = ImageOps.exif_transpose(image)
            avatar.thumbnail((256, 256))
            output = BytesIO()
            avatar.convert("RGB").save(output, format="JPEG", quality=85)
    except (
        UnidentifiedImageError,
        Image.DecompressionBombError,
        OSError,
        ValueError,
    ) as exc:
        raise HTTPException(422, "Choose a valid JPEG, PNG or WebP image.") from exc
    user.photo = "data:image/jpeg;base64," + b64encode(output.getvalue()).decode(
        "ascii"
    )
    db.commit()
    return AccountView.model_validate(user)


@router.delete("/auth/me/photo", response_model=AccountView)
def remove_photo(db: Database, user: ApiUser):
    """Remove the current account profile photo."""
    user.photo = None
    db.commit()
    return AccountView.model_validate(user)


@router.get("/config")
def configuration(request: Request, user: ApiUser):
    """Expose available model profiles and research limits to the frontend."""
    settings = request.app.state.settings
    loader = ModelLoader(settings)
    return {
        "profiles": [
            {
                "id": name,
                "provider": model.provider,
                "model": model.model_name,
                "context_window": model.context_window,
                "max_output_tokens": model.max_output_tokens,
                "request_token_limit": model.request_token_limit,
                "tokens_per_minute": model.tokens_per_minute,
                "requests_per_minute": model.requests_per_minute,
            }
            for name, model in loader.catalog.llm.items()
            if model.structured_output
        ],
        "default_profile": settings.llm_provider,
        "modes": {mode.value: get_limits(settings, mode).model_dump() for mode in Mode},
    }


@router.get("/projects")
def projects(db: Database, user: ApiUser, offset: PAGE = 0, limit: SIZE = 25):
    """List the current user's saved projects."""
    rows = db.scalars(
        select(ResearchProject)
        .where(ResearchProject.user_id == user.id)
        .order_by(ResearchProject.created_at.desc(), ResearchProject.id)
        .offset(offset)
        .limit(limit)
    )
    return [
        {"id": row.id, "name": row.name, "created_at": row.created_at} for row in rows
    ]


@router.post("/projects", status_code=201)
def new_project(db: Database, user: ApiUser, body: ProjectRequest):
    """Create a project owned by the current user."""
    if not (name := body.name.strip()):
        raise HTTPException(422, "Project name is required.")
    row = ResearchProject(id=str(uuid4()), user_id=user.id, name=name)
    db.add(row)
    db.commit()
    return {"id": row.id, "name": row.name}


@router.patch("/projects/{project_id}")
def rename_project(project_id: UUID, db: Database, user: ApiUser, body: ProjectRequest):
    """Rename an existing project owned by the current user."""
    row = db.get(ResearchProject, str(project_id), with_for_update=True)
    if row is None or row.user_id != user.id:
        raise HTTPException(404, "Project not found.")
    if not (name := body.name.strip()):
        raise HTTPException(422, "Project name is required.")
    row.name = name
    db.commit()
    return {"id": row.id, "name": row.name}


@router.post("/research", status_code=202, response_model=RunView)
def start_research(
    request: Request, db: Database, user: ApiUser, body: ResearchRequest
):
    """Create a research run and dispatch its first background job."""
    rate_limit(request, "research", 10)
    try:
        run, job = create_research(db, request.app.state.settings, user.id, body)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    queue_job(request, db, job)
    return run


@router.get("/research", response_model=list[RunView])
def research_history(
    db: Database,
    user: ApiUser,
    offset: PAGE = 0,
    limit: SIZE = 25,
    project_id: UUID | None = None,
    search: Annotated[str, Query(max_length=150)] = "",
    mode: Mode | None = None,
    status: Annotated[str, Query(max_length=32)] = "",
    collection: Literal["all", "reports", "sources", "evaluations"] = "all",
    report_approval: Literal["all", "approved", "pending"] = "all",
    sort: Literal["recent", "oldest", "updated"] = "recent",
):
    """Filter and paginate the current user's research sessions."""
    query = select(ResearchRun).where(
        ResearchRun.user_id == user.id, ResearchRun.deleted_at.is_(None)
    )
    if project_id:
        query = query.where(ResearchRun.project_id == str(project_id))
    if search.strip():
        query = query.where(
            or_(
                ResearchRun.topic.icontains(search.strip(), autoescape=True),
                ResearchRun.title.icontains(search.strip(), autoescape=True),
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


@router.get("/research/{run_id}", response_model=RunView)
def research_status(db: Database, user: ApiUser, run_id: UUID):
    """Return the latest state of an owned research session."""
    return get_owned_run(db, user.id, run_id)


@router.patch("/research/{run_id}", response_model=RunView)
def rename_research(
    db: Database, user: ApiUser, run_id: UUID, body: ResearchTitleRequest
):
    """Update the display title of a research session."""
    run = get_owned_run(db, user.id, run_id, lock=True)
    run.title = body.title
    db.commit()
    return run


@router.delete("/research/{run_id}", status_code=204)
def remove_research(db: Database, user: ApiUser, run_id: UUID):
    """Soft-delete a finished research session from the workspace."""
    run = get_owned_run(db, user.id, run_id, lock=True)
    if run.status in {"pending", "queued", "running", "awaiting_feedback"}:
        raise HTTPException(409, "Cancel the active session before removing it.")
    run.deleted_at = datetime.now(UTC)
    db.commit()
    return Response(status_code=204)


@router.post("/research/{run_id}/feedback", status_code=202, response_model=RunView)
def feedback(
    request: Request, db: Database, user: ApiUser, run_id: UUID, approval: Approval
):
    """Resume a paused research workflow with human feedback."""
    run = get_owned_run(db, user.id, run_id, lock=True)
    queue_job(request, db, continue_research(db, run, approval))
    return run


@router.post("/research/{run_id}/cancel", response_model=RunView)
def cancel(db: Database, user: ApiUser, run_id: UUID):
    """Cancel an active research session."""
    run = get_owned_run(db, user.id, run_id, lock=True)
    cancel_research(db, run)
    db.commit()
    return run


@router.post("/research/{run_id}/retry", status_code=202, response_model=RunView)
def retry(request: Request, db: Database, user: ApiUser, run_id: UUID):
    """Requeue the failed job for an owned research run."""
    run = get_owned_run(db, user.id, run_id, lock=True)
    queue_job(request, db, retry_research(db, run))
    return run


@router.post("/research/{run_id}/revisions", status_code=202, response_model=RunView)
def revise(
    request: Request, db: Database, user: ApiUser, run_id: UUID, body: RevisionRequest
):
    """Queue a new report revision using existing research evidence."""
    run = get_owned_run(db, user.id, run_id, lock=True)
    queue_job(request, db, request_revision(db, run, body.feedback))
    return run


@router.get("/research/{run_id}/sources")
def evidence(
    db: Database, user: ApiUser, run_id: UUID, offset: PAGE = 0, limit: SIZE = 25
):
    """Return paginated evidence records collected for a research session."""
    run = get_owned_run(db, user.id, run_id)
    records = db.scalars(
        select(EvidenceRecord)
        .where(EvidenceRecord.run_id == run.id)
        .order_by(EvidenceRecord.source_id)
        .offset(offset)
        .limit(limit)
    )
    return [{"source": row.source, "passages": row.passages} for row in records]


@router.post("/research/{run_id}/sources/upload", status_code=201)
def upload_source(
    request: Request,
    db: Database,
    user: ApiUser,
    run_id: UUID,
    document: UploadFile,
    file_type: Annotated[str, Form(max_length=12)],
    source_url: Annotated[str, Form(max_length=2048)],
):
    """Extract and attach a source document during plan approval."""
    rate_limit(request, "uploads", 12)
    run = get_owned_run(db, user.id, run_id, lock=True)
    if run.status != "awaiting_feedback" or (run.approval or {}).get("stage") != "plan":
        raise HTTPException(409, "Add documents while reviewing the research plan.")
    body = document.file.read(MAX_BYTES + 1)
    try:
        text, metadata = parse_document(body, file_type)
        source = make_source(
            source_url,
            metadata.get("title") or document.filename or "User document",
            text,
            source_type="web" if file_type == "html" else file_type,
            author=metadata.get("author"),
        ).model_dump()
    except Exception as exc:
        raise HTTPException(
            422, "Invalid document, unsupported format, or invalid public source URL."
        ) from exc
    source["credibility_indicators"].append("user_provided_content")
    source["id"] = "U-" + digest(source["url"] + source["content_hash"])[:16]
    existing = db.scalars(
        select(EvidenceRecord.source_id)
        .where(EvidenceRecord.run_id == run.id)
        .limit(10)
    ).all()
    if source["id"] not in existing and len(existing) >= 10:
        raise HTTPException(
            409, "This research session already has ten uploaded documents."
        )
    passages = select_passages([source], run.topic)
    db.merge(
        EvidenceRecord(
            run_id=run.id, source_id=source["id"], source=source, passages=passages
        )
    )
    db.commit()
    return {"source": source, "passages": passages}


@router.get("/research/{run_id}/reports")
def report_versions(db: Database, user: ApiUser, run_id: UUID):
    """List report versions, their evaluations and approval timestamps."""
    run = get_owned_run(db, user.id, run_id)
    versions = list_versions(db, run.id)
    jobs = {
        job.id: job
        for job in db.scalars(
            select(ResearchJob).where(ResearchJob.id.in_([row.id for row in versions]))
        )
    }
    return [
        {
            "id": row.id,
            "version": row.version,
            "evaluation": row.evaluation,
            "created_at": row.created_at,
            "approved_at": row.approved_at,
            "evaluation_approved_at": row.evaluation_approved_at,
            "revision_instructions": jobs[row.id].payload.get("feedback")
            if row.id in jobs and jobs[row.id].action == "revise"
            else None,
        }
        for row in versions
    ]


@router.put("/research/{run_id}/reports/{version_id}/approval", response_model=RunView)
def approve_report(
    request: Request, db: Database, user: ApiUser, run_id: UUID, version_id: UUID
):
    """Record human approval of one generated report version."""
    run = get_owned_run(db, user.id, run_id, lock=True)
    row = db.get(ReportVersion, str(version_id))
    if not row or row.run_id != run.id:
        raise HTTPException(404, "Report version not found.")
    if (
        not ReportStorage(request.app.state.settings.report_dir)
        .path(row.id, "md")
        .is_file()
    ):
        raise HTTPException(404, "Report file is unavailable.")
    if row.approved_at is None:
        row.approved_at = datetime.now(UTC)
        run.updated_at = datetime.now(UTC)
        db.commit()
        db.refresh(run)
    return run


@router.delete(
    "/research/{run_id}/reports/{version_id}/approval", response_model=RunView
)
def reopen_report(db: Database, user: ApiUser, run_id: UUID, version_id: UUID):
    """Clear human approval for a report version."""
    run = get_owned_run(db, user.id, run_id, lock=True)
    row = db.get(ReportVersion, str(version_id))
    if not row or row.run_id != run.id:
        raise HTTPException(404, "Report version not found.")
    if row.approved_at is not None:
        row.approved_at = None
        run.updated_at = datetime.now(UTC)
        db.commit()
        db.refresh(run)
    return run


@router.put(
    "/research/{run_id}/reports/{version_id}/evaluation-approval",
    response_model=RunView,
)
@router.delete(
    "/research/{run_id}/reports/{version_id}/evaluation-approval",
    response_model=RunView,
)
def review_evaluation(
    request: Request, db: Database, user: ApiUser, run_id: UUID, version_id: UUID
):
    """Record or clear human acceptance of a version's evaluation."""
    run = get_owned_run(db, user.id, run_id, lock=True)
    row = db.get(ReportVersion, str(version_id))
    if not row or row.run_id != run.id:
        raise HTTPException(404, "Report version not found.")
    approved = request.method == "PUT"
    if approved != (row.evaluation_approved_at is not None):
        now = datetime.now(UTC)
        row.evaluation_approved_at = now if approved else None
        run.updated_at = now
        db.commit()
        db.refresh(run)
    return run


@router.get("/research/{run_id}/findings")
def findings(db: Database, user: ApiUser, run_id: UUID):
    """Return claims, verification verdicts and the research critique."""
    run = get_owned_run(db, user.id, run_id)
    return run.findings or {"claims": [], "reviews": [], "critique": {}}


@router.get("/research/{run_id}/reports/{version_id}/{extension}")
def download(
    request: Request,
    db: Database,
    user: ApiUser,
    run_id: UUID,
    version_id: UUID,
    extension: str,
    inline: bool = False,
):
    """Serve an owned report artifact in the requested file format."""
    run = get_owned_run(db, user.id, run_id)
    row = db.get(ReportVersion, str(version_id))
    if not row or row.run_id != run.id or extension not in {"md", "pdf", "docx"}:
        raise HTTPException(404, "Report version not found.")
    artifact = ReportStorage(request.app.state.settings.report_dir).path(
        row.id, extension
    )
    if not artifact.is_file():
        raise HTTPException(404, "Report file is unavailable.")
    return FileResponse(
        artifact,
        filename=f"research-report-v{row.version}.{extension}",
        content_disposition_type="inline" if inline else "attachment",
    )


@router.delete("/research/{run_id}/reports/{version_id}", status_code=204)
def remove_report(
    request: Request, db: Database, user: ApiUser, run_id: UUID, version_id: UUID
):
    """Delete one report version and its generated files."""
    run = get_owned_run(db, user.id, run_id, lock=True)
    row = db.get(ReportVersion, str(version_id))
    if not row or row.run_id != run.id:
        raise HTTPException(404, "Report version not found.")
    ReportStorage(request.app.state.settings.report_dir).delete(row.id)
    db.delete(row)
    db.commit()
    return Response(status_code=204)


@router.get("/research/{run_id}/events")
async def events(request: Request, db: Database, user: ApiUser, run_id: UUID):
    """Stream changes in research status using server-sent events."""
    owned = get_owned_run(db, user.id, run_id)
    run_key, owner_key = owned.id, user.id
    sessions = request.app.state.sessions
    db.close()

    def read():
        with sessions() as connection:
            run = owned_run(connection, owner_key, run_key)
            return RunView.model_validate(run).model_dump(mode="json") if run else None

    async def stream():
        previous = None
        for _ in range(120):
            if await request.is_disconnected():
                break
            state = await anyio.to_thread.run_sync(read)
            if state is None:
                break
            message = json.dumps(state, ensure_ascii=False)
            if message != previous:
                yield f"id: {state['updated_at']}\ndata: {message}\n\n"
                previous = message
            else:
                yield ": keepalive\n\n"
            if state["status"] in {
                "completed",
                "failed",
                "cancelled",
                "awaiting_feedback",
            }:
                break
            await anyio.sleep(2)

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )
