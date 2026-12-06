# Chat WebSocket protocol, version 1

Companion of `openapi.yaml` (tag `chat`), which cannot describe WebSockets. Rules and data shapes
(`Message`, change items) are in [ADR-0010](../docs/adr/0010-chat-module.md) and the
`openapi.yaml` schemas `ChatMessage` and `ChatChange`. Served since E8-3.

## 1. Connecting

1. `POST /v1/chat/ws-ticket` with the bearer access token. Answer 201:
   `{"ticket": "odw1_<43 base64url characters>", "expires_in": 30}`. At most 10 per minute per
   user (429); 503 when Redis is down.
2. Open `wss://<api host>/v1/chat/ws`. **No credential, ticket or id in the URL, query, headers or
   subprotocol.** Only TLS outside local development.
3. Send the `auth` frame as the first frame within 5 seconds.
4. The server answers `ready`, or closes.

The ticket is 32 random bytes. The server stores only its SHA-256 as a Redis key, with the user id
and session id as value, for 30 seconds, and consumes it atomically (`GETDEL`), so it works once.
At `auth` the server first subscribes the user's channel (section 7) and then checks that the
session is not revoked and the user not deleted, so a revocation cannot fall between. The socket
stays bound to that user and session; it outlives the access token, not the session.

## 2. Framing

Text frames only, one JSON object each, UTF-8, with a string field `t`. A client frame is at most
4096 bytes. A server frame is at most 65536 bytes; the client must accept 131072. Binary frames,
invalid JSON, an unknown client `t` or missing fields close the socket with 4400. Clients ignore
unknown server `t` values and unknown fields.

A conversation is named in frames by three fields: `group_id`, `kind`, `subject_id`.

`id` in client frames is a client-chosen string of 1 to 36 characters, echoed in the answer.

## 3. Client frames

```json
{"t": "auth", "ticket": "odw1_..."}
{"t": "sub", "id": "1", "group_id": "<uuid>", "kind": "event", "subject_id": "<uuid>"}
{"t": "unsub", "id": "2", "group_id": "<uuid>", "kind": "event", "subject_id": "<uuid>"}
{"t": "typing", "group_id": "<uuid>", "kind": "event", "subject_id": "<uuid>"}
{"t": "pong"}
```

There is no frame that writes a message; writes use HTTP.

## 4. Server frames

### ready

```json
{"t": "ready", "ping_seconds": 25}
```

### ack

Answers `sub` and `unsub`. For `sub` it carries the head; for `unsub` only `t`, `id`, `op`.

```json
{"t": "ack", "id": "1", "op": "sub", "group_id": "<uuid>", "kind": "event",
 "subject_id": "<uuid>", "rev": 63, "my_read_seq": 40, "others_read_seq": 41,
 "can_post": true, "can_moderate": false, "read_only_reason": null}
```

The server registers the subscription **before** it reads the head, so nothing falls between.
Frames of this conversation may arrive before the `ack`. Access is checked on every `sub`; no
access answers an `error` with `not_found`. At most 20 subscriptions per socket
(`limit_reached`). Subscribing twice answers a new `ack`.

### error

```json
{"t": "error", "id": "1", "code": "not_found"}
```

Codes: `not_found`, `limit_reached`, `chat_read_only` (typing without the posting right),
`unavailable`. `id` is `null` when the frame had none. An error does not close the socket.

### change

One per `rev` of a subscribed conversation.

```json
{"t": "change", "group_id": "<uuid>", "kind": "event", "subject_id": "<uuid>", "rev": 57,
 "change": {"type": "message", "rev": 57, "message": {
   "id": "3f0c9a4e-5b0a-4f43-9d3e-7f2b6a1c8d10", "seq": 41, "rev": 57,
   "client_msg_id": "9a1d2c33-0d4e-4c55-8f0a-1b2c3d4e5f60",
   "sender": {"user_id": "5d7e1f20-1111-4a2b-9c3d-000000000001", "name": "Sara", "deleted": false},
   "body": "see you at eight", "mentions": [], "reply_to": null, "reactions": [],
   "attachment": null, "created_at": "2026-12-04T17:20:05.123456Z",
   "edited_at": null, "deleted_at": null, "deleted_by": null}}}
```

- `change` is a change item of ADR-0010 (`message`, `hidden`, `pin`, `sender_deleted`) with the
  **full current state**. `sender_deleted.name` is `null` for an account that sent nothing in this
  conversation (it only reacted, was mentioned or set the pin). `message.rev` can be higher than the frame's `rev` if the message
  changed again before the frame was built.
- `change` is `null` when the rev belongs to a change private to another user (their delete for
  me). It only advances the counter.
- A recipient who has hidden the message gets `change: null` for a `message` item of it, and a
  `pin` item with `pin: null` for a pin of it. A reply preview of a message the recipient has
  hidden may still arrive as `visible` in a frame: the client must show it as hidden, using its
  hidden ids.

### read

Sent when someone's read position grows. Computed for the recipient.

```json
{"t": "read", "group_id": "<uuid>", "kind": "event", "subject_id": "<uuid>",
 "my_read_seq": 40, "others_read_seq": 41}
```

### typing

```json
{"t": "typing", "group_id": "<uuid>", "kind": "event", "subject_id": "<uuid>",
 "user_id": "<uuid>", "ttl": 5}
```

Not sent back to the typing user's own sockets. The receiver shows it for `ttl` seconds after the
last such frame, and removes it when a message of that user arrives.

### ping

Every `ping_seconds`, after the access check of section 6. It lists every current subscription.

```json
{"t": "ping", "conversations": [
  {"group_id": "<uuid>", "kind": "event", "subject_id": "<uuid>", "rev": 63,
   "my_read_seq": 40, "others_read_seq": 41, "can_post": true, "can_moderate": false,
   "read_only_reason": null}]}
```

The client answers `pong`. The server closes a socket that sent nothing for 60 seconds; a client
that receives no frame for 60 seconds reconnects.

## 5. Typing

The client sends `typing` at most once per 3 seconds while the user types, only in a subscribed
conversation where `can_post` is true. The server needs the same, and keeps one Redis key per
user and conversation with a TTL of 5 seconds. While more than 2 seconds of it remain, a repeat is
dropped silently; else it sets the key and publishes. Typing is never stored elsewhere or logged.

## 6. Access while connected

- A revoked session or deleted user is published on the user's channel (section 7), and the
  gateway **closes the sockets of that session at once** with 4401, sending nothing more on them.
- As the backstop, every 25 seconds (never more than 30) the server checks that the session is not
  revoked, the user is not deleted and every subscription is still readable. A revoked session
  closes with 4401; a lost conversation closes with 4403. On reconnect the client subscribes again
  and gets `not_found` for the lost one, and wipes it. If a revocation was not published (Redis
  failure), the session can receive messages until this check, at most 30 s.
- Besides that, each published change carries its audience, computed after the commit, and is
  delivered only to sockets of users in it. Typing and read frames are delivered only while the
  last access check of that subscription succeeded.
- The same check refreshes `can_post` and `read_only_reason` of every subscription (they are in
  each `ping` entry), so a conversation that gets unlocked, locked again or whose member buys chat
  changes within 30 seconds, with no frame of its own.

### `read_only_reason`

`ack` of `sub` and each `ping` entry carry `read_only_reason`: null while `can_post` is true, else
why it is false. Priority: `draft` and `cancelled` (the event), then `locked`, then `not_paid`.

| Value | Meaning | Who sees it |
| --- | --- | --- |
| `draft`, `cancelled` | the event is not open for posts | everyone who can read |
| `locked` | the conversation is not unlocked (ADR-0011): the organizer holds no chat entitlement and no earlier unlock stands | everyone, the organizer too; the app words it by who is looking |
| `not_paid` | the conversation is unlocked but this member holds no chat entitlement of their own | the member |

`locked` and `not_paid` appear only on a server that enforces entitlements (default off; the
switch is in its database). The set may grow: **a client must treat a reason it does not know as
read-only**, never as an error. A send or a `typing` frame in a read-only conversation is refused
with `chat_read_only` whatever the reason.

## 7. Publishing (server)

- After the transaction commits, and never before, the request builds each change with
  `chat_publish_view` (the current state, sent under the `rev` the write took) and publishes it. No
  batching or delay. A grown read position is published the same way and becomes `read` frames:
  the envelope carries `reads`, the position of every audience member, and the two highest
  positions with their users, from which the gateway computes `my_read_seq` and
  `others_read_seq` for each recipient.
- Redis channel per conversation: `od:chat:conv:<group_id>:<kind>:<subject_id>`; per user:
  `od:chat:user:<user_id>` (closing replaced sockets and revoked sessions). A revocation message
  is `{"revoked_session_ids": ["<uuid>", ...]}`, published after the commit of whatever revoked
  them: logout, revoking one or all other sessions, a replaced login, refresh reuse or device
  mismatch, password change, recovery and account deletion.
- The envelope of a change holds the item, `audience`, `hidden_for`, `private_to`. It contains
  message text: Redis must be reachable by the API only, with authentication, and the channels
  are never logged.
- Each API process holds one `redis.asyncio` PubSub, subscribes a channel with its first local
  subscriber and unsubscribes after the last. If that connection is lost, the process closes its
  sockets with 1012 so that clients catch up.
- A failed publish does not fail the request; it is logged without ids or content. Clients find
  it through a later `rev` or the next `ping`.
- Account deletion publishes the revocation of the account's sessions and no `change` frame.

## 8. Client: ordering, gaps, reconnect

Per conversation the client keeps `synced_rev`: every rev up to it is accounted for. The rules
for HTTP responses (first load, late pages) are in ADR-0010, "Sync rules for clients".

- Frame with `rev == synced_rev + 1`: apply, set `synced_rev = rev`, then apply buffered frames
  that now follow.
- Frame with `rev <= synced_rev`: for a cached message apply only if the item is newer than what
  is cached; for a message that is not cached, ignore it.
- `rev > synced_rev + 1`: frames can arrive out of order. Buffer it; if the gap is not filled
  within 1 second, call `GET changes?after=<synced_rev>` until `has_more` is false, set
  `synced_rev = next_rev`, then drop buffered frames up to it and apply the rest.
- Skipping an item means skipping the insertion of an uncached message only. Every `message` item
  that is applied or caught up also updates cached reply previews and the pin.
- `ack` or `ping` with `rev > synced_rev` and no frames pending: catch up the same way (after the
  1 second wait).
- A lower `rev` (frame, `ack` or `ping`) is normal traffic, since frames may arrive before the
  `ack`. Call `GET changes?after=<synced_rev>`. **Reload only if that response's `rev` is below
  `after`** (the server was restored from a backup).
- The client may instead drop its cache and load the newest page when it is more than 1000 revs
  behind.
- A reload or a dropped cache **never drops the outbox**.
- Only `not_found` on `sub` (or a 404 on a conversation `GET`) wipes the conversation with its
  outbox. An `error` on `typing` does not.

Reconnect: new ticket every time. Delays 1, 2, 4, 8, 16, then 30 seconds, each multiplied by a
random factor between 0.5 and 1.0; reset after a connection lasted 60 seconds. After `ready`,
subscribe again and catch up from `synced_rev`. After 4401, refresh the tokens first; if that
fails the session is over. The socket is open only while the app is in the foreground. While it
cannot be opened and a chat screen is visible, poll `GET changes` every 10 seconds.

## 9. Close codes

| Code | Reason | Client |
| --- | --- | --- |
| 1000 | normal | |
| 1009 | frame too large | fix; reconnect with backoff |
| 1012 | server restarting or lost its Redis subscription | reconnect with backoff |
| 1013 | server busy | reconnect with backoff |
| 4400 | bad frame | reconnect with backoff |
| 4401 | no or bad ticket, auth timeout, session revoked | refresh tokens, then reconnect |
| 4403 | access to a subscribed conversation lost | reconnect, resubscribe |
| 4409 | replaced by a newer socket of the same user | reconnect with backoff, only if visible |
| 4429 | too many frames | wait at least 30 s |

Close reasons carry no ids or text from users.

## 10. Limits

| Limit | Value |
| --- | --- |
| open sockets per user, across all API processes | 5; a sixth closes the oldest with 4409 |
| time to `auth` | 5 s |
| unauthenticated sockets per API process | 100, further ones are closed with 1013 |
| client frame size | 4096 bytes; the server must refuse larger ones while receiving (section 11) |
| client frames | 40 in any 10 s, else 4429 (a reconnect sends `auth` and up to 20 `sub`) |
| subscriptions per socket | 20 |
| ticket requests | 10 per minute per user |
| unsent data per socket | 1 MiB; a slower client is closed with 1013 |

## 11. Load balancer and CDN

- Allow HTTP/1.1 upgrade to WebSocket on `/v1/chat/ws`, over TLS.
- **The server's ping interval must stay below the idle timeout of every proxy in front** (reverse
  proxy, load balancer, CDN). The `ping` frame is sent every 25 s, so each of them needs an idle
  timeout of at least 60 s. If one cannot be raised, lower `ping_seconds` below it with a margin.
  No maximum connection duration is required, since clients reconnect.
- **The ASGI server sets an explicit maximum incoming message size**, here uvicorn with
  `--ws-max-size 4096` (its default is 16777216 bytes). uvicorn's own protocol pings
  (`--ws-ping-interval`, `--ws-ping-timeout`, both 20 s by default) stay on. With the locked
  versions, `--ws auto` selects the `websockets-sansio` implementation; the server task must prove
  with a test against the real server that a larger message closes the socket with 1009.
- Before release, verify the WebSocket upgrade and the idle behaviour **through the CDN on the API
  host** (task E8-3): connect, stay without application traffic other than pings for longer than
  every configured idle timeout, and receive a change afterwards.
- No caching and no buffering. No sticky sessions needed (Redis fans out).
- Do not log frame contents. The URL holds nothing secret.
- A CDN must pass WebSocket through; if it cannot, the API host bypasses it for this path.
- Limit connections per client address at the proxy.
