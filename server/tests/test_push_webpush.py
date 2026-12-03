"""RFC 8291 encryption, the checks of the keys and of the endpoint (ADR-0008). No database."""

import json
import uuid

import pytest
from cryptography.hazmat.primitives.asymmetric import ec

from app.auth.setup import StartupConfigError
from app.push import webpush
from app.push.endpoint import PushOrigins
from app.push.sender import payload
from app.push.setup import build_push_origins
from app.settings import Settings
from tests.push_helpers import Subscriber, b64, point, unb64

# RFC 8291, section 5 and appendix A: published example values, not secrets of anyone.
PLAINTEXT = "V2hlbiBJIGdyb3cgdXAsIEkgd2FudCB0byBiZSBhIHdhdGVybWVsb24"
AUTH_SECRET = "BTBZMqHH6r4Tts7J_aSIgg"  # gitleaks:allow
UA_PRIVATE = "q1dXpw3UpT5VOmu_cf_v6ih07Aems3njxI-JWgLcM94"  # gitleaks:allow
UA_PUBLIC = (
    "BCVxsr7N_eNgVRqvHtD0zTZsEc6-VV-JvLexhqUzORcx"  # gitleaks:allow
    "aOzi6-AYWXvTBHm4bjyPjs7Vd8pZGH6SRpkNtoIAiw4"  # gitleaks:allow
)
AS_PRIVATE = "yfWPiYE-n46HLnH0KqZOF1fJJU3MYrct3AELtAQ-oRw"  # gitleaks:allow
AS_PUBLIC = (
    "BP4z9KsN6nGRTbVYI_c7VJSPQTBtkgcy27mlmlMoZIIg"  # gitleaks:allow
    "Dll6e3vCYLocInmYWAmS6TlzAC8wEqKK6PBru3jl7A8"  # gitleaks:allow
)
SALT = "DGv6ra1nlYgDCS1FRnbzlw"
BODY = (
    "DGv6ra1nlYgDCS1FRnbzlwAAEABBBP4z9KsN6nGRTbVYI_c7VJSPQTBtkgcy27ml"  # gitleaks:allow
    "mlMoZIIgDll6e3vCYLocInmYWAmS6TlzAC8wEqKK6PBru3jl7A_yl95bQpu6cVPT"  # gitleaks:allow
    "pK4Mqgkf1CXztLVBSt2Ks3oZwbuwXPXLWyouBWLVWGNWQexSgSxsj_Qulcy4a-fN"  # gitleaks:allow
)


def _private(value: str) -> ec.EllipticCurvePrivateKey:
    return ec.derive_private_key(int.from_bytes(unb64(value), "big"), ec.SECP256R1())


def test_the_vector_of_rfc_8291() -> None:
    sender = _private(AS_PRIVATE)
    assert b64(point(sender)) == AS_PUBLIC
    assert b64(point(_private(UA_PRIVATE))) == UA_PUBLIC
    body = webpush._encrypt(
        unb64(PLAINTEXT),
        webpush.decode_p256dh(UA_PUBLIC),
        webpush.decode_auth(AUTH_SECRET),
        sender,
        unb64(SALT),
    )
    assert b64(body) == BODY


def test_every_message_has_a_new_key_and_salt() -> None:
    phone = Subscriber()
    first, second = (webpush.encrypt(b"hello", phone.p256dh, phone.auth) for _ in range(2))
    assert phone.decrypt(first) == phone.decrypt(second) == b"hello"
    assert first[:16] != second[:16]  # salt
    assert first[21:86] != second[21:86]  # sender key


def test_one_record_only() -> None:
    phone = Subscriber()
    longest = bytes(webpush.MAX_PLAINTEXT)
    assert phone.decrypt(webpush.encrypt(longest, phone.p256dh, phone.auth)) == longest
    with pytest.raises(ValueError):
        webpush.encrypt(longest + b"x", phone.p256dh, phone.auth)


def test_every_kind_has_the_same_length() -> None:
    phone = Subscriber()
    kinds = ("event_finalized", "transfer_pending", "transfer_confirmed", "transfer_rejected")
    group, object_id = uuid.uuid4(), uuid.uuid4()
    lengths = set()
    for kind in kinds:
        plain = payload({"kind": kind, "group_id": group, "object_id": object_id})
        assert len(plain) == 256
        assert json.loads(plain) == {
            "v": 1,
            "kind": kind,
            "group_id": str(group),
            "id": str(object_id),
        }
        lengths.add(len(webpush.encrypt(plain, phone.p256dh, phone.auth)))
    assert len(lengths) == 1


def test_a_payload_that_does_not_fit_is_refused() -> None:
    with pytest.raises(ValueError):
        payload({"kind": "x" * 200, "group_id": uuid.uuid4(), "object_id": uuid.uuid4()})


def _off_curve() -> str:
    raw = bytearray(unb64(UA_PUBLIC))
    raw[-1] ^= 1
    return b64(bytes(raw))


@pytest.mark.parametrize(
    "value",
    [
        "",
        UA_PUBLIC + "=",
        UA_PUBLIC[:-1],
        UA_PUBLIC + "A",
        UA_PUBLIC[:-1] + "+",
        UA_PUBLIC[:-1] + "\n",
        UA_PUBLIC[:-1] + "é",
        _off_curve(),
        b64(b"\x02" + unb64(UA_PUBLIC)[1:]),  # not marked uncompressed
        b64(b"\x04" + bytes(64)),
        b64(unb64(UA_PUBLIC)[:33]),  # compressed length
    ],
)
def test_a_bad_p256dh(value: str) -> None:
    with pytest.raises(ValueError):
        webpush.decode_p256dh(value)


@pytest.mark.parametrize(
    "value",
    ["", AUTH_SECRET + "==", AUTH_SECRET[:-1], AUTH_SECRET + "A", "!" * 22, b64(bytes(15))],
)
def test_a_bad_auth(value: str) -> None:
    with pytest.raises(ValueError):
        webpush.decode_auth(value)


# ---------------------------------------------------------------- the endpoint
HOST = "https://push.example.org"


@pytest.mark.parametrize(
    "endpoint",
    [
        f"{HOST}/upAbC123_-",
        f"{HOST}/upAbC123?up=1",
        f"{HOST}/{'a' * 128}",
        "https://ntfy.example.net:8443/x?up=1",
    ],
)
def test_an_allowed_endpoint(endpoint: str) -> None:
    origins = PushOrigins.parse(f" {HOST} , https://ntfy.example.net:8443,")
    assert origins.allows(endpoint)


@pytest.mark.parametrize(
    "endpoint",
    [
        "",
        HOST,
        f"{HOST}/",
        "http://push.example.org/t",
        "HTTPS://push.example.org/t",
        "https://PUSH.example.org/t",
        "https://push.example.org./t",
        "https://user@push.example.org/t",
        "https://user:pass@push.example.org/t",
        "https://push.example.org@evil.example/t",
        "https://evil.example/t",
        "https://evil.example/https://push.example.org/t",
        "https://push.example.org.evil.example/t",
        "https://evilpush.example.org/t",
        "https://sub.push.example.org/t",
        "https://push-example.org/t",
        "https://pushXexample.org/t",
        "https://push.example.org:443/t",
        "https://push.example.org:8443/t",
        f"{HOST}/t#fragment",
        f"{HOST}/t/extra",
        f"{HOST}//t",
        f"{HOST}/..",
        f"{HOST}/%2e%2e",
        f"{HOST}/t?up=2",
        f"{HOST}/t?up=1&x=1",
        f"{HOST}/t?x=1",
        f"{HOST}/t?up=1#f",
        f"{HOST}/t\n",
        f"{HOST}/t\r\nHost: evil.example",
        f" {HOST}/t",
        f"{HOST}/t ",
        f"{HOST}/t\x00",
        f"{HOST}/tö",
        "https://püsh.example.org/t",
        f"{HOST}\\@evil.example/t",
        f"{HOST}/{'a' * 129}",
        f"{HOST}/{'a' * 500}",
        "https://ntfy.example.net/t",
        "https://127.0.0.1/t",
    ],
)
def test_a_refused_endpoint(endpoint: str) -> None:
    assert not PushOrigins((HOST,)).allows(endpoint)


def test_an_endpoint_is_at_most_512_characters() -> None:
    long_host = "https://" + ".".join(["a" * 60] * 7) + ".example"
    origins = PushOrigins((long_host,))
    room = 512 - len(long_host) - 1
    assert origins.allows(f"{long_host}/{'t' * room}")
    assert not origins.allows(f"{long_host}/{'t' * (room + 1)}")


@pytest.mark.parametrize("raw", [None, "", "  ", " , ,"])
def test_push_is_off_without_an_origin(raw: str | None) -> None:
    origins = build_push_origins(Settings(database_url="x", push_allowed_origins=raw))
    assert not origins.enabled and not origins.allows(f"{HOST}/t")


@pytest.mark.parametrize(
    "raw",
    [
        "http://push.example.org",
        "push.example.org",
        f"{HOST}/",
        f"{HOST}/path",
        f"{HOST}?up=1",
        f"{HOST}#f",
        "https://user@push.example.org",
        "https://Push.example.org",
        "https://push.example.org.",
        "https://*.example.org",
        "https://push.example.org:0",
        "https://push.example.org:65536",
        "https://push.example.org:",
        "https://",
        "https://[::1]",
        "https://püsh.example.org",
        f"{HOST},ftp://secret-value.example.org",
    ],
)
def test_a_bad_origin_stops_the_start(raw: str) -> None:
    with pytest.raises(StartupConfigError) as excinfo:
        build_push_origins(Settings(database_url="x", push_allowed_origins=raw))
    assert "OPENDONG_PUSH_ALLOWED_ORIGINS" in str(excinfo.value)
    assert "secret-value" not in str(excinfo.value)
