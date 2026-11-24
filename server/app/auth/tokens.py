"""Access tokens (Ed25519 JWT) and refresh tokens (opaque, stored as SHA-256)."""

import base64
import hashlib
import re
import secrets
import time
import uuid
from dataclasses import dataclass

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)

from app.errors import ApiError, unauthenticated

AUDIENCE = "opendong-api"
ALGORITHM = "EdDSA"
ACCESS_TTL = 600
REFRESH_TTL = 30 * 24 * 3600
REFRESH_GRACE = 30  # seconds; also hard-coded in service.refresh's SQL
REFRESH_PREFIX = "odr1_"
MAX_JWT_LENGTH = 2048
_PUBLIC_PEM = re.compile(r"-----BEGIN PUBLIC KEY-----.*?-----END PUBLIC KEY-----", re.DOTALL)


class KeyConfigError(ValueError):
    """Key material is unusable. Messages never contain key material."""


def key_id(public_key: Ed25519PublicKey) -> str:
    raw = public_key.public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    return hashlib.sha256(raw).hexdigest()[:16]


@dataclass(frozen=True)
class Claims:
    user_id: uuid.UUID
    session_id: uuid.UUID


class KeyRing:
    def __init__(self, private_pem: str, previous_public_pem: str | None, issuer: str) -> None:
        try:
            private = serialization.load_pem_private_key(private_pem.encode(), password=None)
        except (ValueError, TypeError, UnicodeError):
            raise KeyConfigError("the JWT private key is not a valid unencrypted PEM") from None
        if not isinstance(private, Ed25519PrivateKey):
            raise KeyConfigError("the JWT private key is not an Ed25519 key")
        self._private = private
        self.issuer = issuer
        current = private.public_key()
        self.kid = key_id(current)
        self._public: dict[str, Ed25519PublicKey] = {self.kid: current}
        if previous_public_pem and previous_public_pem.strip():
            blocks = _PUBLIC_PEM.findall(previous_public_pem)
            if not blocks:
                raise KeyConfigError("the previous JWT public keys contain no PEM public key")
            for block in blocks:
                try:
                    key = serialization.load_pem_public_key(block.encode())
                except ValueError:
                    raise KeyConfigError("a previous JWT public key is not valid PEM") from None
                if not isinstance(key, Ed25519PublicKey):
                    raise KeyConfigError("a previous JWT public key is not an Ed25519 key")
                self._public.setdefault(key_id(key), key)

    def issue(self, user_id: uuid.UUID, session_id: uuid.UUID) -> str:
        now = int(time.time())
        claims = {
            "iss": self.issuer,
            "aud": AUDIENCE,
            "sub": str(user_id),
            "sid": str(session_id),
            "iat": now,
            "exp": now + ACCESS_TTL,
        }
        return jwt.encode(claims, self._private, algorithm=ALGORITHM, headers={"kid": self.kid})

    def verify(self, token: str) -> Claims:
        """Verify signature and claims; any problem is a 401 ``unauthenticated``."""
        if len(token) > MAX_JWT_LENGTH:
            raise unauthenticated()
        try:
            header = jwt.get_unverified_header(token)
            kid = header.get("kid")
            if header.get("alg") != ALGORITHM or not isinstance(kid, str):
                raise unauthenticated()
            key = self._public.get(kid)
            if key is None:
                raise unauthenticated()
            claims = jwt.decode(
                token,
                key,
                algorithms=[ALGORITHM],  # pinned: "none" and HMAC are refused
                audience=AUDIENCE,
                issuer=self.issuer,
                options={"require": ["exp", "iat", "iss", "aud", "sub", "sid"]},
            )
            return Claims(uuid.UUID(claims["sub"]), uuid.UUID(claims["sid"]))
        except ApiError:
            raise
        except (jwt.PyJWTError, ValueError, TypeError, KeyError, AttributeError):
            raise unauthenticated() from None


def new_refresh_token() -> tuple[str, bytes]:
    """A fresh refresh token and the SHA-256 digest that is stored."""
    raw = secrets.token_bytes(32)
    token = REFRESH_PREFIX + base64.urlsafe_b64encode(raw).rstrip(b"=").decode()
    return token, hash_refresh_token(token)


def hash_refresh_token(token: str) -> bytes:
    return hashlib.sha256(token.encode()).digest()
