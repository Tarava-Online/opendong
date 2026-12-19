"""Profile update, avatar, export and account deletion (ADR-0002).

All SQL is constant text with bound parameters and runs in ``user_session(user_id)`` under RLS.
Every write requires ``deleted_at IS NULL``, so a request that was authenticated just before a
deletion cannot put personal data back on the tombstone row. Nothing here logs names, numbers,
card, IBAN, email, object keys or image bytes.
"""

import logging
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import text

from app.auth.emailcode import PURPOSE_RESET_PASSWORD, PURPOSE_VERIFY_EMAIL
from app.auth.service import AuthContext, AuthService, clean_display_name
from app.chat.export import export_chat_messages
from app.errors import ApiError, unauthenticated
from app.events.files import export_files
from app.expenses.export import export_expenses
from app.groups.membership import export_bearer_requests, export_groups, leave_all_groups
from app.ledger.export import export_ledger
from app.me.balance import BalanceGuard
from app.me.images import ImageDecoder, process_avatar
from app.me.schemas import AccountDeleteIn, MeUpdateIn
from app.me.validation import clean_iban, clean_payment_card
from app.push.notices import PushNotices
from app.storage import ObjectStore
from app.storage.outbox import ObjectDeleteQueue, enqueue, own_key
from app.storage.upload import stored_object

logger = logging.getLogger("opendong.profile")

EXPORT_PER_USER = (5, 3600)
AVATAR_PER_USER = (10, 3600)
ADULT_PER_USER = (20, 3600)
AVATAR_PREFIX = "avatars/"  # the form of the key is a CHECK of migration 0009

_LOCK_LIVE_USER = text(
    "SELECT avatar_key FROM users WHERE id = :id AND deleted_at IS NULL FOR NO KEY UPDATE"
)
_CONFIRM_ADULT = text(
    "UPDATE users SET adult_confirmed_at = COALESCE(adult_confirmed_at, now()) "
    "WHERE id = :id AND deleted_at IS NULL RETURNING id"
)
_WITHDRAW_ADULT = text(
    "UPDATE users SET adult_confirmed_at = NULL WHERE id = :id AND deleted_at IS NULL RETURNING id"
)
_SET_AVATAR = text("UPDATE users SET avatar_key = :key, updated_at = now() WHERE id = :id")


class ProfileService:
    def __init__(
        self,
        auth: AuthService,
        store: ObjectStore,
        guard: BalanceGuard,
        deletes: ObjectDeleteQueue,
        decoder: ImageDecoder,
        notices: PushNotices | None = None,
    ) -> None:
        self.auth = auth
        self.notices = notices or PushNotices()
        self.store = store
        self.deletes = deletes
        self.guard = guard
        self.decoder = decoder

    # ------------------------------------------------------------------ update
    async def update(self, ctx: AuthContext, body: MeUpdateIn) -> dict[str, Any]:
        sent = body.model_fields_set
        # Everything is validated before anything is written.
        name = card = iban = None
        if "display_name" in sent and body.display_name is not None:
            name = clean_display_name(body.display_name)
        if body.payment_card is not None:
            card = clean_payment_card(body.payment_card)
        if body.iban is not None:
            iban = clean_iban(body.iban)
        async with self.auth._user(ctx.user_id) as s:
            done = (
                await s.execute(
                    text(
                        "UPDATE users SET "
                        "display_name = CASE WHEN CAST(:set_name AS boolean) "
                        "THEN CAST(:name AS text) ELSE display_name END, "
                        "payment_card = CASE WHEN CAST(:set_card AS boolean) "
                        "THEN CAST(:card AS text) ELSE payment_card END, "
                        "iban = CASE WHEN CAST(:set_iban AS boolean) "
                        "THEN CAST(:iban AS text) ELSE iban END, "
                        "updated_at = now() "
                        "WHERE id = :id AND deleted_at IS NULL RETURNING id"
                    ),
                    {
                        "id": ctx.user_id,
                        "set_name": "display_name" in sent,
                        "name": name,
                        "set_card": "payment_card" in sent,
                        "card": card,
                        "set_iban": "iban" in sent,
                        "iban": iban,
                    },
                )
            ).first()
        if done is None:
            raise unauthenticated()
        return await self.auth.me(ctx)

    # ------------------------------------------------------------------ 18+ confirmation
    async def set_adult(self, ctx: AuthContext, confirmed: bool) -> dict[str, Any]:
        """Confirm (keeping the first time) or withdraw the user's own 18+ confirmation."""
        await self.auth.limiter.hit("adult:usr", str(ctx.user_id), *ADULT_PER_USER)
        async with self.auth._user(ctx.user_id) as s:
            done = (
                await s.execute(
                    _CONFIRM_ADULT if confirmed else _WITHDRAW_ADULT, {"id": ctx.user_id}
                )
            ).first()
        if done is None:
            raise unauthenticated()
        return await self.auth.me(ctx)

    # ------------------------------------------------------------------ avatar
    async def check_upload_rate(self, ctx: AuthContext) -> None:
        await self.auth.limiter.hit("avatar:usr", str(ctx.user_id), *AVATAR_PER_USER)

    async def put_avatar(self, ctx: AuthContext, upload: bytes) -> dict[str, Any]:
        jpeg = await self.decoder.run(process_avatar, upload)
        key = f"{AVATAR_PREFIX}{uuid.uuid4()}.jpg"
        async with stored_object(self.store, self.deletes, key, jpeg):
            old = await self._swap_avatar(ctx.user_id, key)
        if old is not None:
            await self.deletes.discard(old)  # only after the commit
        return await self.auth.me(ctx)

    async def _swap_avatar(self, user_id: uuid.UUID, key: str | None) -> str | None:
        """Point the live user at ``key``, under the row lock, and return the previous key.

        The previous key is queued for deletion in the same transaction.
        """
        async with self.auth._user(user_id) as s:
            row = (await s.execute(_LOCK_LIVE_USER, {"id": user_id})).first()
            if row is None:
                raise unauthenticated()
            await s.execute(_SET_AVATAR, {"id": user_id, "key": key})
            old = own_key(row[0], AVATAR_PREFIX)
            if old is not None:
                await enqueue(s, old)
        return old

    async def delete_avatar(self, ctx: AuthContext) -> None:
        old = await self._swap_avatar(ctx.user_id, None)
        if old is not None:
            await self.deletes.discard(old)

    # ------------------------------------------------------------------ export
    async def export(self, ctx: AuthContext) -> dict[str, Any]:
        await self.auth.limiter.hit("export:usr", str(ctx.user_id), *EXPORT_PER_USER)
        async with self.auth._user(ctx.user_id) as s:
            user = (
                (
                    await s.execute(
                        text(
                            "SELECT id, phone_e164 AS phone, display_name, email, "
                            "avatar_key IS NOT NULL AS has_avatar, payment_card, iban, "
                            "created_at, password_changed_at "
                            "FROM users WHERE id = :id AND deleted_at IS NULL"
                        ),
                        {"id": ctx.user_id},
                    )
                )
                .mappings()
                .first()
            )
            if user is None:
                raise unauthenticated()
            sessions = (
                (
                    await s.execute(
                        text(
                            "SELECT device_name, platform, created_at, last_seen_at, revoked_at "
                            "FROM sessions WHERE user_id = :id ORDER BY created_at, id"
                        ),
                        {"id": ctx.user_id},
                    )
                )
                .mappings()
                .all()
            )
            groups = await export_groups(s)
            bearer_requests = await export_bearer_requests(s)
            expenses = await export_expenses(s)
            ledger = await export_ledger(s)
            chat_messages = await export_chat_messages(s)
            files = await export_files(s)
        return {
            "exported_at": datetime.now(UTC),
            "user": dict(user),
            "sessions": [dict(r) for r in sessions],
            "groups": groups,
            "bearer_requests": bearer_requests,
            **expenses,
            **ledger,
            "chat_messages": chat_messages,
            **files,
        }

    # ------------------------------------------------------------------ delete
    async def delete_account(self, ctx: AuthContext, body: AccountDeleteIn) -> None:
        await self.auth._confirm_password(ctx, body.password)
        async with self.auth._user(ctx.user_id) as s:
            row = (await s.execute(_LOCK_LIVE_USER, {"id": ctx.user_id})).first()
            if row is None:
                raise unauthenticated()
            # Under the user row lock, in the same transaction (ADR-0004).
            is_open = await leave_all_groups(s, ctx.user_id, self.guard.is_open, self.notices)
            # Raised only now: the payer rules of ADR-0006, which refuse while leaving, come
            # first and cannot be confirmed away. The refusal rolls everything back.
            if is_open and not body.confirm_balance:
                raise ApiError(409, "balance_not_zero")
            # The row stays (future ledgers refer to it); everything personal goes. The
            # number leaves the partial unique index, so it can sign up again.
            await s.execute(
                text(
                    "UPDATE users SET phone_e164 = NULL, password_hash = NULL, "
                    "display_name = NULL, email = NULL, email_verified_at = NULL, "
                    "pending_email = NULL, avatar_key = NULL, payment_card = NULL, "
                    "iban = NULL, adult_confirmed_at = NULL, deleted_at = now(), "
                    "updated_at = now() WHERE id = :id"
                ),
                {"id": ctx.user_id},
            )
            revoked = await self.auth._revoke_others(s, ctx.user_id, None, "account_deleted")
            # A device name can hold a person's name. All sessions, also those revoked
            # earlier; the column is NOT NULL, so the tombstone value is empty.
            await s.execute(
                text("UPDATE sessions SET device_name = '' WHERE user_id = :id"),
                {"id": ctx.user_id},
            )
            photo = own_key(row[0], AVATAR_PREFIX)
            if photo is not None:
                await enqueue(s, photo)  # in the outbox when this commits
        # Committed. What follows is cleanup and must not turn the deletion into an error.
        # The chat gateway closes the sockets of the account's sessions; it sends no frame.
        await self.auth.announce_revoked(ctx.user_id, revoked)
        try:
            for purpose in (PURPOSE_VERIFY_EMAIL, PURPOSE_RESET_PASSWORD):
                await self.auth.codes.revoke(purpose, ctx.user_id)
        except ApiError:
            # They expire within 10 minutes and no lookup returns a deleted account.
            logger.warning("could not revoke email codes after a deletion: store unavailable")
        if photo is not None:
            await self.deletes.discard(photo)
