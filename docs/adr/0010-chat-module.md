# 0010. Chat as a reusable module

- Status: Accepted (owner, 2026-12-04; the Apache-2.0 licence of the module directories stays Proposed)
- Date: 2026-12-04

## Context

Epic E8 (spec requirement 10) adds a chat to each event: reply, reaction, images, unread. The
owner also wants it built as a module that can later serve a group-wide chat, and wants it to be
online: a message appears on every connected member's screen at once. Chat holds private
conversation, so access, deletion and what stays after deletion must be fixed before code.

A server part and a Flutter package are written in parallel from this record,
[`contract/openapi.yaml`](../../contract/openapi.yaml) (tag `chat`, the HTTP API) and
[`contract/chat-ws.md`](../../contract/chat-ws.md) (the WebSocket protocol). Where they differ,
the contract files win for wire formats and this record wins for rules.

Spec decision D9 stands: TLS in transit and encryption at rest of the deployment; no end-to-end
encryption in v1, so the operator can read messages.

## Decision

### Scope and phases

| Phase | Content |
| --- | --- |
| 1 | Text, reply, reaction, edit, delete for everyone, delete for me, mention, one pin per conversation, unread counter, sent and seen ticks, typing indicator, offline send queue, realtime |
| 2 | One image per message. Only after migration `0023_event_files` is on `main`, because it replaces `object_delete_pending()` |
| 3 | Push notifications for chat |

Not in v1: voice, video, files, forward, search, stickers, end-to-end encryption, per-person read
receipts. There is no "clear history": nothing deletes all messages of a conversation except the
deletion of its event row, which only happens to drafts.

### Conversations and access

A **conversation** is keyed by `(kind, subject_id)` inside a tenant (here `group_id`). The module
knows no events. Three questions are answered per kind by an adapter: `can_read`, `can_post`,
`can_moderate`. The only kind now is `event` with `subject_id` = event id. A group-wide chat later
is a new kind, a new adapter and a migration that extends the kind check and the host SQL
functions; the module code does not change.

One conversation per event. The `event` adapter:

| Right | Rule |
| --- | --- |
| `can_read` | the visibility of ADR-0005, as `app_can_see_event(event)` answers it; the rules do not change |
| `can_post` | `can_read` and the event is `scheduled`, `finalized` or `settled`. Attending is not needed (owner decision 2026-12-04) |
| `can_moderate` | `can_read`, and the caller is the organizer or a group admin |

`read_only_reason` is `null` when `can_post`, else `draft` or `cancelled`.

- **Everyone who can read can also write.** That includes an effective bearer who pays for an
  attending person but does not attend (full access, owner decision 2026-12-04), an organizer or
  admin who does not attend, and whoever else `app_can_see_event()` lets in. A bearer who does not
  attend is still not counted in the dong share; that is ledger behaviour and the chat does not
  change it.
- A cancelled event is read-only. A finalized event stays writable. A draft is read-only
  (see Open questions). Only these two states answer 403 `chat_read_only`.

What each action needs, on top of `can_read`:

| Action | Needs | In a draft or cancelled event |
| --- | --- | --- |
| send, react, unreact, typing | `can_post` | refused |
| edit | `can_post` and being the sender | refused |
| delete for everyone | being the sender, or `can_moderate` | allowed |
| delete for me, mark read | nothing more | allowed |
| pin, unpin | `can_moderate` (attending is not needed) | refused with `chat_read_only` |

Someone who cannot read gets **404 `not_found`** for every conversation and message route, with
the same body as an unknown id, an unknown kind, an unknown group or a non-member. 403 and 409
are answered only to a caller who can read.

### Message rules

**Body.** The server turns CRLF and CR into LF, normalizes to NFC and removes leading and
trailing white space. The result is 1 to 4000 Unicode code points. Refused with 400
`invalid_message`: control characters (category Cc) other than LF; surrogates; line and
paragraph separators (Zl, Zp); the bidirectional controls and byte order mark that
`clean_display_name` refuses (U+061C, U+200E, U+200F, U+202A to U+202E, U+2066 to U+2069,
U+FEFF); and a body made only of white space, U+200C and U+200D. ZWNJ (U+200C) and ZWJ (U+200D)
are otherwise allowed.

**Mentions.** `mentions` is a list of at most 20 `{user_id, offset, length}`. `offset` and
`length` count Unicode code points (Dart: `runes`, not UTF-16 units). The range starts with `@`,
`length` is 2 to 65, ranges are in ascending order and do not overlap. In a request they refer to
the body **as sent**; the server maps them to the stored body (it normalizes the pieces between
range boundaries separately and trims) and returns the stored offsets. A range that cannot be
mapped (a boundary inside a character composition, or inside trimmed white space) is 400
`invalid_mention`. A newly added mention must name a user who can read the conversation now:
otherwise 400 `invalid_mention`, the same for an unknown id, a non-member and a hidden event. On
edit, a user already mentioned by the stored message may stay even if they lost access. Mentioning
a deleted account that has sent a message in this conversation is 409 `sender_deleted`; any other
deleted account is `invalid_mention`.

A client converts between its own string indexes and code points at the boundary. Dart `String`
indexes and `length` count UTF-16 code units, so `chat_kit` converts through `runes` in both
directions (building a request, and drawing stored mentions) and never passes a `String` index as
an `offset`. Its tests must use Persian text with ZWNJ (U+200C), combining marks and emoji outside
the Basic Multilingual Plane (surrogate pairs); see the worked example under Examples.

**Reply.** `reply_to_id` names a message of the same conversation (else 404 `not_found`; a
message the caller has hidden also gives 404). A deleted target is 409 `message_deleted`; a target
whose sender deleted their account is 409 `sender_deleted`. The reply target cannot be changed
later.

**Reply preview.** Never stored. Every read joins the target and returns
`{message_id, seq, state, sender, excerpt}`, where `state` is `visible`, `deleted` or `hidden`
(hidden by the caller) and `excerpt` is the first 120 code points of the current body, `null`
unless `visible`. `sender` is `null` when `hidden`.

**Reactions.** Reaction set version `1`, twelve keys. The wire carries the key, never the
character; the app maps keys to characters.

| Key | Code points |
| --- | --- |
| `thumbs_up` | U+1F44D |
| `thumbs_down` | U+1F44E |
| `heart` | U+2764 U+FE0F |
| `joy` | U+1F602 |
| `wow` | U+1F62E |
| `sad` | U+1F622 |
| `angry` | U+1F621 |
| `party` | U+1F389 |
| `pray` | U+1F64F |
| `clap` | U+1F44F |
| `fire` | U+1F525 |
| `check` | U+2705 |

One reaction per user, message and key; at most 3 keys per user and message (409
`limit_reached`). An unknown key is 400 `invalid_reaction`. Adding a present reaction or removing
an absent one answers 200 and changes nothing, except on a tombstone, which answers 409
`message_deleted`. A message has at most these entries, in the order
of the table, keys without a reaction left out: `{reaction, count, user_ids}`. `count` includes
deleted accounts, `user_ids` does not. A client ignores a key it does not know. Reacting to a
deleted message is 409 `message_deleted`, to a message of a deleted account 409 `sender_deleted`
(removing one's own reaction from it stays allowed).

**Edit.** Sender only (else 403 `not_message_editor`), at most 48 hours after `created_at` by the
database clock (409 `edit_window_closed`), not for a deleted message (409 `message_deleted`). The
request carries the new `body` and its `mentions`; nothing else can change. An edit that changes
neither body nor mentions answers 200 without a change. A changed message gets `edited_at`. The
old text is not kept.

**Delete for everyone.** The sender at any time; a user with `can_moderate` for any message;
anybody else 403 `not_admin`. In one transaction the body becomes NULL, mentions and reactions
are deleted, `reply_to_id` and `edited_at` are cleared, and `deleted_at` and `deleted_by`
(`self` when the actor is the sender, else `moderator`) are set. If the message was pinned, the
pin is removed. The row stays as a **tombstone** with `seq`, sender, `client_msg_id` and these
fields. There is no revision table and no copy elsewhere. Repeating the delete answers 200 with
the tombstone.

**Delete for me.** Per user and message, stored on the server, so it holds on all devices and
after a reinstall. A hidden message is never returned to that user again; a pin of it shows as no
pin; replies show `state: hidden`. For that user edit, react and pin of it answer 404;
delete for everyone still works under its own rule. Hiding twice, or hiding a tombstone, answers
204 and changes nothing (a tombstone needs no hide row). Deleting for everyone keeps existing hide
rows, so a hidden message does not come back as "message deleted". There is no unhide.

**Pin.** At most one per conversation. Pinning another message replaces the pin. Pinning the
pinned one is 409 `already_pinned` (a client treats it as success). Pinning a tombstone is 409
`message_deleted`. Unpinning when nothing is pinned answers 200 without a change.

**Deleted accounts.** Messages stay. They show the name the user had at deletion:
`sender: {"user_id": null, "name": "...", "deleted": true}`, drawn with the name struck through.
Nobody can reply to or react to such a message, or mention that account (above). In `sender`,
`mentions`, `reactions[].user_ids`, `pin.pinned_by_user_id` and `members` a deleted account has no
`user_id`. The id is sent only in the `sender_deleted` change item, which tells clients which
cached values to drop; that item also exists for a conversation where the account only reacted,
was mentioned or set the pin, and then carries no name. Moderators can still delete or pin its
messages.

### Ordering and sync

Each conversation has a counter `rev` that starts at 0. **Every** change takes the next value,
under the lock of the conversation row, in the same transaction as the change; a rolled back
transaction takes none, so the counter has no gaps. One value belongs to exactly one change item:

| Change | Items and revs |
| --- | --- |
| new message | one `message` item |
| edit, reaction added or removed | one `message` item |
| delete for everyone | one `message` item; if it was pinned, also one `pin` item |
| pin, replace, unpin | one `pin` item |
| delete for me | one `hidden` item, private to that user |
| account deletion | one `sender_deleted` item in each conversation where the account sent, reacted, was mentioned or set the pin |
| a request that changes nothing | none |

A message has an immutable `seq` (position, 1, 2, 3 per conversation, without gaps) and a `rev`
(the value of its last change). Change items:

| `type` | Fields besides `type` and `rev` | Client effect |
| --- | --- | --- |
| `message` | `message` (full current state) | insert or replace |
| `hidden` | `message_id`, `seq` | remove from cache, remember the id |
| `pin` | `pin` (`null`, or `{message, pinned_at, pinned_by_user_id}`) | set the pin |
| `sender_deleted` | `user_id`, `name` (`null` if the account sent nothing here) | with a `name`, rewrite cached messages and reply previews of `user_id` to the deleted sender form; always drop that id from mentions, reactions, the pin and cached members |

`GET .../changes?after=<rev>&limit=` returns the items with `rev` greater than `after`, ascending
by `rev`, at most `limit` (1 to 200, default 100), computed as the **current** state: a message
changed five times appears once, at its latest `rev`. A message hidden by the caller never appears
as a `message` item; other users' `hidden` items never appear. The response also has `rev` (head),
`next_rev` and `has_more`: `next_rev` is the `rev` of the last item when `has_more`, else the head.
The client stores `next_rev` and asks again while `has_more`. A phone that was offline during a
delete therefore receives the tombstone. All parts of one response come from one database
statement. A response whose head `rev` is lower than the `after` that was sent means the server
was restored from a backup: the client reloads that conversation (rules below).

`GET .../messages?before_seq=&limit=` is history: the `limit` (1 to 100, default 50) messages with
the highest `seq` below `before_seq` (without it: the newest), **returned ascending by `seq`**,
tombstones included, hidden messages left out; `has_more` says whether older ones exist; `rev` is
the head at the time of the read. An `after` above the head answers 200 with no changes and
`next_rev` = head.

#### Sync rules for clients

Responses and frames arrive out of order. These rules are binding for every client.

1. **Newer wins.** A cached message is replaced only by a state whose `message.rev` is greater
   than the cached one (from any source: response, page or frame). The client keeps the rev of the
   last pin change it applied; a later pin item applies only if its `rev` is greater, and the pin of
   a state response only if that response's `rev` is not lower.
2. **First load.** A client opening a conversation without a cache loads the state and the newest
   page and sets `synced_rev` = min(`state.rev`, `page.rev`). A pin taken from a state counts as
   applied at `state.rev`.
3. **Late response.** Older pages do not change `synced_rev`. If `page.rev < synced_rev`, the client
   fetches `changes?after=page.rev` to the end and applies it to the page **before** storing or
   showing it. The same holds for any other HTTP response that carries message states and is older
   than `synced_rev` (a write response whose `message.rev`, or a state whose `rev`, is lower).
4. **Uncached messages.** A frame with `rev <= synced_rev` for a message that is not cached is
   ignored. A change item for a message older than the oldest cached one may skip the **insertion**
   only: every `message` item still updates the cached reply previews that quote it and the pin.
5. **Nothing comes back.** The client keeps the ids of the tombstones and hidden messages it has
   seen, cached or not. A reply preview or pin from any source that names such an id is shown and
   stored as deleted or hidden, without excerpt.
6. **Lower head.** A frame, `ack` or `ping` with a lower `rev` than `synced_rev` is normal (frames
   can arrive before the `ack`). The client then calls `changes?after=synced_rev`, and reloads only
   if that response's `rev` is below `after`.
7. **Reload** drops the cached messages, pin, members and revs of one conversation and loads it as
   in rule 2. It **never drops the outbox**, and it keeps the ids of rule 5.

The `chat_kit` tests must cover at least:

- a history page that arrives after a delete of one of its messages was applied (rule 3);
- a `change` frame that arrives before the `ack` of the subscription, followed by an `ack` and a
  `ping` with a lower head: nothing is reloaded and the outbox stays (rules 6 and 7);
- the cached reply preview of a message that is deleted while that message itself is not cached,
  and a late send response that still quotes it (rules 4 and 5);
- a first load where the pin changes between the state read and the page read (rule 2).

**Idempotent send.** `client_msg_id` is a UUID made by the client, unique per conversation and
sender. A send with a stored id compares body (normalized), `reply_to_id` and mentions with the
stored message: equal answers **200** with the stored message, different answers 409
`client_msg_id_conflict`. If the stored message has been edited or deleted, nothing can be
compared (no old text is kept) and the answer is 200 with its current state. A first send answers
201. The replay check comes before the posting right, so a retry after the event was cancelled
still learns that the message was stored.

### Read state and ticks

Each user has `last_read_seq` per conversation, 0 at first. `PUT .../read {last_read_seq}` stores
the greater of the stored value and the smaller of the given value and the conversation's
`last_seq`. It does not take a `rev`: the values only grow, so no ordering is needed. Sending does
not move it; the client marks read.

- `unread` = messages with `seq` above the caller's `last_read_seq` that are not the caller's, not
  deleted and not hidden by the caller. Computed on read.
- `others_read_seq` = the highest `last_read_seq` of all **other** users, 0 if none. No per-person
  receipts are exposed.

Own messages have these ticks: **pending** (still on the phone, a clock), **failed**, **sent**
(accepted by the server, that is delivered to the server: one tick) and **seen** (`seq <=
others_read_seq`: two ticks, "seen by at least one other member"). A client never takes a tick
back, even if `others_read_seq` drops because an account was deleted.

`my_read_seq` and `others_read_seq` travel in the conversation state, in every `changes` response,
in `read` frames and in `ping` frames. They sync across a user's devices and after a reinstall.

### Realtime

The WebSocket is the normal path while connected; REST sync is the catch-up and the source of
truth after a gap. Writes go over REST only. After a commit the server publishes at once to Redis,
and every connected subscriber gets a `change` frame with the full current state of the changed
message, never only a wake-up. A revoked session (logout, revocation, password change, account
deletion) is published too, and its sockets are closed at once. Target: under 1 second on a normal connection. The sender shows its
message at once (optimistic) and reconciles it by `client_msg_id` from the response or the frame,
whichever comes first. The protocol, its limits and the client's duties are in
[`contract/chat-ws.md`](../../contract/chat-ws.md).

### HTTP API

Base path `/v1/groups/{group_id}/chats/{kind}/{subject_id}` (`kind` = `event`). All need a bearer
access token.

| Method and path (after the base) | operationId | Success |
| --- | --- | --- |
| `GET /v1/groups/{group_id}/chats` | `chatsList` | 200 summaries |
| `GET` (base) | `chatGet` | 200 state |
| `GET /messages` | `chatMessagesList` | 200 page |
| `POST /messages` | `chatMessageSend` | 201, replay 200 |
| `PATCH /messages/{message_id}` | `chatMessageEdit` | 200 message |
| `DELETE /messages/{message_id}` | `chatMessageDelete` | 200 tombstone |
| `PUT /messages/{message_id}/hidden` | `chatMessageHide` | 204 |
| `PUT /messages/{message_id}/reactions/{reaction}` | `chatReactionAdd` | 200 message |
| `DELETE /messages/{message_id}/reactions/{reaction}` | `chatReactionRemove` | 200 message |
| `PUT /pin` | `chatPinSet` | 200 state |
| `DELETE /pin` | `chatPinClear` | 200 state |
| `PUT /read` | `chatReadSet` | 200 read state |
| `GET /changes` | `chatChangesList` | 200 changes |
| `GET /members` | `chatMembersList` | 200 members |
| `POST /v1/chat/ws-ticket` | `chatWsTicket` | 201 ticket |

The ticket and the socket (`GET /v1/chat/ws`) are not group scoped: one socket serves every
conversation of a session, and each subscription names its group.

A conversation row is created by the first message. Before that, reads answer an empty
conversation (`rev` 0, `last_seq` 0, no pin), `PUT /read` stores nothing and any message id is 404.
`chatsList` returns the conversations of the group that have a row and that the caller can read,
at most 100, newest message first. `members` returns the users who can read the conversation now,
`{user_id, name, can_post}`, ordered by `user_id`; it is the source for the mention picker and for
the names of reactions.

**Order of checks.** 401; the 404 of visibility; 429 (503 when the rate store is down); input
rules (400); for send, the replay; the posting right (403 `chat_read_only`); the message (404);
ownership (403 `not_message_editor`, `not_admin`); the state of things (400 `invalid_mention`,
409). A 422 for a body that does not match the schema may come first, as elsewhere.

**Error codes.** Body `{"error": "<code>"}`:

```json
{"error": "chat_read_only"}
```

| Status | Code | Meaning |
| --- | --- | --- |
| 400 | `invalid_message` | body rules |
| 400 | `invalid_mention` | range or target |
| 400 | `invalid_reaction` | unknown key |
| 401 | `unauthenticated` | as everywhere |
| 403 | `chat_read_only` | the caller reads but may not write now |
| 403 | `not_message_editor` | edit by someone else |
| 403 | `not_admin` | delete of another's message, pin or unpin without moderation right |
| 404 | `not_found` | unknown or hidden, always the same |
| 409 | `sender_deleted` | reply, reaction or mention aimed at a deleted account |
| 409 | `message_deleted` | action on a tombstone |
| 409 | `edit_window_closed` | older than 48 h |
| 409 | `client_msg_id_conflict` | same id, other content |
| 409 | `already_pinned` | that message is the pin |
| 409 | `limit_reached` | fourth reaction key on one message |
| 429 | `rate_limited` | with `Retry-After` |
| 503 | `unavailable` | Redis or another dependency is down; nothing was done |

**Rate limits** (fixed windows in Redis, failing closed, counted after visibility, replays and
refusals count):

| Bucket | Limit | Key |
| --- | --- | --- |
| send | 30 per minute | user and conversation |
| edit, delete, hide, react, unreact, pin, unpin | 60 per minute, one shared bucket | user and conversation |
| mark read | 120 per minute | user and conversation |
| `GET` of messages, changes, members and state | 240 per minute together | user and conversation |
| `chatsList` | 60 per minute | user |
| ws-ticket | 10 per minute | user |

### Data model (migration `0019_chat`, number provisional)

The number is chosen at merge time from the head of `main`; `down_revision` is that head
(`0023_event_files` is planned). All tables are owned by `opendong_owner`, with `ENABLE` and
`FORCE ROW LEVEL SECURITY`, one policy `<table>_owner TO opendong_owner USING (true) WITH CHECK
(true)`, and **no policy and no grant at all for `opendong_app`**, as for push (ADR-0008). The
application reads and writes only through `SECURITY DEFINER` functions.

The tables below are the complete result of the migration. The split between module SQL and host
SQL (see Module boundary) puts `event_id`, the `kind` check and every foreign key to `users`,
`groups` and `events` in the host part.

`chat_conversations`

| Column | Type and rules |
| --- | --- |
| `id` | `uuid` PK `DEFAULT gen_random_uuid()`; internal, never on the wire |
| `group_id` | `uuid NOT NULL REFERENCES groups (id)` |
| `kind` | `text NOT NULL CHECK (kind IN ('event'))` |
| `subject_id` | `uuid NOT NULL` |
| `event_id` | `uuid GENERATED ALWAYS AS (CASE WHEN kind = 'event' THEN subject_id END) STORED`; `FOREIGN KEY (group_id, event_id) REFERENCES events (group_id, id) ON DELETE CASCADE` |
| `rev`, `last_seq` | `bigint NOT NULL DEFAULT 0` |
| `pinned_message_id`, `pinned_by_user_id` | `uuid NULL`; `(id, pinned_message_id)` references `chat_messages (conversation_id, id)`, `DEFERRABLE INITIALLY DEFERRED` |
| `pinned_at` | `timestamptz NULL` |
| `pin_rev` | `bigint NULL`; the rev of the last pin change, kept after unpinning |
| `created_at` | `timestamptz NOT NULL DEFAULT now()` |

`UNIQUE (group_id, kind, subject_id)`, `UNIQUE (group_id, id)`; index `(pinned_by_user_id)`.

`chat_messages`

| Column | Type and rules |
| --- | --- |
| `id` | `uuid` PK `DEFAULT gen_random_uuid()` |
| `conversation_id`, `group_id` | `uuid NOT NULL`; `FOREIGN KEY (group_id, conversation_id) REFERENCES chat_conversations (group_id, id) ON DELETE CASCADE` |
| `seq`, `rev` | `bigint NOT NULL` |
| `sender_user_id` | `uuid NOT NULL REFERENCES users (id)` |
| `client_msg_id` | `uuid NOT NULL` |
| `body` | `text NULL CHECK (char_length(body) BETWEEN 1 AND 4000)` |
| `reply_to_id` | `uuid NULL`; `(conversation_id, reply_to_id)` references `chat_messages (conversation_id, id)` |
| `created_at` | `timestamptz NOT NULL DEFAULT now()` |
| `edited_at`, `deleted_at` | `timestamptz NULL` |
| `deleted_by` | `text NULL CHECK (deleted_by IN ('self', 'moderator'))` |

`CHECK ((deleted_at IS NULL) = (body IS NOT NULL))`,
`CHECK ((deleted_at IS NULL) = (deleted_by IS NULL))`. `UNIQUE (conversation_id, id)`,
`UNIQUE (conversation_id, seq)` (also the history index), `UNIQUE (conversation_id, rev)` (the
sync index), `UNIQUE (conversation_id, sender_user_id, client_msg_id)`; index
`(sender_user_id)`. Phase 2 relaxes the body check for a message with an attachment and adds
`chat_attachments` (primary key `message_id`); phase 1 has no attachment column.

Other tables (each `message_id` references `chat_messages (id)` and each `conversation_id`
references `chat_conversations (id)`, both `ON DELETE CASCADE`; each `user_id` references
`users (id)`):

| Table | Columns | Keys and indexes |
| --- | --- | --- |
| `chat_mentions` | `message_id`, `ord smallint CHECK (ord BETWEEN 0 AND 19)`, `user_id`, `start_cp integer`, `length_cp integer` | PK `(message_id, ord)`; index `(user_id)` |
| `chat_reactions` | `message_id`, `user_id`, `reaction text` (`CHECK`: the 12 keys), `created_at` | PK `(message_id, user_id, reaction)`; index `(user_id)` |
| `chat_hidden` | `message_id`, `conversation_id`, `user_id`, `rev bigint` | PK `(message_id, user_id)`; `UNIQUE (conversation_id, rev)`; index `(user_id)` |
| `chat_reads` | `conversation_id`, `user_id`, `last_read_seq bigint`, `updated_at` | PK `(conversation_id, user_id)`; index `(user_id)` |
| `chat_former_senders` | `conversation_id`, `user_id`, `name text NULL CHECK (char_length(name) BETWEEN 1 AND 64)` (`NULL`: the account has no message row here), `rev bigint` | PK `(conversation_id, user_id)`; `UNIQUE (conversation_id, rev)` |

The revs of `chat_messages`, `chat_hidden`, `chat_former_senders` and `pin_rev` come from the one
conversation counter, so they never collide.

**Phase 2 (images), room only.** The wire field `attachment` is `null` until then; at most one
attachment per message. Its object is deleted through `pending_object_deletes` when the message
becomes a tombstone or the row goes with its event, `object_delete_pending()` (as replaced by
`0018`) must also protect the chat keys, images are re-encoded and stripped of metadata, and
clients delete the cached file with the tombstone. Upload and download are designed with that
phase.

Deleting an event row (a draft: `eventDelete`, `events_release_left_people()`, an operator)
removes its conversation and everything under it by the cascade. A draft is read-only, so it
normally has none.

### Database functions

Two layers. **Host functions** are the database half of the adapter; they know events and users
and are `SECURITY DEFINER`:

| Function | Returns | Executable by `opendong_app` |
| --- | --- | --- |
| `chat_access(p_kind text, p_subject uuid)` | one row `can_read boolean, can_post boolean, can_moderate boolean, read_only_reason text` for the current user and group; all false for an unknown kind | yes: it takes no acting user, and the service adapter asks it |
| `chat_user_can_read(p_kind text, p_subject uuid, p_user uuid)` | `boolean`: whether that user could read in the current group | no |
| `chat_audience(p_kind text, p_subject uuid)` | `(user_id uuid, can_post boolean)` of every user who can read | no |
| `chat_user_name(p_user uuid)` | `(name text, deleted boolean)` from `users` | no |

**One visibility predicate.** The migration adds `event_visible_to(p_event uuid, p_user uuid)
RETURNS boolean`, `STABLE SECURITY DEFINER`, **not executable by `opendong_app`**. Its body is the
current body of `app_can_see_event()` (created by `0005_events`, replaced by
`0006_event_bearer_visibility`; `0007_events_hardening` changed only its `search_path`) with
`p_user` in place of `app_current_user_id()` and without `app_is_group_member()`, which its own
join on `group_people` (current group, that user, kind `member`, not left) already implies.
`app_can_see_event()` keeps its name, parameter name `p_event_id`, grants and policies and becomes
a wrapper:

```sql
SELECT public.event_visible_to(p_event_id, public.app_current_user_id())
```

Both pin `SET search_path = pg_catalog, public, pg_temp` (a `CREATE OR REPLACE` that copied the
text of `0006` would lose `pg_temp`). `chat_access`, `chat_user_can_read` and `chat_audience` all
use this predicate, so there is no second copy to keep in step.

This changes an existing security function and must be **behaviour preserving**. The existing
event, expense and ledger test suites must pass unchanged, and a new comparison test must show the
same answers as the `0006` body for every user of fixtures that cover: effective bearer, household,
dependent, a member who left, a draft, a cancelled event (published and never published) and a
second group, plus an empty user setting. The downgrade restores the previous body with the
`pg_temp` path.

**Module functions** are the other things the application can execute:

| Function | Check and effect |
| --- | --- |
| `chat_summaries()` | `STABLE`; readable conversations of the current group |
| `chat_state(kind, subject)` | `STABLE`; `can_read` |
| `chat_history(kind, subject, before_seq, limit)` | `STABLE`; `can_read` |
| `chat_changes(kind, subject, after, limit)` | `STABLE`; `can_read`; one statement |
| `chat_message(kind, subject, message_id)` | `STABLE`; `can_read` |
| `chat_members(kind, subject)` | `STABLE`; `can_read` |
| `chat_publish_view(kind, subject, type, message_id)` | `STABLE`; `can_read`; the **current** state for a change of that type (a message may have changed again, so it is found by id, not by rev), with `audience`, `hidden_for` and `private_to` for the gateway; for `read` frames also `reads` (the position of every audience member, 0 if none), which gives each recipient's `my_read_seq`, and the two highest positions of all users with their users, which give `others_read_seq` |
| `chat_send(kind, subject, client_msg_id, body, reply_to, mentions jsonb)` | returns the message id, `created` and the rev taken |
| `chat_edit(...)`, `chat_delete(...)`, `chat_hide(...)`, `chat_react(..., add boolean)`, `chat_pin(kind, subject, message_id or NULL)` | the rules above; each returns the changes it made as `(rev, type, message_id)` rows: none, one, or two (delete of the pinned message). The service publishes one frame per row, with that row's `rev` |
| `chat_mark_read(kind, subject, seq)` | the rules above; returns whether the position grew |
| `chat_export()` | `STABLE`; the caller's own messages |

Rules for all of them, as in ADR-0008:

- owned by `opendong_owner` (who owns the tables and so holds the table-level `SELECT` that
  `INSERT ... ON CONFLICT` needs); `SET search_path = pg_catalog, public, pg_temp`; every name
  schema-qualified;
- `REVOKE ALL ... FROM PUBLIC` on every function, trigger functions and host functions included;
  `GRANT EXECUTE ... TO opendong_app` on module functions and on `chat_access` only;
- the caller comes only from `app_current_user_id()` and `app_current_group_id()`, which apply
  `NULLIF`, so an empty setting matches nothing; no function reads a setting itself and none
  takes the acting user as a parameter;
- every module function starts with `chat_access`, and a caller who cannot read gets no rows
  (reads) or `opendong_chat_not_found` (writes), also for a conversation of another group. The two
  exceptions: `chat_export`, which runs without a group and includes groups the caller has left,
  filters on `sender_user_id = app_current_user_id()`; `chat_summaries` applies `chat_access` per
  row;
- a write raises unless the isolation level is `read committed`.

**Locks.** Every write (send, edit, delete, hide, react, pin, mark read) takes, in this order:
(1) the caller's own `users` row `FOR SHARE`, requiring `deleted_at IS NULL` (else
`opendong_chat_not_found`); (2) the conversation row `FOR NO KEY UPDATE`, **before any other chat
row is read for a decision or written**; (3) message rows. After taking the conversation lock it
**repeats `chat_access` in a new statement**. `chat_send` and `chat_edit` also lock, in step 1 and
together with the caller's row in `id` order, the `users` rows of newly mentioned accounts
`FOR SHARE` (deleted or not), and check mentions only after that, so a mention cannot commit
unseen next to the deletion of the mentioned account. `chat_send` creates a missing conversation
with `INSERT ... ON CONFLICT (group_id, kind, subject_id) DO NOTHING` after the first access
check, then locks it. It catches `foreign_key_violation` on that insert (the event row
disappeared) and raises `opendong_chat_not_found`; without this the answer would be a 500, because
`errors.py` maps only SQLSTATE 23514. No chat function locks `events` or `groups` rows beyond
what foreign keys take: event deletion holds the event row and cascades into the conversation, so
the reverse order would deadlock. As a result a message can commit in the same instant as a
cancel or an attendee change; this is accepted.

Step 1 exists for account deletion: `meDelete` holds the user row `FOR NO KEY UPDATE`, so a write
by the same user either commits first or waits and is refused.

**Refusals** are named check violations, added to `CHECK_VIOLATIONS`; messages carry no content:
`opendong_chat_not_found` (404 `not_found`), `opendong_chat_read_only` (403),
`opendong_chat_not_editor` (403 `not_message_editor`), `opendong_chat_not_moderator` (403
`not_admin`), `opendong_chat_sender_deleted`, `opendong_chat_message_deleted`,
`opendong_chat_edit_window` (409 `edit_window_closed`), `opendong_chat_client_msg_id` (409
`client_msg_id_conflict`), `opendong_chat_already_pinned`, `opendong_chat_reaction_limit` (409
`limit_reached`), `opendong_chat_mention` (400 `invalid_mention`).

### Account deletion

Retained personal data: the name of a deleted account on its old messages. It lives only in
`chat_former_senders` and disappears with the conversation. The table has one row per
conversation in which the account sent (tombstones included), reacted, was mentioned or set the
pin; `name` is filled only where the account has a message row, else `NULL`.

**There is no callable function.** An owner-owned `SECURITY DEFINER` trigger function runs from
`AFTER UPDATE OF deleted_at ON users FOR EACH ROW WHEN (OLD.deleted_at IS NULL AND
NEW.deleted_at IS NOT NULL)`. It uses `OLD.id` and `OLD.display_name` and:

1. locks every conversation concerned `FOR NO KEY UPDATE`, in `id` order;
2. takes a rev in each and inserts the former-sender row;
3. sets `pinned_by_user_id` to `NULL` where it is that account;
4. deletes the account's `chat_reads` and `chat_hidden` rows.

Reactions and mentions of the account stay, without its id on the wire. A call outside a deletion
is impossible, a rolled back deletion leaves nothing behind, and `users_deletion_final()`
(`0011_fund`) already stops the application from taking a deletion back. The trigger needs no
group setting or membership.

`ProfileService.delete_account` needs **no change**: it holds the user row `FOR NO KEY UPDATE`,
runs `leave_all_groups`, and then erases the personal columns and sets `deleted_at` in **one**
`UPDATE` statement, so `OLD.display_name` is still the name. The chat test of account deletion
must fail if a later change clears the name in an earlier statement (a former sender with a
`NULL` name must not occur).

The trigger publishes nothing; connected clients of others get these changes at the next head
check (at most 30 s). The deleted account's own sockets are closed at once through the session
revocation (contract/chat-ws.md).

The data export (`meExport`) gains `chat_messages`: `group_id`, `kind`, `subject_id`, `body`,
`created_at`, `edited_at`, `deleted_at` of the caller's own messages, from `chat_export()`,
also from groups the user has left.

### Module boundary

**Server, `server/app/chat`.** Holds the HTTP and WebSocket routes, schemas, validation, rate
limits, publisher and gateway. It imports nothing else from `app`. It receives, at construction,
the two things it needs to know about the host, plus a Redis client:

```python
@dataclass(frozen=True)
class ChatCaller:
    user_id: UUID
    session_id: UUID

class ChatAccess(Protocol):          # one per kind
    kind: str
    async def can_read(self, session, subject_id: UUID) -> bool: ...
    async def can_post(self, session, subject_id: UUID) -> bool: ...
    async def can_moderate(self, session, subject_id: UUID) -> bool: ...

class ChatIdentity(Protocol):
    async def authenticate(self, request) -> ChatCaller: ...         # bearer token
    async def session_active(self, caller: ChatCaller) -> bool: ...  # not revoked, user live
    def tenant_session(self, user_id: UUID, tenant_id: UUID) -> AsyncContextManager: ...
```

`session` is a database session that `tenant_session` already bound to user and tenant;
`tenant_session` refuses a non-member as `not_found`. The module raises its own error type
(`status`, `code`), which the host maps to the usual error body. The `event` adapter lives with
the events code (`server/app/events/chat_access.py`) and asks `chat_access()`; the identity
adapter lives outside `app/chat` and wraps the existing auth service and `tenant_session`. The
service checks give clean errors; the database functions enforce the same rules on their own.
The module also offers `sessions_revoked(user_id, session_ids)`, which publishes the revocation;
the host calls it after the commit of every statement that revokes a session (logout, revoke,
revoke others, replaced login, refresh reuse or device mismatch, password change, recovery,
account deletion).

**SQL, the same boundary.** The migration is a host file that loads module files.

| Part | Where | Content |
| --- | --- | --- |
| module SQL | `server/app/chat/sql/*.sql`, loaded by the migration | the chat tables with their keys among each other, indexes, row level security, the module functions and the module's own trigger functions |
| host SQL | the app migration | `chat_access`, `chat_user_can_read`, `chat_audience`, `chat_user_name`, `event_visible_to` and the `app_can_see_event` wrapper; every foreign key from a chat table to `users`, `groups` or `events`; the `kind` check; the generated `event_id` column; the account deletion trigger on `users` with its function |

A released SQL file is never edited (a migration must keep doing what it did); a change adds a new
file loaded by a new migration. The server image must contain these files.

**The seam: what module SQL expects from the host.** Another application supplies exactly:

- the four host functions with the signatures and results of the table under Database functions;
- `app_current_user_id()` and `app_current_group_id()`, returning `uuid` or `NULL` (the caller and
  the tenant);
- `users (id uuid primary key, deleted_at timestamptz)`, which the owner role may lock
  `FOR SHARE`;
- `groups (id uuid primary key)`, the tenant table;
- two database roles, the schema owner and the application role (here `opendong_owner` and
  `opendong_app`), whose names the loader substitutes.

It also supplies its own account deletion trigger, foreign keys and `kind` check.

**App, `app/packages/chat_kit`.** A Flutter package with models, sync engine, outbox and widgets.
It imports nothing from `app/lib`. The host supplies:

```dart
class ConversationRef { final String tenantId, kind, subjectId; }

abstract class ChatTransport {
  Future<ConversationState> state(ConversationRef ref);
  Future<List<ConversationSummary>> summaries(String tenantId);
  Future<MessagePage> messages(ConversationRef ref, {int? beforeSeq, int limit});
  Future<ChangePage> changes(ConversationRef ref, {required int after, int limit});
  Future<List<ChatMember>> members(ConversationRef ref);
  Future<ChatMessage> send(ConversationRef ref, OutgoingMessage message);
  Future<ChatMessage> edit(ConversationRef ref, String messageId, String body, List<Mention> mentions);
  Future<ChatMessage> deleteForEveryone(ConversationRef ref, String messageId);
  Future<void> deleteForMe(ConversationRef ref, String messageId);
  Future<ChatMessage> setReaction(ConversationRef ref, String messageId, String reaction, bool on);
  Future<ConversationState> setPin(ConversationRef ref, String? messageId);
  Future<ReadState> markRead(ConversationRef ref, int lastReadSeq);
  Future<String> socketTicket();
  Future<ChatSocket> openSocket(); // Stream<String> frames, send(String), close(); close code
}
// Errors: ChatFailure(status, code, retryAfter); no network = ChatFailure.offline.

abstract class ChatAuth { String get userId; Stream<void> get sessionEnded; }
abstract class ChatClock { DateTime now(); Timer timer(Duration d, void Function() f); }
abstract class ChatStrings { /* every visible string, including "message deleted" */ }
abstract class ChatStore { /* persisted cache and outbox, per conversation; wipe() */ }
```

The package ships an in-memory `ChatStore` for tests. The app adapter (in `app/lib/features/chat`)
implements `ChatTransport` over the existing API client and token refresh, `ChatAuth`,
`ChatStrings` from the ARB files, and an encrypted persistent `ChatStore`.

### Client rules (`chat_kit`)

- **Cache.** Persisted per conversation: messages, pin, members, `synced_rev`, `my_read_seq`,
  `others_read_seq`, hidden and tombstone ids, outbox. Only in encrypted app-private storage,
  excluded from backup, with real erasure (below). Wiped on logout, session expiry or revocation
  and account deletion.
- **Lost access.** Only a 404 from `GET` of the state, messages, changes or members, or
  `not_found` on `sub`, wipes that conversation, its outbox included. A 404 from `chatsList`
  means the group is lost and wipes its conversations. After a 404 on a **write** the client calls
  `chatGet` to decide: a reply to a message hidden on another device answers the same 404.
- **Sync.** The rules under Ordering and sync apply; a reload never drops the outbox.
- **Outbox.** A message is written to the store with its `client_msg_id` before the first attempt.
  One send in flight per conversation, in order. Network errors, 5xx and 503 are retried with
  backoff (1, 2, 4, 8, 16, 30 s, with jitter) and survive an app restart; 429 waits
  `Retry-After`. 400, 403, 404 and 409 mark it **failed** and the queue continues (after a 404,
  see Lost access); the user can retry or discard (a retry without the reply when the target was
  deleted is a new `client_msg_id`). Only sends are queued; edit, delete, reaction and pin need a connection and
  show an error.
- **Pending and failed messages** are shown at the end of the list, after all server messages,
  in outbox order, with a clock or an error mark and no actions except copy, retry and discard.
- **Reconcile.** Match by `client_msg_id` and own `user_id`, from the HTTP response or a frame.
- **Tombstones and hides.** On a tombstone, delete from the store at once: body, mentions,
  reactions, the excerpt in every cached reply to it, the pin copy, any cached image file
  (phase 2) and any shown notification that quotes it. The same for a hidden item. On any message
  change, cached or not, refresh the previews of cached replies and the pin from the new state.
- **Unknown values** (change type, frame type, reaction key, error code) are ignored or treated as
  a general failure.
- **No body, name or draft in logs, crash reports or push.**
- The edit and delete menus are hints only; the server decides.
- Mention offsets are converted through `runes` (see Mentions).

#### Local store and erasure

The store must erase for real: after a tombstone or hide, the removed text must not be readable
from the app's files, even with the database key.

**Choice** (the dependency itself is approved with the app task): `drift` on `package:sqlite3` 3.x
built as **SQLite3 Multiple Ciphers**, selected in `pubspec.yaml` with
`hooks.user_defines.sqlite3.source: sqlite3mc`; random database key kept in the Android Keystore.
Reasons:

- `drift` is already the planned local cache (ADR-0001), and its documentation names this setup
  for encryption. `sqlcipher_flutter_libs`, the older way, is no longer functional.
- SQLite3 Multiple Ciphers is MIT, with its ciphers built in and its third party code under
  licences its project states are MIT compatible: usable in an AGPL application, nothing
  proprietary.
- It is plain native code without Google services. The setting is in `pubspec.yaml`, so `foss` and
  `play` get the same library.

**Condition for F-Droid:** by default `package:sqlite3` downloads **precompiled binaries** from its
GitHub releases. That is a binary blob for F-Droid. The app must instead compile from source
(`source: source` with `path` to a pinned, checksummed amalgamation, with the needed defines).

**Fallback:** the same `drift` code with SQLCipher Community Edition (BSD style licence of Zetetic,
attribution required), `source: sqlcipher`, under the same build-from-source condition. It needs a
crypto provider (OpenSSL or LibTomCrypt), so building it is more work. SQLCipher's Android library
supports API 23 and up on `armeabi-v7a`, `arm64-v8a`, `x86` and `x86_64`. The app's `minSdk` is 26
and does not change.

Not yet verified, and gates of the app task: that the SQLite3 Multiple Ciphers amalgamation builds
from source through the hook for every shipped ABI at `minSdk` 26; the licence files of `drift` and
`package:sqlite3`; and that the `foss` build contains no downloaded native binary.

**Erasure rules:**

- `PRAGMA secure_delete = ON` after the key, on every open, and read back; SQLite then overwrites
  deleted content with zeros. Assert that the cipher is present (`PRAGMA cipher`) and refuse to
  open an unencrypted database, also in release builds.
- After a purge, run `PRAGMA wal_checkpoint(TRUNCATE)`, so the old pages do not stay in the
  write-ahead log. If a reader prevents it, repeat it later.
- No full text index over bodies, drafts or excerpts (`secure_delete` does not scrub the shadow
  tables of virtual tables), and no copy of them outside the database.
- `wipe()` of everything closes the database, deletes the database, WAL and shared memory files
  and destroys the key.
- A test deletes a message with a known marker text and checks that the decrypted database and WAL
  no longer contain it.

Residual: flash storage may keep old encrypted blocks; they are useless without the key.

### Push (phase 3)

Built 2026-12-16 with migration `0026_activity_push`. A notice of kind `chat_message` in the outbox
of ADR-0008, with `id` = the subject id (the event), content free as all payloads. Coalesced to one
row per session and conversation (the existing unique key). Recipients come from `chat_audience`,
minus the sender. Functions, timing and merging are in ADR-0008.

The module knows nothing of push: `ChatService.send` calls `ChatAccess.after_post` in the
transaction of a send that stored a new message, and the host's adapter for `event` queues the
notice. An edit, a delete, a reaction and a replayed send queue nothing.

The server does not look at open sockets. A notice waits 5 seconds, and the sender drops it when
the recipient has nothing unread in the conversation any more: whoever is reading the chat has
marked it read by then. This also covers reading on another device.

There is no mute setting on the server. A user mutes chat notifications on the phone, through
their Android notification channel.

### Reuse and licence

Status of this subsection: **Proposed, needs the owner's decision.** The plan is that
`server/app/chat` and `app/packages/chat_kit` each carry their own `LICENSE` file (Apache-2.0),
while the rest of the repository stays AGPL-3.0-or-later (decision D2 of the spec, which this
would amend). Mixing licences is the owner's decision; no `LICENSE` file is added until then.
The two directories are `app/packages/chat_kit` and `server/app/chat`, the latter including the
module SQL in `server/app/chat/sql`. If confirmed: Apache-2.0 code may be part of the AGPL
program; nothing AGPL-only may be copied into those two directories; contributions to them need
the same DCO sign-off; and the migration, host SQL and adapters stay AGPL.

Reusing the module elsewhere means supplying the two server protocols, the SQL seam under Module
boundary, a migration that loads the module SQL, and the Dart interfaces above.

### Privacy text

The app and the site must tell users all of the following (the wording is written with the
release; no site text is changed by this record):

1. Chat messages are stored on the server of the operator of the instance.
2. They are not end-to-end encrypted: the operator can read them.
3. Everyone who can see the event can read its chat, also members who are only paying for someone
   and do not attend, and people added to the event later can read earlier messages.
4. "Delete for everyone" erases the content for all members. Backups keep deleted and edited
   content for up to 14 days. It cannot take back what someone already read, copied or
   screenshotted.
5. "Delete for me" only hides the message from you; others still see it.
6. If you delete your account, your messages stay, with the name you had, struck through. Delete
   messages you do not want to leave behind **before** deleting the account. Text in which others
   mentioned you stays too.
7. Moderators (the organizer and group admins who see the event) can delete anyone's message.
8. Others in the conversation can see when you are typing and that someone has seen their message.
9. A copy of messages is kept encrypted on your phone until you log out.

### Operator runbook: restoring a backup

Restoring a database backup **brings back messages deleted after the backup was taken** (and old
bodies of edited messages, hides, and anything else changed since). Deletions leave no record
outside the database, so the backup alone cannot say what to delete again.

- Before restoring, if the current database can still be read, export the later deletions:
  `SELECT id, conversation_id, deleted_at, deleted_by FROM chat_messages WHERE deleted_at >
  <backup time>`, and the `chat_hidden` rows added since.
- After restoring and **before** the API is started again, re-apply them in one transaction as the
  schema owner. For each exported id that exists: set `body`, `reply_to_id` and `edited_at` to
  `NULL`, set `deleted_at` and `deleted_by`, delete its mentions and reactions, clear a pin of it
  (setting `pin_rev`), and give the row the next `rev` of its conversation, advancing
  `chat_conversations.rev`. Do not raise a counter further than that.
- If no export is possible, the operator accepts the residual and tells the members that deleted
  messages are visible again.
- Clients whose position is above the restored head reload the conversation (sync rule 6). A client
  whose position the new head has already passed keeps stale entries until its next reload.
- Accounts deleted after the backup are live again after a restore; their deletion has to be
  repeated by the operator as well.

### Tests the server task must include

As the application role: an effective bearer who does not attend can send, edit, react, receive frames and appears in `chat_audience` with `can_post` true, while a cancelled or draft event refuses a write with 403 `chat_read_only`; a second user of the group who cannot see the event (member and admin)
gets 404 on every chat route and on subscribe; a user of another group gets 404 with either group
id; a message id of another conversation is 404 on every message route; an empty session setting
reads nothing; direct `SELECT`, `INSERT`, `UPDATE` and `DELETE` on every chat table are refused;
`chat_access` is executable by the application role while `chat_user_can_read`, `chat_audience`,
`chat_user_name`, `event_visible_to` and the trigger functions are not; all functions pin
`pg_temp` last and are revoked from `PUBLIC`; the comparison test of the visibility predicate;
concurrent sends give gapless `seq` and `rev`; a deleted body is absent from every table, response,
frame, reply preview and export; account deletion racing a send, an edit, a mark read or a mention
of the account never leaves a message, read position or mention without its former-sender row or
recreates a read position; a reader who sent nothing and deletes the account loses reads and hides
in the same transaction; the id of a deleted account appears on the wire only in `sender_deleted`;
a revoked session's socket is closed without waiting for the periodic check; a client frame over
4096 bytes is closed with 1009 by the real ASGI server.

## Consequences

- The chat can serve another kind of subject by adding an adapter.
- All reading goes through definer functions, so a service bug cannot widen access, but each new
  column returned needs a security review.
- Every write to a conversation is serialized on one row. That is ample for a group of at most
  100 people.
- The API processes now hold long-lived connections and a Redis subscription; the proxy and any
  CDN must allow WebSocket upgrade.
- People added to an event, and bearers, see the whole history.
- Deleted and edited text can remain in database files until vacuum, in write-ahead logs and in
  backups for the retention period (14 days).
- Names of deleted accounts are kept for as long as the event exists, which today is forever for
  a published event.
- Messages are never expired and have no per-conversation limit; storage grows with use, bounded
  only by the rate limits.
- Follow-up: server, `chat_kit`, app adapter, threat model status, privacy notice and site text,
  deployment notes for the proxy.

## Alternatives considered

- **A chat service or protocol from outside (Matrix, XMPP).** A second identity and permission
  system to keep equal to event visibility, and much more to self-host.
- **Grants with row-level security for reads** (as for events). Reading hidden rows, other users'
  read state and former names needs filtering anyway; one door is simpler to review.
- **Sending messages over the WebSocket.** Two write paths with the same rules; REST already has
  retries, idempotency and limits. The latency difference is small.
- **Wake-up frames and a REST fetch.** Slower and one request per client per change; the owner
  requires the state in the frame.
- **A separate change log table.** Would keep old states, that is deleted text. Stamping the
  current rows keeps only the present.
- **Per-user revision counters for hides.** Two cursors per conversation; instead others receive
  an empty frame that only advances the counter.
- **Emoji characters as reaction values.** Variation selectors make equal-looking values differ.
- **Remove a deleted account's messages or name.** The owner chose to keep both.
- **Copy the quoted text into the reply.** It would survive the deletion of the original.

## Open questions

Each is decided in this record as recommended, and the owner may overturn it.

| # | Question | Recommended answer |
| --- | --- | --- |
| 1 | May an attending organizer write in a draft? | No: a draft is read-only, so nothing written before publishing appears to others later |
| 2 | Does "read-only" for a cancelled event also forbid deletion? | No: deleting for everyone, for me and marking read stay possible; adding, editing, reacting and pinning do not |
| 3 | May a user who lost access still delete their old messages? | No (404); they can ask the organizer or an admin |
| 4 | Does delete for everyone bring a hidden message back as a tombstone? | No, hide rows are kept |
| 5 | Should a deleted account's reactions be removed? | No; they are counted without an id |
| 6 | Encrypted local store: which one? | `drift` with SQLite3 Multiple Ciphers compiled from source, fallback SQLCipher (see Local store and erasure). This refines "drift on SQLCipher" of ADR-0001 and the epic plan. Source build, ABIs and two licence files are still to be verified; approved with the app task |
| 7 | Screenshot protection (`FLAG_SECURE`) on chat screens? | Not by default; offer it with the money-screen setting (E13) |
| 8 | Cap on messages per conversation? | None in v1; revisit with storage figures |
| 9 | Apache-2.0 for the two module directories? | Owner's decision; see Reuse and licence |
| 10 | Is the operator's backup retention still 14 days everywhere the privacy text is shown? | The text states the retention of the deployment; change it if the deployment keeps backups longer |
| 11 | **Needs the owner's approval with this record:** may the existing security function `app_can_see_event()` become a wrapper around a new `event_visible_to()`? | Yes: one predicate instead of three copies, behaviour preserving, proven by the existing suites and a comparison test. It changes what row level security of events, expenses and the ledger calls, and adds one function call to it |
| 13 | May a bearer who does not attend read and write? | Decided by the owner 2026-12-04: yes, full access; only a draft or cancelled event is read-only |
| 12 | May a deleted account's reaction, mention or pin leave a `chat_former_senders` row? | Yes, without a name: it is needed to make clients drop the cached id, and the row holds only ids that the database already has, no name |

## Examples

A message:

```json
{
  "id": "3f0c9a4e-5b0a-4f43-9d3e-7f2b6a1c8d10",
  "seq": 41,
  "rev": 57,
  "client_msg_id": "9a1d2c33-0d4e-4c55-8f0a-1b2c3d4e5f60",
  "sender": {"user_id": "5d7e1f20-1111-4a2b-9c3d-000000000001", "name": "Sara", "deleted": false},
  "body": "@Ali please bring bread",
  "mentions": [{"user_id": "5d7e1f20-1111-4a2b-9c3d-000000000002", "offset": 0, "length": 4}],
  "reply_to": {
    "message_id": "1b2c3d4e-aaaa-4bbb-8ccc-0123456789ab",
    "seq": 39,
    "state": "visible",
    "sender": {"user_id": null, "name": "Reza", "deleted": true},
    "excerpt": "What is still missing?"
  },
  "reactions": [
    {"reaction": "thumbs_up", "count": 1, "user_ids": ["5d7e1f20-1111-4a2b-9c3d-000000000002"]}
  ],
  "attachment": null,
  "created_at": "2026-12-04T17:20:05.123456Z",
  "edited_at": null,
  "deleted_at": null,
  "deleted_by": null
}
```

(A reply to a deleted account, like the one above, can only date from before the deletion.)

A tombstone:

```json
{
  "id": "3f0c9a4e-5b0a-4f43-9d3e-7f2b6a1c8d10",
  "seq": 41,
  "rev": 63,
  "client_msg_id": "9a1d2c33-0d4e-4c55-8f0a-1b2c3d4e5f60",
  "sender": {"user_id": "5d7e1f20-1111-4a2b-9c3d-000000000001", "name": "Sara", "deleted": false},
  "body": null,
  "mentions": [],
  "reply_to": null,
  "reactions": [],
  "attachment": null,
  "created_at": "2026-12-04T17:20:05.123456Z",
  "edited_at": null,
  "deleted_at": "2026-12-04T17:25:40.000001Z",
  "deleted_by": "self"
}
```

A `changes` response (a phone that last saw rev 60):

```json
{
  "changes": [
    {"type": "hidden", "rev": 61, "message_id": "77777777-2222-4333-8444-555555555555", "seq": 12},
    {"type": "pin", "rev": 62, "pin": null},
    {"type": "message", "rev": 63, "message": {
      "id": "3f0c9a4e-5b0a-4f43-9d3e-7f2b6a1c8d10", "seq": 41, "rev": 63,
      "client_msg_id": "9a1d2c33-0d4e-4c55-8f0a-1b2c3d4e5f60",
      "sender": {"user_id": "5d7e1f20-1111-4a2b-9c3d-000000000001", "name": "Sara", "deleted": false},
      "body": null, "mentions": [], "reply_to": null, "reactions": [], "attachment": null,
      "created_at": "2026-12-04T17:20:05.123456Z", "edited_at": null,
      "deleted_at": "2026-12-04T17:25:40.000001Z", "deleted_by": "self"
    }}
  ],
  "rev": 63,
  "next_rev": 63,
  "has_more": false,
  "my_read_seq": 40,
  "others_read_seq": 41
}
```

A mention in Persian text. The body is `حتماً 🎉 @علی می‌آیی؟`: it has a combining mark (U+064B
after the alef), an emoji outside the Basic Multilingual Plane (U+1F389) and a ZWNJ (U+200C) in
the last word.

| Part | Code points | Offsets in code points | Offsets in Dart `String` (UTF-16) |
| --- | --- | --- | --- |
| `حتماً` | U+062D U+062A U+0645 U+0627 U+064B | 0 to 4 | 0 to 4 |
| space, U+1F389, space | U+0020 U+1F389 U+0020 | 5 to 7 | 5 to 8 (the emoji takes 6 and 7) |
| `@علی` | U+0040 U+0639 U+0644 U+06CC | 8 to 11 | 9 to 12 |
| space, `می‌آیی؟` | U+0020 U+0645 U+06CC U+200C U+0622 U+06CC U+06CC U+061F | 12 to 19 | 13 to 20 |

The body has 20 code points and a Dart `length` of 21. The request sends `offset` 8 and `length` 4,
not the `String` index 9:

```json
{
  "client_msg_id": "9a1d2c33-0d4e-4c55-8f0a-1b2c3d4e5f61",
  "body": "حتماً 🎉 @علی می‌آیی؟",
  "mentions": [{"user_id": "5d7e1f20-1111-4a2b-9c3d-000000000002", "offset": 8, "length": 4}]
}
```

The `change` frame and the other frames are shown in
[`contract/chat-ws.md`](../../contract/chat-ws.md).
