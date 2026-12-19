"""Auth use cases (ADR-0002). All SQL is constant text with bound parameters.

Before a user is known only the four ``auth_*`` SECURITY DEFINER functions are called, through
a session with no ``app.user_id``. Everything after runs in ``user_session(user_id)`` under the
``opendong_app`` RLS policies. Nothing here logs phone numbers, passwords, codes or tokens.
"""

import logging
import unicodedata
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Protocol

from email_validator import EmailNotValidError, validate_email
from fastapi import BackgroundTasks
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.auth import tokens
from app.auth.clientip import ClientIpHeader
from app.auth.emailcode import PURPOSE_RESET_PASSWORD, PURPOSE_VERIFY_EMAIL, EmailCodes
from app.auth.passwords import PasswordService, password_is_weak
from app.auth.phone import normalise_phone
from app.auth.ratelimit import RateLimiter, digest
from app.auth.schemas import (
    DeviceIn,
    EmailCodeIn,
    EmailSetIn,
    LoginIn,
    PasswordChangeIn,
    RecoverIn,
    RecoverRequestIn,
    RefreshIn,
    SignupIn,
)
from app.db import user_session
from app.errors import ApiError, unauthenticated
from app.mail import Mailer, send_quietly, templates
from app.storage import ObjectStore

logger = logging.getLogger("opendong.auth")

SIGNUP_PER_IP = (5, 3600)
LOGIN_PER_IP = (20, 300)
RECOVER_PER_IP = (20, 300)
RECOVER_REQUEST_PER_NUMBER = (3, 3600)
RECOVER_REQUEST_PER_IP = (10, 3600)
EMAIL_SET_PER_USER = (3, 3600)
EMAIL_VERIFY_PER_USER = (10, 3600)
REFRESH_PER_IP = (60, 60)
MAX_EMAIL_LENGTH = 254
NIL_USER = uuid.UUID(int=0)  # stand-in so an unknown number does the same Redis work
LAST_SEEN_RESOLUTION_SECONDS = 60
MAX_DISPLAY_NAME = 64
AVATAR_URL_TTL_SECONDS = 300
_BAD_NAME_CATEGORIES = {"Cc", "Cs", "Zl", "Zp", "Co", "Cn"}
# Bidirectional controls and the byte order mark can make a name display as something else.
# Not all of category Cf: Persian needs ZWNJ (U+200C), and ZWJ (U+200D) joins emoji.
_BAD_NAME_CHARS = frozenset(
    map(
        chr,
        (
            0x061C,  # Arabic letter mark
            0x200E,  # left-to-right mark
            0x200F,  # right-to-left mark
            *range(0x202A, 0x202F),  # embeddings and overrides
            *range(0x2066, 0x206A),  # isolates
            0xFEFF,  # byte order mark
        ),
    )
)

Sm = async_sessionmaker[AsyncSession]


@dataclass(frozen=True)
class AuthContext:
    user_id: uuid.UUID
    session_id: uuid.UUID


class SessionRevocations(Protocol):
    """Told, after the commit, which sessions of a user were just revoked (the chat gateway
    closes their sockets)."""

    async def sessions_revoked(
        self, user_id: uuid.UUID, session_ids: Sequence[uuid.UUID]
    ) -> None: ...


def invalid_credentials() -> ApiError:
    return ApiError(401, "invalid_credentials")


def invalid_token() -> ApiError:
    return ApiError(401, "invalid_token")


def clean_display_name(raw: str, *, max_length: int = MAX_DISPLAY_NAME) -> str:
    name = raw.strip()
    if not 1 <= len(name) <= max_length:
        raise ApiError(400, "invalid_display_name")
    if any(
        ch in _BAD_NAME_CHARS or unicodedata.category(ch) in _BAD_NAME_CATEGORIES for ch in name
    ):
        raise ApiError(400, "invalid_display_name")
    return name


def _pair(access: str, refresh: str) -> dict[str, Any]:
    return {
        "access_token": access,
        "expires_in": tokens.ACCESS_TTL,
        "refresh_token": refresh,
        "refresh_expires_in": tokens.REFRESH_TTL,
    }


def _me(row: Any, avatar_url: str | None) -> dict[str, Any]:
    return {
        "id": row["id"],
        "phone": row["phone_e164"],
        "display_name": row["display_name"],
        "email": row["email"],
        "pending_email": row["pending_email"],
        "avatar_url": avatar_url,
        "payment_card": row["payment_card"],
        "iban": row["iban"],
        "created_at": row["created_at"],
        "adult_confirmed": row["adult_confirmed"],
    }


def clean_email(raw: str) -> str:
    """Trim, check the syntax (no DNS lookup), lower-case the domain; else 400 invalid_email."""
    candidate = raw.strip()
    if not candidate or len(candidate) > MAX_EMAIL_LENGTH:
        raise ApiError(400, "invalid_email")
    try:
        # strict: also enforces the 64-octet local-part limit
        return validate_email(candidate, check_deliverability=False, strict=True).normalized
    except EmailNotValidError:
        raise ApiError(400, "invalid_email") from None


_SELECT_ME = text(
    "SELECT id, phone_e164, display_name, email, pending_email, avatar_key, payment_card, iban, "
    "created_at, adult_confirmed_at IS NOT NULL AS adult_confirmed "
    "FROM users WHERE id = :id AND deleted_at IS NULL"
)


class AuthService:
    def __init__(
        self,
        sessionmaker: Sm,
        keys: tokens.KeyRing,
        limiter: RateLimiter,
        passwords: PasswordService,
        codes: EmailCodes,
        mailer: Mailer,
        trusted_proxy_hops: int,
        store: ObjectStore,
        *,
        client_ip_header: ClientIpHeader | None = None,
    ) -> None:
        self.sm = sessionmaker
        self.keys = keys
        self.limiter = limiter
        self.passwords = passwords
        self.codes = codes
        self.mailer = mailer
        self.trusted_proxy_hops = trusted_proxy_hops
        self.client_ip_header = client_ip_header
        self.store = store
        self.revocations: SessionRevocations | None = None  # set by the host

    # ------------------------------------------------------------------ helpers
    async def announce_revoked(self, user_id: uuid.UUID, session_ids: Sequence[uuid.UUID]) -> None:
        """After the commit of whatever revoked these sessions. A failure never fails the
        request: the gateway's own access check closes the sockets within 30 seconds."""
        if self.revocations is None or not session_ids:
            return
        try:
            await self.revocations.sessions_revoked(user_id, session_ids)
        except Exception as exc:
            logger.warning("session revocation not published (%s)", type(exc).__name__)

    def _me_payload(self, row: Any) -> dict[str, Any]:
        key = row["avatar_key"]
        url = self.store.presigned_get_url(key, AVATAR_URL_TTL_SECONDS) if key else None
        return _me(row, url)

    def _user(self, user_id: uuid.UUID):  # noqa: ANN202 - context manager
        return user_session(user_id, sessionmaker=self.sm)

    async def _lookup(self, function: str, phone: str) -> Any:
        # `function` is one of two constants below, never user input.
        query = {
            "auth_login_lookup": text("SELECT user_id, password_hash FROM auth_login_lookup(:p)"),
            "auth_recovery_lookup": text("SELECT user_id, email FROM auth_recovery_lookup(:p)"),
        }[function]
        async with self.sm() as s, s.begin():
            return (await s.execute(query, {"p": phone})).mappings().first()

    async def _new_refresh(
        self, s: AsyncSession, user_id: uuid.UUID, session_id: uuid.UUID
    ) -> tuple[str, uuid.UUID]:
        token, digest_ = tokens.new_refresh_token()
        token_id = (
            await s.execute(
                text(
                    "INSERT INTO refresh_tokens (session_id, user_id, token_hash, expires_at) "
                    "VALUES (:sid, :uid, :h, now() + CAST(:ttl AS double precision) "
                    "* interval '1 second') RETURNING id"
                ),
                {"sid": session_id, "uid": user_id, "h": digest_, "ttl": tokens.REFRESH_TTL},
            )
        ).scalar_one()
        return token, token_id

    async def _open_session(
        self,
        s: AsyncSession,
        user_id: uuid.UUID,
        device: DeviceIn,
        revoked: list[uuid.UUID] | None = None,
    ) -> dict[str, Any]:
        """Replace the device's session, create a new one and its first refresh token.

        The user row is locked first, so concurrent logins of one user queue up instead of
        racing on the unique index ``sessions_active_device``. A deletion that committed after
        the caller checked the credentials is seen here, and the transaction rolls back.
        The ids of the replaced sessions are appended to ``revoked``, for the caller to announce
        after the commit.
        """
        live = await s.execute(
            # NO KEY UPDATE: a concurrent refresh holds its session lock and needs KEY SHARE
            # on this row (foreign key of the new token); FOR UPDATE could deadlock with it.
            text("SELECT id FROM users WHERE id = :uid AND deleted_at IS NULL FOR NO KEY UPDATE"),
            {"uid": user_id},
        )
        if live.first() is None:
            raise invalid_credentials()
        replaced = await s.execute(
            text(
                "UPDATE sessions SET revoked_at = now(), revoke_reason = 'replaced' "
                "WHERE user_id = :uid AND device_id = :did AND revoked_at IS NULL RETURNING id"
            ),
            {"uid": user_id, "did": device.device_id},
        )
        if revoked is not None:
            revoked.extend(replaced.scalars().all())
        session_id = (
            await s.execute(
                text(
                    "INSERT INTO sessions (user_id, device_id, device_name, platform) "
                    "VALUES (:uid, :did, :name, :platform) RETURNING id"
                ),
                {
                    "uid": user_id,
                    "did": device.device_id,
                    "name": device.name,
                    "platform": device.platform,
                },
            )
        ).scalar_one()
        refresh, _ = await self._new_refresh(s, user_id, session_id)
        return _pair(self.keys.issue(user_id, session_id), refresh)

    async def _revoke(self, s: AsyncSession, session_id: uuid.UUID, reason: str) -> list[uuid.UUID]:
        """Returns the ids it revoked, for the caller to announce after the commit."""
        done = await s.execute(
            text(
                "UPDATE sessions SET revoked_at = now(), revoke_reason = :r "
                "WHERE id = :sid AND revoked_at IS NULL RETURNING id"
            ),
            {"sid": session_id, "r": reason},
        )
        return list(done.scalars().all())

    async def _revoke_others(
        self, s: AsyncSession, user_id: uuid.UUID, keep: uuid.UUID | None, reason: str
    ) -> list[uuid.UUID]:
        """Returns the ids it revoked, for the caller to announce after the commit."""
        done = await s.execute(
            text(
                "UPDATE sessions SET revoked_at = now(), revoke_reason = :r "
                "WHERE user_id = :uid AND revoked_at IS NULL "
                "AND (CAST(:keep AS uuid) IS NULL OR id <> CAST(:keep AS uuid)) RETURNING id"
            ),
            {"uid": user_id, "keep": keep, "r": reason},
        )
        return list(done.scalars().all())

    # ------------------------------------------------------------------ sign-up
    async def signup(self, ip: str, body: SignupIn) -> dict[str, Any]:
        await self.limiter.hit("signup:ip", ip, *SIGNUP_PER_IP)
        phone = normalise_phone(body.phone)
        if phone is None:
            raise ApiError(400, "invalid_phone")
        if password_is_weak(body.password, phone):
            raise ApiError(400, "weak_password")
        name = clean_display_name(body.display_name)
        password_hash = await self.passwords.hash(body.password)
        async with self.sm() as s, s.begin():
            user_id = (
                await s.execute(
                    text("SELECT auth_signup(:phone, :ph, :name)"),
                    {"phone": phone, "ph": password_hash, "name": name},
                )
            ).scalar_one()
        if user_id is None:
            raise ApiError(409, "phone_unavailable")
        async with self._user(user_id) as s:
            pair = await self._open_session(s, user_id, body.device)
            me = (await s.execute(_SELECT_ME, {"id": user_id})).mappings().one()
        return {"tokens": pair, "user": self._me_payload(me)}

    # ------------------------------------------------------------------ login
    async def login(self, ip: str, body: LoginIn) -> dict[str, Any]:
        await self.limiter.hit("login:ip", ip, *LOGIN_PER_IP)
        phone = normalise_phone(body.phone)
        # An unparseable number is still counted and locked (by its raw text) so the lockout
        # cannot be used to tell valid numbers from invalid ones.
        ident = digest(phone if phone else "raw:" + body.phone.strip())
        # Atomic: refuses while locked, else counts this attempt *before* the check.
        await self.limiter.begin_attempt("num", ident)
        row = await self._lookup("auth_login_lookup", phone) if phone else None
        stored = row["password_hash"] if row else self.passwords.dummy_hash
        ok = await self.passwords.verify(stored, body.password)
        if row is None or not ok:
            raise invalid_credentials()
        await self.limiter.reset("num", ident)
        user_id = row["user_id"]
        new_hash = (
            await self.passwords.hash(body.password)
            if self.passwords.needs_rehash(stored)
            else None
        )
        replaced: list[uuid.UUID] = []
        async with self._user(user_id) as s:
            if new_hash:
                await s.execute(
                    text("UPDATE users SET password_hash = :h, updated_at = now() WHERE id = :id"),
                    {"h": new_hash, "id": user_id},
                )
            pair = await self._open_session(s, user_id, body.device, replaced)
            me = (await s.execute(_SELECT_ME, {"id": user_id})).mappings().one()
        await self.announce_revoked(user_id, replaced)
        return {"tokens": pair, "user": self._me_payload(me)}

    # ------------------------------------------------------------------ refresh
    async def refresh(self, ip: str, body: RefreshIn) -> dict[str, Any]:
        await self.limiter.hit("refresh:ip", ip, *REFRESH_PER_IP)
        async with self.sm() as s, s.begin():
            row = (
                (
                    await s.execute(
                        text("SELECT * FROM auth_refresh_lookup(:h)"),
                        {"h": tokens.hash_refresh_token(body.refresh_token)},
                    )
                )
                .mappings()
                .first()
            )
        if row is None or row["session_revoked_at"] is not None or row["user_deleted_at"]:
            raise invalid_token()
        pair, revoked = await self._rotate(row, body.device_id)
        if revoked:
            # Committed above; answered below so the revocation is not rolled back.
            logger.warning("refresh reuse or device mismatch: session %s revoked", revoked)
            await self.announce_revoked(row["user_id"], [revoked])
        if pair is None:
            raise invalid_token()
        return {"tokens": pair}

    async def _rotate(self, row: Any, device_id: uuid.UUID) -> tuple[dict[str, Any] | None, Any]:
        user_id, session_id, token_id = row["user_id"], row["session_id"], row["token_id"]
        async with self._user(user_id) as s:
            # Serialise refreshes of one session (token family).
            locked = (
                await s.execute(
                    text("SELECT revoked_at FROM sessions WHERE id = :sid FOR UPDATE"),
                    {"sid": session_id},
                )
            ).first()
            if locked is None or locked[0] is not None:
                return None, None
            if row["device_id"] != device_id:
                await self._revoke(s, session_id, "device_mismatch")
                return None, session_id
            tok = (
                (
                    await s.execute(
                        text(
                            "SELECT used_at, replaced_by, expires_at <= now() AS expired, "
                            "coalesce(used_at > now() - interval '30 seconds', false) AS in_grace "
                            "FROM refresh_tokens WHERE id = :id"
                        ),
                        {"id": token_id},
                    )
                )
                .mappings()
                .one()
            )
            if tok["expired"]:
                return None, None
            if tok["used_at"] is None:
                refresh, new_id = await self._new_refresh(s, user_id, session_id)
                await s.execute(
                    text(
                        "UPDATE refresh_tokens SET used_at = now(), replaced_by = :n WHERE id = :o"
                    ),
                    {"n": new_id, "o": token_id},
                )
            else:
                # Used already. Same device within 30 s of the first use, and the token it was
                # replaced by was never used: the response was lost. Rotate again and
                # invalidate the in-between token (used, replaced by nothing, so it never
                # qualifies for a grace retry itself).
                between = tok["replaced_by"]
                unused = False
                if tok["in_grace"] and between is not None:
                    unused = (
                        await s.execute(
                            text("SELECT used_at IS NULL FROM refresh_tokens WHERE id = :id"),
                            {"id": between},
                        )
                    ).scalar_one_or_none()
                if not unused:
                    await self._revoke(s, session_id, "refresh_reuse")
                    return None, session_id
                refresh, new_id = await self._new_refresh(s, user_id, session_id)
                await s.execute(
                    text(
                        "UPDATE refresh_tokens SET used_at = now(), replaced_by = NULL "
                        "WHERE id = :id"
                    ),
                    {"id": between},
                )
                await s.execute(
                    text("UPDATE refresh_tokens SET replaced_by = :n WHERE id = :o"),
                    {"n": new_id, "o": token_id},
                )
            await s.execute(
                text("UPDATE sessions SET last_seen_at = now() WHERE id = :sid"),
                {"sid": session_id},
            )
            return _pair(self.keys.issue(user_id, session_id), refresh), None

    # ------------------------------------------------------------------ recover
    async def recover_request(
        self, ip: str, body: RecoverRequestIn, background: BackgroundTasks
    ) -> None:
        """Always succeeds for a valid-format number; whether a mail goes out is not revealed.

        Code creation and sending happen in a background task after the response."""
        await self.limiter.hit("recover-req:ip", ip, *RECOVER_REQUEST_PER_IP)
        phone = normalise_phone(body.phone)
        if phone is None:
            raise ApiError(400, "invalid_phone")
        await self.limiter.hit("recover-req:num", digest(phone), *RECOVER_REQUEST_PER_NUMBER)
        row = await self._lookup("auth_recovery_lookup", phone)
        if row is not None:
            background.add_task(
                self._send_code, PURPOSE_RESET_PASSWORD, row["user_id"], row["email"]
            )

    async def _send_code(self, purpose: str, user_id: uuid.UUID, email: str) -> None:
        """Background: create a code and mail it. Failures are logged without address or code."""
        try:
            code = await self.codes.issue(purpose, user_id)
        except ApiError:
            logger.warning("code creation failed: store unavailable")
            return
        template = (
            templates.reset_code
            if purpose == PURPOSE_RESET_PASSWORD
            else templates.verify_email_code
        )
        await send_quietly(self.mailer, email, *template(code))

    async def recover(
        self, ip: str, body: RecoverIn, background: BackgroundTasks
    ) -> dict[str, Any]:
        # Counted first, so a blocked client cannot add to any number's lockout.
        await self.limiter.hit("recover:ip", ip, *RECOVER_PER_IP)
        phone = normalise_phone(body.phone)
        if phone is None:
            raise ApiError(400, "invalid_phone")
        if password_is_weak(body.new_password, phone):
            raise ApiError(400, "weak_password")
        ident = digest(phone)
        # The reset code is guessable (6 digits), so attempts share the login lockout of the
        # number; counted before the code is checked.
        await self.limiter.begin_attempt("num", ident)
        row = await self._lookup("auth_recovery_lookup", phone)
        user_id = row["user_id"] if row else NIL_USER  # unknown number: same Redis work
        ok = await self.codes.check(PURPOSE_RESET_PASSWORD, user_id, body.code)
        if row is None or not ok:
            raise invalid_credentials()
        await self.limiter.reset("num", ident)
        password_hash = await self.passwords.hash(body.new_password)
        revoked: list[uuid.UUID] = []
        async with self._user(user_id) as s:
            await s.execute(
                text(
                    "UPDATE users SET password_hash = :ph, password_changed_at = now(), "
                    "updated_at = now() WHERE id = :id"
                ),
                {"ph": password_hash, "id": user_id},
            )
            # Under the user row lock: a Redis failure rolls the change back.
            await self.codes.revoke(PURPOSE_RESET_PASSWORD, user_id)
            revoked += await self._revoke_others(s, user_id, None, "recovered")
            pair = await self._open_session(s, user_id, body.device, revoked)
            me = (await s.execute(_SELECT_ME, {"id": user_id})).mappings().one()
        await self.announce_revoked(user_id, revoked)
        background.add_task(
            send_quietly, self.mailer, row["email"], *templates.password_reset_notice()
        )
        return {"tokens": pair, "user": self._me_payload(me)}

    # ------------------------------------------------------------------ authenticated
    async def authenticate(self, token: str) -> AuthContext:
        claims = self.keys.verify(token)
        async with self._user(claims.user_id) as s:
            row = (
                await s.execute(
                    text(
                        "SELECT s.last_seen_at < now() - CAST(:res AS double precision) "
                        "* interval '1 second' AS stale "
                        "FROM sessions s JOIN users u ON u.id = s.user_id "
                        "WHERE s.id = :sid AND s.revoked_at IS NULL AND u.deleted_at IS NULL"
                    ),
                    {"sid": claims.session_id, "res": LAST_SEEN_RESOLUTION_SECONDS},
                )
            ).first()
            if row is None:
                raise unauthenticated()
            if row[0]:
                await s.execute(
                    text("UPDATE sessions SET last_seen_at = now() WHERE id = :sid"),
                    {"sid": claims.session_id},
                )
        return AuthContext(claims.user_id, claims.session_id)

    async def logout(self, ctx: AuthContext) -> None:
        async with self._user(ctx.user_id) as s:
            revoked = await self._revoke(s, ctx.session_id, "logout")
        await self.announce_revoked(ctx.user_id, revoked)

    async def me(self, ctx: AuthContext) -> dict[str, Any]:
        async with self._user(ctx.user_id) as s:
            row = (await s.execute(_SELECT_ME, {"id": ctx.user_id})).mappings().first()
        if row is None:
            raise unauthenticated()
        return self._me_payload(row)

    async def _confirm_password(self, ctx: AuthContext, password: str) -> str:
        """Check the signed-in user's password under the shared per-user lockout.

        Returns the user's phone (for the password policy)."""
        ident = str(ctx.user_id)
        await self.limiter.begin_attempt("usr", ident)  # atomic, counted before the check
        async with self._user(ctx.user_id) as s:
            row = (
                (
                    await s.execute(
                        text(
                            "SELECT password_hash, phone_e164 FROM users "
                            "WHERE id = :id AND deleted_at IS NULL"
                        ),
                        {"id": ctx.user_id},
                    )
                )
                .mappings()
                .first()
            )
        if row is None:
            raise unauthenticated()
        if not await self.passwords.verify(row["password_hash"], password):
            raise ApiError(403, "wrong_password")
        await self.limiter.reset("usr", ident)
        return row["phone_e164"]

    async def change_password(self, ctx: AuthContext, body: PasswordChangeIn) -> None:
        phone = await self._confirm_password(ctx, body.current_password)
        if password_is_weak(body.new_password, phone):
            raise ApiError(400, "weak_password")
        new_hash = await self.passwords.hash(body.new_password)
        async with self._user(ctx.user_id) as s:
            changed = await s.execute(
                text(
                    "UPDATE users SET password_hash = :h, password_changed_at = now(), "
                    "updated_at = now() WHERE id = :id AND deleted_at IS NULL RETURNING id"
                ),
                {"h": new_hash, "id": ctx.user_id},
            )
            if changed.first() is None:
                raise unauthenticated()
            await self.codes.revoke(PURPOSE_RESET_PASSWORD, ctx.user_id)
            revoked = await self._revoke_others(s, ctx.user_id, ctx.session_id, "password_changed")
        await self.announce_revoked(ctx.user_id, revoked)

    async def set_email(
        self, ctx: AuthContext, body: EmailSetIn, background: BackgroundTasks
    ) -> dict[str, Any]:
        """Store ``pending_email`` and mail it a verification code."""
        email = clean_email(body.email)
        # Always needs the password, also for the first address: whoever sets it can reset the
        # password, so an access token alone must not be enough (shared per-user lockout).
        if body.current_password is None:
            raise ApiError(403, "wrong_password")
        await self._confirm_password(ctx, body.current_password)
        await self.limiter.hit("email-set:usr", str(ctx.user_id), *EMAIL_SET_PER_USER)
        async with self._user(ctx.user_id) as s:
            # The UPDATE locks the user row until commit and the code is issued under that lock,
            # so concurrent requests cannot leave one address pending with the code that was
            # mailed to another. A Redis failure rolls the pending address back.
            changed = await s.execute(
                text(
                    "UPDATE users SET pending_email = :e, updated_at = now() "
                    "WHERE id = :id AND deleted_at IS NULL RETURNING id"
                ),
                {"e": email, "id": ctx.user_id},
            )
            if changed.first() is None:
                raise unauthenticated()
            code = await self.codes.issue(PURPOSE_VERIFY_EMAIL, ctx.user_id)
            me = (await s.execute(_SELECT_ME, {"id": ctx.user_id})).mappings().one()
        background.add_task(send_quietly, self.mailer, email, *templates.verify_email_code(code))
        return self._me_payload(me)

    async def verify_email(
        self, ctx: AuthContext, body: EmailCodeIn, background: BackgroundTasks
    ) -> dict[str, Any]:
        await self.limiter.hit("email-verify:usr", str(ctx.user_id), *EMAIL_VERIFY_PER_USER)
        async with self._user(ctx.user_id) as s:
            pending = (
                await s.execute(
                    text("SELECT pending_email FROM users WHERE id = :id AND deleted_at IS NULL"),
                    {"id": ctx.user_id},
                )
            ).scalar_one_or_none()
        if pending is None:
            raise ApiError(400, "invalid_code")
        if not await self.codes.check(PURPOSE_VERIFY_EMAIL, ctx.user_id, body.code):
            raise ApiError(400, "invalid_code")
        async with self._user(ctx.user_id) as s:
            row = (
                (
                    await s.execute(
                        text(
                            "SELECT email, pending_email FROM users "
                            "WHERE id = :id AND deleted_at IS NULL FOR UPDATE"
                        ),
                        {"id": ctx.user_id},
                    )
                )
                .mappings()
                .first()
            )
            if row is None:
                raise unauthenticated()
            if row["pending_email"] != pending:  # changed while we were checking the code
                raise ApiError(400, "invalid_code")
            await s.execute(
                text(
                    "UPDATE users SET email = pending_email, email_verified_at = now(), "
                    "pending_email = NULL, updated_at = now() "
                    "WHERE id = :id AND deleted_at IS NULL"
                ),
                {"id": ctx.user_id},
            )
            # A reset code mailed to the earlier address must not outlive it.
            await self.codes.revoke(PURPOSE_RESET_PASSWORD, ctx.user_id)
            me = (await s.execute(_SELECT_ME, {"id": ctx.user_id})).mappings().one()
        old = row["email"]
        if old is not None and old != pending:
            background.add_task(send_quietly, self.mailer, old, *templates.email_changed_notice())
        return self._me_payload(me)

    async def list_sessions(self, ctx: AuthContext) -> list[dict[str, Any]]:
        async with self._user(ctx.user_id) as s:
            rows = (
                (
                    await s.execute(
                        text(
                            "SELECT id, device_name, platform, created_at, last_seen_at "
                            "FROM sessions WHERE user_id = :uid AND revoked_at IS NULL "
                            "ORDER BY last_seen_at DESC, created_at DESC"
                        ),
                        {"uid": ctx.user_id},
                    )
                )
                .mappings()
                .all()
            )
        return [dict(r) | {"current": r["id"] == ctx.session_id} for r in rows]

    async def revoke_session(self, ctx: AuthContext, session_id: uuid.UUID) -> None:
        async with self._user(ctx.user_id) as s:
            # RLS already hides other users' sessions; the user_id filter is belt and braces.
            done = (
                await s.execute(
                    text(
                        "UPDATE sessions SET revoked_at = now(), revoke_reason = 'revoked' "
                        "WHERE id = :sid AND user_id = :uid AND revoked_at IS NULL RETURNING id"
                    ),
                    {"sid": session_id, "uid": ctx.user_id},
                )
            ).first()
        if done is None:
            raise ApiError(404, "not_found")
        await self.announce_revoked(ctx.user_id, [done[0]])

    async def revoke_other_sessions(self, ctx: AuthContext) -> None:
        async with self._user(ctx.user_id) as s:
            revoked = await self._revoke_others(s, ctx.user_id, ctx.session_id, "revoked")
        await self.announce_revoked(ctx.user_id, revoked)
