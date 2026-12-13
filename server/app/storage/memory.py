"""In-memory ``ObjectStore`` for tests. It is never selected by configuration."""

from urllib.parse import urlencode

from app.storage import ObjectStoreError


class MemoryObjectStore:
    def __init__(self) -> None:
        self.objects: dict[str, tuple[bytes, str]] = {}
        self.dispositions: dict[str, str] = {}  # of the objects stored with one
        self.fail = False  # makes put and delete raise, to simulate an outage

    def _check(self) -> None:
        if self.fail:
            raise ObjectStoreError("store down")

    async def put(
        self, key: str, data: bytes, content_type: str, content_disposition: str | None = None
    ) -> None:
        self._check()
        self.objects[key] = (data, content_type)
        if content_disposition is not None:
            self.dispositions[key] = content_disposition

    async def delete(self, key: str) -> None:
        self._check()
        self.objects.pop(key, None)
        self.dispositions.pop(key, None)

    def presigned_get_url(
        self,
        key: str,
        expires_in: int,
        *,
        content_disposition: str | None = None,
        content_type: str | None = None,
    ) -> str:
        query = {"expires": str(expires_in)}
        if content_disposition is not None:
            query["response-content-disposition"] = content_disposition
        if content_type is not None:
            query["response-content-type"] = content_type
        return f"https://objects.invalid/{key}?{urlencode(query)}"
