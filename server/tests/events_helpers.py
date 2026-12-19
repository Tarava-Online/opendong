"""Helpers of the event tests: a fixed clock, two groups with people, and events."""

import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta

from tests.groups_helpers import User, Users

# Noon UTC: the same date in Tehran.
NOW = datetime(2026, 3, 10, 12, 0, tzinfo=UTC)
TODAY = date(2026, 3, 10)


class FixedClock:
    def __init__(self) -> None:
        self.now = NOW

    def __call__(self) -> datetime:
        return self.now


def day(offset: int = 0) -> str:
    return (TODAY + timedelta(days=offset)).isoformat()


@dataclass
class World:
    """Group A: Alice (creator, admin), Bob and Carol (members, joined in that order), Dan
    (second admin) and Bob's child. Group B: Eve alone. ``pid`` holds the person ids."""

    group: dict
    other: dict
    alice: User
    bob: User
    carol: User
    dan: User
    eve: User
    pid: dict[str, str]

    @property
    def base(self) -> str:
        return f"/v1/groups/{self.group['id']}/events"

    def url(self, event: dict, suffix: str = "") -> str:
        return f"{self.base}/{event['id']}{suffix}"

    def attendees(self, *who: str) -> list[dict]:
        return [{"person_id": self.pid[name]} for name in who]

    async def event(
        self,
        organizer: User,
        who: tuple[str, ...] | None = ("alice",),
        status: str = "scheduled",
        **fields: object,
    ) -> dict:
        """An event of ``organizer``, taken to ``status`` through the API. ``who=None`` leaves
        the attendee list out of the request."""
        body = {"name": "Trip", "start_date": day()} | fields
        if who is not None:
            body["attendees"] = self.attendees(*who)
        r = await organizer.post(self.base, body)
        assert r.status_code == 201, r.text
        event = r.json()
        steps = {
            "draft": (),
            "scheduled": ("publish",),
            "cancelled": ("publish", "cancel"),
            "finalized": ("publish", "finalize"),
        }[status]
        for step in steps:
            r = await organizer.post(self.url(event, f"/{step}"))
            assert r.status_code == 200, r.text
            event = r.json()
        return event

    async def stored_override(self, event: dict, who: str, bearer: str) -> None:
        """An override that is stored already, from before only the allowed people could be
        named (ADR-0017). Written past the triggers."""
        from tests.expenses_helpers import as_replica

        statement = (
            "UPDATE event_attendees SET bearer_override_person_id = :b "
            "WHERE event_id = :e AND person_id = :p"
        )
        params = {"b": self.pid[bearer], "e": event["id"], "p": self.pid[who]}
        await as_replica(self.alice.api.db_env, (statement, params))

    async def guest(self, organizer: User, event: dict, **fields: object) -> dict:
        body = {"display_name": "Guest", "weight_permille": 1000, "mode": "self"} | fields
        r = await organizer.post(self.url(event, "/guests"), body)
        assert r.status_code == 201, r.text
        return r.json()


async def make_world(users: Users) -> World:
    alice, bob, carol, dan, eve = [
        await users.new(name) for name in ("Alice", "Bob", "Carol", "Dan", "Eve")
    ]
    group = await alice.create_group("A")
    pid = {"alice": group["my_person_id"]}
    for name, user in (("bob", bob), ("carol", carol), ("dan", dan)):
        pid[name] = (await user.join(alice, group))["my_person_id"]
    r = await alice.person(group, pid["dan"], role="admin")
    assert r.status_code == 200, r.text
    pid["child"] = (await bob.dependent(group, "Kid", 500))["id"]
    other = await eve.create_group("B")
    pid["eve"] = other["my_person_id"]
    pid["unknown"] = str(uuid.uuid4())
    return World(group, other, alice, bob, carol, dan, eve, pid)
