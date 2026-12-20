"""JWT authentication, refresh-session rotation and request rate limiting."""

from datetime import UTC, datetime, timedelta
from hashlib import sha256
from threading import Lock
from time import monotonic
from typing import Annotated
from uuid import uuid4

import jwt
from fastapi import Depends, HTTPException, Request, Response

from research_and_analyst.api.dependencies import Database
from research_and_analyst.config.settings import Settings
from research_and_analyst.database.models import LoginSession, User

ACCESS = "research_access"
REFRESH = "research_refresh"
REFRESH_PATH = "/api/v1/auth"


def signing_key(settings: Settings):
    """Return the configured JWT secret after checking its minimum length."""
    if settings.jwt_secret is None or len(settings.jwt_secret.get_secret_value()) < 32:
        raise HTTPException(503, "JWT_SECRET must contain at least 32 characters.")
    return settings.jwt_secret.get_secret_value()


def issue_tokens(request: Request, response: Response, db: Database, user: User):
    """Issue access and refresh cookies and persist the refresh token hash."""
    settings = request.app.state.settings
    key = signing_key(settings)
    now = datetime.now(UTC)
    access_ttl = timedelta(minutes=settings.access_token_minutes)
    refresh_ttl = timedelta(days=settings.refresh_token_days)
    options = {"httponly": True, "secure": settings.cookie_secure, "samesite": "strict"}
    for name, kind, ttl, path in (
        (ACCESS, "access", access_ttl, "/"),
        (REFRESH, "refresh", refresh_ttl, REFRESH_PATH),
    ):
        token = jwt.encode(
            {
                "sub": str(user.id),
                "kind": kind,
                "iat": now,
                "exp": now + ttl,
                "jti": str(uuid4()),
            },
            key,
            algorithm="HS256",
        )
        response.set_cookie(
            name, token, max_age=int(ttl.total_seconds()), path=path, **options
        )
        if kind == "refresh":
            db.add(
                LoginSession(
                    token_hash=sha256(token.encode()).hexdigest(),
                    user_id=user.id,
                    expires_at=now + ttl,
                )
            )


def decode(request: Request, token: str, kind: str):
    """Verify a JWT and return its authenticated user identifier."""
    try:
        payload = jwt.decode(
            token,
            signing_key(request.app.state.settings),
            algorithms=["HS256"],
            options={"require": ["sub", "iat", "exp", "jti"]},
        )
        if payload.get("kind") == kind:
            return int(payload["sub"])
    except (jwt.InvalidTokenError, ValueError, TypeError):
        pass
    raise HTTPException(401, "Session expired. Sign in again.")


def require_user(request: Request, db: Database):
    """Resolve the current user from a valid access token."""
    token = request.cookies.get(ACCESS)
    user = db.get(User, decode(request, token, "access")) if token else None
    if user is None:
        raise HTTPException(401, "Sign in to access research.")
    return user


ApiUser = Annotated[User, Depends(require_user)]


class RateLimiter:
    """Maintain process-local request counters within expiring time windows."""
    def __init__(self):
        self.buckets = {}
        self.lock = Lock()

    def increment(self, key: str) -> int:
        """Increment the counter for a key and discard expired buckets."""
        now = monotonic()
        with self.lock:
            self.buckets = {
                name: value for name, value in self.buckets.items() if value[1] > now
            }
            calls, expires = self.buckets.get(key, (0, now + 60))
            self.buckets[key] = (calls + 1, expires)
            return calls + 1


def rate_limit(request: Request, bucket: str, limit: int):
    """Reject requests that exceed the configured rate for a client."""
    addr = request.client.host if request.client else "unknown"
    key = f"research:rate:{bucket}:{sha256(addr.encode()).hexdigest()}"
    if request.app.state.rate_limiter.increment(key) > limit:
        raise HTTPException(
            429,
            "Too many requests. Try again in a minute.",
            headers={"Retry-After": "60"},
        )


def refresh_session(request: Request, response: Response, db: Database):
    """Validate and rotate a refresh token before issuing new cookies."""
    token = request.cookies.get(REFRESH)
    if not token:
        raise HTTPException(401, "Sign in to renew this session.")
    user_id = decode(request, token, "refresh")
    session = db.get(
        LoginSession, sha256(token.encode()).hexdigest(), with_for_update=True
    )
    if session is None or session.user_id != user_id:
        raise HTTPException(401, "Refresh session has expired.")
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(401, "Account is unavailable.")
    db.delete(session)
    issue_tokens(request, response, db, user)
    db.commit()
    return user
