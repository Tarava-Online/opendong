"""In-memory ``ObjectStore`` for tests. It is never selected by configuration."""

from app.storage import ObjectStoreError


class MemoryObjectStore:
    def __init__(self) -> None:
        self.objects: dict[str, tuple[bytes, str]] = {}
        self.fail = False  # makes put and delete raise, to simulate an outage

    def _check(self) -> None:
        if self.fail:
            raise ObjectStoreError("store down")

    async def put(self, key: str, data: bytes, content_type: str) -> None:
        self._check()
        self.objects[key] = (data, content_type)

    async def delete(self, key: str) -> None:
        self._check()
        self.objects.pop(key, None)

    def presigned_get_url(self, key: str, expires_in: int) -> str:
        return f"https://objects.invalid/{key}?expires={expires_in}"
