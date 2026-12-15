"""FastAPI application factory."""

import asyncio
import logging
from collections import Counter
from collections.abc import AsyncIterator, Callable, Sequence
from contextlib import asynccontextmanager

import httpx
from argon2 import PasswordHasher
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from redis.asyncio import Redis
from sqlalchemy import text

from app.auth import routes as auth_routes
from app.auth.setup import build_auth
from app.billing import gift_routes
from app.billing import routes as billing_routes
from app.billing.gifts import GiftService
from app.billing.service import BillingService
from app.billing.setup import check_billing, read_enforced
from app.chat import routes as chat_routes
from app.chat.gateway import ChatGateway
from app.chat.redis_publisher import RedisChatPublisher
from app.chat.service import ChatService
from app.chat_host import ChatRateLimits, HostChatIdentity
from app.db import make_engine, make_sessionmaker
from app.errors import install_error_handlers
from app.events import file_routes
from app.events import routes as event_routes
from app.events.chat_access import EventChatAccess
from app.events.covers import EventCoverService
from app.events.files import EventFileService
from app.events.lifecycle import Clock, system_clock
from app.events.service import EventService
from app.expenses import routes as expense_routes
from app.expenses.service import ExpenseService
from app.games import routes as game_routes
from app.games.poll import RoomHub
from app.games.service import GameService
from app.groups import routes as group_routes
from app.groups.codes import build_invite_codes
from app.groups.service import GroupService
from app.ledger import routes as ledger_routes
from app.ledger.debts import DebtService
from app.ledger.fund import FundService
from app.ledger.receipts import TransferReceiptService
from app.ledger.service import LedgerService
from app.ledger.statements import StatementService
from app.mail import Mailer
from app.me import routes as me_routes
from app.me.balance import BalanceGuard, LedgerBalanceGuard
from app.me.images import ImageDecoder
from app.me.profile import ProfileService
from app.push import routes as push_routes
from app.push.notices import PushNotices
from app.push.sender import INTERVAL_SECONDS as PUSH_INTERVAL_SECONDS
from app.push.sender import PushSender
from app.push.service import PushService
from app.push.setup import build_push_origins
from app.security import SecurityHeadersMiddleware
from app.settings import Settings
from app.skin import routes as skin_routes
from app.skin.loader import SkinSource
from app.storage import ObjectStore, media_routes
from app.storage.outbox import ObjectDeleteQueue

READY_TIMEOUT_SECONDS = 5
logger = logging.getLogger("opendong.readyz")


def load_game_registry() -> tuple[dict, Callable[[str, str], Sequence]]:
    """The engines and the packs of the party games (ADR-0016). They are written in a change of
    their own: until app.games.registry exists the registry is empty, no room can be opened and
    the other game routes answer as for a room that is not there."""
    try:
        from app.games import registry
    except ModuleNotFoundError as exc:
        if exc.name != "app.games.registry":
            raise
        return {}, lambda game, level: ()
    return registry.ENGINES, getattr(registry, "items_for", lambda game, level: ())


def create_app(
    settings: Settings | None = None,
    *,
    redis_client: Redis | None = None,
    hasher: PasswordHasher | None = None,
    mailer: Mailer | None = None,
    store: ObjectStore | None = None,
    balance_guard: BalanceGuard | None = None,
    clock: Clock = system_clock,
    push_transport: httpx.AsyncBaseTransport | None = None,
    push_interval: float = PUSH_INTERVAL_SECONDS,
) -> FastAPI:
    """The keyword arguments are injection points for tests. ``clock`` decides what "today" is
    for events."""
    settings = settings or Settings()  # values come from the environment
    engine = make_engine(settings.database_url.get_secret_value())
    sessionmaker = make_sessionmaker(engine)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        # Fails fast (StartupConfigError, never echoing values) on missing/invalid settings.
        created_redis = None
        sweeper = None
        sender = None
        sending = None
        gateway = None
        billing = None
        games_hub = None
        try:
            check_billing(settings, await read_enforced(sessionmaker))
            app.state.auth, created_redis = build_auth(
                settings,
                sessionmaker,
                redis_client=redis_client,
                hasher=hasher,
                mailer=mailer,
                store=store,
            )
            origins = build_push_origins(settings)
            notices = PushNotices(origins.enabled)
            app.state.push = PushService(app.state.auth, origins)
            app.state.groups = GroupService(app.state.auth, build_invite_codes(settings))
            app.state.events = EventService(app.state.auth, clock, notices)
            app.state.ledger = LedgerService(app.state.auth)
            app.state.fund = FundService(app.state.auth, notices)
            app.state.debts = DebtService(app.state.auth)
            app.state.statements = StatementService(
                app.state.auth, app.state.ledger, app.state.fund, app.state.debts
            )
            deletes = ObjectDeleteQueue(sessionmaker, app.state.auth.store)
            decoder = ImageDecoder()  # one bound for avatars and receipts together
            app.state.expenses = ExpenseService(app.state.auth, deletes, decoder)
            app.state.event_covers = EventCoverService(
                app.state.auth, app.state.events, deletes, decoder
            )
            app.state.event_files = EventFileService(
                app.state.auth,
                app.state.events,
                deletes,
                decoder,
                settings.files_server_quota_bytes,
            )
            app.state.transfer_receipts = TransferReceiptService(
                app.state.auth, app.state.fund, deletes, decoder
            )
            app.state.profile = ProfileService(
                app.state.auth,
                app.state.auth.store,
                balance_guard or LedgerBalanceGuard(),
                deletes,
                decoder,
            )
            # The Bazaar client is created on first use, and only when billing is configured.
            billing = app.state.billing = BillingService(app.state.auth, settings)
            app.state.gifts = GiftService(app.state.auth)
            # Realtime: the publisher writes to the Redis of the API, the gateway of this process
            # reads it. Both share the identity, so access is the same as over HTTP.
            chat_redis = app.state.auth.limiter.redis
            chat_identity = HostChatIdentity(app.state.auth)
            chat_publisher = RedisChatPublisher(chat_redis, chat_identity)
            app.state.chat = ChatService(
                chat_identity,
                {"event": EventChatAccess()},
                ChatRateLimits(app.state.auth.limiter),
                chat_publisher,
            )
            app.state.auth.revocations = chat_publisher
            gateway = ChatGateway(chat_redis, chat_identity, app.state.chat.access)
            app.state.chat_gateway = gateway
            await gateway.start()
            # Long poll of the games: one Redis subscriber per process (ADR-0016).
            engines, items = load_game_registry()
            games_hub = RoomHub(chat_redis)
            await games_hub.start()
            app.state.games = GameService(app.state.auth, engines, items, games_hub)
            sweeper = asyncio.create_task(
                deletes.run(settings.object_sweep_interval_seconds), name="object-sweeper"
            )
            app.state.object_sweeper = sweeper
            # Not started when push is off.
            app.state.push_sender = app.state.push_task = None
            if origins.enabled:
                sender = PushSender(sessionmaker, origins, transport=push_transport)
                sending = asyncio.create_task(sender.run(push_interval), name="push-sender")
                app.state.push_sender, app.state.push_task = sender, sending
            yield
        finally:
            tasks = [task for task in (sweeper, sending) if task is not None]
            for task in tasks:
                task.cancel()
            if tasks:
                # wait() does not raise the tasks' CancelledError.
                await asyncio.wait(tasks)
            if sender is not None:
                await sender.aclose()
            if games_hub is not None:
                await games_hub.stop()
            if gateway is not None:
                await gateway.stop()
            if billing is not None:
                await billing.aclose()
            if created_redis is not None:
                await created_redis.aclose()
            await engine.dispose()

    app = FastAPI(
        title="Open Dong API",
        version="0.5.0",
        lifespan=lifespan,
        docs_url="/docs" if settings.debug else None,
        redoc_url="/redoc" if settings.debug else None,
        openapi_url="/openapi.json" if settings.debug else None,
    )
    app.state.settings = settings
    app.state.skin = SkinSource(settings.skin_dir)
    app.state.engine = engine
    app.state.sessionmaker = sessionmaker
    app.state.media_downloads = Counter()  # running downloads per client address
    media_routes.hide_tokens_in_access_log()
    install_error_handlers(app)
    app.include_router(auth_routes.router)
    app.include_router(me_routes.router)
    app.include_router(push_routes.router)
    app.include_router(group_routes.router)
    app.include_router(event_routes.router)
    app.include_router(file_routes.router)
    app.include_router(media_routes.router)
    app.include_router(expense_routes.router)
    app.include_router(ledger_routes.router)
    app.include_router(billing_routes.router)
    app.include_router(gift_routes.router)
    app.include_router(game_routes.router)
    app.include_router(skin_routes.router)
    app.include_router(chat_routes.router)
    app.include_router(chat_routes.ws_router)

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
