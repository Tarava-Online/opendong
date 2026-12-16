"""API error type and handlers: bodies are ``{"error": "<code>"}`` as the contract says."""

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import DBAPIError

from app.chat.errors import ChatError


class ApiError(Exception):
    def __init__(self, status: int, code: str, headers: dict[str, str] | None = None) -> None:
        super().__init__(code)
        self.status = status
        self.code = code
        self.headers = headers or {}


def unauthenticated() -> ApiError:
    return ApiError(401, "unauthenticated", {"WWW-Authenticate": "Bearer"})


def unavailable() -> ApiError:
    return ApiError(503, "unavailable")


def rate_limited(retry_after: int) -> ApiError:
    return ApiError(429, "rate_limited", {"Retry-After": str(max(1, int(retry_after)))})


# Check violations that the database raises by name (ADR-0006, "Error codes"). The service
# pre-checks most of these rules; a race or a path without a pre-check answers the same.
CHECK_VIOLATIONS: dict[str, tuple[int, str]] = {
    "opendong_organizer": (400, "invalid_organizer"),
    "opendong_finalize_date": (409, "event_not_started"),
    "opendong_finalize_attendees": (409, "no_attendees"),
    "opendong_finalize_bearer": (409, "invalid_bearer"),
    "opendong_finalize_sponsor": (409, "invalid_sponsor"),
    # 0008_expenses
    "opendong_expense_not_editable": (409, "not_editable"),
    "opendong_expense_payer": (400, "invalid_payer"),
    "opendong_expense_sum": (400, "payer_sum_mismatch"),
    "opendong_expense_limit": (409, "limit_reached"),
    "opendong_expense_revisions": (409, "limit_reached"),
    "opendong_attendee_is_payer": (409, "attendee_is_payer"),
    "opendong_member_is_payer": (409, "member_is_payer"),
    "opendong_event_has_expenses": (409, "event_has_expenses"),
    # 0010_ledger. The refusals of a posting (opendong_post_*) and of the journal itself
    # (opendong_ledger_unbalanced and the like, opendong_event_unposted) have no API error:
    # only a defect of the server could cause one.
    "opendong_ledger_not_found": (404, "not_found"),
    "opendong_ledger_not_manager": (403, "not_admin"),
    "opendong_reopen_not_finalized": (409, "not_finalized"),
    "opendong_reopen_member_left": (409, "member_left"),
    "opendong_reopen_due_received": (409, "guest_due_received"),
    "opendong_reopen_limit": (409, "limit_reached"),
    "opendong_due_not_creditor": (403, "not_creditor"),
    # 0012_debts_payments. No API error: opendong_debt_final.
    "opendong_debt_party": (400, "invalid_party"),
    "opendong_debt_id_conflict": (409, "id_conflict"),
    "opendong_debt_not_debtor": (403, "not_debtor"),
    "opendong_debt_not_creditor": (403, "not_creditor"),
    "opendong_debt_not_pending": (409, "not_pending"),
    # 0011_fund. No API error: opendong_transfer_final and opendong_release_without_deletion.
    "opendong_transfer_party": (400, "invalid_party"),
    "opendong_transfer_id_conflict": (409, "id_conflict"),
    "opendong_transfer_not_custodian": (403, "not_custodian"),
    "opendong_transfer_not_confirmer": (403, "not_confirmer"),
    "opendong_transfer_not_creator": (403, "not_creator"),
    "opendong_transfer_not_pending": (409, "not_pending"),
    # 0015_transfer_receipts.
    "opendong_transfer_receipt_party": (403, "not_transfer_side"),
    "opendong_transfer_receipt_closed": (409, "not_editable"),
    "opendong_transfer_receipt_limit": (409, "limit_reached"),
    "opendong_transfer_receipt_uploader": (403, "not_receipt_uploader"),
    "opendong_no_custodian": (409, "no_custodian"),
    "opendong_fund_insufficient": (409, "fund_insufficient"),
    "opendong_pending_limit": (409, "limit_reached"),
    "opendong_offer_not_admin": (403, "not_admin"),
    "opendong_offer_no_cash": (409, "invalid_transition"),
    "opendong_offer_pending": (409, "pending_fund_transfers"),
    "opendong_offer_not_offered": (403, "not_offered"),
    "opendong_custodian_has_cash": (409, "custodian_has_cash"),
    "opendong_custodian_pending": (409, "pending_fund_transfers"),
    # 0014_people_hardening has no API error: opendong_left_is_final.
    # 0027_bearer_consent.
    "opendong_bearer_consent": (403, "bearer_not_allowed"),
    "opendong_guardian_consent": (403, "guardian_not_allowed"),
    "opendong_override_bearer": (403, "bearer_not_allowed"),
    # 0013_settlement_access. Leaving and removal; an admin learns only that something is open.
    "opendong_member_open_state": (409, "open_balance"),
    # 0018_chat (ADR-0010). The messages carry no content.
    "opendong_chat_not_found": (404, "not_found"),
    "opendong_chat_read_only": (403, "chat_read_only"),
    "opendong_chat_not_editor": (403, "not_message_editor"),
    "opendong_chat_not_moderator": (403, "not_admin"),
    "opendong_chat_sender_deleted": (409, "sender_deleted"),
    "opendong_chat_message_deleted": (409, "message_deleted"),
    "opendong_chat_edit_window": (409, "edit_window_closed"),
    "opendong_chat_client_msg_id": (409, "client_msg_id_conflict"),
    "opendong_chat_already_pinned": (409, "already_pinned"),
    "opendong_chat_reaction_limit": (409, "limit_reached"),
    "opendong_chat_mention": (400, "invalid_mention"),
    # 0023_event_files.
    "opendong_file_not_found": (404, "not_found"),
    "opendong_file_not_attendee": (403, "not_attendee"),
    "opendong_file_not_editor": (403, "not_file_editor"),
    "opendong_file_not_editable": (409, "not_editable"),
    "opendong_file_media_not_paid": (403, "media_not_paid"),
    "opendong_file_limit": (409, "limit_reached"),
    "opendong_file_event_full": (409, "event_storage_full"),
    "opendong_file_group_full": (409, "group_storage_full"),
    "opendong_file_server_full": (409, "server_storage_full"),
    "opendong_file_upload_id": (409, "upload_id_conflict"),
    # 0024_gift_codes.
    "opendong_file_gift_photos_only": (409, "gift_photos_only"),
    "opendong_file_gift_full": (409, "gift_full"),
}
_CHECK_VIOLATION_SQLSTATE = "23514"


def named_check_violation(exc: DBAPIError) -> tuple[int, str] | None:
    """The API error of a known check violation. SQLAlchemy keeps the SQLSTATE on ``orig``,
    its asyncpg adapter keeps the driver's exception, which has the name, as the cause."""
    if getattr(exc.orig, "sqlstate", None) != _CHECK_VIOLATION_SQLSTATE:
        return None
    name = getattr(getattr(exc.orig, "__cause__", None), "constraint_name", None)
    return CHECK_VIOLATIONS.get(name)


def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(DBAPIError)
    async def _database_error(_: Request, exc: DBAPIError) -> JSONResponse:
        """Also for a violation that surfaces at ``COMMIT``. Everything else stays a 500."""
        known = named_check_violation(exc)
        if known is None:
            raise exc
        status, code = known
        return JSONResponse({"error": code}, status_code=status)

    @app.exception_handler(ApiError)
    async def _api_error(_: Request, exc: ApiError) -> JSONResponse:
        return JSONResponse({"error": exc.code}, status_code=exc.status, headers=exc.headers)

    @app.exception_handler(ChatError)
    async def _chat_error(_: Request, exc: ChatError) -> JSONResponse:
        # The chat module has its own error type (it imports nothing from app).
        return JSONResponse({"error": exc.code}, status_code=exc.status, headers=exc.headers)

    @app.exception_handler(RequestValidationError)
    async def _validation(_: Request, exc: RequestValidationError) -> JSONResponse:
        # FastAPI's default echoes the offending input, which here can be a password.
        detail = [
            {"loc": list(e.get("loc", ())), "msg": e.get("msg", ""), "type": e.get("type", "")}
            for e in exc.errors()
        ]
        return JSONResponse({"detail": detail}, status_code=422)
