"""Helpers of the group tests: users with tokens, groups and joining."""

import uuid
from dataclasses import dataclass

import httpx

from tests.conftest import PASSWORD, AuthApi

UNKNOWN = "00000000-0000-4000-8000-000000000000"
_SIGNUP_KEY = "od:rl:signup:ip:203.0.113.9"


@dataclass
class User:
    api: AuthApi
    tokens: dict
    id: str
    phone: str
    name: str

    async def call(self, method: str, path: str, json: object = None) -> httpx.Response:
        kwargs = {} if json is None else {"json": json}
        return await self.api.client.request(
            method, path, headers=self.api.bearer(self.tokens), **kwargs
        )

    async def get(self, path: str) -> httpx.Response:
        return await self.call("GET", path)

    async def post(self, path: str, json: object = None) -> httpx.Response:
        return await self.call("POST", path, json)

    async def patch(self, path: str, json: object) -> httpx.Response:
        return await self.call("PATCH", path, json)

    async def delete(self, path: str) -> httpx.Response:
        return await self.call("DELETE", path)

    async def create_group(self, name: str = "Friends", **extra) -> dict:
        r = await self.post("/v1/groups", {"name": name, **extra})
        assert r.status_code == 201, r.text
        return r.json()

    async def code(self, group: dict, max_uses: int = 10) -> dict:
        r = await self.post(f"/v1/groups/{group['id']}/invites", {"max_uses": max_uses})
        assert r.status_code == 201, r.text
        return r.json()

    async def join(self, admin: "User", group: dict) -> dict:
        """Join ``group`` with a fresh code of ``admin``; returns the caller's view of it."""
        code = (await admin.code(group, 1))["code"]
        r = await self.post("/v1/invites/accept", {"code": code})
        assert r.status_code == 200, r.text
        return r.json()

    async def phone_invite(self, group: dict, phone: str) -> httpx.Response:
        return await self.post(f"/v1/groups/{group['id']}/phone-invites", {"phone": phone})

    async def dependent(self, group: dict, name: str = "Child", weight: int = 500, **extra) -> dict:
        r = await self.post(
            f"/v1/groups/{group['id']}/dependents",
            {"display_name": name, "weight_permille": weight, **extra},
        )
        assert r.status_code == 201, r.text
        return r.json()

    async def people(self, group: dict) -> dict[str, dict]:
        r = await self.get(f"/v1/groups/{group['id']}/people")
        assert r.status_code == 200, r.text
        return {p["id"]: p for p in r.json()}

    async def person(self, group: dict, person_id: str, **changes) -> httpx.Response:
        return await self.patch(f"/v1/groups/{group['id']}/people/{person_id}", changes)

    async def accept(self, group: dict, request_id: str) -> httpx.Response:
        return await self.post(f"/v1/groups/{group['id']}/bearer-requests/{request_id}/accept")

    async def decline(self, group: dict, request_id: str) -> httpx.Response:
        return await self.post(f"/v1/groups/{group['id']}/bearer-requests/{request_id}/decline")

    async def cancel(self, group: dict, request_id: str) -> httpx.Response:
        return await self.delete(f"/v1/groups/{group['id']}/bearer-requests/{request_id}")

    async def requests(self, group: dict) -> dict[str, list[dict]]:
        r = await self.get(f"/v1/groups/{group['id']}/bearer-requests")
        assert r.status_code == 200, r.text
        return r.json()

    async def ask(self, group: dict, person_id: str, by: "User", **changes: object) -> dict:
        """A change of bearer or guardian that needs consent (ADR-0017): the caller asks and
        ``by`` accepts. Returns the person as the caller sees them afterwards."""
        r = await self.person(group, person_id, **changes)
        assert r.status_code == 200, r.text
        request = r.json()["bearer_request"]
        assert request is not None, r.text
        accepted = await by.accept(group, request["id"])
        assert accepted.status_code == 204, accepted.text
        return (await self.people(group))[person_id]

    async def dependent_for(
        self, group: dict, guardian: "User", guardian_id: str, name: str = "Child"
    ) -> dict:
        """A dependent the caller (an admin) creates for another member, after that member
        accepted it."""
        made = await self.dependent(group, name, guardian_person_id=guardian_id)
        accepted = await guardian.accept(group, made["bearer_request"]["id"])
        assert accepted.status_code == 204, accepted.text
        return (await self.people(group))[made["id"]]

    async def leave(self, group: dict) -> httpx.Response:
        return await self.post(f"/v1/groups/{group['id']}/leave")

    async def remove(self, group: dict, person_id: str) -> httpx.Response:
        return await self.delete(f"/v1/groups/{group['id']}/people/{person_id}")

    async def delete_account(self, *, confirm_balance: bool = False) -> httpx.Response:
        body = {"password": PASSWORD, "confirm_balance": confirm_balance}
        return await self.post("/v1/me/delete", body)


class Users:
    """Signs up as many users as a test needs (clearing the per-IP sign-up limit)."""

    def __init__(self, api: AuthApi) -> None:
        self.api = api
        self.count = 0

    async def new(self, name: str | None = None, phone: str | None = None) -> User:
        self.count += 1
        phone = phone or f"+98912000{self.count:04d}"
        name = name or f"user{self.count}"
        await self.api.redis.delete(_SIGNUP_KEY)
        r = await self.api.signup(phone=phone, name=name, device=self.api.device(str(uuid.uuid4())))
        assert r.status_code == 201, r.text
        return User(self.api, r.json()["tokens"], r.json()["user"]["id"], phone, name)


def error(r: httpx.Response) -> tuple[int, str]:
    return r.status_code, r.json()["error"]
