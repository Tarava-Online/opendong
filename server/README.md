# Open Dong server

FastAPI + SQLAlchemy 2 (async) + Alembic on PostgreSQL 16. Python 3.12, managed with
uv.

## Setup

To run a server for real users, use the Docker Compose kit in
[deploy/README.md](../deploy/README.md). The steps below are for development.

```sh
cd server
uv python install 3.12          # if 3.12 is missing
uv sync                         # installs the locked dependencies (incl. dev)
```

## Database roles (created by the operator, not by migrations)

Row-level security only protects data when the application does **not** connect as the table
owner or as a superuser. Create two roles before the first migration:

| Role | Purpose | Must be |
| --- | --- | --- |
| `opendong_owner` | owns the schema, runs Alembic migrations | not superuser |
| `opendong_app` | login role used by the running API | not owner, not superuser, no `BYPASSRLS` |

```sql
CREATE ROLE opendong_owner LOGIN PASSWORD '<generate one>' NOSUPERUSER NOBYPASSRLS;
CREATE ROLE opendong_app   LOGIN PASSWORD '<generate one>' NOSUPERUSER NOBYPASSRLS
                           NOCREATEDB NOCREATEROLE;
GRANT USAGE, CREATE ON SCHEMA public TO opendong_owner;
GRANT USAGE ON SCHEMA public TO opendong_app;
```

The migration grants table privileges to `opendong_app` and fails if that role is missing.
Every request that touches tenant data must go through `app.db.tenant_session`, which sets
`app.user_id` / `app.group_id` for the current transaction only. The SQL functions
`app_current_user_id()` / `app_current_group_id()` return NULL for a missing or empty setting,
so an unset session matches no rows.

## Tenant isolation rules

- `tenant_session(user_id, group_id)` must only receive ids the caller has **already
  authorised** (for groups: confirmed by `my_group_memberships()`). On the group tables RLS
  also requires an active membership, but roles are decided by the API alone.
- Setting `app.*` variables by hand (`SET`, `set_config`) anywhere outside `app/db.py`
  (`tenant_session`, `user_session`, `bind_group`) is forbidden.
- Never build SQL by string formatting or concatenation; use bound parameters.

## Configuration

Every value comes from an environment variable, or from a file named by `<VARIABLE>_FILE`
(Docker/Kubernetes secrets). A `.env` file is read only if `OPENDONG_ENV_FILE` names it.

| Variable | Required | Meaning |
| --- | --- | --- |
| `OPENDONG_DATABASE_URL` | yes | URL for the running API (role `opendong_app`), e.g. `postgresql://opendong_app:<password>@<db-host>:5432/opendong` |
| `OPENDONG_MIGRATION_DATABASE_URL` | for migrations | same database, role `opendong_owner` |
| `OPENDONG_DEBUG` | no | development mode, never in production: `true` enables `/docs`, `/redoc`, `/openapi.json`, drops the CSP and allows the `console` mail backend (default `false`) |
| `OPENDONG_JWT_PRIVATE_KEY` | yes | PKCS#8 PEM of the Ed25519 key that signs access tokens; normally supplied as `OPENDONG_JWT_PRIVATE_KEY_FILE=<path>` |
| `OPENDONG_JWT_PREVIOUS_PUBLIC_KEYS` | no | PEM bundle of older public keys that still verify tokens during a key rotation (`..._FILE` works too) |
| `OPENDONG_JWT_ISSUER` | no | `iss` claim (default `opendong`) |
| `OPENDONG_REDIS_URL` | yes | e.g. `redis://:<password>@<redis-host>:6379/0`; rate limits and lockout (see below) |
| `OPENDONG_TRUSTED_PROXY_HOPS` | no | number of reverse proxies in front of the API (default `0`) |
| `OPENDONG_CLIENT_IP_HEADER` | no | CDN header that carries the client address (see Client address) |
| `OPENDONG_CLIENT_IP_HEADER_SOURCES` | with the header | comma-separated CIDRs of the CDN |
| `OPENDONG_MAIL_BACKEND` | yes | `smtp`, or `console` (only with `OPENDONG_DEBUG=true`, see Mail) |
| `OPENDONG_SMTP_HOST` | with `smtp` | e.g. `smtp.example.org` |
| `OPENDONG_SMTP_PORT` | no | default `587` |
| `OPENDONG_SMTP_USERNAME` | no | login is attempted only when set |
| `OPENDONG_SMTP_PASSWORD` | no | normally `OPENDONG_SMTP_PASSWORD_FILE=<path>` |
| `OPENDONG_MAIL_FROM` | with `smtp` | sender address, e.g. `noreply@example.org` |
| `OPENDONG_SMTP_TLS` | no | `starttls` (default) or `tls` (implicit); plain text is not offered |
| `OPENDONG_S3_ENDPOINT_URL` | yes | URL of the S3-compatible store, `https`; plain `http` only for a loopback host with media keys or with `OPENDONG_DEBUG=true`. Without media keys it must be reachable by the apps too (see Profile) |
| `OPENDONG_S3_BUCKET` | yes | a **private** bucket, e.g. `opendong-media` |
| `OPENDONG_S3_REGION` | yes | e.g. `garage` for the development Garage |
| `OPENDONG_S3_ACCESS_KEY` | yes | access key id (`..._FILE` works) |
| `OPENDONG_S3_SECRET_KEY` | yes | secret key; normally `OPENDONG_S3_SECRET_KEY_FILE=<path>` |
| `OPENDONG_MEDIA_KEYS` | no | keys that encrypt the stored objects ([ADR-0015](../docs/adr/0015-encryption-of-stored-files.md)): one per line, 64 hex digits (`openssl rand -hex 32`), the first encrypts and all decrypt; normally `OPENDONG_MEDIA_KEYS_FILE=<path>`. Empty: objects are stored as they are. Objects stored before need `python -m app.storage.encrypt` once, with the API stopped |
| `OPENDONG_PUBLIC_URL` | with media keys | `https` address of this API as the apps see it; photos and files are then loaded from `/v1/media/` of it |
| `OPENDONG_INVITE_CODE_KEY` | yes | secret of at least 32 bytes (`openssl rand -hex 32`) that keys the stored invite codes; normally `OPENDONG_INVITE_CODE_KEY_FILE=<path>`. Changing it voids every outstanding invite code |
| `OPENDONG_FILES_SERVER_QUOTA_BYTES` | no | bytes of all shared files of events together (default `5368709120`, 5 GiB; `0` switches their upload off) |
| `OPENDONG_OBJECT_SWEEP_INTERVAL_SECONDS` | no | how often queued object deletions are retried (default `300`, 1 to 86400) |
| `OPENDONG_PUSH_ALLOWED_ORIGINS` | no | comma-separated `https` origins of the UnifiedPush servers the API may call, e.g. `https://push.example.org`; empty (default) means push is off (see Push notifications) |
| `OPENDONG_PUSH_APP_ORIGIN` | no | the one of those origins that is your own push server; the app may then receive without a distributor app (ADR-0013). Anything not in the list stops the start |
| `OPENDONG_BILLING_SKUS` | no | comma-separated SKU ids that can be bought; empty (default) means all. An unknown id stops the start. Paid purchases of other SKUs keep working |
| `OPENDONG_ENV_FILE` | no | path of a dotenv file to load |
| `OPENDONG_<NAME>_FILE` | no | read `OPENDONG_<NAME>` from this file instead |

The server refuses to start (without printing any value) when the JWT key, the Redis URL, the
mail backend, the object store settings or the invite code key are missing or invalid. It does not contact the store
at startup.

## Authentication

Design: [ADR-0002](../docs/adr/0002-auth-without-sms.md), recovery amended by
[ADR-0003](../docs/adr/0003-email-recovery.md). Phone + password, no SMS: the number is not
verified. After sign-up the app collects an email (`PUT /v1/me/email`, which always needs the
account password), confirms it with a
6-digit code (`POST /v1/me/email/verify`), and a forgotten password is reset with a 6-digit code
sent to that verified email (`POST /v1/auth/recover/request`, then `/v1/auth/recover`).

### Mail

Codes and notices are plain-text mail (Persian then English, no links). They are sent after the
HTTP response, so a slow or failing mail server never delays or breaks a request; a failure is
logged without the address or the code. Codes live in Redis only (SHA-256, 10 minutes, 5 tries).

- `smtp`: standard-library `smtplib`, 10-second timeout, STARTTLS by default or implicit TLS
  (`OPENDONG_SMTP_TLS=tls`). Needs `OPENDONG_SMTP_HOST` and `OPENDONG_MAIL_FROM`; the provider is
  the operator's choice.
- `console`: **development only.** Prints every message, including the codes, to standard
  output, and the server logs a warning at startup. The server refuses to start with it unless
  `OPENDONG_DEBUG=true`. Never use it in production.

Generate the signing key once and keep it out of the repository and the image:

```sh
openssl genpkey -algorithm ed25519 -out jwt.pem     # PKCS#8 PEM
chmod 600 jwt.pem                                   # then OPENDONG_JWT_PRIVATE_KEY_FILE=<path to jwt.pem>
```

To rotate, generate a new key, put the old **public** key in the previous-keys bundle
(`openssl pkey -in <old private key> -pubout`), restart, and drop it from the bundle after the
longest access-token lifetime (10 minutes) has passed.

**Redis is required** for rate limits and the progressive lockout. If Redis is unreachable,
sign-up, login, recover, refresh and the password confirmations answer `503 unavailable` (fail
closed). Windows are fixed windows. The lockout is atomic (one Redis script, counted before the
password or code is checked): per phone number (keyed by a SHA-256 of the number) at most 5
checks, then a 60 s lock that doubles with every further attempt up to 1 hour. Login and the
reset code share it, and a successful reset clears it. A pending reset code is also voided when
the password is changed or a new email is verified. The reset confirm step is limited to 20
attempts per client IP in 5 minutes.

**Client address.** Limits are per client IP. By default the peer address is used and
`X-Forwarded-For` is ignored. Behind a reverse proxy set `OPENDONG_TRUSTED_PROXY_HOPS` to the
number of proxies; the entry that many positions from the **right** of `X-Forwarded-For` is
used (the left-most entry is client-controlled and never trusted). Make sure the proxy appends
to, or overwrites, the header and that the API is reachable only through it.

If a CDN sits in front of a proxy that discards the CDN's `X-Forwarded-For`, set
`OPENDONG_TRUSTED_PROXY_HOPS` so that the address found is the CDN's, and set
`OPENDONG_CLIENT_IP_HEADER` to the CDN's client-address header with
`OPENDONG_CLIENT_IP_HEADER_SOURCES` to the CDN's ranges. The header counts only for requests
from those ranges, and only when it appears once with one IP address. Check that the CDN
overwrites a value the client sends, and keep the ranges up to date.

The migration `0002_auth` creates `users`, `sessions`, `refresh_tokens` (RLS enabled and forced)
and four `SECURITY DEFINER` functions used before a user is known. Every request after that
runs through `app.db.user_session`, which sets only `app.user_id`.

## Profile, photo, export and deletion

- `PATCH /v1/me` changes the display name, payment card (Luhn) and IBAN (`IR`, mod 97). Persian
  and Arabic-Indic digits are stored as ASCII. Card and IBAN are returned only to their owner
  (who else may see them is decided in E5).
- `PUT /v1/me/avatar` accepts JPEG, PNG or WebP (decided by content) up to 5 MiB and 25 million
  pixels. The upload is read after authentication, stays in memory, and is re-encoded to a JPEG
  of at most 512 px with no metadata, stored as `avatars/<random uuid>.jpg`. Only the first frame
  of an animation is kept. At most two images are decoded at a time per process. Limit the
  request body size at the reverse proxy too (a little over 5 MiB).
- Uploads are limited to 10 per user per hour (429; counted before the body is read, 503 if
  Redis is down). An upload that waits more than 5 seconds for a free decoder answers 503.
- `avatar_url` is a presigned GET URL valid for 300 seconds. It is signed for
  `OPENDONG_S3_ENDPOINT_URL` (path style), so that address must be reachable by the apps, over
  HTTPS in production. Keep the bucket private. With `OPENDONG_MEDIA_KEYS` every URL of a photo
  or file points to `GET /v1/media/{token}` of the API instead, valid as long, and only the API
  needs to reach the store.
- Receipts of expenses (`POST` and `DELETE` under
  `.../expenses/{expense_id}/receipts`, [ADR-0006](../docs/adr/0006-expenses-receipts.md))
  live in the same bucket. An upload takes the same formats and limits as a photo and is
  re-encoded to a JPEG of at most 2048 px and 5 MiB with no metadata, stored as
  `receipts/<random uuid>.jpg` and listed in `expense_receipts` (migration
  `0009_expense_receipts`). At most 5 per expense, and 30 uploads per user per hour. Their
  `url` is a presigned GET URL valid for 300 seconds.
- The cover image of an event (`PUT` and `DELETE` under `.../events/{event_id}/cover`,
  [ADR-0005](../docs/adr/0005-events-attendance-lifecycle.md)) takes the same image rules and
  shares the upload limit. It is stored as `event-covers/<random uuid>.jpg` and listed in
  `event_covers` (migration `0017_event_cover`), one per event. A cancelled event takes no new
  cover, but the one it has can be removed. A database trigger queues the
  key of every deleted row, also when the row goes with its event.
- Shared files of an event (`.../events/{event_id}/files`,
  [ADR-0009](../docs/adr/0009-event-shared-files.md), migration `0023_event_files`): photos,
  music and documents of at most 20 MiB, judged by content, stored as
  `event-files/<random uuid>.<extension>` as an attachment. Photos are re-encoded to at most
  2560 px and keep only the place and time of capture; music and documents are stored byte for
  byte. At most 500 files and 200 MiB per event, 1 GiB per group and
  `OPENDONG_FILES_SERVER_QUOTA_BYTES` per server; 200 uploads and 600 download URLs per user
  per hour; three uploads at once per process. Files stay when their uploader deletes the
  account. The proxy must allow the body size and time
  ([deploy/README.md](../deploy/README.md#shared-files-of-events)), and the bucket listing
  for orphans of `event-files/` compares with `event_files.object_key`.
- Replacing or removing a photo, and deleting the account, queue the old key in
  `pending_object_deletes` in the same transaction, then delete the object right after the
  commit. Removing a receipt, or deleting its expense, does the same; there a database trigger
  queues the key of every deleted `expense_receipts` row. If the store fails then, the request
  still succeeds and the row stays. A background task in every API process retries the queue
  (100 keys per round, `attempts` counts the failures; it never gives up). An upload that fails
  after, or while, storing its object is queued too. An upload while the store is down answers
  503.
- A process that is killed between storing an object and committing the upload can still leave
  an orphan. To find one, compare the `avatars/` listing of the bucket with `users.avatar_key`,
  the `receipts/` listing with `expense_receipts.object_key`, the `transfer-receipts/` listing
  with `transfer_receipts.object_key` and the `event-covers/` listing with
  `event_covers.object_key`. A key still in
  `pending_object_deletes` is not an orphan: the sweeper will delete it. Take the listing
  first and query afterwards, and leave very new objects alone, because an upload stores its
  object before it commits its row. Query as `opendong_owner` or a superuser: row-level
  security shows these rows to the application role only within a user's or group's session,
  so there every object could look like an orphan.
- The application role can only `INSERT` into the queue. The sweeper uses the same role through
  three `SECURITY DEFINER` functions, which never return a key that a user or a receipt still
  uses, so the API does not need the owner's credentials.
- To back up and restore the stored images, see
  [deploy/README.md](../deploy/README.md#backups).
- `GET /v1/me/export` returns the user's own data as a JSON attachment (5 per hour; 503 if Redis
  is down), including group memberships and the dependents the user guards.
- `POST /v1/me/delete` needs the password (shared lockout). The `users` row stays as a tombstone
  with every personal column set to NULL, all sessions are revoked, outstanding email codes are
  removed, and the number can sign up again. The device name of every session is set to an empty
  string. Session rows (with the random device ids) and token hashes remain for reuse detection;
  no request can reach them. `app.me.balance.BalanceGuard` always reports 0 until the ledger
  exists.

The migration `0003_profile` creates the queue and its functions. Run
`alembic upgrade head` **before** starting this version: without it, replacing or removing a
photo and deleting an account with a photo fail. Downgrading drops the queue, including keys
that are still pending.

## Events

Design: [ADR-0005](../docs/adr/0005-events-attendance-lifecycle.md); the API is in the contract
under the `events` tag.

- Migration `0005_events` creates `events`, `event_attendees` and `event_guests` (RLS enabled and
  forced), the definer functions `app_can_see_event()` and `events_release_left_people()`,
  triggers for the lifecycle and read-only rules, and `groups.open_events` (kept by a trigger).
  The downgrade deletes every event.
- Leaving, removal and account deletion call `events_release_left_people()` in the same
  transaction.
- "Today" is the date in `Asia/Tehran`; the `tzdata` dependency supplies the zone where the
  system has no time zone database.
- An event that was never published (a draft, or a draft that was cancelled) is visible to its
  organizer only.
- The database refuses to finalize an event while an attendance has no snapshot.
- Limits: 500 draft or scheduled events per group, 50 guests per event, 100 attendees, 90 days
  per event; 30 event creations per user per hour (Redis down: 503).

## Groups and invites

Design: [ADR-0004](../docs/adr/0004-groups-households-invites.md); the API is in the contract
under the `groups` tag.

- Migration `0004_groups` creates `groups`, `group_people` and `group_invites` (RLS enabled and
  forced, no `DELETE` for the app role) and ten `SECURITY DEFINER` functions: the nine of the
  ADR and `my_group_export()`, which gives the data export the memberships the user has left.
  Run `alembic upgrade head` **before** starting this version; account deletion and the export
  need it too. The downgrade deletes every group.
- Every change in a group locks the group row first, so the last-admin, bearer and size rules
  hold under parallel requests.
- Limits: 30 active groups per user, 100 active people and 20 active invites per group; 10
  group creations per user per hour, 20 invite codes per group per hour, 20 phone invites per
  group per day; 10 failed invite codes per user and 30 per IP per hour. Redis down: 503.
- Invite codes are shown once and stored as HMAC-SHA256 under `OPENDONG_INVITE_CODE_KEY`.
- Leaving or removal sets `left_at`; when the last member goes, the group's invites are revoked.
  Deleting an account leaves every group and promotes the longest-standing member where needed.

## Push notifications

Design: [ADR-0008](../docs/adr/0008-push-notifications.md); migration `0016_push`. The built-in
receiver of the app: [ADR-0013](../docs/adr/0013-built-in-push-receiver.md).

- Each entry of `OPENDONG_PUSH_ALLOWED_ORIGINS` is `https://host` or `https://host:port`,
  lowercase, without a path or a trailing slash or dot. Anything else stops the start. An
  endpoint is accepted, and later called, only as `<origin>/<token>` or `<origin>/<token>?up=1`.
- With at least one origin, every API process runs a sender that takes queued notices every 5
  seconds. It sends a kind and two ids, encrypted for the device (RFC 8291). Removing an origin
  stops delivery to it.
- The sender ignores proxy environment variables and follows no redirect, so the API needs a
  direct route to the listed origins.
- Subscribing is limited to 20 per user per hour (503 if Redis is down). Endpoints and keys are
  not logged, returned or exported.
- A user keeps at most 10 subscribed devices, the newest.

## Chat

Design: [ADR-0010](../docs/adr/0010-chat-module.md); migration `0018_chat`. Phase 1 serves the
HTTP API of the `chat` tag of the contract and the realtime gateway of
[`contract/chat-ws.md`](../contract/chat-ws.md): `POST /v1/chat/ws-ticket` and the WebSocket
`/v1/chat/ws`.

- It needs **no new setting**. Rate limits, tickets, typing marks, the socket registry and the
  pub/sub of the gateway use the Redis of the API (reachable by the API only, with
  authentication: the channels carry message text). Tickets and typing keys expire in 30 s and
  5 s.
- The image starts uvicorn with `--ws-max-size 4096`, the client frame limit of the contract
  (uvicorn's default is 16 MiB). Keep that option if you change the command, and put a proxy
  idle timeout of at least 60 s in front of the WebSocket (the server pings every 25 s).
- The module is `app/chat` (imports nothing else from `app`, SQL in `app/chat/sql`, which the
  migration loads and the image contains). The `event` adapter is `app/events/chat_access.py`,
  the identity and limiter adapters are `app/chat_host.py`.
- The tables have no policy and no grant for the application role. It reaches chat only through
  the `SECURITY DEFINER` functions `chat_*`; `chat_access` is the one host function it may call.
- The service calls a `ChatPublisher` after each commit; `RedisChatPublisher` builds each change
  with `chat_publish_view` and publishes it, and the gateway makes one frame per recipient (it
  never forwards the envelope). Session revocations (logout, revoke, replaced login, refresh
  reuse, password change, recovery, account deletion) are published too and close the sockets.
- Deleting an account keeps its messages with the name it had (a trigger on `users`). The
  data export has `chat_messages`.
- The downgrade of `0018_chat` refuses while a message exists.

## Paid modules (Cafe Bazaar)

Design: [ADR-0011](../docs/adr/0011-paid-modules-bazaar.md); migrations `0019_billing` and
`0020_chat_gating`; code in
`app/billing`. Routes (tag `billing`): `GET /v1/billing/products`, `GET /v1/billing/entitlements`,
`POST /v1/billing/intents`, `POST /v1/billing/purchases`, `POST /v1/billing/refresh`.

- Settings (all optional; a fork without them sells nothing and checks nothing):
  `OPENDONG_BAZAAR_API_TOKEN_FILE` (file with the per-app Bazaar token; billing is "configured"
  only when it exists and is not empty), `OPENDONG_BAZAAR_PACKAGE_NAME`,
  `OPENDONG_BAZAAR_BASE_URL`, `OPENDONG_BAZAAR_USE_ACTIVE_SUBSCRIPTIONS` (default
  off; fallback for a restore with a renewal token, unverified, see the ADR),
  `OPENDONG_BAZAAR_CALLS_PER_HOUR` (default 300: the most calls to Bazaar per hour for the whole
  server, one Redis counter shared by the purchase and refresh routes and the sweep; past it the
  routes answer 503 `billing_unavailable` with `Retry-After: 300` and the sweep ends with
  `stopped=cap`). The API token is never logged or returned.
- `linkedSubscriptionToken` (first token or previous one) is **still to be verified with real
  calls**. A subscription bound from the initial token (the status API answered) is stored with
  no linked token, so the refresh asks Bazaar about that token; only a binding through the
  active-subscriptions fallback stores the linked token and asks about it.
- No database transaction is open while Bazaar is called: the writing functions lock the user's
  row. A purchase is bound in three steps (look up the payload, ask Bazaar, bind), a refresh in
  three (read what is due, ask Bazaar for at most 5 rows, write).
- `payload` of `POST /v1/billing/purchases` is optional. A payload this account issued is the
  normal path. With none, or one this account did not issue, the purchase is restored
  automatically: a paid purchase that is bound to no account is bound to the account that asks
  (owner decision 2026-12-05). Bazaar must confirm it is paid (a refunded one-time purchase is
  422 `purchase_not_valid`; a subscription must end in the future), for the SKU sent, and no
  other account may hold the token (409). So a deleted and re-created account gets its purchase
  back without a grant. Two accounts that share one Bazaar account can claim each other's
  unbound purchase; the grant command below settles disputes.
- `POST /v1/billing/purchases` is limited to 20 per hour per account and 60 per hour per
  address (an IPv6 address counts as its /64 network), counted before any Bazaar call on both
  paths. A refund is noticed when the app
  refreshes and by the hourly sweep below.

### Chat gating and the entitlement switch (DONG-106)

Migration `0020_chat_gating`; ADR-0011, "Chat rules". With the switch **on**, the conversation of
an event is *unlocked* when the organizer holds an active `chat` entitlement at the first check,
the unlock is stored (`event_chat_unlocks`) and stays when the organizer changes or leaves; a
refund of the unlocking purchase, the revoke or expiry of the unlocking grant, or the deletion of
the account that holds it (the deletion releases its purchases) locks it again. A member posts
only with an own active `chat` entitlement. Otherwise `can_post` is false and `read_only_reason`
is `locked` (conversation not unlocked) or `not_paid` (unlocked, the member holds none); `draft`
and `cancelled` come first. Reading, `can_moderate` and visibility do not change. A group grant
counts only for the events of its own group.

- **The rule is in SQL, once**: `chat_gate_reason(event, user)`, called by `chat_access`,
  `chat_audience` and so by every function of the chat module. The Python code only calls
  `chat_unlock_event` (in the transaction of a send, before `chat_send`) to store the unlock.
- **The switch is a database row** (`billing_config`, default off; read by `billing_enforced()`),
  not a setting: no environment variable or session setting can change it, and the application
  role cannot write it. The owner flips it:

  ```sh
  python -m app.billing.cli enforce status|on|off
  ```

  `on` is refused when billing is not configured here (no token file); a server whose database
  says "on" and has no token file refuses to start; so does one whose database says "off" while
  the retired `OPENDONG_ENTITLEMENT_ENFORCED` is set to a true value (run `enforce on` first,
  then unset it). The SQL gate reads the row on every call, so a flip counts at once, with no
  restart; only the `enforced` flag that `/billing/products`, `/billing/entitlements` and the
  Python helper report is cached for five seconds in each process (`ENFORCED_TTL_SECONDS`). With
  it off, everything answers as before the migration.

### Refund sweep (operator command, run hourly)

```sh
python -m app.billing.cli sweep [--limit N] [--dry-run]
```

A bounded scheduled check, not continuous polling. It runs as the owner (same connection as the
grant command) and needs the Bazaar token file (`OPENDONG_BAZAAR_API_TOKEN_FILE`) and the Redis
URL (the call cap is shared with the API). It reads the
purchases that are due, of every account, in one short transaction (a one-time purchase daily for
its first 30 days and then every 30 days; a subscription by the rules of `/refresh`; at most
`--limit` rows, default 200, at most 1000), then asks Bazaar about each one in turn (0.2 s
apart, no transaction open) and writes each answer in its own short transaction. It stops at the
first Bazaar outage, refusal of our API token or when the hourly call cap is reached. A row is
written only if it was not renewed or refreshed meanwhile. `--dry-run` asks Bazaar and writes nothing. The
output is one line, `sweep: due=N checked=N refunded=N failed=N` (plus `stopped=<reason>` when it
ended early); never a token. Exit codes: `0` done, `1` the database failed or Bazaar was
unavailable, refused our token or the cap was reached, `2` bad input, no token file or no
Redis URL. `deploy/README.md` has the
compose service and the cron line.

### Grants (operator command)

Run on the server, with the owner connection (`OPENDONG_MIGRATION_DATABASE_URL`, the variable
that Alembic uses; or `OPENDONG_MIGRATION_DATABASE_URL_FILE` with a secret file). There is no
HTTP route for it.

```sh
python -m app.billing.cli grant --kind chat|media (--phone <number> | --group-id <uuid>) \
    --reason <text> [--until YYYY-MM-DD]
python -m app.billing.cli revoke <grant-id>
python -m app.billing.cli list [--all]
python -m app.billing.cli gift-create CODE --days N --max-groups N --photos N --mib N \
    --redeem-until YYYY-MM-DD
python -m app.billing.cli gift-stop CODE
python -m app.billing.cli gift-list
```

- The phone is read like at sign-up (`09121234567` and `+989121234567` are the same). A group
  grant covers every active member, those who join later too. `--until` is the last day, through
  its end (UTC). `granted_by` is `cli:<operating-system user>`.
- Exit codes: `0` done, `2` wrong input (unknown phone or group, bad date, no such grant, no
  database URL), `1` the database failed. The connection URL is never printed.
- A gift code (ADR-0011, "Gift codes") opens chat and a limited number of photos for a group, once
  per account and once per group. Case, spaces and the Arabic or Persian form of letters and digits
  make no difference. `gift-stop` ends new uses; running gifts go on. To end one gift, `revoke`
  both of its grants (`list` shows them, with the limits of the media grant). Accounts with the
  same verified email count as one. While enforcement is off no code can be used. A downgrade of
  `0024_gift_codes` forgets who used a code: give a code made after it a new name.
- Do not sell grants: what users pay for goes through Bazaar.

## Run

```sh
uv run alembic upgrade head      # as the owner role (OPENDONG_MIGRATION_DATABASE_URL)
uv run uvicorn app.main:create_app --factory --host 127.0.0.1 --port 8000
```

Local services (Postgres, Redis, Garage S3, ntfy; development only, bound to 127.0.0.1):

```sh
cp .env.dev.example .env.dev     # then edit the placeholders; .env.dev is untracked
docker compose --env-file .env.dev -f compose.dev.yaml up -d
```

`.env.dev.example` also holds every `OPENDONG_*` setting the server needs to start in
development (debug mode, console mail, the local Postgres, Redis and Garage). After replacing the
placeholders, creating the [database roles](#database-roles-created-by-the-operator-not-by-migrations)
and the Garage setup below (it prints the S3 key pair), run the two commands above under "Run"
with `export OPENDONG_ENV_FILE=.env.dev`.

Garage needs a one-time setup after the first start (single node, one bucket):

```sh
G="docker compose --env-file .env.dev -f compose.dev.yaml exec garage /garage"
$G status                                   # copy the node id
$G layout assign -z dev -c 1G <node-id> && $G layout apply --version 1
$G key create opendong-dev && $G bucket create opendong-media
$G bucket allow --read --write opendong-media --key opendong-dev
```

## HTTP security headers

The app sets `X-Content-Type-Options`, `Referrer-Policy`, `Cache-Control: no-store`,
`X-Frame-Options` and a restrictive `Content-Security-Policy` on every response, including
unhandled 500s (the CSP is omitted when `OPENDONG_DEBUG=true` so Swagger UI works).
`Strict-Transport-Security` is deliberately **not** set here: configure HSTS at the TLS-terminating
reverse proxy.

## Tests and checks

The tests need a **disposable** PostgreSQL database and a superuser URL in
`OPENDONG_TEST_DATABASE_URL`. They create the two roles, drop and recreate `rls_probe` and run
the migrations. Never point them at a real database.

A guard refuses to start the setup (exit code 2) unless the database host is loopback
(`127.0.0.1`, `::1`, `localhost` or a unix socket) **and** the database name ends with `_test`.
CI service containers that cannot satisfy this may set `OPENDONG_TEST_ALLOW_DESTRUCTIVE=1`.

```sh
export OPENDONG_TEST_DATABASE_URL='postgresql://<superuser>:<password>@127.0.0.1:<port>/<db>'
uv run pytest -q
uv run ruff check . && uv run ruff format --check .
uv run bandit -q -r app
uv run pip-audit
```

The API contract lives in `../contract/openapi.yaml`; a test fails when the generated OpenAPI
paths and methods differ from it.
