"""FastAPI application factory."""

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from sqlalchemy import text

from app.db import make_engine, make_sessionmaker
from app.security import SecurityHeadersMiddleware
from app.settings import Settings

READY_TIMEOUT_SECONDS = 5
logger = logging.getLogger("opendong.readyz")


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings()  # values come from the environment
    engine = make_engine(settings.database_url.get_secret_value())

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        yield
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
    app.state.sessionmaker = make_sessionmaker(engine)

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
