"""Helpers of the chat tests (ADR-0010): a conversation of an event, calls with the right paths,
and a cleanup that keeps chat rows from blocking the downgrade tests that run after them."""

import uuid
from dataclasses import dataclass

import httpx
import pytest

from tests.conftest import DbEnv, wipe
from tests.events_helpers import FixedClock, World, make_world
from tests.groups_helpers import User, Users

CHAT_TABLES = (
    "chat_former_senders, chat_reads, chat_hidden, chat_reactions, chat_mentions, "
    "chat_messages, chat_conversations"
)


@pytest.fixture(autouse=True)
async def clean_chat(db_env: DbEnv):
    """Chat rows never stay behind: the downgrade of 0018 refuses while a message exists."""
    yield
    await wipe(db_env.admin_url, f"TRUNCATE {CHAT_TABLES}")


@pytest.fixture
async def world(make_api) -> World:
    return await make_world(Users(await make_api(clock=FixedClock())))


def new_id() -> str:
    return str(uuid.uuid4())


@dataclass
class Chat:
    """The conversation of one event of ``world``."""

    world: World
    event: dict

    @property
    def group_id(self) -> str:
        return self.world.group["id"]

    @property
    def base(self) -> str:
        return f"/v1/groups/{self.group_id}/chats/event/{self.event['id']}"

    def url(self, suffix: str = "") -> str:
        return self.base + suffix

    async def send(
        self, user: User, body: str = "hello", client_msg_id: str | None = None, **extra: object
    ) -> httpx.Response:
        payload = {"client_msg_id": client_msg_id or new_id(), "body": body} | extra
        return await user.post(self.url("/messages"), payload)

    async def say(self, user: User, body: str = "hello", **extra: object) -> dict:
        """Send and expect 201; returns the message."""
        r = await self.send(user, body, **extra)
        assert r.status_code == 201, r.text
        return r.json()

    async def edit(
        self, user: User, message: dict, body: str, mentions: list | None = None
    ) -> httpx.Response:
        return await user.patch(
            self.url(f"/messages/{message['id']}"), {"body": body, "mentions": mentions or []}
        )

    async def delete(self, user: User, message: dict) -> httpx.Response:
        return await user.delete(self.url(f"/messages/{message['id']}"))

    async def hide(self, user: User, message: dict) -> httpx.Response:
        return await user.call("PUT", self.url(f"/messages/{message['id']}/hidden"))

    async def react(
        self, user: User, message: dict, key: str, *, on: bool = True
    ) -> httpx.Response:
        path = self.url(f"/messages/{message['id']}/reactions/{key}")
        return await user.call("PUT" if on else "DELETE", path)

    async def pin(self, user: User, message: dict | None) -> httpx.Response:
        if message is None:
            return await user.delete(self.url("/pin"))
        return await user.call("PUT", self.url("/pin"), {"message_id": message["id"]})

    async def read(self, user: User, seq: int) -> httpx.Response:
        return await user.call("PUT", self.url("/read"), {"last_read_seq": seq})

    async def state(self, user: User) -> httpx.Response:
        return await user.get(self.url())

    async def page(self, user: User, query: str = "") -> httpx.Response:
        return await user.get(self.url("/messages" + query))

    async def changes(self, user: User, after: int, query: str = "") -> httpx.Response:
        return await user.get(self.url(f"/changes?after={after}{query}"))

    async def members(self, user: User) -> httpx.Response:
        return await user.get(self.url("/members"))

    def mention(self, user: User, offset: int, length: int) -> dict:
        return {"user_id": user.id, "offset": offset, "length": length}


async def open_chat(world: World, who: tuple[str, ...] = ("alice", "carol"), **kw: object) -> Chat:
    """A scheduled event of Alice with the given attendees."""
    return Chat(world, await world.event(world.alice, who, **kw))


def ids_in(value: object) -> set[str]:
    """Every string of a JSON document, for the check that an id is nowhere in it."""
    found: set[str] = set()
    if isinstance(value, dict):
        for k, v in value.items():
            found |= ids_in(k) | ids_in(v)
    elif isinstance(value, list):
        for v in value:
            found |= ids_in(v)
    elif isinstance(value, str):
        found.add(value)
    return found
