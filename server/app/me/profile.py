"""Profile update, avatar, export and account deletion (ADR-0002).

All SQL is constant text with bound parameters and runs in ``user_session(user_id)`` under RLS.
Every write requires ``deleted_at IS NULL``, so a request that was authenticated just before a
deletion cannot put personal data back on the tombstone row. Nothing here logs names, numbers,
card, IBAN, email, object keys or image bytes.
"""

import asyncio
import logging
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import text

from app.auth.emailcode import PURPOSE_RESET_PASSWORD, PURPOSE_VERIFY_EMAIL
from app.auth.service import AuthContext, AuthService, clean_display_name
from app.errors import ApiError, unauthenticated, unavailable
from app.expenses.export import export_expenses
from app.groups.membership import export_groups, leave_all_groups
from app.me.balance import BalanceGuard
from app.me.images import UnsupportedImage, process_avatar
from app.me.schemas import AccountDeleteIn, MeUpdateIn
from app.me.validation import clean_iban, clean_payment_card
from app.storage import ObjectStore, ObjectStoreError
from app.storage.outbox import ObjectDeleteQueue, enqueue

logger = logging.getLogger("opendong.profile")

EXPORT_PER_USER = (5, 3600)
AVATAR_PER_USER = (10, 3600)
DECODE_WAIT_SECONDS = 5
# A PNG or WebP at the pixel limit needs a few hundred MiB while it is decoded and converted;
# this bounds how many are in memory at once.
MAX_PARALLEL_DECODES = 2

_LOCK_LIVE_USER = text(
    "SELECT avatar_key FROM users WHERE id = :id AND deleted_at IS NULL FOR NO KEY UPDATE"
)
_SET_AVATAR = text("UPDATE users SET avatar_key = :key, updated_at = now() WHERE id = :id")


class ProfileService:
    def __init__(
        self,
        auth: AuthService,
        store: ObjectStore,
        guard: BalanceGuard,
        deletes: ObjectDeleteQueue,
    ) -> None:
        self.auth = auth
        self.store = store
        self.deletes = deletes
        self.guard = guard
        self._decodes = asyncio.Semaphore(MAX_PARALLEL_DECODES)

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

    # ------------------------------------------------------------------ avatar
    async def check_upload_rate(self, ctx: AuthContext) -> None:
        await self.auth.limiter.hit("avatar:usr", str(ctx.user_id), *AVATAR_PER_USER)

    async def _discard(self, key: str) -> None:
        """Delete an already queued object right away. If that fails, the sweeper retries."""
        try:
            await self.deletes.delete_now(key)
        except Exception as exc:  # noqa: BLE001 - the request already succeeded
            logger.warning("could not clear a queued deletion (%s)", type(exc).__name__)

    async def _abandon_upload(self, key: str, *, certainly_unused: bool) -> None:
        """Queue the object of an upload that did not complete.

        It is deleted right away only when no row can point to it. After any other failure
        the commit may have happened although its answer was lost; the sweeper checks that.
        """
        try:
            await self.deletes.add(key)
        except Exception as exc:  # noqa: BLE001 - the original error must reach the caller
            logger.warning("could not queue an unused object (%s)", type(exc).__name__)
            certainly_unused = True  # nothing else will remove it: try now
        if certainly_unused:
            await self._discard(key)

    async def _decode(self, upload: bytes) -> bytes:
        try:
            async with asyncio.timeout(DECODE_WAIT_SECONDS):
                await self._decodes.acquire()
        except TimeoutError:
            raise unavailable() from None
        try:
            return await asyncio.to_thread(process_avatar, upload)
        except UnsupportedImage:
            raise ApiError(400, "unsupported_image") from None
        finally:
            self._decodes.release()

    async def put_avatar(self, ctx: AuthContext, upload: bytes) -> dict[str, Any]:
        jpeg = await self._decode(upload)
        key = f"avatars/{uuid.uuid4()}.jpg"
        try:
            await self.store.put(key, jpeg, "image/jpeg")
        except ObjectStoreError:
            # A timed-out request may still have stored the object.
            await self._abandon_upload(key, certainly_unused=False)
            raise unavailable() from None
        except BaseException:
            await self._abandon_upload(key, certainly_unused=False)
            raise
        try:
            old = await self._swap_avatar(ctx.user_id, key)
        except ApiError:  # raised inside the transaction, so it rolled back
            await self._abandon_upload(key, certainly_unused=True)
            raise
        except BaseException:
            await self._abandon_upload(key, certainly_unused=False)
            raise
        if old is not None:
            await self._discard(old)  # only after the commit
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
            if row[0] is not None:
                await enqueue(s, row[0])
        return row[0]

    async def delete_avatar(self, ctx: AuthContext) -> None:
        old = await self._swap_avatar(ctx.user_id, None)
        if old is not None:
            await self._discard(old)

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
            expenses = await export_expenses(s)
        return {
            "exported_at": datetime.now(UTC),
            "user": dict(user),
            "sessions": [dict(r) for r in sessions],
            "groups": groups,
            **expenses,
        }

    # ------------------------------------------------------------------ delete
    async def delete_account(self, ctx: AuthContext, body: AccountDeleteIn) -> None:
        await self.auth._confirm_password(ctx, body.password)
        async with self.auth._user(ctx.user_id) as s:
            row = (await s.execute(_LOCK_LIVE_USER, {"id": ctx.user_id})).first()
            if row is None:
                raise unauthenticated()
            if await self.guard.balance(s, ctx.user_id) != 0 and not body.confirm_balance:
                raise ApiError(409, "balance_not_zero")
            # Under the user row lock, in the same transaction (ADR-0004).
            await leave_all_groups(s, ctx.user_id)
            # The row stays (future ledgers refer to it); everything personal goes. The
            # number leaves the partial unique index, so it can sign up again.
            await s.execute(
                text(
                    "UPDATE users SET phone_e164 = NULL, password_hash = NULL, "
                    "display_name = NULL, email = NULL, email_verified_at = NULL, "
                    "pending_email = NULL, avatar_key = NULL, payment_card = NULL, "
                    "iban = NULL, deleted_at = now(), updated_at = now() WHERE id = :id"
                ),
                {"id": ctx.user_id},
            )
            await self.auth._revoke_others(s, ctx.user_id, None, "account_deleted")
            # A device name can hold a person's name. All sessions, also those revoked
            # earlier; the column is NOT NULL, so the tombstone value is empty.
            await s.execute(
                text("UPDATE sessions SET device_name = '' WHERE user_id = :id"),
                {"id": ctx.user_id},
            )
            if row[0] is not None:
                await enqueue(s, row[0])  # the photo: in the outbox when this commits
        # Committed. What follows is cleanup and must not turn the deletion into an error.
        try:
            for purpose in (PURPOSE_VERIFY_EMAIL, PURPOSE_RESET_PASSWORD):
                await self.auth.codes.revoke(purpose, ctx.user_id)
        except ApiError:
            # They expire within 10 minutes and no lookup returns a deleted account.
            logger.warning("could not revoke email codes after a deletion: store unavailable")
        if row[0] is not None:
            await self._discard(row[0])
