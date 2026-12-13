"""Web Push message encryption: RFC 8291 over the ``aes128gcm`` coding of RFC 8188.

One record, with a fresh sender key and salt for every message. Only primitives of the
``cryptography`` package are used. No VAPID (ADR-0008).
"""

import base64
import binascii
import re
import secrets

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

RECORD_SIZE = 4096
POINT_BYTES = 65  # uncompressed P-256 point
AUTH_BYTES = 16
SALT_BYTES = 16
_TAG_BYTES = 16
MAX_PLAINTEXT = RECORD_SIZE - _TAG_BYTES - 1
_BASE64URL = re.compile(r"[A-Za-z0-9_-]*")


def _decode(value: str, length: int) -> bytes:
    """Canonical base64url without padding of exactly ``length`` bytes."""
    if len(value) != (length * 4 + 2) // 3 or not _BASE64URL.fullmatch(value):
        raise ValueError("not base64url of the expected length")
    try:
        raw = base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
    except binascii.Error:
        raise ValueError("not base64url") from None
    if len(raw) != length or base64.urlsafe_b64encode(raw).rstrip(b"=").decode() != value:
        raise ValueError("not canonical base64url")
    return raw


def _public_key(point: bytes) -> ec.EllipticCurvePublicKey:
    # from_encoded_point also takes compressed points and refuses a point off the curve.
    if point[:1] != b"\x04":
        raise ValueError("not an uncompressed point")
    return ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), point)


def decode_p256dh(value: str) -> bytes:
    point = _decode(value, POINT_BYTES)
    try:
        _public_key(point)
    except ValueError:
        raise ValueError("not a P-256 point") from None
    return point


def decode_auth(value: str) -> bytes:
    return _decode(value, AUTH_BYTES)


def _hkdf(salt: bytes, secret: bytes, info: bytes, length: int) -> bytes:
    return HKDF(algorithm=hashes.SHA256(), length=length, salt=salt, info=info).derive(secret)


def _encrypt(
    plaintext: bytes,
    ua_public: bytes,
    auth_secret: bytes,
    sender_key: ec.EllipticCurvePrivateKey,
    salt: bytes,
) -> bytes:
    """The message body for a given sender key and salt. Only ``encrypt`` and the test of the
    RFC vector call this: a key and salt must never be used twice."""
    if len(plaintext) > MAX_PLAINTEXT:
        raise ValueError("too long for one record")
    sender_public = sender_key.public_key().public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
    )
    shared = sender_key.exchange(ec.ECDH(), _public_key(ua_public))
    ikm = _hkdf(auth_secret, shared, b"WebPush: info\x00" + ua_public + sender_public, 32)
    key = _hkdf(salt, ikm, b"Content-Encoding: aes128gcm\x00", 16)
    nonce = _hkdf(salt, ikm, b"Content-Encoding: nonce\x00", 12)
    # 0x02 delimits the last record.
    record = AESGCM(key).encrypt(nonce, plaintext + b"\x02", None)
    header = salt + RECORD_SIZE.to_bytes(4, "big") + len(sender_public).to_bytes(1, "big")
    return header + sender_public + record


def encrypt(plaintext: bytes, p256dh: str, auth: str) -> bytes:
    """Encrypt for a subscription, given its keys as stored (base64url)."""
    return _encrypt(
        plaintext,
        decode_p256dh(p256dh),
        decode_auth(auth),
        # P-256 is required by Web Push (RFC 8291); the scanner rule does not fit here.
        # nosemgrep: python.cryptography.security.insufficient-ec-key-size.insufficient-ec-key-size
        ec.generate_private_key(ec.SECP256R1()),
        secrets.token_bytes(SALT_BYTES),
    )
