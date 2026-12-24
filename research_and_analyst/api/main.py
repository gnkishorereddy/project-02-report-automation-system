"""Create the FastAPI application, initialize resources and serve the React Workbench."""

from contextlib import asynccontextmanager
from datetime import UTC, datetime
from uuid import uuid4

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from starlette.exceptions import HTTPException as StarletteHTTPException

from research_and_analyst.api.routes.v1 import router as api_router
from research_and_analyst.api.security import RateLimiter
from research_and_analyst.api.services.research_service import ResearchConflict
from research_and_analyst.config.settings import ROOT, Settings, get_settings
from research_and_analyst.database.db_config import (
    initialize_database,
    load_jwt_signing_key,
)
from research_and_analyst.logger import GLOBAL_LOGGER
from research_and_analyst.workers.tasks import BackgroundResearch, apply_retention


class WorkbenchFiles(StaticFiles):
    """Serve the React build and support client-side navigation."""

    async def get_response(self, path, scope):
        """Return a static file or the React entry point for an HTML navigation request."""
        try:
            return await super().get_response(path, scope)
        except StarletteHTTPException as exc:
            accept = Request(scope).headers.get("accept", "")
            if (
                exc.status_code != 404
                or "text/html" not in accept
                or path.startswith("assets/")
                or "." in path
            ):
                raise
            return await super().get_response("index.html", scope)


def exceeds_upload_limit(length: str, maximum: int) -> bool:
    """Reject missing, invalid or oversized upload content lengths."""
    return not length.isdecimal() or len(length) > 8 or int(length) > maximum


def create_app(
    settings: Settings | None = None, *, sessions=None, publisher=None
) -> FastAPI:
    """Construct an application with configurable database and job dispatch dependencies."""
    config = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.settings = config
        app.state.sessions = sessions or initialize_database(config)
        app.state.jwt_signing_key = (
            config.jwt_secret.get_secret_value()
            if config.jwt_secret
            else load_jwt_signing_key(app.state.sessions)
        )
        worker = None
        if publisher is None:
            worker = BackgroundResearch(app.state.sessions, config)
            apply_retention(app.state.sessions, config)
            worker.start()
        app.state.dispatch = publisher or worker.dispatch
        app.state.rate_limiter = RateLimiter()
        try:
            yield
        finally:
            if worker is not None:
                worker.close()
            if sessions is None:
                app.state.sessions.kw["bind"].dispose()

    app = FastAPI(title="Research Report Generator", lifespan=lifespan)
    frontend = ROOT / "frontend" / "dist"
    frontend_available = (frontend / "index.html").is_file()
    app.include_router(api_router)

    @app.get("/", include_in_schema=False)
    def workbench():
        if not frontend_available:
            raise HTTPException(
                503, "Frontend build missing. Run npm --prefix frontend run build."
            )
        return RedirectResponse("/app/", status_code=303)

    @app.exception_handler(ResearchConflict)
    def research_conflict(request: Request, error: ResearchConflict):
        return JSONResponse({"detail": str(error)}, status_code=409)

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        correlation_id = str(uuid4())
        origin = request.headers.get("origin")
        length = request.headers.get("content-length", "")
        if (
            request.url.path.endswith("/sources/upload")
            and request.method == "POST"
            and exceeds_upload_limit(length, 4_032_000)
        ):
            response = JSONResponse(
                {"detail": "Documents must be smaller than 4 MB."}, status_code=413
            )
        elif (
            request.url.path == "/api/v1/auth/me/photo"
            and request.method == "PUT"
            and exceeds_upload_limit(length, 5 * 1024 * 1024 + 65536)
        ):
            response = JSONResponse(
                {"detail": "Profile photo must be 5 MB or smaller."}, status_code=413
            )
        elif (
            request.method in {"POST", "PATCH", "PUT", "DELETE"}
            and origin
            and origin != str(request.base_url).rstrip("/")
        ):
            response = JSONResponse(
                {"detail": "Cross-origin requests are blocked."}, status_code=403
            )
        else:
            try:
                response = await call_next(request)
            except Exception as exc:  # noqa: BLE001 - return a generic error at the HTTP boundary
                GLOBAL_LOGGER.error(
                    "Request failed",
                    correlation_id=correlation_id,
                    error_type=type(exc).__name__,
                )
                response = JSONResponse(
                    {"detail": "The request could not be completed."}, status_code=500
                )
        response.headers["X-Request-ID"] = correlation_id
        response.headers["X-Content-Type-Options"] = "nosniff"
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.get("/health")
    def health_check():
        return {"status": "healthy", "timestamp": datetime.now(UTC).isoformat()}

    @app.get("/ready")
    def readiness():
        try:
            with app.state.sessions() as db:
                db.execute(text("SELECT 1"))
        except SQLAlchemyError:
            return JSONResponse({"status": "unavailable"}, status_code=503)
        return {"status": "ready"}

    if frontend_available:
        app.mount(
            "/app", WorkbenchFiles(directory=frontend, html=True), name="frontend"
        )
    return app


app = create_app()
