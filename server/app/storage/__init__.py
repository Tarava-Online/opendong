"""Object storage for user files: a tiny interface, an S3 backend and an in-memory fake."""

from typing import Protocol


class ObjectStoreError(Exception):
    """The store failed. Never carries a key, URL or credential."""


class ObjectStore(Protocol):
    async def put(
        self, key: str, data: bytes, content_type: str, content_disposition: str | None = None
    ) -> None:
        """Create or replace one object. A ``content_disposition`` is stored with it, answered
        on every download, and gets the longer write timeout. Raises ``ObjectStoreError``."""
        ...

    async def delete(self, key: str) -> None:
        """Remove one object; a missing object is not an error. Raises ``ObjectStoreError``."""
        ...

    def presigned_get_url(
        self,
        key: str,
        expires_in: int,
        *,
        content_disposition: str | None = None,
        content_type: str | None = None,
    ) -> str:
        """A URL that lets its holder read the object for ``expires_in`` seconds (no I/O). The
        two optional values are signed into the URL as the response headers, whatever the object
        has stored."""
        ...
