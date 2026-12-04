"""The error of the chat module. The host maps it to its own error body (``{"error": code}``)."""


class ChatError(Exception):
    """A refusal with an HTTP status and one of the codes of ADR-0010. Never carries content."""

    def __init__(self, status: int, code: str, headers: dict[str, str] | None = None) -> None:
        super().__init__(code)
        self.status = status
        self.code = code
        self.headers = headers or {}


def not_found() -> ChatError:
    """The one answer for an unknown group, kind, subject or message and for a non-reader."""
    return ChatError(404, "not_found")


def invalid_message() -> ChatError:
    return ChatError(400, "invalid_message")


def invalid_mention() -> ChatError:
    return ChatError(400, "invalid_mention")


def invalid_reaction() -> ChatError:
    return ChatError(400, "invalid_reaction")
