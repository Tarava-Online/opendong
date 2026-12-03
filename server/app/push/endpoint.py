"""Which push endpoints the server may call (ADR-0008, "Allowed endpoints").

An endpoint is hostile input. It is accepted only when the whole raw string has the shape of an
ntfy UnifiedPush endpoint on an origin the operator listed. The same check runs again before
every send.
"""

import re

MAX_ENDPOINT = 512
_LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
# https, a lowercase host without a trailing dot, an optional port. No user info, path, query
# or fragment.
_ORIGIN = re.compile(rf"https://{_LABEL}(?:\.{_LABEL})*(?::([1-9][0-9]{{0,4}}))?")
_PATH = r"/[A-Za-z0-9_-]{1,128}(?:\?up=1)?"


class PushOrigins:
    """The allowed origins. None allowed means push is off."""

    def __init__(self, origins: tuple[str, ...] = ()) -> None:
        for origin in origins:
            match = _ORIGIN.fullmatch(origin)
            if match is None or (match.group(1) is not None and int(match.group(1)) > 65535):
                raise ValueError("not an https origin")  # never echo the value
        self.origins = tuple(dict.fromkeys(origins))
        self._patterns = tuple(re.compile(re.escape(o) + _PATH) for o in self.origins)

    @classmethod
    def parse(cls, raw: str | None) -> "PushOrigins":
        """A comma-separated list; empty items are ignored."""
        items = (item.strip() for item in (raw or "").split(","))
        return cls(tuple(item for item in items if item))

    @property
    def enabled(self) -> bool:
        return bool(self.origins)

    def allows(self, endpoint: str) -> bool:
        if len(endpoint) > MAX_ENDPOINT or not endpoint.isascii():
            return False
        # fullmatch: `$` would let a trailing newline through.
        return any(pattern.fullmatch(endpoint) for pattern in self._patterns)
