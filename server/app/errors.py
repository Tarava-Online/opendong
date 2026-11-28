"""API error type and handlers: bodies are ``{"error": "<code>"}`` as the contract says."""

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import DBAPIError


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
}
_CHECK_VIOLATION_SQLSTATE = "23514"


def _named_check_violation(exc: DBAPIError) -> tuple[int, str] | None:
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
        known = _named_check_violation(exc)
        if known is None:
            raise exc
        status, code = known
        return JSONResponse({"error": code}, status_code=status)

    @app.exception_handler(ApiError)
    async def _api_error(_: Request, exc: ApiError) -> JSONResponse:
        return JSONResponse({"error": exc.code}, status_code=exc.status, headers=exc.headers)

    @app.exception_handler(RequestValidationError)
    async def _validation(_: Request, exc: RequestValidationError) -> JSONResponse:
        # FastAPI's default echoes the offending input, which here can be a password.
        detail = [
            {"loc": list(e.get("loc", ())), "msg": e.get("msg", ""), "type": e.get("type", "")}
            for e in exc.errors()
        ]
        return JSONResponse({"detail": detail}, status_code=422)
