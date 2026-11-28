"""Input checks shared by the pure ledger functions."""

import uuid


def require_int(value: object, name: str) -> int:
    """``bool`` is a subclass of ``int`` and is refused like any other type."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be an int")
    return value


def require_non_negative(value: object, name: str) -> int:
    number = require_int(value, name)
    if number < 0:
        raise ValueError(f"{name} must not be negative")
    return number


def require_uuid(value: object, name: str) -> uuid.UUID:
    if not isinstance(value, uuid.UUID):
        raise ValueError(f"{name} must be a UUID")
    return value
