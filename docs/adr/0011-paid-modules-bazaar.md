# 0011. Paid modules on Cafe Bazaar: purchases and entitlements

- Status: Proposed (draft; the product and price decisions are the owner's, 2026-12-05)
- Date: 2026-12-05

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

The 90 day plan is the one we steer to: the two longer plans save only a little more per day, so
they look like poor value next to it. In the app the plans show the price per 30 days and the
saving. Discount words stay out of the Bazaar store page (rule on false attraction).

### Entitlements

An **entitlement** belongs to an account and has a kind, `chat` or `media`, and a source,
`bazaar` or `grant`. `chat` does not expire. `media` is active while `now < valid_until`. The
function `entitlement_active(account, kind)` answers from the purchases and the grants.

`ENTITLEMENT_ENFORCED` (server setting, default **off**) turns the checks on. It is on only on
the pilot. With it off, every check passes, so a self-hosted fork never meets a paywall that
points at our Bazaar products.

### Purchase flow

1. The app asks `POST /v1/billing/intents {sku}`. The server returns a random single-use
   `payload` bound to the account and the SKU, valid 15 minutes.
2. The app starts the Bazaar purchase with that string as the developer payload.
3. On success the app sends `POST /v1/billing/purchases {sku, purchase_token, payload}`.
4. The server checks the payload (known, unused, same account and SKU), asks the Bazaar API
   whether the token is a real purchase of that SKU, and for a subscription reads `valid_until`
   and `linkedSubscriptionToken`.
5. The server binds the token to the account. A token (or linked subscription token) already
   bound to another account is refused with 409. Then the entitlement exists.

The Bazaar API token for the app is a server secret (environment of the api container on the
pilot, never in git, never in the app, never in logs). The purchase token is stored, never
returned by any route and never logged.

### Keeping state fresh without timers

No per-user timer. `POST /v1/billing/refresh` (called when the app starts and when the purchase
screen opens) revalidates a subscription whose `valid_until` has passed or is within a day, and a
one-time purchase not checked for 24 hours (refund detection). Every result is cached with its
time. A failing Bazaar call never removes an entitlement by itself: the last known state stays
until the next successful answer, but a subscription never extends past its `valid_until`.

### Chat rules

ADR-0010 `can_read` and `can_post` stay as they are, plus two conditions when enforcement is on:

- The conversation is **unlocked** when the event's organizer has an active `chat` entitlement.
  An unlocked conversation can be read by everyone who could read it before.
- `can_post` also needs the sender to hold an active `chat` entitlement (own purchase or grant).
  The organizer holds one by definition. Without it the member is a reader (`chat_read_only`
  with reason `not_paid`).
- An exception class that may post without an entitlement. **Open question 1.**

A locked conversation answers like a read-only one with reason `locked`; the app shows who can
unlock it.

### Media rules

Uploading a shared file (ADR-0009) or a chat image needs an active `media` entitlement of the
uploader. Avatars, event covers and receipt photos stay free. When the entitlement ends:

1. Day 0: no new uploads. Files stay visible to the event as before and the owner of the files
   can download all of them.
2. Day 15: the files that account uploaded are deleted through the existing object outbox. Chat
   text stays. This is irreversible, so the deletion job is behind `BILLING_DELETE_ENABLED`
   (default off) until the owner confirms the exact scope (open question 3).
3. A renewal at any time before the deletion restores everything and cancels the countdown.

The app announces the end, the countdown and the download in the notification and on the screen.

### Grants

`entitlement_grants` lets an operator give `chat` or `media` to an account or to a whole group
without a purchase (team, gifts, the Bazaar reviewer account). A grant has a reason, who made it,
an optional end and a revoke time. Grants are made with a command on the server
(`grant`, `revoke`, `list`); there is no HTTP route for it, so no remote admin surface. The
operator must not sell grants: content sold to users goes through Bazaar.

### Data model (names provisional, one migration, number taken at merge time)

`billing_intents`, `billing_purchases` (account, sku, kind, token, linked token, valid_until,
state, checked_at), `entitlement_grants`, and the function `entitlement_active()`. All tables are
owned by `opendong_owner` with row level security; the application role reads its own rows only
through `SECURITY DEFINER` functions. The checklist of global section 2.3 applies: the empty
tenant guard with `NULLIF`, table-level `SELECT` for the owning role, verification as
`SET ROLE opendong_app`, and a second account that must not see or use another account's
purchase. `0018_chat` is the last migration on `main`; the event files migration of ADR-0009 is
planned before this one.

### Builds

Only a new `bazaar` product flavor contains the Bazaar billing library and the
`PAY_THROUGH_BAZAAR` permission; `foss` and `play` have no purchase path. An entitlement belongs
to the account, so it works in every build; the server checks it, whatever the app is.

## Consequences

- Reading, ledger, events and receipts stay free, which satisfies the free-part rule.
- Revenue (at 15 % Bazaar share and 10 % VAT, about 77 % of the price) is known only after the
  settlement in the Bazaar panel; the 15 % rate applies to the first 10 billion rial a year per
  app, then 30 %.
- A Bazaar outage never locks a paying user out, but a refund is noticed up to a day late.
- The deletion at day 15 is the one irreversible part, and is off until confirmed.
- The Bazaar API token is a new production secret (intake on the pilot, rotation by the owner).

## Alternatives considered

- **Closed source for the paid modules.** Does not take back the code already public and costs a
  second repository; the server check is the real lock.
- **A 100 percent discount code through Bazaar.** Every redemption is still a Bazaar sale with an
  invoice; a server grant is simpler.
- **Polling every subscriber on a timer.** More load and more failure points than checking when
  the user acts.
- **Everyone must pay for chat.** Conflicts with the Bazaar rule against forcing purchases for
  features and with the owner's wish that an organizer can open a chat for the group.

## Open questions

| # | Question | Recommended answer |
| --- | --- | --- |
| 1 | Who is the exception that may post without paying? The owner said "guests". In ADR-0005 a guest is an event-only participant without an account, so a guest cannot use the chat at all. | A person who joined through an invitation to this event only and has an account (needs a model that does not exist yet), or nobody; decided by the owner |
| 2 | May a member buy chat when the organizer has not, to unlock the conversation for the group? | No: only the organizer's purchase (or grant) unlocks |
| 3 | Does the day 15 deletion include chat images the person sent, or only shared files? | Both are media the person uploaded; chat text stays |
| 4 | Bazaar API: the new per-app token method or the old OAuth method; the endpoint that validates a one-time purchase. | New token method if it covers both; checked with a real call in DONG-105 |
| 5 | Product price ceiling of the Bazaar panel for the 919,000 toman plan. | Ask Bazaar to raise it if the panel refuses |
