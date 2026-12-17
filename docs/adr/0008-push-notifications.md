# 0008. Push notifications over UnifiedPush

- Status: Accepted
- Date: 2026-12-02
- Amended by [0013](0013-built-in-push-receiver.md): the app can receive without a distributor
  app.
- Amended 2026-12-03 after the security review: at most 10 subscriptions per user, an enqueue
  that does not wait for locked rows, a payload padded to 256 bytes, a bounded sender round and
  `push_gone` matching the endpoint.
- Amended 2026-12-16 with migration `0026_activity_push`: notices about new chat messages and new
  shared files of an event (see [Activity notices](#activity-notices-migration-0026)).
- Amended 2026-12-16 (DONG-135) with migration `0027_bearer_consent`: four kinds for payer and
  guardian requests (see [ADR-0017](0017-bearer-consent.md)).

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

| `kind` | `id` is | Since |
| --- | --- | --- |
| `event_finalized` | the event | `0016` |
| `transfer_pending`, `transfer_confirmed`, `transfer_rejected` | the transfer | `0016` |
| `chat_message` | the event of the conversation | `0026` |
| `event_files` | the event of the shared files | `0026` |
| `bearer_request`, `bearer_accepted`, `bearer_ended` | the request | `0027` |
| `bearer_added` | the dependent | `0027` |

Amended 2026-12-16 (DONG-135): the four kinds of `0027` go to the person asked
(`bearer_request`), to the asker (`bearer_accepted`), to the sides of an ended household that did
not end it (`bearer_ended`) and to the payer of a household a dependent joined (`bearer_added`,
not when the payer did it). Their enqueue functions take only an id, read the recipients from the
stored rows and queue only for a row changed in the current transaction. `push_claim` drops an
unsent `bearer_request` whose request is no longer pending.

No name, amount, title, note, message text or file name is ever in a payload.
Before encryption the JSON is padded with trailing spaces to 256 bytes, so the length of a message
does not show its kind.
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

An endpoint is accepted only when the raw string, at most 512 ASCII characters, fully matches
`^https://<host>(:<port>)?/[A-Za-z0-9_-]{1,128}(\?up=1)?$`, built once per allowed origin:

- `<host>` is that origin's host exactly, lowercase, without a trailing dot (no suffix or
  wildcard match);
- `:<port>` appears only when the configured origin names a port;
- so there is no user info, no fragment, no other path or query. This is the shape of an ntfy
  UnifiedPush endpoint.

The same check runs again before every send, so removing an origin stops delivery to it. The
sender posts exactly that string, verifies certificates, follows no redirect, ignores proxy
environment variables, uses a 5 second connect and 10 second total timeout and reads at most
4 KiB of the response. We do not filter resolved addresses: the user cannot choose a host, and a
hijacked name of an allowed host cannot present a valid certificate for it from an internal
service. Other distributor URL shapes are not supported in this phase.

### Storage (migration `0016`)

`0016` follows `0015_transfer_receipts`; it merges after that migration or is renumbered.

- `push_subscriptions`: one row per session (primary key `session_id`, references `sessions`),
  `user_id`, `endpoint` (unique), `p256dh`, `auth`, timestamps.
- `push_outbox`: one row per subscription and notice, unique on (`session_id`, `kind`,
  `group_id`, `object_id`) because transfer ids are unique only inside a group; plus
  `created_at`, `sent_at`, `attempts`, `next_attempt_at`; references `push_subscriptions` with
  `ON DELETE CASCADE`.

Both tables have forced row-level security, one policy for `opendong_owner`
(`USING (true) WITH CHECK (true)`, without it the functions see nothing) and **no policy and no
grant for `opendong_app`**. The application reaches them only through `SECURITY DEFINER`
functions owned by `opendong_owner`, each with a fixed `search_path` ending in `pg_temp`.
`EXECUTE` is revoked from `PUBLIC` and granted to `opendong_app` (not for the trigger function).
Caller checks use `app_current_user_id()` and `app_current_group_id()`, which already turn an
empty setting into NULL.

| Function | Caller check and effect |
| --- | --- |
| `push_subscribe(session, endpoint, p256dh, auth)` | reads the caller's own, unrevoked session `FOR SHARE` (so a revoke cannot slip past). Removes another session's row with the same endpoint, then upserts this session's row in place (`ON CONFLICT (session_id) DO UPDATE`, never delete and insert) and drops its queued notices. A user keeps at most 10 subscriptions: this one and the 9 newest others by `updated_at`. Concurrent calls of one user are serialized by an advisory lock on the user, taken before the one on the endpoint. |
| `push_unsubscribe(session)` | the session is the caller's own. |
| `push_status(session)` | the session is the caller's own; returns whether a row exists. |
| `push_enqueue_event_finalized(event)` | the event is in the current group and the caller is an active member of it. |
| `push_enqueue_transfer(transfer)` | the transfer is in the current group and the caller is a party to it or the custodian recorded on it. |
| `push_enqueue_chat_message(message)` (`0026`) | the message is in the current group, was sent by the caller in this transaction, is not deleted and belongs to the conversation of an event. |
| `push_enqueue_event_file(file)` (`0026`) | the file is in the current group and was stored by the caller's person in this transaction. |
| `push_event_visible(group, event, user)` (`0026`) | not granted to `opendong_app`. For `push_claim`: asks `event_visible_to` with `app.group_id` bound to the notice's group for that one call, because the sender has no group setting. |
| `push_claim(limit, max_idle)` | none (the sender). Takes due rows with `FOR UPDATE SKIP LOCKED`, counts the attempt, sets the next one. |
| `push_done(id)`, `push_gone(session, endpoint)` | none (the sender). `push_gone` deletes the subscription only if both match. |

The enqueue functions take only the object's id. They derive recipients and kind from stored
rows, and they queue **only when that row changed in the current transaction**
(`events.finalized_at = now()`, `ledger_transfers.created_at = now()` for a pending transfer,
`decided_at = now()` for a decided one). Otherwise they do nothing, so an idempotent replay or a
wrong call cannot notify again, pick a recipient or invent a notice.

An enqueue first locks the target subscriptions with `FOR KEY SHARE SKIP LOCKED` and inserts only
for the rows it locked, so a concurrent unsubscribe cannot raise a foreign-key error and is not
waited for; a skipped subscription gets no notice. Both enqueue functions set
`lock_timeout = '2s'` for any other lock. For the kinds of `0016` the insert is
`ON CONFLICT (session_id, kind, group_id, object_id) DO UPDATE SET sent_at = NULL, attempts = 0,
created_at = now(), next_attempt_at = now() WHERE push_outbox.sent_at < now() - interval '10 minutes'`: a queued
notice is not queued twice, one sent less than 10 minutes ago is dropped, an older sent row is
reused.

A trigger on `sessions`, `AFTER UPDATE OF revoked_at ... WHEN (OLD.revoked_at IS NULL AND
NEW.revoked_at IS NOT NULL)`, removes that session's subscription. This covers logout, replaced
logins, revoked devices, refresh-token reuse, password change and reset, and account deletion.
The trigger function is `SECURITY DEFINER`. An expired refresh token revokes nothing, so the
sender removes those subscriptions (see Delivery).

### Who is told

Never the person whose action caused the notice. A person is reached through
`group_people.user_id` and only while an active member (`kind = 'member'`, `left_at IS NULL`,
user not deleted).

| Notice | Recipients |
| --- | --- |
| `event_finalized` | every person with a member-account line in the event's unreversed `kind = 'event'` ledger entry (as `app_event_posted_lines` reads them; cover entries do not count) |
| `transfer_pending` | the one who can confirm: for a deposit the custodian recorded on it, while still the group's custodian; else the receiving person |
| `transfer_confirmed`, `transfer_rejected` | the paying side, the receiving side and the creator |

| Transfer kind | Paying side | Receiving side |
| --- | --- | --- |
| payment | `from_person_id` | `to_person_id` |
| deposit | `from_person_id` | `custodian_person_id` |
| refund, payout | `custodian_person_id` | `to_person_id` |

A transfer created already confirmed is a `transfer_confirmed` notice. Cancelling a transfer and
reopening an event send nothing.

### Activity notices (migration `0026`)

Added 2026-12-16. Both kinds tell the same people: everyone `chat_audience('event', event)` returns
(the active members who can see the event), except the caller.

| Notice | Queued for | Nothing is queued for | Delay | Gap |
| --- | --- | --- | --- | --- |
| `chat_message` | a newly stored message of an event's chat | an edit, a delete, a reaction, a pin, a replayed send | 5 seconds | 1 minute |
| `event_files` | a newly stored shared file | a removal, a replayed upload | 30 seconds | 10 minutes |

One row per subscription, kind and event. Activity is merged instead of dropped:

- no row yet: a new one, due after the delay;
- a row that is still queued: left alone, it already announces the event;
- a sent row: queued again, due after the delay or one gap after it was last sent, whichever is
  later (`GREATEST(now() + delay, sent_at + gap)`).

Before claiming, `push_claim` drops a queued row of these kinds when there is nothing left to say:

- the recipient can no longer see the event, or the event is gone;
- `chat_message`: the recipient has nothing unread in the conversation, counted as
  `chat_summaries` counts it (messages above their read position that are not theirs, not deleted
  and not hidden by them);
- `event_files`: no file of the event by somebody else exists that is as new as the row (stored
  no earlier than one second before the row was queued).

### Delivery

The service calls the enqueue function in the same transaction as the change, inside a savepoint
(`begin_nested`): if it fails, the failure is logged without ids and the change goes on. A notice
never fails the change. A create that was a replay (`created` false) does not call it. Nothing is
sent inside the request.

A background task in the API process, like the object sweeper, claims due rows every few
seconds. `push_claim` commits before any HTTP call; `push_done` and `push_gone` each run in their
own transaction. A whole round is bounded to 120 seconds. Before returning rows, `push_claim`:

- removes subscriptions whose session is revoked, belongs to a deleted user or was not seen
  within `max_idle` (the refresh-token lifetime);
- removes queued notices whose recipient is no longer an active member, `transfer_pending`
  notices of a transfer that is no longer pending, `event_finalized` notices of an event that
  is no longer finalized, and activity notices with nothing left to say (see Activity notices).

| Answer from the push server | Effect |
| --- | --- |
| 2xx | mark the row sent |
| 404, 410 | delete the subscription, only if it still has that endpoint |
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
- Whoever knows a device's endpoint can take over its subscription, and that device then stops
  getting notices. Endpoint paths are long and random.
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
