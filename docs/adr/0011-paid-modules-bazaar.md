# 0011. Paid modules on Cafe Bazaar: purchases and entitlements

- Status: Proposed (draft; the product and price decisions are the owner's, 2026-12-05)
- Date: 2026-12-05
- Amends: [0009](0009-event-shared-files.md) (who may upload and what happens when the right ends) and [0010](0010-chat-module.md) (`can_post`)

## Context

We publish the app on Cafe Bazaar as a free app with paid modules (epic DONG-102). The chat and
the shared files cost us server, storage and backup money, so the owner wants to charge for them.
The Bazaar rules that shape the design (developers.cafebazaar.ir, read 2026-12-05):

- A free app with in-app purchases is allowed; a paid app with in-app purchases is not.
- Digital features and cloud services must be sold only through Bazaar billing, with no link to
  another way of paying. The price in the app must equal the price in the Bazaar client, and an
  outside price may not be lower than the Bazaar price.
- Part of the app must be free before anything is sold. What the user gets must be said before
  the purchase. A subscription must keep serving until its period ends.
- Precise location is a dangerous permission and needs a reason for the reviewer.
- Bazaar sends us no server notification that we found. We learn the state of a subscription by
  asking its API (`validUntilTimestampMsec`, `autoRenewing`, and `linkedSubscriptionToken`, which
  stays the same across renewals).

The repository is AGPL-3.0 and public (ADR-0010 keeps the chat module in it). Anyone may build and
run the code, so the code cannot be the lock. The server we run is the lock.

## Decision

### Products

| Product | Bazaar kind | SKU | Price in toman, incl. VAT (panel field is rial, x10) |
| --- | --- | --- | --- |
| Chat | one-time, non-consumable | `chat_unlock` | 135,000 |
| Media, 30 days | subscription | `media_30d` | 105,000 |
| Media, 90 days | subscription | `media_90d` | 239,000 |
| Media, 180 days | subscription | `media_180d` | 469,000 |
| Media, 365 days | subscription | `media_365d` | 919,000 |

The app reads the prices at run time from the Bazaar product details (`SkuDetails`) and computes
the price per 30 days and the saving from them; it never hard-codes a price, so the price in the
app always equals the price in the Bazaar client. Discount words stay out of the Bazaar store
page (rule on false attraction). The reasoning behind the price steps is kept in the operator
notes, not here.

### Entitlements

An **entitlement** belongs to an account and has a kind, `chat` or `media`, and a source,
`bazaar` or `grant`. `chat` does not expire. `media` is active while `now < valid_until`. The
function `entitlement_active(account, kind)` answers from the purchases and the grants.

The **enforcement switch** turns the checks on. It is a row of the database (`billing_config`,
default **off**), read by the function `billing_enforced()` and changed only by the operator with
the owner command `python -m app.billing.cli enforce on|off|status` (refused while billing is not
configured; no restart). The SQL gate reads the row on every call, so a flip counts at once for
every process; only the `enforced` flag that `/billing/products`, `/billing/entitlements` and the
Python helper report is cached in the process for 5 seconds. It is not an
environment variable or a session setting: those fail open (a missing or lost value means "off")
and cannot be the lock, and the application role has no privilege on the table. Nobody can empty
the table either: a `BEFORE TRUNCATE` trigger on `billing_config` and on `event_chat_unlocks`
raises, and the owner has no DELETE policy. It is on only on
the pilot. With it off, every check passes, so a self-hosted fork never meets a paywall that
points at our Bazaar products. A server whose database says "on" and has no Bazaar token file
refuses to start. (The first draft had a setting `ENTITLEMENT_ENFORCED`; it has no effect now,
and a server that finds it set to a true value while the database says off **refuses to start**,
telling the operator to run `enforce on` first: an operator who still sets it expects enforcement.)

### Purchase flow

1. The app asks `POST /v1/billing/intents {sku}`. The server returns a random single-use
   `payload` bound to the account and the SKU, valid 15 minutes.
2. The app starts the Bazaar purchase with that string as the developer payload.
3. On success the app sends `POST /v1/billing/purchases {sku, purchase_token, payload}`. The
   `payload` is optional: a restore (a new device, a reinstall) sends only the token.
4. The server limits the calls (20 per hour per account, 60 per hour per address; an IPv6 address
   counts as its /64 network), **before** it
   looks at the payload and before any Bazaar call, so a missing intent cannot cost an unlimited
   number of Bazaar calls. Then it asks the Bazaar API whether the token is a real purchase of
   that SKU, and for a subscription reads `valid_until` and `linkedSubscriptionToken`.
   - If the payload is one this account issued for this SKU (it may be expired or used: a paid
     purchase is never lost because the intent timed out), a one-time purchase must also carry
     it as Bazaar's developer payload (constant-time compare).
   - If the payload is missing, or is **not** one this account issued, it is **not refused**
     (owner decision 2026-12-05: "a paid purchase that is bound to no account is bound to the
     account that asks"). This is the **restore path**: Bazaar's answer alone decides. A
     one-time purchase must be in the normal state (a refunded one, state 1, is refused with
     422 `purchase_not_valid`: the deletion trigger erased our own refund record, so Bazaar is
     the only protection). A subscription's `valid_until` must be in the future. The SKU in the
     Bazaar path is the SKU sent, so a token Bazaar knows for another SKU is refused. For a
     subscription Bazaar answers only for the first token; a renewal token alone is refused
     with 422 `purchase_not_found` unless the unverified active-subscriptions endpoint is on.
   - **`linkedSubscriptionToken` is unverified**: it may name the first token of the
     subscription or the previous one, and must be **verified with real calls**. Until then the
     server binds a linked token only when the answer came from the active-subscriptions
     fallback. When the status API answered (the initial token, by the docs) nothing is linked:
     the stored token is the first token and the refresh and the sweep ask Bazaar about it.
   - Every call to Bazaar (routes and sweep) counts against one server-wide cap of 300 per hour
     (`BAZAAR_CALLS_PER_HOUR`, a Redis counter). Past it the routes answer 503
     `billing_unavailable` with `Retry-After: 300` and the sweep ends with `stopped=cap`.
   - A refresh answer is written only if the row's `checked_at` is still the one that was read
     (a bind or refresh in between made it stale); a refund is written anyway, being final.
5. The server binds the token to the account. Sending a token that is already bound to the same
   account answers 200 and changes nothing (idempotent). A token (or linked subscription token)
   bound to another account is refused with 409, on both paths. Then the entitlement exists.
   The first account that submits an unbound, paid token gets it; this is also how an account
   that was deleted and created again gets its purchase back (the deletion unbinds the token),
   with no operator step.

The intent payload only proves that the purchase was started by this account; the proof that it
was paid is the Bazaar answer. No database transaction is open while Bazaar is called, on either
path.

How the server calls Bazaar is **not settled** (open question 4): the documented subscription
endpoint (`pardakht.cafebazaar.ir/devapi/v2/...`) needs an OAuth `access_token` (the old
method), while the new method uses a per-app token in the `CAFEBAZAAR-PISHKHAN-API-SECRET`
header, and we have not confirmed that it covers subscription status. Nothing is created in the
Bazaar panel until DONG-105 has checked this with a real call.

The Bazaar API credential for the app is a server secret (environment of the api container on the
pilot, never in git, never in the app, never in logs). The purchase token is stored, never
returned by any route and never logged.

### Keeping state fresh without timers

No per-user timer. Two things revalidate purchases, by one set of rules:

- `POST /v1/billing/refresh` (called when the app starts and when the purchase screen opens;
  rate limited per account) revalidates, at most 5 rows per call, a subscription whose
  `valid_until` has passed or is within a day (or that was not checked for 7 days, and at most
  once an hour), and a one-time purchase that is due.
- A server-side **refund sweep**, `python -m app.billing.cli sweep`, run hourly from cron
  (owner decision 2026-12-05). A refund used to be noticed only when the app called `/refresh`,
  and a patched app never calls it. The sweep runs as `opendong_owner`, not as the application
  role: the application role stays user-scoped and has no function that returns tokens across
  users. It reads the due rows of all accounts in one short transaction
  (`billing_sweep_due`), closes it, asks Bazaar about each row in turn (0.2 s pause, at most
  200 rows per run, `--limit`), stops at the first Bazaar outage or refusal of our API token,
  and writes each answer in a new short transaction (`billing_sweep_refresh`). It never holds a
  transaction across a Bazaar call. Both sweep functions and the internal rules function are
  executable by `opendong_owner` only.

The rules are written once, in SQL. **Due:** a one-time purchase is due daily for the first 30
days after it was bought and then every 30 days (a refund is final and is never asked about
again); a subscription keeps its rules (7 day recheck, within one day of its end, dead 7 days
after its end). `/refresh` and the sweep use the same helper, so they agree. **Applied:** one
internal function holds what an answer does (a refund is final, a subscription's end is exactly
what Bazaar answered, `active` is written only while that end is in the future); both
`billing_purchase_refresh` (app) and `billing_sweep_refresh` (owner) call it. The sweep is a
bounded scheduled check, not continuous polling. Every result is cached with its time. A
failing Bazaar call never removes an entitlement by itself: the last known state stays until
the next successful answer, and a subscription never extends past its `valid_until`.

### Chat rules

ADR-0010 `can_read` and `can_post` stay as they are, plus two conditions when enforcement is on:

- The conversation is **unlocked** when its event's organizer holds an active `chat`
  entitlement at the time of the first check, and the unlock is then **stored** on the
  conversation (who unlocked it, by which purchase or grant): at the first post, or at the
  moment the organizer role moves to someone else or the organizer leaves the group, whichever
  comes first, so a change before any post cannot lose it. It stays unlocked when the
  organizer role moves to someone else. Only the refund of that purchase, or the revoke of that
  grant, locks it again. An unlocked conversation can be read by everyone who could read it
  before.
- `can_post` also needs the sender to hold an active `chat` entitlement (own purchase or grant).
  The organizer holds one by definition. Without it the member is a reader (`chat_read_only`
  with reason `not_paid`).
- One exception, decided by the owner on 2026-12-05: an **event guest**, an account that was
  invited to this one event without joining the group, may read and post in that event's chat
  without an entitlement, as long as the conversation is unlocked. The guest has nothing in any
  other event. Event guests do not exist yet; their model is the work of DONG-113 and a
  separate ADR (it amends ADR-0004, 0005 and 0010). Until then the exception has no effect and
  everyone else is a reader.

A locked conversation answers like a read-only one with reason `locked`. The app tells the
organizer how to unlock it and tells the others that the organizer has not unlocked the chat.

How it is built (DONG-106, migration `0020_chat_gating`):

- **One copy of the rule, in SQL.** `chat_gate_reason(event, user)` answers null (the right is not
  stopped by money), `locked` or `not_paid`. `chat_access` (`can_post`, `read_only_reason`) and
  `chat_audience` (`can_post` of each member) both call it, and the module's functions call
  `chat_access`, so the state, the member list, every write and the realtime view agree. The
  member list is the exception that keeps **who has paid private**: `chat_audience` takes only
  the event status and the `locked` state into account, never `not_paid`, so in an unlocked
  conversation every member of the list has the same `can_post`. A member's own `not_paid` is in
  their own `chat_access` (the state, the write refusal), and nowhere else. The
  Python code only reads the answers. `can_read`, `can_moderate` and visibility are untouched.
  Reasons by priority: `draft`/`cancelled`, then `locked`, then `not_paid`; `can_post` is false for
  all of them and a write answers 403 `chat_read_only`. Clients must treat a reason they do not
  know as read-only (`read_only_reason` was already a free string in the 0.8.0 clients).
- **Unlocked** = a valid stored unlock exists, **or** the event's current organizer holds a
  chat entitlement now. The second branch keeps reading consistent before any write stored the
  row: `chat_access` is a read-only function and never writes. The row (`event_chat_unlocks`: the
  event, who unlocked, by which purchase or grant) is stored by one function,
  `chat_unlock_store(event, user)` (the user's purchase, else a grant of theirs or of the group
  that covers them; no row when they hold none; a valid row is kept, an invalid one replaced),
  from three places: `chat_unlock_event`, which the send path calls in its own transaction
  before the post is checked (the user is the organizer); a `BEFORE UPDATE OF
  organizer_person_id` trigger on `events` (the **outgoing** organizer); and a `BEFORE UPDATE OF
  left_at, kind` trigger on `group_people` for a member who stops being an active member (every
  event of theirs that is not cancelled). The triggers write nothing with enforcement off, never
  raise, and take no lock on the account row, so they can neither block the change nor deadlock
  with an account deletion (which holds that row first). One exception to "no waiting" (0021): the
  member-left trigger takes a `FOR NO KEY UPDATE` row lock on the leaver's events, in id order, and
  can wait on them (for example behind a `FOR SHARE` or a foreign key check on an event row). No
  new route.
- **When a stored unlock is valid.** While its source is: a purchase is valid while its state is
  `active` (not `refunded`); a grant while it is not revoked and not expired. The organizer
  leaving, being replaced or losing the role changes nothing. **The deletion of the account that
  holds the source also ends it** (decided in DONG-106 and confirmed by the owner on 2026-12-06): the deletion
  releases the account's purchases and grants (0019 deletes the rows so the person can bind the
  token to a new account), and the unlock's keys cascade with them, so the deletion never fails
  and never leaves a conversation unlocked by a purchase that no longer exists. Otherwise one
  purchase could unlock the conversations of an account, be released, and unlock those of a
  second account. The conversation locks again until a member's next post finds an organizer who
  holds an entitlement; reading never stops. The alternative, keeping the unlock for good after the
  deletion, needs the unlock to hold its own record of the purchase and is a decision for the
  owner. **Account deletion ends the unlock of the deleted person's own purchase** is an
  owner-confirmed decision (owner, 2026-12-06), no longer open. Only an unlock **stored from a group
  grant** survives the deletion of the organizer's account: a group grant belongs to the group, not
  to the organizer (0019 deletes only the grants of the deleted user), so such a conversation
  stays open for the group's members after the organizer is gone. `chat_unlock_store` prefers the
  organizer's own purchase over a group grant, so an organizer who holds both stores the
  purchase-backed unlock, and that unlock ends with the account (0019 deletes the purchases and the
  unlock cascades). In a finalized or settled event this leaves the members locked until an
  operator grants again. **Known gap, owner decision pending (DONG-115).**
- **A member may post** when the member holds an own active `chat` entitlement, or is the
  account that unlocked this conversation (so an organizer who unlocked it with a group grant
  does not lose the right by leaving the group). Another organizer who did not unlock it needs an
  own entitlement like anyone.
- **Group grants** count for the chat only for the events of their own group: a grant of group A
  gives nothing in an event of group B (`entitlement_active_in(user, kind, group)`).
  `entitlement_active` itself is unchanged: the billing views still count a group grant
  everywhere. Confirmed by the owner on 2026-12-06.
- **Moderators.** A moderator (the organizer or a group admin) who holds no entitlement in a
  `locked` or `not_paid` conversation can delete messages but cannot pin, edit or react: the same
  as in a `draft` or `cancelled` conversation, where `can_post` is false and those writes need
  it. `can_moderate` is unchanged.
- The event guest exception (DONG-113) will be added in `chat_gate_reason` only.
- **Downgrade.** The downgrade of `0020_chat_gating` drops the triggers, the tables and the
  functions and puts the bodies of `0018_chat` back. The unlock rows that outlived a change of
  organizer cannot be rebuilt (a new upgrade stores an unlock only from the organizer of the
  moment), so a downgrade followed by an upgrade re-locks those conversations until their
  organizer holds an entitlement.

### Media rules

Uploading a shared file (ADR-0009) or a chat image needs an active `media` entitlement of the
uploader. This amends ADR-0009, which says upload opens at publication and never closes: it now
also needs the entitlement. Avatars, event covers and receipt photos stay free. When the
entitlement ends:

An event guest may upload to the shared files of the event they were invited to without an own
`media` entitlement (owner decision 2026-12-05); see open question 6 for who carries the cost.

1. Day 0: no new uploads. Files stay visible to the event as before and the owner of the files
   can download all of them.
2. Day 15: the files that account uploaded, and the chat images it sent, are deleted with the
   delete, outbox and quota rules of ADR-0009. Chat text stays. This is irreversible, so the
   deletion job is behind `BILLING_DELETE_ENABLED` (default off) until the owner confirms. Copies
   in backups follow the operator's backup retention, which the privacy text must say.
3. A renewal at any time before the deletion restores everything and cancels the countdown.

The day 15 deletion job must use `valid_until`, never `state`: `entitlement_active` and the
entitlement view check `valid_until`, so the state `expired` is never needed and is not written.

The app announces the end, the countdown and the download in the notification and on the screen.

**The gate (DONG-106, migration `0022_media_gating`).** One copy of the rule in SQL, like the chat
gate: `media_gate_reason(event, user)` answers NULL, `locked` (no such event) or `not_paid` (no
active `media` entitlement of the user that counts in the event's group), and `media_upload_reason(event)`
answers it for the caller of the session (`locked` also for an event the caller cannot see, so
another tenant learns nothing). With enforcement off both answer NULL. A group grant counts only
inside the events of its own group (`entitlement_active_in`, owner decision 2026-12-06). Only the
upload is gated; reading and downloading are not. The migration added the helper and no call
site (the chat message has no attachment yet). The shared files (ADR-0009, migration
`0023_event_files`) are the first caller: `check_upload` calls `media_upload_reason` (adapter:
`app.billing.media_gate.media_gate_reason`) before the body is read, answers 403 `media_not_paid`,
and the file list reports `upload_block`. The event guest exception (DONG-113) will go into `media_gate_reason` only.

### Grants

`entitlement_grants` lets an operator give `chat` or `media` to an account or to a whole group
without a purchase (team, gifts, the Bazaar reviewer account). A grant on a group also covers
people who join it later. A grant has a reason, who made it,
an optional end and a revoke time. Grants are made with a command on the server
(`grant`, `revoke`, `list`); there is no HTTP route for it, so no remote admin surface. The
operator must not sell grants: content sold to users goes through Bazaar.

### Gift codes

Approved by the owner on 2026-12-14. A gift code gives a group chat and a limited number of
photos for a limited time, free. Codes are never sold. Live location is not part of it.

- **The gift** is two group grants (`chat` and `media`) with the same end, made when a member uses
  the code. The first code: 30 days from its use, at most 50 groups, 20 photos and 30 MiB
  (31,457,280 bytes) per group, usable until 2027-01-02. All numbers are columns of the code.
- **Who:** any active member. Once per account and once per group for each code (unique
  constraints), never while the group has another running gift. A verified email was required at
  first and is not any more (migration 0030, decided 2026-12-20): email is optional, and a
  throwaway address passed the check anyway. A person with many accounts is slowed down, not
  stopped: the number of groups is the real limit. With enforcement off no code can be used.
- **A code is public** (it is posted on Instagram), so the limits are the lock, not the secrecy.
  It is stored folded and readable in a table the application role cannot read. Counting and
  inserting happen under a lock on the group, then on the code, so the cap cannot be passed.
- **Limits of the photos.** Grants get nullable `max_photos` and `max_bytes`; a grant without them
  is unlimited as before. `event_file_add` first looks for an unlimited right of the uploader (own
  purchase, own grant, unlimited group grant). Only when there is none, the limited grant is used:
  the file must be a photo (`gift_photos_only`, 409), the live files of that grant stay within
  both limits (`gift_full`, 409), and the file stores the grant. The quotas of ADR-0009 still apply.
- **Not a purchase.** The billing views (`entitlement_active`) do not count a gift, so a member can
  buy while it runs. The locks use the group's rights and do count it.
- **The end.** Posting locks again: an unlock stored from the gift ends with its grant, unless the
  organizer holds another right. A right of the organizer replaces the gift as the source of the
  unlock at their next post or when the organizer changes, so a purchase outlives the gift. Reading stays. Uploads stop; photos of the gift stay readable for
  at least 15 days. The job that deletes them afterwards is **not built** and needs its own
  approval; it must touch only files that carry the grant. The app shows the end from the start.
- **Operator commands:** `gift-create`, `gift-stop` (no new uses; running gifts go on) and
  `gift-list` (with counts). `revoke` of the grants ends a single gift. No HTTP route creates codes.
- **Builds.** The entry is in every build except `bazaar`, where it stays hidden until Cafe Bazaar
  confirms in writing that a free code is allowed: its payment rules demand that features are
  activated only through its payment channel and do not mention free gifts. The state of a running
  gift is shown in every build.

### Data model (names provisional, one migration, number taken at merge time)

`billing_intents`, `billing_purchases` (account, sku, kind, token, linked token, valid_until,
state, checked_at), `entitlement_grants`, and the function `entitlement_active()` (migration
`0019_billing`); then `billing_config` (the switch) and `event_chat_unlocks` with the functions
of "Chat rules" (migration `0020_chat_gating`). All tables are
owned by `opendong_owner` with row level security; the application role reads its own rows only
through `SECURITY DEFINER` functions. The checklist of global section 2.3 applies: the empty
tenant guard with `NULLIF`, table-level `SELECT` for the owning role, verification as
`SET ROLE opendong_app`, and a second account that must not see or use another account's
purchase. `0018_chat` is the last migration on `main`; the event files migration of ADR-0009 is
planned before this one.

### Builds

Only a new `bazaar` product flavor contains the Bazaar billing library and the
`PAY_THROUGH_BAZAAR` permission; `foss` and `play` have no purchase path. An entitlement belongs
to the account, so it works in every build; the server checks it, whatever the app is. The
other builds offer no way to buy, so on a server with enforcement on, their users can read but
not post. That is acceptable: the pilot is the only server with enforcement on.

## Consequences

- Reading, ledger, events and receipts stay free, which satisfies the free-part rule.
- Revenue (at 15 % Bazaar share and 10 % VAT, about 77 % of the price) is known only after the
  settlement in the Bazaar panel; the 15 % rate applies to the first 10 billion rial a year per
  app, then 30 %.
- A Bazaar outage never locks a paying user out. A refund is noticed by the hourly owner sweep
  (bounded, not continuous: a one-time purchase is asked about daily for its first 30 days and
  then monthly) as well as by `/refresh`, independent of the client, so it is noticed up to a
  day late for a purchase younger than 30 days and up to 30 days late after that.
- A purchase that is bound to no account is bound to the account that asks (owner decision
  2026-12-05). So two Dongino accounts that share one Bazaar account can claim each other's
  purchase while it is unbound, including a purchase still in flight after a network failure
  (the app paid, but the bind call never arrived). The owner accepted this trade-off. Once a
  token is bound it stays with its account (409 for any other). The CLI grant remains the
  remedy for disputes.
- The deletion at day 15 is the one irreversible part, and is off until confirmed.
- The Bazaar API token is a new production secret (intake on the pilot, rotation by the owner).

## Alternatives considered

- **Closed source for the paid modules.** Does not take back the code already public and costs a
  second repository; the server check is the real lock.
- **A 100 percent discount code through Bazaar.** Every redemption is still a Bazaar sale with an
  invoice; a server grant is simpler.
- **Polling every subscriber on a timer.** More load and more failure points than checking when
  the user acts. The refund sweep is the bounded exception the owner asked for (2026-12-05): it
  asks only about purchases that are due by the rules above, at most 200 per run, once an hour.
- **An app-role function for the sweep.** It would return tokens across users to the role the
  API runs as; the sweep is an owner-only command instead.
- **Refusing a payload this account did not issue** (the first version of the purchase flow).
  It made a re-created account depend on an operator grant; replaced by the automatic restore.
- **Everyone must pay for chat.** Conflicts with the Bazaar rule against forcing purchases for
  features and with the owner's wish that an organizer can open a chat for the group.

## Open questions

| # | Question | Recommended answer |
| --- | --- | --- |
| 1 | May an invited event guest (an account, not in the group) chat and use the gallery in that one event without paying? | Decided by the owner 2026-12-05: yes, in that event only; the model is DONG-113 |
| 2 | May a member buy chat when the organizer has not, to unlock the conversation for the group? | No: only the organizer's purchase (or grant) unlocks |
| 3 | Does the day 15 deletion include chat images the person sent, or only shared files? | Decided as recommended, the owner may overturn it: both are media the person uploaded; chat text stays |
| 4 | Bazaar API: the new per-app token method or the old OAuth method; the endpoint that validates a one-time purchase; whether the original token shows renewals. | Read in the Bazaar docs 2026-12-05: the new method (header `CAFEBAZAAR-PISHKHAN-API-SECRET`, one token per app, no OAuth) calls the same `pardakht.cafebazaar.ir/devapi/v2/api` paths for both kinds. One-time: `validate/<pkg>/inapp/<sku>/purchases/<token>` returns `purchaseState` (0 normal, 1 refunded). Subscription: `applications/<pkg>/subscriptions/<sku>/purchases/<token>` answers only for the **initial** token (a renewal token does not answer) with `validUntilTimestampMsec`, `autoRenewing`, `linkedSubscriptionToken`; `applications/<pkg>/active-subscriptions/<token>` lists the current subscription (the docs show it with OAuth only). Use the new method; DONG-105 confirms each call, and the active-subscriptions one, with a real call and the 5 minute test subscription |
| 5 | Product price ceiling of the Bazaar panel for the 919,000 toman plan. | Ask Bazaar to raise it if the panel refuses |
| 6 | Who carries a guest's media? | Decided as recommended by the owner 2026-12-05. Guest uploads count as the organizer's: they are allowed only while the organizer (or a group grant) holds an active `media` entitlement, and they are deleted with the organizer's files at the day 15 deletion. Otherwise free accounts could use guest invitations to avoid paying |
| 7 | Cap on guests per event, and may a person be a guest of many events? | Cap and one-event rule decided as recommended by the owner 2026-12-05 (the number is for the guest ADR): a cap per event (number to set in the guest ADR); a guest is free only inside the event they were invited to, and pays for chat anywhere else |
