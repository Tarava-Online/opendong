"""FastAPI application factory."""

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from argon2 import PasswordHasher
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from redis.asyncio import Redis
from sqlalchemy import text

from app.auth import routes as auth_routes
from app.auth.setup import build_auth
from app.db import make_engine, make_sessionmaker
from app.errors import install_error_handlers
from app.mail import Mailer
from app.me import routes as me_routes
from app.security import SecurityHeadersMiddleware
from app.settings import Settings

READY_TIMEOUT_SECONDS = 5
logger = logging.getLogger("opendong.readyz")


def create_app(
    settings: Settings | None = None,
    *,
    redis_client: Redis | None = None,
    hasher: PasswordHasher | None = None,
    mailer: Mailer | None = None,
) -> FastAPI:
    """``redis_client``, ``hasher`` and ``mailer`` are injection points for tests."""
    settings = settings or Settings()  # values come from the environment
    engine = make_engine(settings.database_url.get_secret_value())
    sessionmaker = make_sessionmaker(engine)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        # Fails fast (StartupConfigError, never echoing values) on missing/invalid auth settings.
        created_redis = None
        try:
            app.state.auth, created_redis = build_auth(
                settings,
                sessionmaker,
                redis_client=redis_client,
                hasher=hasher,
                mailer=mailer,
            )
            yield
        finally:
            if created_redis is not None:
                await created_redis.aclose()
            await engine.dispose()

    app = FastAPI(
        title="Open Dong API",
        version="0.1.0",
        lifespan=lifespan,
        docs_url="/docs" if settings.debug else None,
        redoc_url="/redoc" if settings.debug else None,
        openapi_url="/openapi.json" if settings.debug else None,
    )
    app.state.settings = settings
    app.state.engine = engine
    app.state.sessionmaker = sessionmaker
    install_error_handlers(app)
    app.include_router(auth_routes.router)
    app.include_router(me_routes.router)

    # Wrap the complete stack so the headers also reach responses that Starlette's
    # ServerErrorMiddleware builds for unhandled exceptions (add_middleware would sit inside it).
    build_stack = app.build_middleware_stack
    app.build_middleware_stack = lambda: SecurityHeadersMiddleware(
        build_stack(), csp=not settings.debug
    )

    @app.get("/healthz")
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/readyz", responses={503: {"description": "Database unavailable"}})
    async def readyz(request: Request) -> JSONResponse:
        try:
            async with asyncio.timeout(READY_TIMEOUT_SECONDS):
                async with request.app.state.sessionmaker() as session:
                    await session.execute(text("SELECT 1"))
        except Exception as exc:
            # Class name only: the message can contain the database URL.
            logger.warning("readyz: database check failed (%s)", type(exc).__name__)
            return JSONResponse({"status": "unavailable"}, status_code=503)
        return JSONResponse({"status": "ready"})

    return app
