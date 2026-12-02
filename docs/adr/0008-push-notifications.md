# 0008. Push notifications over UnifiedPush

- Status: Proposed
- Date: 2026-12-02

## Context

Members need to hear that an event was finalized (their share is now fixed) and that a payment
waits for them or was decided. ADR-0001 chose a `Notifier` interface with UnifiedPush and FCM
and content-free payloads. FCM needs a Google project and a service account, and its client
library would have to stay out of the `foss` flavor.

A UnifiedPush endpoint is a URL that the phone's distributor app hands to us and that our server
later calls. A signed-in user can send any URL, so the endpoint is hostile input.

## Decision

### Scope of this phase

We will ship UnifiedPush only, in both flavors. FCM, notices about new expenses, debt reminders,
notices about personal debts and per-category settings come later. A user without a distributor
app (for example ntfy) gets no notifications; the app says how to install one. There is no other
fallback.

The only setting is on or off, per device: on means this session has a subscription.

### Payload

The server sends this JSON, encrypted with Web Push (RFC 8291, `aes128gcm`):

```json
{"v": 1, "kind": "transfer_pending", "group_id": "<uuid>", "id": "<uuid>"}
```

`kind` is `event_finalized` (`id` is the event), `transfer_pending`, `transfer_confirmed` or
`transfer_rejected` (`id` is the transfer). No name, amount, title or note is ever in a payload.
The app shows one fixed, generic text and fetches content only after the user opens it. The code
that receives a push in the background makes no authenticated request: a second refresh of the
rotating refresh token could revoke the session.

We will not use VAPID (RFC 8292) in this phase. The allowed servers do not require it.

### API

All three need a signed-in session and act on that session only.

| Method and path | operationId | Body | Answers |
| --- | --- | --- | --- |
| `GET /v1/me/push` | `mePushGet` | | `200 {enabled, subscribed, servers}` |
| `PUT /v1/me/push/subscription` | `mePushSubscribe` | `{endpoint, keys: {p256dh, auth}}` | `204`, `409 push_disabled`, `422 invalid_push_endpoint`, `429` |
| `DELETE /v1/me/push/subscription` | `mePushUnsubscribe` | | `204`, also when there is none |

`enabled` says whether the operator configured push. `servers` lists the allowed origins, so the
app can tell the user which server to set in the distributor. `keys` are base64url without
padding: `p256dh` is a 65-byte uncompressed P-256 point on the curve, `auth` is 16 bytes.
Subscribing is limited to 20 per hour per user. The endpoint and keys are never returned,
logged or put in the account export.

### Allowed endpoints

The operator sets `OPENDONG_PUSH_ALLOWED_ORIGINS`, a comma-separated list of `https` origins.
Empty means push is off: nothing is queued and subscribing answers `409 push_disabled`.

An endpoint is accepted only when all of this holds:

- scheme `https`, no user info, no fragment, at most 512 characters, ASCII only;
- host and port equal one allowed origin exactly (no suffix or wildcard match);
- the path is one segment matching `/[A-Za-z0-9_-]{1,128}` and the query is empty or `up=1`
  (the shape of an ntfy UnifiedPush endpoint).

The same check runs again before every send, so removing an origin stops delivery to it. The
sender verifies certificates, follows no redirect, ignores proxy environment variables, uses
short timeouts and does not read the response body beyond a small bound. We do not filter
resolved addresses: the user cannot choose a host, and a hijacked name of an allowed host cannot
present a valid certificate for it from an internal service.

Other distributor URL shapes are not supported in this phase.

### Storage (migration `0016`)

- `push_subscriptions`: one row per session (primary key `session_id`, references `sessions`),
  `user_id`, `endpoint` (unique), `p256dh`, `auth`, timestamps.
- `push_outbox`: one row per subscription and notice (unique on `session_id`, `kind`,
  `object_id`), with `group_id`, `created_at`, `sent_at`, `attempts`, `next_attempt_at`;
  references `push_subscriptions` with `ON DELETE CASCADE`.

Both tables have forced row-level security and **no grant to `opendong_app`**. The application
reaches them only through `SECURITY DEFINER` functions owned by `opendong_owner`, each with a
fixed `search_path` ending in `pg_temp`, `EXECUTE` revoked from `PUBLIC`, and every caller
check written with `NULLIF` on the session variables:

| Function | Caller check and effect |
| --- | --- |
| `push_subscribe(session, endpoint, p256dh, auth)` | the session belongs to `app.user_id` and is not revoked. Removes any other row with the same endpoint, then inserts or replaces the session's row and drops its queued notices. |
| `push_unsubscribe(session)` | the session belongs to `app.user_id`. |
| `push_status(session)` | the session belongs to `app.user_id`; returns whether a row exists. |
| `push_enqueue_event_finalized(event)` | the event is in `app.group_id`, is finalized, and `app.user_id` is an active member of that group. |
| `push_enqueue_transfer(transfer)` | the transfer is in `app.group_id` and `app.user_id` is a party to it or the custodian recorded on it. |
| `push_claim(limit)` | none (the sender). Takes due rows with `FOR UPDATE SKIP LOCKED`, counts the attempt, sets the next one. |
| `push_done(id)`, `push_gone(session)` | none (the sender). |

The enqueue functions take only the object's id. They derive the recipients and the kind from
stored rows, so a wrong call can neither pick a recipient nor invent a notice.

A trigger on `sessions` removes a session's subscription as soon as `revoked_at` is set, which
covers logout, replaced logins, revoked devices, refresh-token reuse, password reset and
account deletion. The trigger function is `SECURITY DEFINER`.

### Who is told

Never the person whose action caused the notice, and only active members with a user account.

| Notice | Recipients |
| --- | --- |
| `event_finalized` | every person with a line in the event's current posting |
| `transfer_pending` | the one who can confirm: the recorded custodian for a deposit (while still the group's custodian), else the receiving person |
| `transfer_confirmed`, `transfer_rejected` | the paying person, the receiving person and the creator |

Cancelling a transfer and reopening an event send nothing.

A notice identical to a queued one is not queued twice. One identical to a notice sent less than
10 minutes ago is dropped; after that it is queued again (a reopened event that is finalized
again tells its members again).

### Delivery

The service calls the enqueue function in the same transaction as the change, and nothing is
sent inside it. A background task in the API process, like the object sweeper, claims due rows
every few seconds. `push_claim` returns only rows whose session is not revoked, was seen within
the refresh-token lifetime, belongs to a live user, and whose recipient is still an active
member of the group; it deletes the others.

| Answer from the push server | Effect |
| --- | --- |
| 2xx | mark the row sent |
| 404, 410 | delete the subscription |
| 408, 429, 5xx, network error | try again later with growing delays, at most 5 attempts or 24 hours |
| anything else | mark the row sent (give up) |

Sent and abandoned rows are removed after 24 hours. The request carries `TTL: 86400`.

### App

The user turns notifications on in the profile screen; nothing is registered before that. The
app asks for `POST_NOTIFICATIONS` at that moment. It unregisters from the distributor and
deletes the server subscription when the user turns the setting off, logs out, deletes the
account or the session expires. When the distributor gives a new endpoint the app sends it
again. A message that could not be decrypted, has an unknown `v` or `kind`, or is malformed is
ignored. Tapping a notification opens the group; an id the user cannot see shows nothing.

## Consequences

- A push provider learns timing and the phone's address, not content.
- Users need a second app and, for the operator's own server, one setting in it. Many will not
  do this; FCM (later) covers users with Google services.
- The sender runs with the application role. Whoever controls that role can read queued
  endpoints and keys through `push_claim` and could then send false notifications. They contain
  no data, and the app shows only its fixed text.
- A user can make the server post encrypted bytes to a one-segment path of an allowed origin.
- A distributor that requires VAPID, or uses another URL shape, does not work yet.
- Delivery is best effort. Nothing depends on a notice arriving.

## Alternatives considered

- **FCM now.** Needs owner-held Google credentials and flavor-specific client code. Later.
- **The app keeps its own connection** (foreground service). No second app, but battery cost and
  a permanent notification.
- **Any public `https` endpoint**, with address filtering. More distributors work, but the
  server could be made to call any host. The allowlist is simpler to get right.
- **Row-level security with direct grants** instead of functions. The sender has no user
  context, and delivery rows of other users must be written by the person who acted.
- **Database triggers** to queue notices. Hidden behavior on the ledger tables, harder to test.
- **Sending from the request.** A slow push server would slow or break the change itself.
