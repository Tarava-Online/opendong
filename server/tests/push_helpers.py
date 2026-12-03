"""Helpers of the push tests (ADR-0008): a subscriber with real keys, a fake push server and
what the two tables hold (read as the superuser)."""

import asyncio
import base64
import json
import os
import secrets

import httpx
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from tests.conftest import DbEnv, admin_query
from tests.events_helpers import World
from tests.groups_helpers import User

ORIGIN = "https://push.example.org"
STATUS = "/v1/me/push"
SUBSCRIPTION = "/v1/me/push/subscription"
# operationId -> (method, path).
PUSH_ROUTES = {
    "mePushGet": ("GET", STATUS),
    "mePushSubscribe": ("PUT", SUBSCRIPTION),
    "mePushUnsubscribe": ("DELETE", SUBSCRIPTION),
}
NAMES = ("alice", "bob", "carol", "dan", "eve")


def b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def unb64(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def point(key: ec.EllipticCurvePrivateKey) -> bytes:
    return key.public_key().public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
    )


def _hkdf(salt: bytes, secret: bytes, info: bytes, length: int) -> bytes:
    return HKDF(algorithm=hashes.SHA256(), length=length, salt=salt, info=info).derive(secret)


class Subscriber:
    """The phone: its keys and the endpoint its distributor handed out."""

    def __init__(self, origin: str = ORIGIN) -> None:
        self.key = ec.generate_private_key(ec.SECP256R1())
        self.secret = os.urandom(16)
        self.endpoint = f"{origin}/up{secrets.token_urlsafe(18)}?up=1"
        self.p256dh = b64(point(self.key))
        self.auth = b64(self.secret)

    def body(self, **changes: object) -> dict:
        keys = {"p256dh": self.p256dh, "auth": self.auth}
        return {"endpoint": self.endpoint, "keys": keys} | changes

    def decrypt(self, message: bytes) -> bytes:
        """RFC 8291 from the receiving side, written apart from the server's code."""
        salt, record_size = message[:16], int.from_bytes(message[16:20], "big")
        length = message[20]
        sender, record = message[21 : 21 + length], message[21 + length :]
        assert record_size == 4096 and length == 65 and len(record) <= record_size
        peer = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), sender)
        shared = self.key.exchange(ec.ECDH(), peer)
        ikm = _hkdf(self.secret, shared, b"WebPush: info\x00" + point(self.key) + sender, 32)
        key = _hkdf(salt, ikm, b"Content-Encoding: aes128gcm\x00", 16)
        nonce = _hkdf(salt, ikm, b"Content-Encoding: nonce\x00", 12)
        plain = AESGCM(key).decrypt(nonce, record, None)
        assert plain.endswith(b"\x02")
        return plain[:-1]

    def payload(self, request: httpx.Request) -> dict:
        return json.loads(self.decrypt(request.content))


class Unread(httpx.AsyncByteStream):
    """A response body that must never be read."""

    def __init__(self) -> None:
        self.read = self.closed = False

    async def __aiter__(self):
        self.read = True
        yield b"x" * 1_000_000

    async def aclose(self) -> None:
        self.closed = True


class FakePush(httpx.AsyncBaseTransport):
    """Answers every request with ``answer``: a status or an exception."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.bodies: list[Unread] = []
        self.answer: int | Exception = 201
        self.delay = 0.0
        self.before = None

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        await request.aread()
        self.requests.append(request)
        if self.before is not None:
            await self.before(request)
        await asyncio.sleep(self.delay)
        if isinstance(self.answer, Exception):
            raise self.answer
        self.bodies.append(Unread())
        headers = {"Location": "https://elsewhere.example.org/x"}
        return httpx.Response(self.answer, headers=headers, stream=self.bodies[-1])


async def subscribe(user: User, subscriber: Subscriber | None = None) -> Subscriber:
    subscriber = subscriber or Subscriber()
    r = await user.call("PUT", SUBSCRIPTION, subscriber.body())
    assert r.status_code == 204, r.text
    return subscriber


async def subscribe_all(world: World) -> dict[str, Subscriber]:
    return {name: await subscribe(getattr(world, name)) for name in NAMES}


async def session_of(db_env: DbEnv, user: User) -> str:
    ((session,),) = await admin_query(
        db_env.admin_url,
        "SELECT id FROM sessions WHERE user_id = :u AND revoked_at IS NULL",
        u=user.id,
    )
    return str(session)


async def subscriptions(db_env: DbEnv) -> list[tuple[str, str]]:
    """(user id, endpoint)."""
    rows = await admin_query(
        db_env.admin_url, "SELECT user_id, endpoint FROM push_subscriptions ORDER BY endpoint"
    )
    return [(str(user), endpoint) for user, endpoint in rows]


async def notices(db_env: DbEnv, world: World) -> list[tuple[str, str, str]]:
    """(name, kind, object id) of every outbox row, sorted."""
    names = {getattr(world, name).id: name for name in NAMES}
    rows = await admin_query(
        db_env.admin_url,
        "SELECT s.user_id, o.kind, o.object_id FROM push_outbox o "
        "JOIN push_subscriptions s ON s.session_id = o.session_id",
    )
    return sorted((names[str(user)], kind, str(obj)) for user, kind, obj in rows)


async def clear_outbox(db_env: DbEnv) -> None:
    await admin_query(db_env.admin_url, "DELETE FROM push_outbox")
