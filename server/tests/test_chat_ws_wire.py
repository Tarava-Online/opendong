"""The frame of one recipient (contract/chat-ws.md, sections 4 and 7). Pure functions: no database,
no Redis. The envelope holds text and everyone's read position; these tests pin what leaves it."""

import json
import uuid

from app.chat import wire

KEY = (str(uuid.uuid4()), "event", str(uuid.uuid4()))
ALICE, CAROL, DAN, GONE = (str(uuid.uuid4()) for _ in range(4))
SECRET = "the secret text of the message"


def message_item() -> dict:
    return {
        "type": "message",
        "message": {"id": str(uuid.uuid4()), "seq": 3, "rev": 7, "body": SECRET, "reply_to": None},
    }


def envelope(item: dict, **extra: object) -> dict:
    base = {
        "v": 1,
        "type": "change",
        "rev": 7,
        "item": item,
        "audience": [ALICE, CAROL, DAN],
        "hidden_for": [],
        "private_to": None,
    }
    return base | extra


def frame(user: str, env: dict) -> dict | None:
    text = wire.change_frame(user, KEY, env)
    return None if text is None else json.loads(text)


def test_a_message_goes_to_the_audience_with_the_full_state() -> None:
    f = frame(CAROL, envelope(message_item()))
    assert f["t"] == "change" and f["rev"] == 7
    assert (f["group_id"], f["kind"], f["subject_id"]) == KEY
    assert f["change"]["type"] == "message" and f["change"]["rev"] == 7
    assert f["change"]["message"]["body"] == SECRET


def test_nobody_outside_the_audience_gets_a_frame() -> None:
    assert wire.change_frame(GONE, KEY, envelope(message_item())) is None
    assert wire.read_frame(GONE, KEY, read_env()) is None


def test_a_user_who_hid_the_message_never_receives_its_text() -> None:
    env = envelope(message_item(), hidden_for=[CAROL])
    f = frame(CAROL, env)
    assert f["rev"] == 7 and f["change"] is None  # the rev still advances the counter
    assert SECRET not in wire.change_frame(CAROL, KEY, env)
    assert frame(ALICE, env)["change"]["message"]["body"] == SECRET  # others still get it


def test_a_pin_of_a_hidden_message_has_no_message_for_the_one_who_hid_it() -> None:
    pin = {
        "type": "pin",
        "pin": {"message": {"body": SECRET}, "pinned_at": "x", "pinned_by_user_id": ALICE},
    }
    env = envelope(pin, hidden_for=[CAROL])
    mine = frame(CAROL, env)
    assert mine["change"] == {"type": "pin", "rev": 7, "pin": None}
    assert SECRET not in json.dumps(mine)
    assert frame(DAN, env)["change"]["pin"]["message"]["body"] == SECRET


def test_a_hide_is_private_to_the_one_who_made_it() -> None:
    env = envelope({"type": "hidden", "message_id": "m1", "seq": 3}, private_to=CAROL)
    assert frame(CAROL, env)["change"] == {"type": "hidden", "rev": 7, "message_id": "m1", "seq": 3}
    for other in (ALICE, DAN):
        f = frame(other, env)
        assert f["rev"] == 7 and f["change"] is None
        assert "m1" not in json.dumps(f)


def test_a_frame_over_the_server_limit_is_sent_without_its_item() -> None:
    big = {"type": "message", "message": {"body": "x" * (wire.MAX_SERVER_FRAME_BYTES + 1)}}
    text = wire.change_frame(ALICE, KEY, envelope(big))
    assert len(text.encode()) < wire.MAX_SERVER_FRAME_BYTES
    assert json.loads(text)["change"] is None and json.loads(text)["rev"] == 7


def read_env() -> dict:
    return {
        "v": 1,
        "type": "read",
        "audience": [ALICE, CAROL, DAN],
        "reads": {ALICE: 4, CAROL: 9, DAN: 0},
        "top_reads": [{"user_id": CAROL, "pos": 9}, {"user_id": ALICE, "pos": 4}],
    }


def test_a_read_frame_carries_only_the_two_allowed_numbers() -> None:
    for user, mine, others in ((ALICE, 4, 9), (CAROL, 9, 4), (DAN, 0, 9)):
        text = wire.read_frame(user, KEY, read_env())
        f = json.loads(text)
        assert set(f) == {"t", "group_id", "kind", "subject_id", "my_read_seq", "others_read_seq"}
        assert (f["my_read_seq"], f["others_read_seq"]) == (mine, others)
        # Nobody's position, and nobody's id, beyond the recipient's own two numbers.
        assert ALICE not in text and CAROL not in text and DAN not in text


def test_others_read_seq_is_zero_when_nobody_else_has_read() -> None:
    env = read_env() | {"reads": {ALICE: 2}, "top_reads": [{"user_id": ALICE, "pos": 2}]}
    f = json.loads(wire.read_frame(ALICE, KEY, env))
    assert (f["my_read_seq"], f["others_read_seq"]) == (2, 0)


def test_the_typing_frame() -> None:
    f = json.loads(wire.typing_frame(KEY, ALICE))
    assert f == {
        "t": "typing",
        "group_id": KEY[0],
        "kind": "event",
        "subject_id": KEY[2],
        "user_id": ALICE,
        "ttl": 5,
    }


def test_channel_names_are_those_of_the_contract() -> None:
    assert wire.conv_channel(KEY) == f"od:chat:conv:{KEY[0]}:event:{KEY[2]}"
    assert wire.user_channel(ALICE) == f"od:chat:user:{ALICE}"
