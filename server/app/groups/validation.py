"""Group name rules: the display-name rules with their own error code."""

from app.auth.service import clean_display_name
from app.errors import ApiError


def clean_group_name(raw: str) -> str:
    try:
        return clean_display_name(raw)
    except ApiError:
        raise ApiError(400, "invalid_group_name") from None
