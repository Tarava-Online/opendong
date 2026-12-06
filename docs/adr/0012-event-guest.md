# 0012. Event guest with an account

- Status: Proposed (DONG-113, design only: no code and no migration come with it). The owner decided
  open questions 1, 3 and 5 on 2026-12-06, as recommended; the rest waits for acceptance.
- Date: 2026-12-06
- Amends: [0004](0004-groups-households-invites.md) (a second kind of invite, for one event),
  [0005](0005-events-attendance-lifecycle.md) ("Guests have no account and see nothing" stays true
  of the account-less guests; a new kind of person can read one event), [0010](0010-chat-module.md)
  (`can_read` of the event adapter) and [0011](0011-paid-modules-bazaar.md) (the guest exception of
  "Chat rules" and "Media rules", open questions 1, 6 and 7). It also touches the shared files of
  `0009-event-shared-files` (ADR-0009, on the `feat/event-files-*` branches, not on `main`; named
  here only, see "Media").

## Context

The owner decided on 2026-12-05 that a person with an account can be invited to **one event**
without joining the group, and that in that event they read, chat and use the gallery without
paying. Today nothing of the kind exists:

- ADR-0005 "Guests": an event guest is a row of `event_guests` with no account, "no access".
  They exist to share the bill (`self`, `sponsor`, `shared`). ADR-0005 also says "Guests have no
  account and see nothing". To avoid a clash of names, this ADR calls the new person an **event
  guest** only in the sense of ADR-0011 and names the table `event_guest_access`; the old row is
  the **account-less guest**.
- ADR-0004 invites (`group_invites`: a code of 10 Crockford base32 characters stored as an HMAC,
  7 days, `max_uses` 1..50, or a phone invite) bring a person into the **group**, which gives them
  the people list, the weights and the ledger of the group.
- Every route of the server runs in `tenant_session(user, group)` (`server/app/db.py`) and the
  row level security of `events`, `event_attendees` and `event_guests` requires
  `app_is_group_member()` (ADR-0005 "Visibility and RLS"). Chat reads, writes and the member list
  go through `chat_access`, `chat_user_can_read` and `chat_audience` (migrations `0018_chat`,
  `0020_chat_gating`), and all three join `group_people` with `kind = 'member'` and `left_at IS
  NULL`. A person who is not an active member therefore cannot reach any of it, and
  `event_visible_to()` (`0018_chat`) is one predicate shared by events, expenses, the ledger and
  chat.
- ADR-0011 decided the money side and left the model to this ADR: an event guest needs no `chat`
  or `media` entitlement of their own in the invited event; their media counts as the organizer's
  (open question 6); a guest is free only in the invited event and pays for chat anywhere else; a
  person may be a guest of many events; the cap per event is for this ADR (open question 7); and
  "the event guest exception (DONG-113) will be added in `chat_gate_reason` only" (the line in
  "How it is built"; `0020_chat_gating` repeats it in its docstring).

The forces: a guest must see **only what the chat and the gallery need**, never the group's money
or people; the group's isolation (ADR-0004) must not get a second, weaker door; and a free
invitation must not become a way to avoid paying.

## Decision

### Model

We will add a person kind next to the member, without touching `group_people`. A guest is **not**
a `group_people` row: it would count toward the 100-person limit, appear in the people list, need
weights, a bearer and leaving rules (the reasons ADR-0005 gave against account-less guests as
`group_people` rows), and every existing policy that means "a member" would have to be re-read.

Two new tables, owned by `opendong_owner`, `FORCE ROW LEVEL SECURITY`, names provisional, in one
migration whose number is taken at merge time (after the event files migration of ADR-0009 and the
chat gating, `0020_chat_gating`, which is the last one on `main`):

- `event_guest_invites(id, group_id, event_id, code_hash, created_by_user_id, expires_at,
  revoked_at, used_at, used_by_user_id, created_at)`. One row is one code and **one use**
  (`used_at` set once, under a row lock). `code_hash` is the HMAC-SHA256 of ADR-0004 with the same
  server key, never the code.
- `event_guest_access(id, group_id, event_id, user_id, invited_by_user_id, invite_id, joined_at,
  ended_at, ended_reason)`. `ended_reason` is `left`, `removed`, `joined_group`,
  `account_deleted` or `event_ended` (the last is derived, not stored, see "End of access").
  Composite key `(group_id, event_id)` to `events (group_id, id)` with `ON DELETE CASCADE`, as the
  chat tables do (a draft that is deleted takes its rows along). A partial unique index allows one
  active row per `(event_id, user_id)`.

The **application role gets no privilege on either table** and no policy. The owner has the
table-level `SELECT`, `INSERT` and `UPDATE` that the `SECURITY DEFINER` functions need (a
`TO opendong_owner` policy `USING (true) WITH CHECK (true)` lets them through `FORCE`, as in
`0002` and `0004`; this is the checklist of ADR-0011 "Data model"). The application reaches a
guest's data only through the functions below, so a forgotten route check returns nothing instead
of another event's rows. Every new function is `SECURITY DEFINER`, owned by `opendong_owner`,
`SET search_path = pg_catalog, public, pg_temp`, schema-qualifies every table, reads the caller
only from `app_current_user_id()`, is revoked from `PUBLIC` and granted only to `opendong_app`
when the route needs it.

### Invitation by link or code

- **Who.** The organizer of a `scheduled` event, only. Not a group admin and not an attendee:
  the organizer is the person whose entitlement carries the guest's media (below), and ADR-0005
  already lets admins see only the events they belong to. A draft has no guests (it is visible to
  its organizer only and its chat is read-only); a cancelled, finalized or settled event gets no
  new invitations.
- **What.** `POST /v1/events/{event_id}/guest-invites` returns once a code of the ADR-0004 kind
  (10 Crockford base32 characters, `secrets`, 50 bits) and a link of the form
  `https://<app domain>/guest/<code>`. A link that opens the app waits for the verified-domain
  deep links of E14 (ADR-0004 "Consequences"); until then the link is only a text that the app
  can parse and the person can paste the code. The server stores only the HMAC. The creating device
  keeps a copy in secure storage by the rule of ADR-0004 (amended 2026-11-28, DONG-61); the same
  rules for deletion apply.
- **Expiry.** 7 days, and never later than the access end of the event (below). **Revoke:** the
  organizer revokes an unused code (`DELETE .../guest-invites/{id}`); the codes are also revoked
  when the person who made them stops being the organizer, leaves the group or deletes the
  account (the same rule as ADR-0004 for an admin's invites; `events_release_left_people()` and
  the organizer transfer call it).
- **One code, one person.** `used_at` is set by the redeem under `FOR UPDATE`; a second redeem
  of the code is the same 404 `invalid_invite` as a wrong, expired or revoked code (no
  distinction, as in ADR-0004). Failed codes are counted per user and per address in Redis
  with the existing limiter, failing closed.
- **Redeem.** `POST /v1/events/guest-invites/redeem {code}` calls the definer function
  `event_guest_redeem(code_hash)`. It refuses (without changing anything) a caller who is already
  an active member of the event's group: 409 `already_member`, and the person simply uses the
  group. It also refuses a caller who has an active guest row for the event (idempotent: answers
  200 with the same event). A member who later **joins the group** by an ADR-0004 invite gets
  their guest rows of that group closed (`ended_reason = 'joined_group'`) in the same transaction
  (`invite_code_redeem` and `phone_invite_accept` are changed for this): the member path is richer
  and wins, so a person is never both.
- **Session.** The redeem and the guest routes open `tenant_session(user, group)` like every
  route (the group id comes from the guest function, `my_guest_events()`, never from the request
  alone). Because the guest is not a member, `app_is_group_member()` is false and the policies of
  ADR-0004, 0005, 0006 and 0007 return no row to them. That is deliberate: **the tables stay
  closed, the functions open a door that is narrow.**

### What a guest sees

In the invited event, and nowhere else:

- the event: name, dates, status and phase, the place label and coordinates (they need them to
  come), the organizer's display name and photo;
- the chat of the event (`can_read`, and `can_post` while the event is `scheduled`, `finalized`
  or `settled` and the gate allows it);
- the gallery of the event (ADR-0009, by name, see "Media");
- the **attendees** by display name and photo for the members who attend, and the **number** of
  attending dependents and of account-less guests, without their names (children's names are the
  most sensitive thing in a group, and the guest has no use for them);
- the chat's member list (`chat_members`), which lists readers: the members who may see the event
  and the other guests of the same event.

A guest never sees: the people list of the group, other events (not even their names), weights,
bearers, expenses, receipts, the dong table, the ledger, the fund, balances, guest dues, invites
of the group, or the phone, email, card or IBAN of anybody.

How the line is held (words, no SQL here):

1. `event_visible_to()` and `app_can_see_event()` **are not changed**. They are the one predicate
   behind events, expenses, the ledger and chat (ADR-0010 "One visibility predicate"); widening it
   would hand a guest the money. A new predicate `event_guest_can_read(event, user)` is true when
   the user has an active `event_guest_access` row for the event, the group of the row is the
   event's group, the user is not an active member of that group, the user's account is not
   deleted, the event is not a `draft` and the access has not ended. It is executable by the
   owner only (as `event_visible_to`), and used only by the functions named below.
2. The three chat host functions get a second branch. `chat_access` answers
   `can_read = event_visible_to OR event_guest_can_read` for the caller, `can_moderate` stays
   organizer or admin (a guest never moderates), and `can_post` and `read_only_reason` follow the
   status and the gate. Today they obtain the caller through a join on `group_people`; the guest
   branch gets the caller from `app_current_user_id()` and the group from `app_current_group_id()`
   instead. `chat_user_can_read` and `chat_audience` add the guests of the event as readers
   (`chat_audience` lists every user who can read; a guest is one). Both keep **who has paid
   private** (0020 docstring): the list shows the same `can_post` to everyone in an unlocked
   conversation.
3. Everything else the module does (history, changes, message, summaries, publish view, the
   websocket subscribe and the 25-second re-check) already asks `chat_access`, so it follows.
4. A narrow definer function `event_guest_view(event)` returns the columns listed above for the
   one event, or no row. The attendee names come from a second narrow function that returns the
   display name and avatar key of attending members only (the shape of `group_member_profiles()`,
   ADR-0004, restricted to the attendees of that event and to `kind = member`).
5. The empty tenant case: `app_current_user_id()` and `app_current_group_id()` use `NULLIF(...,
   '')::uuid` (`0001_base`), so an empty setting is NULL and matches nothing. Each new predicate
   and function must keep that: no `COALESCE` of the setting to a default, no comparison that a
   NULL could satisfy. The tests run as `SET ROLE opendong_app` with an empty setting and expect
   zero rows (the checklist of ADR-0011 "Data model").
6. A **second account** test is required: a guest of event A reads nothing of event B in the
   same group, nothing of another group, no expense or ledger row, and cannot use the code or the
   access of another guest.

### The chat gate

ADR-0011 puts the exception **in `chat_gate_reason` only**. That stays true and is enough, once
the three host functions above can see the guest:

- `chat_gate_reason(event, user)` answers NULL for a user who has an active guest access to
  exactly this event (`event_guest_can_read`), **in a conversation that is unlocked**. In a locked
  conversation the guest is `locked` like everyone else (the organizer has not paid; ADR-0011
  "the exception applies as long as the conversation is unlocked"). The `not_paid` branch, the
  one that tests the user's own `chat` entitlement, is skipped for the guest.
- The guest has no effect in any other event: the check names the event of the call, so a guest of
  event A has no access to event B of the same group at all (no read, so no gate to pass) and none
  in any event of another group; to chat there they must be a member or a guest of that event.
- A guest of a **different** event who is also a member of this group pays as a member; the
  member branch decides first (the guest row is closed on joining, above).
- The **unlock** (`chat_unlock_store`, `chat_unlock_valid`) is untouched: a guest never unlocks a
  conversation, only the organizer's purchase or grant does. A guest's post does not call
  `chat_unlock_event`.
- With enforcement off (`billing_enforced()` false) the gate answers NULL for everyone, as
  today.

### Media

(ADR-0009 is on the event files branches; this section is a requirement on it, to be carried into
its text when the two meet, not an edit of it.)

- A guest may upload to the shared files of the event and read them, with no `media` entitlement
  of their own. The upload is allowed **only while the organizer, or a grant of the group, holds
  an active `media` entitlement** (`entitlement_active_in(organizer, 'media', group)`, the
  function of `0020_chat_gating`). If the organizer's entitlement ends, guest uploads stop on the
  same day as the organizer's own (ADR-0011 "Media rules", day 0).
- Guest uploads count as the organizer's: the quota, the day 15 deletion and the download of the
  files all use the organizer of the event **at the time of the upload** as the account that
  carries the cost. The file row therefore needs a "cost owner" column besides the uploader. When
  the organizer role moves, files stay with the organizer they were counted to (the same choice
  ADR-0011 made for the stored unlock).
- At day 15 the files of the guest are deleted with the organizer's files, with the same
  `BILLING_DELETE_ENABLED` switch.
- Avatars and event covers stay free (ADR-0011) and are not part of this.

### Cap and abuse limits

- **Cap: 20 event guests per event**, counting active guests plus unused unexpired codes, so a
  burst of codes cannot go past it and a redeem under the cap's lock is race-free (the cap is
  checked on both create and redeem, in the redeem under the event row lock).
  Reasons: the group limit is 100 people and an event has at most 50 account-less guests (ADR-0005),
  so 20 is a fifth of a full group, which covers the families, neighbours and friends of friends
  that one trip really has; each guest adds a chat reader, a websocket (5 per user), and media the
  organizer pays for, so a small number keeps the cost of an invitation visible to the organizer;
  and the free ride is bounded: a group that wants more people joins the group (and its members pay
  for their own chat). 20 can be raised later by a migration without any other change.
- **Per account: 30 active guest events** per person (the same bound as 30 active groups, ADR-0004),
  so one account cannot become a guest of thousands of events. Past it the redeem answers 409
  `guest_limit_reached`. A person may be a guest of many events within it.
- **Rate limits** (fixed windows in Redis, failing closed, as ADR-0010): creating a code 10 per hour
  per user and 20 per day per event; redeem attempts 10 per hour per user and per address (an IPv6
  address counts as its /64 network, as ADR-0011); the failed-code limiter of ADR-0004 shared with
  group codes, so a person cannot probe both spaces separately.
- **One code, one person**, 7 days, revoke, as above. A code is never accepted twice, and the
  answer for any bad code is 404 `invalid_invite`.
- The organizer removes a guest (`DELETE .../guests/{user_id}`); there is no ban list in v1: a
  removed person may be invited again with a new code.

### End of access

Access is a **function of the state**, evaluated on every call and every re-check (the chat's
25-second session check closes a websocket whose access ended), so nothing has to run on a
schedule (the principle of ADR-0005's derived `phase`).

- **The event ends the access.** The guest keeps access until **30 days after the last day of the
  event** (`COALESCE(end_date, start_date)`, in `Asia/Tehran`), after which the event, its chat
  and its files answer 404 `not_found` to them. For a cancelled event the 30 days count from
  `cancelled_at`. 30 days is about the time a trip's photos are still being shared, and longer than the 15 days
  of the media deletion in ADR-0011; it is open question 1. Members are not
  affected: they keep the event as ADR-0005 says (finalized events are never deleted).
- **The organizer removes the guest**, or the guest **leaves** (`DELETE .../guests/me`): the row
  gets `ended_at` and the reason. A guest who leaves keeps their own messages in the conversation
  (ADR-0010 keeps text); the name stays as they typed it. They are not a "deleted account".
- **Joining the group** closes the guest row (above) and gives the member rules.
- **The guest's account is deleted.** The row ends with `account_deleted`; the existing trigger of
  ADR-0010 "Account deletion" (`users_chat_deleted`, `AFTER UPDATE OF deleted_at ON users`) already
  covers every conversation where the account sent, so their messages show the deleted-sender form
  and the name kept on the old messages is the retained data the threat model already lists.
  `meDelete` must also close the guest rows in the same transaction (one more call next to
  `leave_all_groups`, or an `AFTER UPDATE` trigger of the same shape); nothing blocks the deletion,
  and no guest can be a payer or a bearer, so none of the ADR-0006 deletion blocks apply. Files the
  guest uploaded stay as the event's record and follow ADR-0009's rule for a deleted uploader
  (to be confirmed when ADR-0009 lands). The data export (`meExport`) gains the guest events the
  account joined, and `chat_export()` already returns the caller's own messages from any group.
- **The organizer's account is deleted or the organizer leaves the group.** ADR-0005
  `events_release_left_people()` already hands over or ends the events they organized. If the
  event is **handed over**, guests stay, their pending codes (made by the old organizer) are
  revoked, and the media cost owner of new uploads is the new organizer. If the event is **ended**
  (cancelled), the guests keep read access for 30 days from `cancelled_at`, then lose it. The
  deletion of an organizer account releases its purchases and grants (0019), which locks the
  conversation again for the guest as for everyone (ADR-0011): reading never stops.
- **A refunded or ended entitlement** locks chat for the guest exactly as for members (ADR-0011).

### PII exposed to a guest

Display names and avatars (presigned, at most 5 minutes) of: the organizer, the attending members
and the other readers of the chat (members and guests); the event name, dates and the place
(coordinates are PII of the organizer's plans). Message text of the whole conversation, **including
the history from before they joined** (the rule ADR-0010 and the threat model already accept for a
person added later; the privacy text must say it to the organizer when they invite). Nothing else:
no phone, email, card, IBAN, weight, bearer, balance or the names of dependents. A guest's own
display name and photo are visible to everyone who can read the chat; the invitation screen says
so before the redeem.

## Consequences

- The group's isolation does not get weaker: no existing policy or predicate changes; a
  guest's whole surface is a few definer functions with their own tests. The price is a second
  code path in the three chat host functions, which already carry the cross-module rule (ADR-0010
  "One visibility predicate"); that change is **behaviour preserving for members** and needs the
  same comparison test, with a guest, a removed guest, a guest of another event and a member who
  became a guest-less member as extra fixtures.
- ADR-0011's wording "in `chat_gate_reason` only" holds for the **money** rule. The **access** rule
  needs the host functions to learn the guest; ADR-0011 should be read as saying the gate is the
  only place money is decided, not that no other function changes. The ADR-0011 text is not
  edited here; when this ADR is accepted, ADR-0011 gets an "Amended by 0012" note on that line.
- The unit of free use is the event, so a group can bring 20 non-paying readers into every event.
  The cap, the organizer-only invitation, the requirement that the organizer holds the media
  entitlement and that the conversation was unlocked by the organizer keep the free use paid for
  by the one person who invited.
- Reading the whole history on joining can surprise the organizer; the invite screen says it.
- A removed guest has already read what they read: the same residual as for a removed member
  (threat model, "Group members can screenshot or forward"). Their cached chat is wiped by the
  existing rule when the server answers 404 on subscribe.
- The new tables add a second kind of invite code; the failed-code limiter and the codes' key are
  shared, so a key rotation covers both.
- Follow-up work, none of it started: the migration and the SQL functions; the routes and the
  OpenAPI additions; the changes in `invite_code_redeem`, `phone_invite_accept`, `meDelete`,
  `events_release_left_people()`; the guest tab in the app; an update of
  [threat-model.md](../threat-model.md); the privacy text; and the matching change in ADR-0009's
  text.

### Wire and API contract delta (no OpenAPI edit is part of this ADR)

New routes (names provisional; all `/v1`, all 404 `not_found` for what the caller may not see):

1. `POST /events/{event_id}/guest-invites` (organizer; `scheduled` only) creates a code and link;
   answers the code once. 201.
2. `GET /events/{event_id}/guest-invites` (organizer) lists unused codes (id, expiry, no code).
3. `DELETE /events/{event_id}/guest-invites/{invite_id}` (organizer) revokes. 204.
4. `POST /events/guest-invites/redeem {code}` (any signed-in account) joins as a guest. 200 with
   the event id and group id; 404 `invalid_invite`, 409 `already_member`, 409
   `guest_limit_reached`, 409 `event_guest_cap` (the event is full), 429 `rate_limited`.
5. `GET /guest/events` lists the caller's guest events (id, group id, name, dates, phase,
   organizer name, access end date). `GET /guest/events/{event_id}` returns the guest view of one.
6. `GET /events/{event_id}/guests` (organizer) lists active guests (user id, name, photo,
   joined_at); `DELETE /events/{event_id}/guests/{user_id}` (organizer) removes; `DELETE
   /guest/events/{event_id}` lets the guest leave. 204.
7. Chat routes and the websocket are **unchanged in shape**: a guest uses the same paths with the
   event's group in the session. `chatsList` includes the guest's events. `chat_members` entries
   gain no field; guests appear as readers. `read_only_reason` gains no new value (`locked` and
   `not_paid` exist).
8. Gallery routes (ADR-0009) accept a guest of the event for read and upload under the media rule
   above; their error codes gain `media_not_paid` only if ADR-0009 does not already have one.
9. `/me` gains a list of the guest events or a link to route 5; `meExport` gains `guest_events`.
10. Clients must treat an unknown member kind or role as a reader. The group routes
    (`/groups/...`) still answer 404 to a guest: they have no group access.
11. Realtime: the audience of a published change includes the guests of the event; a guest's
    access end publishes the same session-revocation-style close for that conversation only.
12. Error codes added: `already_member`, `guest_limit_reached`, `event_guest_cap`.

## Alternatives considered

- **A guest as a `group_people` row of a new kind (`kind = 'guest'`).** Reuses leaving and
  removal, but every policy that says "member" must be audited, the 100-person limit and the people
  list would count guests, and one bug exposes the group. Rejected, for the reasons ADR-0005 gave
  against account-less guests as rows.
- **Widening `event_visible_to()` / `app_can_see_event()` for the guest.** One change and chat
  works at once, but the same predicate guards expenses, the ledger and the dong table
  (ADR-0006, 0007); a guest would read the money. Rejected: a separate predicate used only by chat
  and gallery functions.
- **A phone invite for guests.** Reveals nothing but goes to whoever registered the number
  (ADR-0002, unverified phones), and a guest has less reason to be found by number. Codes only.
- **Reusable guest codes with `max_uses` greater than 1.** Easy sharing, but the cap and "who
  invited whom" become hard to reason about and a leaked code adds readers. One code, one person.
- **Guests who may invite other guests, or admins who invite.** Breaks the rule that the organizer
  carries the cost. Organizer only.
- **Giving the guest an own `chat` entitlement for the event (a grant row).** It would put free
  guests into `entitlement_grants` and the billing views, and a refund of the organizer's purchase
  would not lock them. The gate answers it directly instead.
- **A guest is free in any event once invited anywhere.** Rejected by the owner (ADR-0011 question
  7): free only in the invited event.
- **No end date: access for as long as the event exists.** Finalized events are never deleted, so a
  guest would read an event's chat and files for ever. Rejected; a derived end date costs no
  scheduler.
- **A scheduler that revokes guests at the end date.** A missed run leaves access open
  (ADR-0005 rejected the same for `phase`). The access is computed.

## Open questions

| # | Question | Recommended answer |
| --- | --- | --- |
| 1 | How long after the event may a guest keep reading? | Decided by the owner 2026-12-06 as recommended. 30 days after the last day of the event (after `cancelled_at` for a cancelled one), then 404. The owner may choose 14 (the day 15 deletion of media) or "while the event exists" |
| 2 | May a guest see attending members' names and photos? | Yes for members; dependents and account-less guests only as a count |
| 3 | Cap per event | Decided by the owner 2026-12-06 as recommended: 20 (active guests plus unused codes), and 30 guest events per account |
| 4 | May the guest read the chat history from before they joined? | Yes (the rule for a person added later, ADR-0010 and the threat model); the invite screen tells the organizer |
| 5 | Who may invite? | Decided by the owner 2026-12-06 as recommended: The organizer of a scheduled event only; invites by a group admin or by a guest are not offered |
| 6 | Do invitations stop when the event is finalized? | Yes: only `scheduled` events take new guests; existing guests stay until their access ends |
| 7 | Should a guest be able to join by phone invite as well? | No: link or code only, as above |
| 8 | When the organizer's account is deleted and the event is cancelled by the release, do guests lose the files at once? | No: they keep read access until the access end; deleting files is the day 15 rule of ADR-0011, unchanged |
| 9 | Should the guest's messages stay with their name after they leave or are removed? | Yes: same as a former member's name in ADR-0010; only account deletion uses the deleted-sender form |
