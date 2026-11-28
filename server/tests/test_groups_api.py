"""Groups, people, households and the permission matrix (ADR-0004)."""

import asyncio

import pytest

from tests.conftest import AuthApi
from tests.groups_helpers import UNKNOWN, User, Users, error
from tests.test_profile_avatar import png_with_metadata

GROUP_KEYS = {
    "id",
    "name",
    "currency",
    "custodian_person_id",
    "created_at",
    "my_person_id",
    "my_role",
    "member_count",
    "people_count",
}
PERSON_KEYS = {
    "id",
    "kind",
    "display_name",
    "avatar_url",
    "role",
    "weight_permille",
    "bearer_person_id",
    "guardian_person_id",
    "is_me",
    "joined_at",
}
NOT_FOUND = (404, "not_found")
NOT_ADMIN = (403, "not_admin")
BAD_NAMES = [
    "   ",
    "x" * 65,
    "a\tb",
    f"evil{chr(0x202E)}name",  # right-to-left override
    f"a{chr(0x2066)}b",  # isolate
    f"line{chr(0x2028)}x",  # line separator
    f"{chr(0xFEFF)}x",  # byte order mark
]


@pytest.fixture
def users(api: AuthApi) -> Users:
    return Users(api)


async def _household(users: Users) -> tuple[User, User, User, dict, str, str, str]:
    """admin, two members and their person ids in one group."""
    admin, bob, cleo = [await users.new(n) for n in ("admin", "bob", "cleo")]
    group = await admin.create_group()
    b = (await bob.join(admin, group))["my_person_id"]
    c = (await cleo.join(admin, group))["my_person_id"]
    return admin, bob, cleo, group, group["my_person_id"], b, c


# ---------------------------------------------------------------- groups
async def test_create_get_and_list(users: Users) -> None:
    admin = await users.new()
    assert (await admin.get("/v1/groups")).json() == []
    group = await admin.create_group("  سفر‌ها  ", my_weight_permille=750)
    assert set(group) == GROUP_KEYS
    assert group["name"] == "سفر‌ها" and group["currency"] == "IRT"
    assert group["my_role"] == "admin" and group["custodian_person_id"] is None
    assert (group["member_count"], group["people_count"]) == (1, 1)
    second = await admin.create_group("Second")
    assert (await admin.get(f"/v1/groups/{group['id']}")).json() == group
    assert (await admin.get("/v1/groups")).json() == [group, second]  # oldest join first
    (me,) = (await admin.people(group)).values()
    assert set(me) == PERSON_KEYS
    assert me["is_me"] and me["role"] == "admin" and me["weight_permille"] == 750
    assert me["bearer_person_id"] == me["id"] == group["my_person_id"]
    assert me["display_name"] == admin.name and me["avatar_url"] is None


@pytest.mark.parametrize("name", BAD_NAMES)
async def test_group_name_rules(users: Users, name: str) -> None:
    admin = await users.new()
    assert error(await admin.post("/v1/groups", {"name": name})) == (400, "invalid_group_name")
    group = await admin.create_group()
    r = await admin.patch(f"/v1/groups/{group['id']}", {"name": name})
    assert error(r) == (400, "invalid_group_name")
    assert (await admin.get(f"/v1/groups/{group['id']}")).json() == group


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"name": ""},
        {"name": None},
        {"name": "x", "currency": "USD"},
        {"name": "x", "my_weight_permille": 0},
        {"name": "x", "my_weight_permille": 1001},
        {"name": "x", "my_weight_permille": "500"},
        {"name": "x", "my_weight_permille": None},
    ],
)
async def test_group_create_schema(users: Users, body: dict) -> None:
    admin = await users.new()
    assert (await admin.post("/v1/groups", body)).status_code == 422
    assert (await admin.get("/v1/groups")).json() == []


async def test_update_group_and_custodian(users: Users) -> None:
    admin, bob, _, group, _, b, _ = await _household(users)
    url = f"/v1/groups/{group['id']}"
    r = await admin.patch(url, {"name": "New", "custodian_person_id": b})
    assert r.status_code == 200
    assert (r.json()["name"], r.json()["custodian_person_id"]) == ("New", b)
    r = await admin.patch(url, {"name": "Newer"})
    assert r.json()["custodian_person_id"] == b  # absent: unchanged
    r = await admin.patch(url, {"custodian_person_id": None})
    assert (r.json()["name"], r.json()["custodian_person_id"]) == ("Newer", None)
    child = await admin.dependent(group)
    for person in (child["id"], UNKNOWN):
        r = await admin.patch(url, {"custodian_person_id": person})
        assert error(r) == (400, "invalid_person")
    for body in ({}, {"name": None}, {"currency": "IRT"}):
        assert (await admin.patch(url, body)).status_code == 422
    assert error(await bob.patch(url, {"name": "Mine"})) == NOT_ADMIN


async def test_unauthenticated(api: AuthApi) -> None:
    g = f"/v1/groups/{UNKNOWN}"
    for method, path in [
        ("GET", "/v1/groups"),
        ("GET", g),
        ("POST", g + "/leave"),
        ("GET", g + "/people"),
        ("DELETE", f"{g}/people/{UNKNOWN}"),
        ("GET", g + "/invites"),
        ("DELETE", f"{g}/invites/{UNKNOWN}"),
        ("GET", "/v1/me/invites"),
        ("POST", f"/v1/me/invites/{UNKNOWN}/accept"),
        ("POST", f"/v1/me/invites/{UNKNOWN}/decline"),
    ]:
        r = await api.client.request(method, path)
        assert error(r) == (401, "unauthenticated"), path


# ---------------------------------------------------------------- cross-group IDOR
async def test_no_access_to_another_group(users: Users) -> None:
    alice, mallory = await users.new("alice"), await users.new("mallory")
    a = await alice.create_group("A")
    b = await mallory.create_group("B")
    child = await alice.dependent(a)
    invite = await alice.code(a)
    ga = f"/v1/groups/{a['id']}"
    calls = [
        ("GET", "", None),
        ("PATCH", "", {"name": "x"}),
        ("POST", "/leave", None),
        ("GET", "/people", None),
        ("POST", "/dependents", {"display_name": "x", "weight_permille": 1}),
        ("PATCH", f"/people/{child['id']}", {"weight_permille": 1}),
        ("PATCH", f"/people/{a['my_person_id']}", {"role": "member"}),
        ("DELETE", f"/people/{child['id']}", None),
        ("DELETE", f"/people/{a['my_person_id']}", None),
        ("GET", "/invites", None),
        ("POST", "/invites", {}),
        ("DELETE", f"/invites/{invite['id']}", None),
        ("POST", "/phone-invites", {"phone": "09121111111"}),
    ]
    before = await alice.api.sql(
        "SELECT * FROM group_people UNION ALL SELECT * FROM group_people ORDER BY id"
    )
    for method, suffix, body in calls:
        real = await mallory.call(method, ga + suffix, body)
        unknown = await mallory.call(method, f"/v1/groups/{UNKNOWN}{suffix}", body)
        assert error(real) == NOT_FOUND, (method, suffix)
        assert real.content == unknown.content and unknown.status_code == 404
    # A body that fails validation still says nothing about the group.
    assert error(await mallory.patch(ga, {"nonsense": 1})) == NOT_FOUND

    # Ids of group A under the URL of the caller's own group B.
    gb = f"/v1/groups/{b['id']}"
    for method, suffix, body in [
        ("PATCH", f"/people/{child['id']}", {"weight_permille": 1}),
        ("PATCH", f"/people/{a['my_person_id']}", {"role": "member"}),
        ("DELETE", f"/people/{child['id']}", None),
        ("DELETE", f"/people/{a['my_person_id']}", None),
        ("DELETE", f"/invites/{invite['id']}", None),
    ]:
        assert error(await mallory.call(method, gb + suffix, body)) == NOT_FOUND, suffix
    # ... and as references inside a body.
    for response in [
        await mallory.patch(gb, {"custodian_person_id": a["my_person_id"]}),
        await mallory.person(b, b["my_person_id"], bearer_person_id=a["my_person_id"]),
        await mallory.post(
            gb + "/dependents",
            {"display_name": "x", "weight_permille": 1, "guardian_person_id": a["my_person_id"]},
        ),
    ]:
        assert error(response) == (400, "invalid_person")
    after = await alice.api.sql(
        "SELECT * FROM group_people UNION ALL SELECT * FROM group_people ORDER BY id"
    )
    assert [r for r in after if str(r[1]) == a["id"]] == [r for r in before if str(r[1]) == a["id"]]
    assert [i["id"] for i in (await alice.get(ga + "/invites")).json()] == [invite["id"]]
    assert [g["id"] for g in (await mallory.get("/v1/groups")).json()] == [b["id"]]


async def test_a_former_member_gets_404(users: Users) -> None:
    admin, bob, _, group, _, b, _ = await _household(users)
    assert (await admin.remove(group, b)).status_code == 204
    for suffix in ("", "/people", "/invites"):
        assert error(await bob.get(f"/v1/groups/{group['id']}{suffix}")) == NOT_FOUND
    assert (await bob.get("/v1/groups")).json() == []
    assert error(await admin.remove(group, b)) == NOT_FOUND  # already gone
    assert error(await admin.person(group, b, weight_permille=5)) == NOT_FOUND


# ---------------------------------------------------------------- people
async def test_people_order_privacy_and_avatars(api: AuthApi, users: Users) -> None:
    admin, bob, cleo, group, a, b, c = await _household(users)
    child = await bob.dependent(group, "Dana")
    assert (await admin.person(group, c, role="admin")).status_code == 200
    r = await bob.api.client.put(
        "/v1/me/avatar",
        files={"file": ("a.png", png_with_metadata(), "image/png")},
        headers=api.bearer(bob.tokens),
    )
    assert r.status_code == 200
    r = await cleo.get(f"/v1/groups/{group['id']}/people")
    listed = r.json()
    assert [p["id"] for p in listed] == [a, c, b, child["id"]]  # admins, members, dependents
    assert all(set(p) == PERSON_KEYS for p in listed)
    assert [p["is_me"] for p in listed] == [False, True, False, False]
    assert listed[2]["avatar_url"] and "avatars/" in listed[2]["avatar_url"]
    assert listed[3] == {**child, "is_me": False}
    assert listed[3]["role"] is None and listed[3]["avatar_url"] is None
    assert listed[3]["guardian_person_id"] == listed[3]["bearer_person_id"] == b
    for user in (admin, bob):
        assert user.phone not in r.text


async def test_deleted_account_shows_as_deleted_member(api: AuthApi, users: Users) -> None:
    """A deletion leaves every group; should a row ever remain active, nothing of it shows."""
    admin, bob, _, group, _, b, _ = await _household(users)
    await api.sql(
        "UPDATE users SET deleted_at = now(), display_name = 'leftover', "
        "avatar_key = 'avatars/11111111-1111-4111-8111-111111111111.jpg' "
        "WHERE id = CAST(:u AS uuid)",
        u=bob.id,
    )
    person = (await admin.people(group))[b]
    assert person["display_name"] is None and person["avatar_url"] is None


# ---------------------------------------------------------------- permission matrix
async def test_permissions_on_members(users: Users) -> None:
    admin, bob, cleo, group, a, b, c = await _household(users)
    for target in (a, b, c):  # of a member, a plain member changes only the own bearer
        for change in ({"weight_permille": 500}, {"role": "admin"}):
            assert error(await bob.person(group, target, **change)) == NOT_ADMIN
        if target != b:
            assert error(await bob.person(group, target, bearer_person_id=b)) == NOT_ADMIN
        for change in ({"display_name": "x"}, {"guardian_person_id": b}):
            assert error(await bob.person(group, target, **change)) == (400, "invalid_field")
            assert error(await admin.person(group, target, **change)) == (400, "invalid_field")
    assert error(await bob.remove(group, c)) == NOT_ADMIN
    assert error(await bob.remove(group, b)) == NOT_ADMIN  # leaving is POST /leave
    url = f"/v1/groups/{group['id']}/invites"
    assert error(await bob.get(url)) == NOT_ADMIN
    assert error(await bob.post(url, {})) == NOT_ADMIN
    assert error(await bob.delete(f"{url}/{UNKNOWN}")) == NOT_ADMIN
    assert error(await bob.phone_invite(group, "09121111111")) == NOT_ADMIN

    # Nothing else goes along with the own bearer.
    for extra in ({"weight_permille": 500}, {"role": "admin"}):
        assert error(await bob.person(group, b, bearer_person_id=c, **extra)) == NOT_ADMIN
    assert (await admin.people(group))[b]["bearer_person_id"] == b
    r = await bob.person(group, b, bearer_person_id=c)
    assert r.status_code == 200 and r.json()["bearer_person_id"] == c

    r = await admin.person(group, b, weight_permille=250, role="admin", bearer_person_id=b)
    assert r.status_code == 200
    assert (r.json()["weight_permille"], r.json()["role"], r.json()["bearer_person_id"]) == (
        250,
        "admin",
        b,
    )
    assert (await bob.remove(group, a)).status_code == 204  # now an admin


@pytest.mark.parametrize("payer", ["the admin", "a third member"])
async def test_an_admin_names_no_payer_for_another_member(users: Users, payer: str) -> None:
    admin, bob, _, group, a, b, c = await _household(users)
    bearer = a if payer == "the admin" else c
    refused = (403, "bearer_not_allowed")
    assert error(await admin.person(group, b, bearer_person_id=bearer)) == refused
    # Refused before any write, and also for a person who does not exist.
    r = await admin.person(group, b, weight_permille=1, role="admin", bearer_person_id=bearer)
    assert error(r) == refused
    assert error(await admin.person(group, b, bearer_person_id=UNKNOWN)) == refused
    person = (await admin.people(group))[b]
    assert (person["bearer_person_id"], person["weight_permille"], person["role"]) == (
        b,
        1000,
        "member",
    )
    # With a payer chosen by the member the admin still names no other one; the reset to self
    # is written.
    assert (await bob.person(group, b, bearer_person_id=c)).status_code == 200
    assert error(await admin.person(group, b, bearer_person_id=a)) == refused
    r = await admin.person(group, b, bearer_person_id=b)
    assert r.status_code == 200 and r.json()["bearer_person_id"] == b


@pytest.mark.parametrize("actor", ["guardian", "admin"])
async def test_the_bearer_of_a_dependent(users: Users, actor: str) -> None:
    admin, bob, cleo, group, a, b, c = await _household(users)
    user = bob if actor == "guardian" else admin
    refused = (403, "bearer_not_allowed")
    # Bob is paid by Cleo, so a child of Bob starts with Cleo.
    assert (await bob.person(group, b, bearer_person_id=c)).status_code == 200
    kid = (await bob.dependent(group))["id"]
    for bearer in (a, kid, UNKNOWN):
        assert error(await user.person(group, kid, bearer_person_id=bearer)) == refused
    r = await user.person(group, kid, weight_permille=1, bearer_person_id=a)
    assert error(r) == refused
    person = (await admin.people(group))[kid]
    assert (person["bearer_person_id"], person["weight_permille"]) == (c, 500)
    # The guardian passes the first rule, but pays through Cleo: no chain.
    assert error(await user.person(group, kid, bearer_person_id=b)) == (409, "bearer_chain")
    r = await user.person(group, kid, bearer_person_id=c)
    assert r.status_code == 200 and r.json()["bearer_person_id"] == c
    assert error(await cleo.person(group, kid, bearer_person_id=c)) == NOT_ADMIN


async def test_a_new_guardian_becomes_the_bearer(users: Users) -> None:
    admin, _, cleo, group, a, b, c = await _household(users)
    kid = (await admin.dependent(group, guardian_person_id=b))["id"]

    async def state() -> tuple[str, str]:
        person = (await admin.people(group))[kid]
        return person["guardian_person_id"], person["bearer_person_id"]

    # The same guardian again changes nothing.
    assert (await admin.person(group, kid, guardian_person_id=b)).status_code == 200
    assert await state() == (b, b)
    # The bearer is judged against the new guardian: the old one no longer qualifies.
    r = await admin.person(group, kid, guardian_person_id=c, bearer_person_id=b)
    assert error(r) == (403, "bearer_not_allowed")
    assert await state() == (b, b)
    assert (await admin.person(group, kid, guardian_person_id=c)).status_code == 200
    assert await state() == (c, c)
    # Under a new guardian who is paid by someone else the default is that payer.
    assert (await admin.person(group, kid, guardian_person_id=b)).status_code == 200
    dan = await users.new("dan")
    d = (await dan.join(admin, group))["my_person_id"]
    assert (await cleo.person(group, c, bearer_person_id=d)).status_code == 200
    assert (await admin.person(group, kid, guardian_person_id=c)).status_code == 200
    assert await state() == (c, d)
    # Naming the guardian instead of their payer would make a chain.
    assert (await admin.person(group, kid, guardian_person_id=b)).status_code == 200
    r = await admin.person(group, kid, guardian_person_id=c, bearer_person_id=c)
    assert error(r) == (409, "bearer_chain")
    assert await state() == (b, b)
    r = await admin.person(group, kid, guardian_person_id=c, bearer_person_id=d)
    assert r.status_code == 200
    assert await state() == (c, d)


async def _bearers(viewer: User, group: dict, *ids: str) -> list[str]:
    people = await viewer.people(group)
    return [people[i]["bearer_person_id"] for i in ids]


async def test_the_household_follows_its_payer(users: Users) -> None:
    admin, bob, cleo, group, a, b, c = await _household(users)
    # Bob pays for two own children: they do not hold Bob back (no chain).
    first = (await bob.dependent(group, "one"))["id"]
    second = (await bob.dependent(group, "two"))["id"]
    others = (await cleo.dependent(group, "other"))["id"]
    r = await bob.person(group, b, bearer_person_id=c)
    assert r.status_code == 200, r.text
    assert await _bearers(admin, group, b, first, second, others) == [c, c, c, c]
    assert await _bearers(admin, group, c) == [c]
    # From one payer straight to another.
    assert (await bob.person(group, b, bearer_person_id=a)).status_code == 200
    assert await _bearers(admin, group, b, first, second, others) == [a, a, a, c]
    # Repeating the value moves nothing; the reset brings the own children back.
    assert (await bob.person(group, b, bearer_person_id=a)).status_code == 200
    assert await _bearers(admin, group, first, second) == [a, a]
    assert (await bob.person(group, b, bearer_person_id=b)).status_code == 200
    assert await _bearers(admin, group, b, first, second, others) == [b, b, b, c]


async def test_a_reset_moves_only_the_guarded_dependents(users: Users) -> None:
    admin, bob, cleo, group, a, b, c = await _household(users)
    mine = (await bob.dependent(group, "mine"))["id"]
    theirs = (await cleo.dependent(group, "theirs"))["id"]
    for user, person in ((bob, b), (cleo, c)):
        assert (await user.person(group, person, bearer_person_id=a)).status_code == 200
    assert (await bob.person(group, b, bearer_person_id=b)).status_code == 200
    assert await _bearers(admin, group, mine, theirs) == [b, a]


async def test_an_admins_reset_brings_the_guarded_dependents_back(users: Users) -> None:
    admin, bob, cleo, group, a, b, c = await _household(users)
    mine = (await bob.dependent(group, "mine"))["id"]
    theirs = (await cleo.dependent(group, "theirs"))["id"]
    for user, person in ((bob, b), (cleo, c)):
        assert (await user.person(group, person, bearer_person_id=a)).status_code == 200
    assert (await admin.person(group, b, bearer_person_id=b)).status_code == 200
    assert await _bearers(admin, group, b, mine, c, theirs) == [b, b, a, a]


async def test_a_dependent_of_another_guardian_does_not_move(api: AuthApi, users: Users) -> None:
    """Only a leftover value makes a member pay for it without paying for its guardian."""
    admin, bob, cleo, group, a, b, c = await _household(users)
    theirs = (await cleo.dependent(group))["id"]
    await api.sql(
        "UPDATE group_people SET bearer_person_id = CAST(:b AS uuid) WHERE id = CAST(:d AS uuid)",
        b=b,
        d=theirs,
    )
    assert error(await bob.person(group, b, bearer_person_id=a)) == (409, "bearer_chain")
    assert await _bearers(admin, group, b, theirs) == [b, b]


async def test_an_admin_hands_no_dependent_to_their_own_household(users: Users) -> None:
    admin, bob, cleo, group, a, b, c = await _household(users)
    kid = (await bob.dependent(group))["id"]
    assert (await cleo.person(group, c, bearer_person_id=a)).status_code == 200
    refused = (403, "guardian_not_allowed")
    for extra in ({}, {"bearer_person_id": a}, {"display_name": "Mine"}):
        assert error(await admin.person(group, kid, guardian_person_id=c, **extra)) == refused
    person = (await admin.people(group))[kid]
    assert (person["guardian_person_id"], person["bearer_person_id"], person["display_name"]) == (
        b,
        b,
        "Child",
    )
    # The guardian's own choice is not refused, also when the guardian is an admin.
    r = await bob.person(group, kid, guardian_person_id=c)
    assert r.status_code == 200, r.text
    assert await _bearers(admin, group, kid) == [a]
    own = (await admin.dependent(group))["id"]
    assert (await admin.person(group, own, guardian_person_id=c)).status_code == 200
    assert await _bearers(admin, group, own) == [a]


@pytest.mark.parametrize("how", ["leave", "removal", "deletion"])
async def test_the_dependents_of_a_gone_payer_go_to_the_guardians_payer(
    api: AuthApi, users: Users, how: str
) -> None:
    admin, bob, cleo, group, a, b, c = await _household(users)
    dan = await users.new("dan")
    d = (await dan.join(admin, group))["my_person_id"]
    # Cleo and the child are paid by Bob.
    cleos = (await cleo.dependent(group, "ck"))["id"]
    assert (await cleo.person(group, c, bearer_person_id=b)).status_code == 200
    # Dan is paid by the admin; a leftover value still has Dan's child paid by Bob.
    dans = (await dan.dependent(group, "dk"))["id"]
    assert (await dan.person(group, d, bearer_person_id=a)).status_code == 200
    await api.sql(
        "UPDATE group_people SET bearer_person_id = CAST(:b AS uuid) WHERE id = CAST(:d AS uuid)",
        b=b,
        d=dans,
    )
    if how == "leave":
        assert (await bob.leave(group)).status_code == 204
    elif how == "removal":
        assert (await admin.remove(group, b)).status_code == 204
    else:
        assert (await bob.delete_account()).status_code == 204
    assert await _bearers(admin, group, c, cleos, d, dans) == [c, c, a, a]


async def test_a_member_who_pays_for_a_member_still_cannot_name_a_payer(users: Users) -> None:
    admin, bob, cleo, group, a, b, c = await _household(users)
    kid = (await bob.dependent(group))["id"]
    assert (await cleo.person(group, c, bearer_person_id=b)).status_code == 200
    assert error(await bob.person(group, b, bearer_person_id=a)) == (409, "bearer_chain")
    assert await _bearers(admin, group, b, c, kid) == [b, b, b]  # nothing moved


async def test_an_admin_repeating_a_payer_changes_nothing(users: Users) -> None:
    admin, bob, _, group, _, b, c = await _household(users)
    kid = (await bob.dependent(group))["id"]
    assert (await bob.person(group, b, bearer_person_id=c)).status_code == 200
    r = await admin.person(group, b, bearer_person_id=c)
    assert r.status_code == 200 and r.json()["bearer_person_id"] == c
    r = await admin.person(group, b, bearer_person_id=c, weight_permille=750)
    assert r.status_code == 200 and r.json()["weight_permille"] == 750
    assert await _bearers(admin, group, b, kid) == [c, c]
    # A member who is not an admin still changes nothing of another member.
    assert error(await bob.person(group, c, bearer_person_id=c)) == NOT_ADMIN


async def test_an_admin_never_takes_over_as_guardian(users: Users) -> None:
    admin, bob, cleo, group, a, b, c = await _household(users)
    kid = (await bob.dependent(group))["id"]
    refused = (403, "guardian_not_allowed")
    for extra in ({}, {"bearer_person_id": a}, {"display_name": "Mine"}):
        assert error(await admin.person(group, kid, guardian_person_id=a, **extra)) == refused
    person = (await admin.people(group))[kid]
    assert (person["guardian_person_id"], person["bearer_person_id"], person["display_name"]) == (
        b,
        b,
        "Child",
    )
    # Handing the dependent to someone else stays an admin's right.
    assert (await admin.person(group, kid, guardian_person_id=c)).status_code == 200
    assert error(await bob.person(group, kid, guardian_person_id=b)) == NOT_ADMIN
    # The guardian hands over, also to the admin, and may not take it back.
    r = await cleo.person(group, kid, guardian_person_id=a)
    assert r.status_code == 200, r.text
    assert (r.json()["guardian_person_id"], r.json()["bearer_person_id"]) == (a, a)
    assert error(await cleo.person(group, kid, guardian_person_id=c)) == NOT_ADMIN
    # An admin who is the guardian may say so again.
    assert (await admin.person(group, kid, guardian_person_id=a)).status_code == 200
    # A second admin cannot take it either.
    assert (await admin.person(group, b, role="admin")).status_code == 200
    assert error(await bob.person(group, kid, guardian_person_id=b)) == refused


async def test_permissions_on_dependents(users: Users) -> None:
    admin, bob, cleo, group, a, b, c = await _household(users)
    child = await bob.dependent(group)
    pid = child["id"]
    # Neither admin nor guardian.
    for change in ({"display_name": "x"}, {"weight_permille": 1}, {"bearer_person_id": c}):
        assert error(await cleo.person(group, pid, **change)) == NOT_ADMIN
    assert error(await cleo.remove(group, pid)) == NOT_ADMIN
    # The guardian.
    r = await bob.person(group, pid, display_name=" Dee ", weight_permille=750, bearer_person_id=b)
    assert r.status_code == 200
    assert (r.json()["display_name"], r.json()["weight_permille"]) == ("Dee", 750)
    assert r.json()["bearer_person_id"] == b
    assert error(await cleo.person(group, pid, guardian_person_id=c)) == NOT_ADMIN
    for user in (bob, admin):
        assert error(await user.person(group, pid, role="member")) == (400, "invalid_field")
    assert error(await bob.person(group, pid, display_name="  ")) == (400, "invalid_display_name")
    # The admin.
    r = await admin.person(group, pid, guardian_person_id=c, display_name="Dina")
    assert r.status_code == 200 and r.json()["guardian_person_id"] == c
    assert error(await bob.person(group, pid, weight_permille=1)) == NOT_ADMIN
    for bad in (pid, UNKNOWN):
        assert error(await admin.person(group, pid, guardian_person_id=bad)) == (
            400,
            "invalid_person",
        )
    assert (await cleo.remove(group, pid)).status_code == 204  # the new guardian
    other = await bob.dependent(group)
    assert (await admin.remove(group, other["id"])).status_code == 204
    assert set(await admin.people(group)) == {a, b, c}


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"display_name": None},
        {"weight_permille": None},
        {"weight_permille": 1001},
        {"weight_permille": 1.5},
        {"bearer_person_id": None},
        {"bearer_person_id": "x"},
        {"role": "owner"},
        {"role": None},
        {"guardian_person_id": None},
        {"user_id": UNKNOWN},
    ],
)
async def test_person_update_schema(users: Users, body: dict) -> None:
    admin = await users.new()
    group = await admin.create_group()
    r = await admin.patch(f"/v1/groups/{group['id']}/people/{group['my_person_id']}", body)
    assert r.status_code == 422


async def test_dependent_create_rules(users: Users) -> None:
    admin, bob, _, group, a, b, c = await _household(users)
    url = f"/v1/groups/{group['id']}/dependents"
    base = {"display_name": "Kid", "weight_permille": 500}
    assert error(await bob.post(url, {**base, "guardian_person_id": c})) == NOT_ADMIN
    assert (await bob.dependent(group, guardian_person_id=b))["guardian_person_id"] == b
    assert (await admin.dependent(group, guardian_person_id=c))["guardian_person_id"] == c
    kid = await admin.dependent(group)
    assert kid["guardian_person_id"] == kid["bearer_person_id"] == a
    for guardian in (kid["id"], UNKNOWN):
        r = await admin.post(url, {**base, "guardian_person_id": guardian})
        assert error(r) == (400, "invalid_person")
    r = await bob.post(url, {**base, "display_name": f"a{chr(0x202E)}b"})
    assert error(r) == (400, "invalid_display_name")
    for bad in ({"display_name": "x"}, {**base, "guardian_person_id": None}, {**base, "x": 1}):
        assert (await bob.post(url, bad)).status_code == 422
    # A guardian whose share someone else pays: the child's goes to the same payer, no chain.
    dan = await users.new("dan")
    d = (await dan.join(admin, group))["my_person_id"]
    assert (await dan.person(group, d, bearer_person_id=a)).status_code == 200
    kid = await dan.dependent(group)
    assert (kid["guardian_person_id"], kid["bearer_person_id"]) == (d, a)


async def test_an_admin_creates_no_dependent_they_would_pay_for(users: Users) -> None:
    admin, bob, cleo, group, a, b, c = await _household(users)
    assert (await bob.person(group, b, bearer_person_id=a)).status_code == 200
    before = await admin.people(group)
    url = f"/v1/groups/{group['id']}/dependents"
    body = {"display_name": "Kid", "weight_permille": 500, "guardian_person_id": b}
    assert error(await admin.post(url, body)) == (403, "guardian_not_allowed")
    assert await admin.people(group) == before
    # The guardian's own choice: the same dependent, paid by the admin.
    kid = await bob.dependent(group, "Kid")
    assert (kid["guardian_person_id"], kid["bearer_person_id"]) == (b, a)
    # A guardian the admin does not pay for.
    kid = await admin.dependent(group, guardian_person_id=c)
    assert (kid["guardian_person_id"], kid["bearer_person_id"]) == (c, c)


async def test_bearer_rules(users: Users) -> None:
    admin, bob, cleo, group, a, b, c = await _household(users)
    kid = await admin.dependent(group)
    chain = (409, "bearer_chain")
    # b is paid by c.
    assert (await bob.person(group, b, bearer_person_id=c)).status_code == 200
    # a would be paid by b, who does not pay their own share.
    assert error(await admin.person(group, a, bearer_person_id=b)) == chain
    # c pays b, so c cannot get another bearer.
    assert error(await cleo.person(group, c, bearer_person_id=a)) == chain
    # a pays only the own child, who moves along and back.
    assert (await admin.person(group, a, bearer_person_id=c)).status_code == 200
    assert await _bearers(admin, group, a, kid["id"]) == [c, c]
    assert (await admin.person(group, a, bearer_person_id=a)).status_code == 200
    for bad in (kid["id"], UNKNOWN):
        r = await bob.person(group, b, bearer_person_id=bad)
        assert error(r) == (400, "invalid_person")
    # Back to the own share is always allowed.
    assert (await cleo.person(group, c, bearer_person_id=c)).status_code == 200
    assert (await admin.person(group, b, bearer_person_id=b)).status_code == 200
    people = await admin.people(group)
    assert [people[p]["bearer_person_id"] for p in (a, b, c, kid["id"])] == [a, b, c, a]


async def test_parallel_bearer_changes_make_no_chain(users: Users) -> None:
    _, bob, cleo, group, _, b, c = await _household(users)
    results = await asyncio.gather(
        bob.person(group, b, bearer_person_id=c), cleo.person(group, c, bearer_person_id=b)
    )
    assert sorted(r.status_code for r in results) == [200, 409]


# ---------------------------------------------------------------- last admin, leaving, removal
async def test_last_admin(users: Users) -> None:
    admin, bob, _, group, a, b, _ = await _household(users)
    last = (409, "last_admin")
    assert error(await admin.leave(group)) == last
    assert error(await admin.person(group, a, role="member")) == last
    assert error(await admin.remove(group, a)) == last
    assert (await admin.person(group, a, role="admin")).status_code == 200
    assert (await admin.person(group, b, role="admin")).status_code == 200
    assert (await admin.person(group, a, role="member")).status_code == 200
    assert error(await bob.leave(group)) == last
    assert (await bob.person(group, a, role="admin")).status_code == 200
    assert (await bob.remove(group, b)).status_code == 204  # not the last: removes themself
    assert (await admin.get(f"/v1/groups/{group['id']}")).json()["member_count"] == 2


async def test_two_admins_leaving_at_once(users: Users) -> None:
    admin, bob, _, group, _, b, _ = await _household(users)
    await admin.person(group, b, role="admin")
    results = await asyncio.gather(admin.leave(group), bob.leave(group))
    assert sorted(r.status_code for r in results) == [204, 409]


async def test_sole_member_may_leave_and_the_invites_die(api: AuthApi, users: Users) -> None:
    admin, other = await users.new(), await users.new()
    group = await admin.create_group()
    await admin.dependent(group)
    code = (await admin.code(group))["code"]
    assert (await admin.phone_invite(group, other.phone)).status_code == 202
    assert (await admin.leave(group)).status_code == 204
    assert (await admin.get("/v1/groups")).json() == []
    assert (await other.get("/v1/me/invites")).json() == []
    r = await other.post("/v1/invites/accept", {"code": code})
    assert error(r) == (404, "invalid_invite")
    assert await api.sql("SELECT count(*) FROM group_people WHERE left_at IS NULL") == [(0,)]
    assert await api.sql("SELECT count(*) FROM group_invites WHERE revoked_at IS NULL") == [(0,)]
    assert await api.sql("SELECT count(*) FROM group_people") == [(2,)]  # rows stay


@pytest.mark.parametrize("by_removal", [False, True])
async def test_leave_and_removal_cascade(api: AuthApi, users: Users, by_removal: bool) -> None:
    admin, bob, cleo, group, a, b, c = await _household(users)
    bobs_kid = await bob.dependent(group, "bk")
    # Bob pays for Cleo, for Cleo's child and for Dan.
    assert (await cleo.person(group, c, bearer_person_id=b)).status_code == 200
    cleos_kid = await cleo.dependent(group, "ck")
    assert cleos_kid["bearer_person_id"] == b
    dan = await users.new("dan")
    d = (await dan.join(admin, group))["my_person_id"]
    assert (await dan.person(group, d, bearer_person_id=b)).status_code == 200
    await admin.patch(f"/v1/groups/{group['id']}", {"custodian_person_id": b})

    if by_removal:
        assert (await admin.remove(group, b)).status_code == 204
    else:
        assert (await bob.leave(group)).status_code == 204
    people = await admin.people(group)
    assert set(people) == {a, c, d, cleos_kid["id"]}
    assert people[d]["bearer_person_id"] == d
    assert people[c]["bearer_person_id"] == c
    assert people[cleos_kid["id"]]["bearer_person_id"] == c  # its guardian pays again
    after = (await admin.get(f"/v1/groups/{group['id']}")).json()
    assert after["custodian_person_id"] is None
    assert (after["member_count"], after["people_count"]) == (3, 4)
    left = await api.sql("SELECT id::text FROM group_people WHERE left_at IS NOT NULL ORDER BY 1")
    assert [r[0] for r in left] == sorted([b, bobs_kid["id"]])
    # Joining again makes a new row.
    again = await bob.join(admin, group)
    assert again["my_person_id"] != b and again["people_count"] == 5


# ---------------------------------------------------------------- account deletion
async def test_account_deletion_leaves_groups_and_promotes(api: AuthApi, users: Users) -> None:
    admin, bob, cleo, group, a, b, c = await _household(users)
    kid = await admin.dependent(group)
    assert (await bob.person(group, b, bearer_person_id=a)).status_code == 200
    solo = await admin.create_group("solo")
    theirs = await cleo.create_group("cleo's")
    await admin.join(cleo, theirs)
    assert (await admin.delete_account()).status_code == 204

    people = await bob.people(group)
    assert set(people) == {b, c}
    assert people[b]["role"] == "admin"  # joined before cleo
    assert people[c]["role"] == "member" and people[b]["bearer_person_id"] == b
    assert (await cleo.get(f"/v1/groups/{theirs['id']}")).json()["member_count"] == 1
    active = "SELECT count(*) FROM group_people WHERE left_at IS NULL AND group_id = :g"
    assert await api.sql(active, g=solo["id"]) == [(0,)]
    gone = "SELECT count(*) FROM group_people WHERE left_at IS NOT NULL AND id = :p"
    assert await api.sql(gone, p=kid["id"]) == [(1,)]


async def test_deletion_does_not_promote_when_another_admin_stays(users: Users) -> None:
    admin, bob, cleo, group, _, b, c = await _household(users)
    await admin.person(group, c, role="admin")
    assert (await admin.delete_account()).status_code == 204
    people = await cleo.people(group)
    assert (people[b]["role"], people[c]["role"]) == ("member", "admin")


async def test_a_failed_deletion_keeps_the_memberships(api: AuthApi, users: Users) -> None:
    admin, _, _, group, a, _, _ = await _household(users)
    r = await admin.post("/v1/me/delete", {"password": "wrong password"})
    assert r.status_code == 403
    assert (await admin.people(group))[a]["role"] == "admin"


# ---------------------------------------------------------------- export
async def test_export_contains_own_groups_only(users: Users) -> None:
    admin, bob, cleo, group, _, b, _ = await _household(users)
    await bob.dependent(group, "Bob's kid", 250)
    await cleo.dependent(group, "Cleo's kid")
    old = await bob.create_group("Old", my_weight_permille=750)
    assert (await bob.leave(old)).status_code == 204
    await admin.create_group("Not Bob's")

    r = await bob.get("/v1/me/export")
    assert r.status_code == 200
    first, second = r.json()["groups"]
    assert set(first) == {
        "group_id",
        "group_name",
        "role",
        "weight_permille",
        "joined_at",
        "left_at",
        "dependents",
    }
    assert (first["group_id"], first["role"], first["left_at"]) == (group["id"], "member", None)
    assert first["dependents"] == [
        {"display_name": "Bob's kid", "weight_permille": 250, "left_at": None}
    ]
    assert (second["group_name"], second["role"], second["weight_permille"]) == (
        "Old",
        "admin",
        750,
    )
    assert second["left_at"] is not None and second["dependents"] == []
    for other in ("Cleo's kid", "Not Bob's", admin.phone, cleo.phone, admin.id, cleo.id):
        assert other not in r.text

    assert (await bob.leave(group)).status_code == 204
    left = (await bob.get("/v1/me/export")).json()["groups"][0]
    assert left["left_at"] and left["dependents"][0]["left_at"]


# ---------------------------------------------------------------- limits
async def test_group_create_rate_limit(users: Users) -> None:
    admin = await users.new()
    for _ in range(10):
        await admin.create_group()
    r = await admin.post("/v1/groups", {"name": "x"})
    assert error(r) == (429, "rate_limited") and int(r.headers["retry-after"]) > 0
    await (await users.new()).create_group()  # per user


async def test_group_create_is_503_when_redis_is_down(api: AuthApi, users: Users) -> None:
    admin = await users.new()
    api.server.connected = False
    assert error(await admin.post("/v1/groups", {"name": "x"})) == (503, "unavailable")
    assert await api.sql("SELECT count(*) FROM groups") == [(0,)]


async def _seed_groups(api: AuthApi, user: User, count: int) -> None:
    await api.sql(
        "WITH g AS (INSERT INTO groups (name, created_by_user_id) "
        "SELECT 'seed', CAST(:u AS uuid) FROM generate_series(1, :n) RETURNING id), "
        "p AS (SELECT gen_random_uuid() AS pid, id FROM g) "
        "INSERT INTO group_people (id, group_id, kind, user_id, role, weight_permille, "
        "bearer_person_id) SELECT pid, id, 'member', CAST(:u AS uuid), 'admin', 1000, pid FROM p",
        u=user.id,
        n=count,
    )


async def test_30_groups_per_user(api: AuthApi, users: Users) -> None:
    admin, other = await users.new(), await users.new()
    group = await other.create_group()
    await _seed_groups(api, admin, 29)
    last = await admin.create_group()
    limit = (409, "limit_reached")
    assert error(await admin.post("/v1/groups", {"name": "x"})) == limit
    code = (await other.code(group, 1))["code"]
    assert error(await admin.post("/v1/invites/accept", {"code": code})) == limit
    await other.phone_invite(group, admin.phone)
    ((invite,),) = await api.sql("SELECT id::text FROM group_invites WHERE kind = 'phone'")
    assert error(await admin.post(f"/v1/me/invites/{invite}/accept")) == limit
    assert (await admin.leave(last)).status_code == 204
    # Neither refused attempt used the invite.
    assert (await admin.post("/v1/invites/accept", {"code": code})).status_code == 200


async def test_30_groups_holds_under_parallel_creates(api: AuthApi, users: Users) -> None:
    admin = await users.new()
    await _seed_groups(api, admin, 28)
    results = await asyncio.gather(*[admin.post("/v1/groups", {"name": "x"}) for _ in range(5)])
    assert sorted(r.status_code for r in results) == [201, 201, 409, 409, 409]


async def test_100_people_per_group(api: AuthApi, users: Users) -> None:
    admin, other = await users.new(), await users.new()
    group = await admin.create_group()
    code = (await admin.code(group))["code"]
    await api.sql(
        "INSERT INTO group_people (group_id, kind, display_name, weight_permille, "
        "bearer_person_id, guardian_person_id) SELECT CAST(:g AS uuid), 'dependent', 'd', 1, "
        "CAST(:p AS uuid), CAST(:p AS uuid) FROM generate_series(1, 98)",
        g=group["id"],
        p=group["my_person_id"],
    )
    last = await admin.dependent(group)
    limit = (409, "limit_reached")
    r = await admin.post(
        f"/v1/groups/{group['id']}/dependents", {"display_name": "x", "weight_permille": 1}
    )
    assert error(r) == limit
    assert error(await other.post("/v1/invites/accept", {"code": code})) == limit
    assert (await admin.remove(group, last["id"])).status_code == 204
    assert (await other.post("/v1/invites/accept", {"code": code})).status_code == 200
