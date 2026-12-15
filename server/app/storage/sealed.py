"""Encryption of stored objects (ADR-0015): the format, the keys and the download tokens.

An encrypted object is::

    magic (5) | key id (8) | nonce (12) | wrapped data key (48) | chunk | chunk | ...

Every object has a random AES-256 data key of its own, wrapped with AES-256-GCM by a key derived
from the operator's media key. The object key (its name in the bucket) is authenticated with the
wrapped key, so an object moved to another name does not open. The content is cut into chunks of
``CHUNK`` bytes, each sealed with AES-256-GCM; the nonce holds the chunk's number and whether it is
the last one, so chunks cannot be reordered, dropped or cut off unnoticed. A nonce never repeats
under a data key, because a data key encrypts one object once.
"""

import base64
import binascii
import hashlib
import hmac
import json
import os
import time
from collections.abc import Callable
from dataclasses import dataclass, field

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.hashes import SHA256
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

# Starts with a zero byte and is not text, so none of the accepted file types begins with it.
MAGIC = b"\x00ODE\x01"
CHUNK = 256 * 1024
_ID, _NONCE, _KEY, _TAG = 8, 12, 32, 16
HEADER = len(MAGIC) + _ID + _NONCE + _KEY + _TAG


class SealError(Exception):
    """Not an encrypted object, an unknown key, or changed data. Never carries a key or name."""


class MediaKeyError(ValueError):
    """The media keys are malformed. Never carries the value."""


def _derive_bytes(key: bytes, purpose: bytes) -> bytes:
    derived = HKDF(algorithm=SHA256(), length=_KEY, salt=None, info=b"opendong media " + purpose)
    return derived.derive(key)


def _derive(key: bytes, purpose: bytes) -> AESGCM:
    return AESGCM(_derive_bytes(key, purpose))


@dataclass(frozen=True)
class _MediaKey:
    id: bytes
    wrap: AESGCM
    url: AESGCM
    version: bytes = field(repr=False)


@dataclass(frozen=True)
class MediaLink:
    """What a download token names."""

    key: str
    content_type: str
    content_disposition: str | None


class MediaKeys:
    """The operator's media keys: one per line, 64 hex digits. The first one encrypts; all of them
    decrypt, so that a key can be replaced."""

    def __init__(self, text: str) -> None:
        self._keys: list[_MediaKey] = []
        for line in text.split():
            try:
                key = binascii.unhexlify(line)
            except (binascii.Error, ValueError):
                raise MediaKeyError("a media key must be 64 hex digits") from None
            if len(key) != _KEY:
                raise MediaKeyError("a media key must be 64 hex digits")
            identity = hashlib.sha256(b"opendong media key id" + key).digest()[:_ID]
            self._keys.append(
                _MediaKey(
                    identity,
                    _derive(key, b"wrap"),
                    _derive(key, b"url"),
                    _derive_bytes(key, b"version"),
                )
            )
        if not self._keys:
            raise MediaKeyError("no media key")

    # ------------------------------------------------------------------ objects
    def seal(self, name: str, data: bytes) -> bytes:
        current = self._keys[0]
        data_key, nonce = os.urandom(_KEY), os.urandom(_NONCE)
        wrapped = current.wrap.encrypt(nonce, data_key, MAGIC + name.encode())
        cipher = AESGCM(data_key)
        parts = [MAGIC, current.id, nonce, wrapped]
        count = max(1, -(-len(data) // CHUNK))
        view = memoryview(data)
        for i in range(count):
            chunk = view[i * CHUNK : (i + 1) * CHUNK]
            parts.append(cipher.encrypt(_chunk_nonce(i, i == count - 1), chunk, None))
        return b"".join(parts)

    def data_key(self, name: str, header: bytes) -> bytes:
        if len(header) != HEADER or not header.startswith(MAGIC):
            raise SealError("not an encrypted object")
        rest = header[len(MAGIC) :]
        identity, nonce, wrapped = rest[:_ID], rest[_ID : _ID + _NONCE], rest[_ID + _NONCE :]
        for key in self._keys:
            if key.id == identity:
                try:
                    return key.wrap.decrypt(nonce, wrapped, MAGIC + name.encode())
                except InvalidTag:
                    raise SealError("the object was changed") from None
        raise SealError("unknown media key")

    def unseal(self, name: str, sealed: bytes) -> bytes:
        view = memoryview(sealed)
        position = 0

        def read(size: int) -> bytes:
            nonlocal position
            part = bytes(view[position : position + size])
            position += len(part)
            return part

        reader = SealedReader(self, name, read, len(sealed))
        return b"".join(iter(reader.next_chunk, None))

    def is_current(self, sealed: bytes) -> bool:
        return sealed[len(MAGIC) :].startswith(self._keys[0].id)

    # ------------------------------------------------------------------ download tokens
    def token(self, link: MediaLink, expires_in: int) -> str:
        """An opaque, expiring name of one object for a URL. Its content is encrypted, so that the
        URL shows neither the object key nor the file name."""
        payload = [
            int(time.time()) + expires_in,
            link.key,
            link.content_type,
            link.content_disposition,
        ]
        nonce = os.urandom(_NONCE)
        sealed = self._keys[0].url.encrypt(nonce, json.dumps(payload).encode(), None)
        return base64.urlsafe_b64encode(nonce + sealed).rstrip(b"=").decode()

    def version(self, name: str) -> str:
        """The same short text for every URL of one object, so that a phone can keep what it has
        loaded. It opens nothing and does not tell the object key."""
        return hmac.new(self._keys[0].version, name.encode(), hashlib.sha256).hexdigest()[:32]

    def read_token(self, token: str) -> MediaLink | None:
        """None for a token that is malformed, changed, expired or of another server."""
        try:
            raw = base64.b64decode(token + "=" * (-len(token) % 4), altchars=b"-_", validate=True)
        except (binascii.Error, ValueError):
            return None
        if len(raw) < _NONCE + _TAG:
            return None
        for key in self._keys:
            try:
                payload = key.url.decrypt(raw[:_NONCE], raw[_NONCE:], None)
            except InvalidTag:
                continue
            expires, name, content_type, disposition = json.loads(payload)
            return MediaLink(name, content_type, disposition) if time.time() < expires else None
        return None


def _chunk_nonce(number: int, last: bool) -> bytes:
    return number.to_bytes(_NONCE - 1, "big") + bytes([last])


class SealedReader:
    """Opens an encrypted object chunk by chunk. ``read(n)`` gives at most ``n`` bytes and ``b""``
    at the end; ``size`` is the size of the whole encrypted object."""

    def __init__(self, keys: MediaKeys, name: str, read: Callable[[int], bytes], size: int) -> None:
        self._read = read
        self._cipher = AESGCM(keys.data_key(name, self._exactly(HEADER)))
        self._left = size - HEADER
        self._count = max(1, -(-self._left // (CHUNK + _TAG)))
        self._number = 0
        self.plain_size = self._left - self._count * _TAG
        if self.plain_size < 0:
            raise SealError("the object was changed")

    def _exactly(self, size: int) -> bytes:
        data = b""
        while len(data) < size:
            part = self._read(size - len(data))
            if not part:
                raise SealError("the object ends early")
            data += part
        return data

    def next_chunk(self) -> bytes | None:
        """The next plain bytes, or None after the last chunk."""
        if self._number == self._count:
            return None
        size = min(self._left, CHUNK + _TAG)
        data = self._exactly(size)
        nonce = _chunk_nonce(self._number, self._number == self._count - 1)
        self._left -= size
        self._number += 1
        try:
            return self._cipher.decrypt(nonce, data, None)
        except InvalidTag:
            raise SealError("the object was changed") from None
