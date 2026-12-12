"""FastAPI app factory — uses flyfun-common for auth and user management."""

import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from flyfun_common.auth import (
    SlidingSessionMiddleware,
    create_auth_router,
    is_dev_mode,
)
from flyfun_common.autorouter import create_autorouter_routes_router
from flyfun_common.db import SessionLocal, ensure_dev_user, get_engine, init_shared_db
from sqlalchemy.exc import SQLAlchemyError
from starlette.middleware.sessions import SessionMiddleware

from ..airport_resolver import AirportResolver
from ..db.maintenance import purge_orphaned_usage
from ..db.models import AppBase, Usage
from ..registry import MappingRegistry
from . import account_export, airports, email_text, generate, prefill, privacy, validate
from .keys import session_middleware_secret
from .middleware import BodySizeLimitMiddleware, RedactedErrorMiddleware

logger = logging.getLogger(__name__)

# Default paths for templates and mappings
_BASE_DIR = Path(__file__).parent.parent
_TEMPLATES_DIR = os.environ.get("TEMPLATES_DIR", str(_BASE_DIR / "templates"))
_MAPPINGS_DIR = os.environ.get("MAPPINGS_DIR", str(_BASE_DIR / "mappings"))
_AIRPORTS_DB = os.environ.get("AIRPORTS_DB", "")


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_shared_db()
    AppBase.metadata.create_all(get_engine())
    session = SessionLocal()
    try:
        if is_dev_mode():
            ensure_dev_user(session)
        # Accounts deleted from another FlyFun app leave their usage rows here.
        # Housekeeping: a failure is logged, never fatal to startup.
        try:
            purged = purge_orphaned_usage(session)
            session.commit()
        except SQLAlchemyError as exc:
            session.rollback()
            logger.warning("usage purge failed: %s", type(exc).__name__)
        else:
            if purged:
                logger.info("Purged %d usage rows of deleted accounts", purged)
    finally:
        session.close()
    logger.info("FlightForms API started (env=%s)", os.environ.get("ENVIRONMENT", "development"))
    yield


def create_app() -> FastAPI:
    if not is_dev_mode() and os.environ.get("JWT_SECRET") in (None, "", "change-me-in-production"):
        raise RuntimeError("JWT_SECRET must be set to a secure value in production")

    app = FastAPI(
        title="FlightForms API",
        version="0.1.0",
        docs_url="/docs" if is_dev_mode() else None,
        redoc_url=None,
        # No public API description in production, like /docs.
        openapi_url="/openapi.json" if is_dev_mode() else None,
        lifespan=lifespan,
    )

    # Innermost first (add_middleware wraps outward): the body limit sits
    # closest to the routes so its 413 is a normal response, and the error
    # middleware catches whatever the routes raise before Starlette logs it.
    app.add_middleware(BodySizeLimitMiddleware)
    app.add_middleware(RedactedErrorMiddleware)

    # Security headers middleware
    from starlette.middleware.base import BaseHTTPMiddleware
    from starlette.requests import Request as StarletteRequest

    class SecurityHeadersMiddleware(BaseHTTPMiddleware):
        async def dispatch(self, request: StarletteRequest, call_next):
            response = await call_next(request)
            response.headers["X-Content-Type-Options"] = "nosniff"
            response.headers["X-Frame-Options"] = "DENY"
            response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
            if not is_dev_mode():
                response.headers["Strict-Transport-Security"] = "max-age=63072000; includeSubDomains"
            return response

    app.add_middleware(SecurityHeadersMiddleware)

    # SessionMiddleware required for OAuth state roundtrip.
    # Apple OAuth uses response_mode=form_post (cross-origin POST),
    # so SameSite must be "none" + https_only for the cookie to survive.
    # Its own key, derived from JWT_SECRET: never the JWT signing key itself.
    app.add_middleware(
        SessionMiddleware,
        secret_key=session_middleware_secret(),
        same_site="none",
        https_only=not is_dev_mode(),
    )

    # Rolling JWTs: when a request's token is near expiry, mint a successor
    # and surface it via Set-Cookie (browser) or X-Renewed-Token (Bearer).
    app.add_middleware(SlidingSessionMiddleware)

    if is_dev_mode():
        from starlette.middleware.cors import CORSMiddleware
        app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])

    def _on_delete_user(user_id: str, db):
        """Clean up app-specific data when a user deletes their account.

        Every table deleted here must be in `account_export.EXPORTED_TABLES`
        (GDPR Art. 20 mirrors Art. 17); a test enforces it.
        """
        db.query(Usage).filter(Usage.user_id == user_id).delete()

    # Mount shared auth router (Google/Apple OAuth, /auth/me, /auth/logout, /auth/account)
    app.include_router(create_auth_router(on_delete_user=_on_delete_user), tags=["auth"])

    # Initialize registry and resolver
    registry = MappingRegistry(_MAPPINGS_DIR, _TEMPLATES_DIR)
    resolver = AirportResolver(_AIRPORTS_DB if _AIRPORTS_DB else None)

    # Configure route modules
    airports.configure(registry, resolver)
    email_text.configure(registry, resolver)
    generate.configure(registry, resolver)
    prefill.configure(registry, resolver)
    validate.configure(registry)

    # Register routes
    app.include_router(airports.router, tags=["airports"])
    app.include_router(email_text.router, tags=["email"])
    app.include_router(generate.router, tags=["generate"])
    app.include_router(prefill.router, tags=["prefill"])
    app.include_router(validate.router, tags=["validate"])
    app.include_router(privacy.router)
    app.include_router(account_export.router)

    # "Import from Autorouter" in the app: read-only access to the pilot's
    # recent routes. Deliberately *not* the account-linking router — the flyfun
    # apps share one database and one encryption key, so a pilot who linked
    # Autorouter on the weather app is already linked here, and mounting the
    # OAuth flow again would need a second redirect URI registered upstream.
    app.include_router(create_autorouter_routes_router())

    @app.get("/health")
    def health():
        return {"status": "ok"}

    return app
