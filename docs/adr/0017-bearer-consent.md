# 0017. Consent before someone pays another person's share

- Status: Accepted
- Date: 2026-12-16

## Context

`group_people.bearer_person_id` is the one live value that decides who is charged when an event
is finalized (ADR-0007), who sees the event and its chat (ADR-0005) and how a household is shown.
Until now a member set it alone (ADR-0004, R1), so a person could be given another person's
shares, and the view of that person's events, without being asked. ADR-0005 (DONG-53) and
ADR-0007 accepted that for the first versions.

There were four ways to put a share on a person who was not asked:

1. A member names another member as their own bearer (and so for the dependents of R6).
2. A dependent is handed to another guardian, or an admin creates one for another guardian; the
   new guardian, or whoever pays them, pays.
3. A bearer override on one event (`event_attendees.bearer_override_person_id`).
4. A guest with mode `sponsor`.

Closing only the first leaves bypasses through the second and the third.

## Decision

We will change the live value only when the named person accepts. Visibility
(`app_can_see_event`), the dong engine, the finalize snapshot and settlement keep reading the same
column and do not change. (DONG-135, migration `0027_bearer_consent`.)

### Requests

- A member asks another member to pay for them (`kind = bearer`), or a guardian or an admin asks
  a member to take over a dependent (`kind = guardian`). Until the answer nothing moves.
- There is one pending request per person and kind; a new one replaces it. It expires after 14
  days, judged on read and on write, without a background job. The asker can cancel it. After a
  decline the same pair waits 7 days. A user can make 10 requests a day.
- Only the person asked accepts or declines. No admin accepts for someone else.
- Everything is judged again at the accept, under the group lock: both sides are active, the
  payer bears their own share, the result is no chain (409 `bearer_chain`), and for a hand-over
  R8 and R9 of ADR-0004, R9 against the person who asked.
- Accepting `bearer` moves the member and the dependents of R6 to the payer in one transaction.
  It applies to every event that is not finalized. The consent covers the dependents the member
  guards now and later; the payer is told when that household grows.
- Accepting `guardian` sets the guardian and, as the dependent's bearer, the new guardian's
  current bearer. That row is spent by the accept; nothing later depends on it.
- An admin who creates a dependent for another member creates it under themself, with a pending
  hand-over.

### Ending

- The member, the payer and an admin can end a household at any time, without the other side:
  `PATCH` of the member's bearer to the member. Leaving, removal and account deletion end it too.
- Ending takes effect at once. Finalized events do not change. Open events go back to the member:
  the bearer overrides of draft and scheduled events that name the former bearer for the member
  and the dependents they guard are cleared in the same transaction, also in events the caller
  does not see.

### Event overrides and sponsors

- A bearer override that changes may name only the attendee themself, the dependent's guardian,
  the attendee's live bearer, or the caller (someone who volunteers). Anyone else answers 403
  `bearer_not_allowed`. An override that does not change stays valid.
- Guest sponsors are unchanged. A sponsor must attend, so they see the guest, and an organizer
  can already move most of an event onto a person with weights and expenses. That an organizer
  can charge an attending person a normal share is event trust (E5) and is also unchanged.

### Database

- `bearer_consents(id, group_id, kind, person_id, to_person_id, requested_by_person_id, status,
  basis, created_at, expires_at, decided_at, ended_at, ended_by_person_id)`, forced RLS. The
  application role has `SELECT` only, on rows where the caller asked or is asked. All writes go
  through `SECURITY DEFINER` functions that read the caller from `app_current_person_id()` and
  lock the group row first.
- Triggers on `group_people` hold the rule for every writer: a member's bearer changes to another
  person only with an active accepted row for that pair, a dependent's bearer is its guardian or
  the guardian's bearer, and a dependent's guardian changes only with a row accepted in the same
  transaction. The same triggers end rows, close pending requests and clear overrides. A trigger
  on `event_attendees` holds the override rule.
- Households that existed before get an accepted row with `basis = before_consent`, so nothing
  moves on upgrade. Such a row records that the household predates this decision. It is never to
  be read as consent by a later feature.

### Notices

Four content-free push kinds (ADR-0008): `bearer_request` to the person asked, `bearer_accepted`
to the asker, `bearer_ended` to the side that did not end it (id of each: the request) and
`bearer_added` to the payer when a dependent joins a household they pay for (id: the dependent).
A decline sends nothing.

## Consequences

- Nobody starts paying another member's share, or becomes a dependent's guardian, without saying
  yes. A new dependent of a member whose household is paid for is the exception by design: the
  chain rule leaves nobody else who could pay for it, so the payer is told and can stop.
- A payer sees the member's open events, with costs and chat history, from the accept on.
- App versions from before this change can ask (and show the old payer without explanation) but
  cannot answer. It fails closed. The server is released before the app.
- Any change of a member's bearer, also a reset by an admin or the payer stopping, cancels that
  member's own pending bearer request without a notice; they ask again if they still want it.
- "A third person pays for this attendee tonight" is no longer possible unless that person sets
  it themself. An event-scoped request can be added later.
- Consent to pay is not consent to show one's balance or card: household transfers stay a label
  and are still never paired by the settlement plan (ADR-0007, DONG-134).
- Code that writes `bearer_person_id` or `guardian_person_id` directly now has to satisfy the
  triggers, also in tests and in operator scripts.
- The downgrade drops the table with pending requests and the history. Households in force stay
  in `group_people`.

## Alternatives considered

- **Consent stored beside the live value, read by finalize and visibility:** every reader of the
  bearer would need the consent rule, and one that forgot it would charge or reveal. Keeping the
  live value as the only truth changes no reader.
- **Apply an accept only to new events:** it needs an override "pays for themself" on every open
  event, but the member no longer bears their own share, so finalize would refuse it.
- **Ask the payer again for every new dependent:** until the answer nobody could pay for the
  dependent, because of the chain rule.
- **Reset existing households and ask everyone again:** it would move money in open events
  without anyone asking for that.
- **Checks only in the service:** the application role can update `bearer_person_id` directly, so
  one defect in a route would skip consent. The rule belongs in the database.
- **Only let the organizer sponsor a guest:** protects nobody while weights and expenses can do
  the same.
