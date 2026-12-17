# 0004. Groups, households, dependents, weights and invites

- Status: Accepted
- Date: 2026-11-25

## Context

Epic E2 adds the group: a circle of friends with one currency, one ledger and one fund
(ledger and fund arrive in E5). The spec needs people with and without accounts (children,
a spouse without a phone), a member who pays for others (a household), share weights below
one, two roles, and invites. Group data must stay inside the group: a member of one group
must not read or change another group's rows, and the API must not reveal whether a phone
number has an account (ADR-0002 accepted that only for sign-up).

Postgres row-level security is the second enforcement layer (ADR-0001). The `users` table
is visible only to its own row (ADR-0002), so a member cannot read other members' names
through it.

## Decision

### Data model

We will add three tables, all with `FORCE ROW LEVEL SECURITY`:

- `groups(id, name, currency, custodian_person_id, created_by_user_id, created_at)`.
  `currency` is `IRT` (toman, integer amounts) in v1.
- `group_people(id, group_id, kind, user_id, display_name, role, weight_permille,
  bearer_person_id, guardian_person_id, joined_at, left_at)`. One row per participant:
  - `kind = member`: has `user_id`, `role` in (`admin`, `member`), `display_name` NULL (the
    name comes from `users`), `guardian_person_id` NULL.
  - `kind = dependent`: no `user_id`, no `role`, own `display_name`, `guardian_person_id`
    set to an active member.
  - `weight_permille` is an integer 1..1000 (adult 1000; the app offers 1000/750/500/250).
  - `bearer_person_id` is the person who pays this person's share; it equals `id` for
    someone who bears their own share. A household is a bearer plus everyone pointing at
    them. A bearer must be an active member who bears their own share, so there are no
    chains (409 `bearer_chain`). A dependent's bearer starts as its guardian's bearer.
  - Leaving or removal sets `left_at`; rows are never deleted because the E5 ledger will
    reference them. A user has at most one active row per group (partial unique index).
- `group_invites(id, group_id, kind, code_hash, phone, max_uses, uses, created_by_person_id,
  expires_at, revoked_at, declined_at, created_at)`.
  - `kind = code`: 10 Crockford base32 characters (50 bits) from `secrets`, stored only as
    HMAC-SHA256 with a server key, valid 7 days, `max_uses` 1..50.
  - `kind = phone`: an E.164 number, valid 30 days, one use; re-inviting refreshes it.

Events (E3) and the ledger (E5) copy weight and bearer into each attendance when an event
is finalized, so later edits in the group do not change finished events.

### Who may do what

The creator is the first admin. Admins rename the group, set the custodian, invite,
revoke invites, change roles, weights and bearers, and remove people. A member manages the
dependents they guard (name, weight, bearer, removal). A member's own name and photo are
changed through `/v1/me`. The last admin cannot leave or be demoted while other members
remain (409 `last_admin`); when the last admin deletes their account, the longest-standing
member becomes admin. When a member leaves or is removed, their dependents leave too and
other members they bore bear their own share again (for dependents see R11 below).

Amended 2026-11-26 (DONG-53): who may name a bearer is narrower than the paragraph above.
The effective bearer of an attending person sees the event (ADR-0005), so an admin could
otherwise make themself the payer of a member only to read that member's events. A request
outside these rules answers 403 `bearer_not_allowed` and writes nothing:

- **R1.** Only a member sets their own live bearer to someone else (any eligible bearer), or
  back to themself. A member who is not an admin may change this one field of their own row
  and nothing else; weight and role stay admin-only.
- **R2.** An admin who is not that member may only reset the member's bearer to the member.
  Sending the current value again changes nothing and is accepted.
- **R3.** A dependent's bearer, set by the guardian or an admin, is the guardian or the
  guardian's current bearer. A request that changes the guardian is judged against the new
  guardian.
- **R6.** The household follows its payer. When a member changes their own bearer, the same
  transaction moves to the new bearer the active dependents that member guards who are paid by
  the member or by the previous bearer; on a reset those come back to the member. Dependents
  of another guardian never move. Why: a parent who pays for an own child could otherwise
  never name a payer (the chain rule), and a former payer would keep seeing the child's
  events.
- **R7.** A dependent's default bearer is its guardian's bearer (the guardian when they bear
  their own share). A change of guardian without a bearer in the request sets that default,
  so it never makes a chain.
- **R8.** The current guardian or an admin may change a dependent's guardian to an active
  member, but an admin who is not already the guardian never names themself (403
  `guardian_not_allowed`). Why: the guardian decides the bearer, so taking that role would
  reopen the way to a dependent's events that R1 to R3 close.
- **R9.** An admin who is not the current guardian cannot change the guardian when the
  dependent's resulting bearer would be that admin, for example by handing it to a member who
  has the admin as payer (403 `guardian_not_allowed`). Why: the same way to the events as in
  R8, one step removed. The current guardian's own hand-over is not restricted.
  Amended 2026-11-27 (DONG-54): R9 also covers creating a dependent. An admin cannot create a
  dependent for another guardian when its resulting bearer (R7) would be that admin (403
  `guardian_not_allowed`, nothing written). A guardian creating their own dependent is not
  restricted.
- **R10.** An admin's reset of a member's bearer (R2) moves the dependents back as the
  member's own reset does (R6), so the former payer stops seeing their events.
- **R11.** When a payer leaves, is removed or deletes their account, every other active
  dependent they paid for gets its guardian's bearer (R7), not its own share. Members they
  paid for bear their own share.

The chain rule applies after these, judged on the result including the dependents that move
(409 `bearer_chain`). Stored values are not migrated.

Amended 2026-12-16 (DONG-135, [ADR-0017](0017-bearer-consent.md)): the named person consents.

- **R1.** A member still asks alone, but their bearer becomes another member only when that member
  accepts the request. Back to themself stays immediate.
- **R2.** The reset to the member is also allowed to the member's current bearer, for that single
  field: a payer can stop paying.
- **R6.** The dependents move at the accept, in the same transaction, and back at any reset.
- **R7.** Unchanged for the value; it takes effect when the new guardian accepts.
- **R8.** A change of guardian is a request to the new guardian. R8 is judged at the request and
  again at the accept.
- **R9.** Judged at the request and again at the accept, against the person who asked. A dependent
  an admin creates for another guardian is created under the admin, with a pending request to that
  guardian.

### Isolation

- The `opendong_app` policy on each of the three tables is
  `USING (group_id = app_current_group_id() AND app_is_group_member())` with the same
  `WITH CHECK` (for `groups` the column is `id`). `app_current_group_id()` already uses
  `NULLIF`, so an empty setting matches nothing. As in migration 0002, a separate policy
  `TO opendong_owner` lets the `SECURITY DEFINER` functions (which run as the owner) see
  rows despite `FORCE ROW LEVEL SECURITY`.
- `app_is_group_member()` is a `STABLE SECURITY DEFINER` function returning whether
  `app_current_user_id()` has an active `kind = member` row in `app_current_group_id()`. So
  even a route that opens `tenant_session(user, group)` for the wrong group sees no rows.
- The API still checks membership before opening a group session and answers 404
  `not_found` for a group that does not exist and for one the caller is not in.
- Steps that happen before the caller is a member, or across groups, go through narrow
  `SECURITY DEFINER` functions. Each is owned by `opendong_owner`, has
  `SET search_path = pg_catalog, public`, schema-qualifies every table, reads the caller
  only from `app_current_user_id()` (never from an argument), is `REVOKE`d from `PUBLIC`
  and `GRANT EXECUTE`d only to `opendong_app`:
  - `group_create(name, weight)`: inserts the group and the creator's admin row.
  - `my_group_memberships()`: the caller's active groups with person id and role.
  - `group_member_profiles()`: for `app_current_group_id()`, and only when
    `app_is_group_member()`, the members' person id, display name, avatar key and deleted
    flag. No phone, email, card or IBAN.
  - `invite_code_lookup(code_hash)` and `invite_code_redeem(code_hash)`: preview and join;
    the redeem locks the invite row, checks expiry, revocation and `uses < max_uses`,
    increments `uses` and inserts the member row in one transaction.
  - `my_phone_invites()`, `phone_invite_accept(id)`, `phone_invite_decline(id)`: match the
    caller's own phone from `users` inside the function.
- Amended 2026-11-28 (DONG-61, owner decision): the server is unchanged, it still stores
  only the HMAC and returns a code once, in the create answer. The **creating device** keeps
  a copy in its Keystore-backed secure storage (one entry mapping invite id to group id and
  code), so that its user can see, copy and share an active code again; other devices only
  see that the invite exists. The copy is deleted on logout, session expiry and revocation
  from that device. An invite that ended in any other way (expired, used up, revoked
  elsewhere) loses its copy the next time that device loads the group's active invite list;
  until then it can outlive the invite, as can the codes of a group the user has left (until
  logout). A code is never written when the session ended while it was being created, and is
  never logged. Logout deletes the codes before the tokens, and every new login (log in,
  sign-up, password recovery; not a token refresh) also removes any copy left over, for
  example by an app killed during a logout, so another account does not inherit it. If
  storage refuses both to delete and to overwrite the copy, the login still succeeds and the
  app does not read the copy while it keeps running; that memory is lost on a restart.
- Phone invites answer 202 whether or not the number has an account. Wrong, expired,
  revoked and used-up codes all answer 404 `invalid_invite`; failed codes are limited per
  user and per IP in Redis (fail closed, as in ADR-0002).
- Size limits stop abuse: 30 active groups per user, 100 active people per group, 20
  active invite codes per group. Phone invites are not counted, so their 202 never depends
  on the group's other invites; the limit of 20 per group per day bounds them.
- Invites created by an admin are revoked when that admin leaves, is removed or is demoted.

### Privacy toward other members

Group members see each other's display name and photo (presigned, at most 5 minutes) and
the people list. Phone numbers, emails, cards and IBANs stay private; card and IBAN become
visible to debtors in E5 (DONG-37). The data export lists the user's memberships and the
dependents they guard.

## Consequences

- Two layers protect group data: the route's membership check and RLS with a membership
  test. A forgotten check in a route returns nothing instead of another group's rows.
- `app_is_group_member()` runs in every policy; it is a primary-key lookup on a small
  table and `STABLE`, so the cost is low. If it shows up in profiles, the membership can be
  cached in a session setting by `tenant_session`.
- Nine `SECURITY DEFINER` functions must stay minimal; any new column they return needs a
  security review (global gate, checklist items 1 to 4).
- Dependents have no login; a child who later gets an account is added as a new member and
  the dependent row is removed. Merging the two histories is future work.
- Invite links that open the app (verified domain deep links) wait for E14; until then the
  code is shared as text.

## Alternatives considered

- **Policies on `group_id` only, membership checked only in routes:** one missed check
  would expose a group. Adding the membership function costs little.
- **A membership subquery directly in each policy:** a policy on `group_people` that reads
  `group_people` recurses; a `SECURITY DEFINER` helper avoids that.
- **Separate tables for members and dependents:** two shapes for the same ledger
  participant; E5 would need a union everywhere.
- **Bearer chains (A pays for B who pays for C):** harder to explain and to compute; a
  household with one payer covers the real cases.
- **Invite by phone answering "no such user":** reveals accounts; rejected.
- **Readable stored invite codes (show again later):** a database leak would hand out
  working codes; admins create a new code instead. (The device copy of the 2026-11-28
  amendment does not change this: the server still cannot show a code again.)
