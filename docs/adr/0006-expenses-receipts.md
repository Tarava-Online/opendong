# 0006. Expenses and receipts

- Status: Accepted (product rules approved 2026-11-27)
- Date: 2026-11-27

Amended 2026-11-28 by [ADR-0007](0007-ledger-fund-settlement.md): finalize still locks the
expenses, but a reopen makes the event `scheduled` and its expenses editable again.

## Context

Epic E4 records what was bought in an event (ADR-0005): who paid, how much, optionally item by
item, with photos of receipts. E5 will turn these rows into ledger postings, so they must be
exact when an event is finalized: integer toman, payers that add up to the total, and payers
who still are the people the ledger will credit. The service is not the only writer of the
facts these rules rest on: `events_release_left_people()` is a `SECURITY DEFINER` function
that deletes attendances and cancels events below the service, and a service bug or an
injected statement runs as `opendong_app`. The money rules therefore live in the database too.

A security review of E3 left four hardening items. They come first, as their own migration,
because the expense permissions depend on the organizer column and on the finalize rules.

## Decision

### Migrations and order

Three migrations, three server changes, in this order. All run as `opendong_owner`.

| Migration | Content | Contract routes served |
| --- | --- | --- |
| `0007_events_hardening` | hardening of the E3 schema (next section) | none new |
| `0008_expenses` | expenses, payers, lines, revisions, guards | `expense*` except receipts |
| `0009_expense_receipts` | receipts and the object outbox change | `expenseReceipt*` |

The server change that ships the last of them sets the contract and server version to 0.3.0.
Until `0009` exists, `receipts` is `[]` and `receipt_count` is 0.

Conventions for every function created or replaced by these migrations: schema-qualified
table and function names; `SET search_path = pg_catalog, public, pg_temp` (the same schemas
as the earlier migrations, with the temporary schema searched last, so a temporary object
cannot shadow a name inside a definer function); `REVOKE ALL ... FROM PUBLIC` in the same
migration; `GRANT EXECUTE ... TO opendong_app` only where this ADR says so. Trigger functions
never get a grant: a trigger fires without it, and without the revoke the app role could
attach a definer trigger function to a temporary table of its own.

Errors raised by a trigger use `ERRCODE = 'check_violation'`, a constant message without data,
and a `CONSTRAINT` name starting with `opendong_`. The server has **one** exception handler
that turns a check violation with a known name into the API error of the table under
"Error codes", also when it surfaces at `COMMIT` (deferred triggers). An unknown name stays a
500. So a race, or a path the service does not pre-check, answers 409 and never 500.

### 0007_events_hardening

**a. `groups.open_events` is not writable by the application.**

- `REVOKE UPDATE ON groups FROM opendong_app; GRANT UPDATE (name, custodian_person_id) ON
  groups TO opendong_app`. These are the only columns the server updates (group rename,
  custodian set and clear).
- `events_count_open()` becomes `SECURITY DEFINER` (it needs `SELECT` and `UPDATE` on
  `groups` as the owner). Its trigger is unchanged. The migration recomputes `open_events`
  of every group from `events`, so an earlier wrong value does not survive.
- `SELECT ... FOR NO KEY UPDATE` / `FOR UPDATE` on a group still works: Postgres asks for
  `UPDATE` on at least one column. The app has no `INSERT` on `groups`, so no
  `INSERT ... ON CONFLICT` is affected. Wherever `ON CONFLICT` is used on another table it
  needs table-level `SELECT`, which stays as it is.

**b. No forged organizer.**

- New `app_current_person_id() RETURNS uuid`, `STABLE SECURITY DEFINER`, executable by the
  app: the id of the active `kind = member` row of `app_current_user_id()` in
  `app_current_group_id()`, else NULL (an empty setting matches nothing through the `NULLIF`
  of both helpers). It needs `SELECT` on `group_people`.
- The `events` INSERT policy gains `organizer_person_id = (SELECT app_current_person_id())`.
- `events_guard()` refuses an UPDATE that **changes** the organizer unless the new organizer
  is an active member (as today) **and** attends the event (`opendong_organizer`). The
  organizer still need not attend afterwards, and an unchanged organizer is not re-checked.
- `events_release_left_people()` keeps its body and still works: it chooses the heir among the
  attending active members, after deleting the attendances of the people who left, so the new
  organizer satisfies both conditions. Cancelling and deleting do not change the organizer.

**c. Finalize preconditions in the guard.** On `scheduled -> finalized`, `events_guard()`
additionally requires, in this order:

| check | constraint name |
| --- | --- |
| every attendance has its snapshot (as today) | (as today) |
| at least one attendance | `opendong_finalize_attendees` |
| every snapshot bearer is an active `kind = member` row of the group with `bearer_person_id = id` | `opendong_finalize_bearer` |
| every `sponsor` guest names an attending person who is such a member | `opendong_finalize_sponsor` |
| `start_date <= (clock_timestamp() AT TIME ZONE 'Asia/Tehran')::date` | `opendong_finalize_date` |

The sponsor row mirrors the existing service rule. The date uses the database clock, read after
the service read its own, so only a clock difference between the two hosts around midnight can
make them disagree, and then the answer is 409 `event_not_started`.

`finalized -> settled` is **removed** from the guard: every update of a finalized, cancelled or
settled event raises "event is read-only". E5 replaces the guard with its own definer path.

**d. Performance of visibility.** `app_can_see_event()` cannot be inlined, and the policies call
it for every scanned event and again for every attendee and guest row that the list counts.
Visibility semantics do not change; only how often the rule is evaluated.

- In every policy of `events`, `event_attendees` and `event_guests`,
  `app_is_group_member()` is written `(SELECT app_is_group_member())`, so it is evaluated once
  per statement.
- The `events` SELECT, UPDATE and DELETE `USING` becomes `group_id = app_current_group_id() AND
  (SELECT app_is_group_member()) AND (organizer_person_id = (SELECT app_current_person_id()) OR
  app_can_see_event(id))` (DELETE keeps `AND status = 'draft'`). The first alternative is rule
  1 of ADR-0005 read from the row. After an organizer transfer the new row still passes through
  the second, which reads the statement's snapshot, as today.
- New index `events (group_id, start_date DESC, id)`, so the list reads in order and stops at
  the page size. Its filters are written as plain comparisons on `start_date` and `status`
  where possible.
- New `app_event_counts(p_event_ids uuid[]) RETURNS TABLE (event_id uuid, attendee_count
  bigint, guest_count bigint, i_am_attending boolean)`, `STABLE SECURITY DEFINER`, executable
  by the app. It takes at most the first 100 ids, keeps those for which
  `app_can_see_event()` is true (once per event), and counts attendees and guests with one
  grouped join. It needs `SELECT` on `events`, `event_attendees` and `event_guests`. The list
  query selects its page and joins this function once instead of the per-row subqueries.
- Acceptance: the list returns the same rows and values as before for the whole visibility
  matrix of ADR-0005; the number of `app_can_see_event()` calls of a list does not grow with
  the number of attendees or guests (`track_functions` or `EXPLAIN (ANALYZE)` as the app role).

**e. Search path of the earlier definer functions.** Postgres searches the temporary schema
first for tables and types unless the path names `pg_temp`. `0007` therefore runs `ALTER
FUNCTION ... SET search_path = pg_catalog, public, pg_temp` on every `SECURITY DEFINER`
function created by `0002` to `0006`; bodies, owners and grants do not change. A test reads
`pg_proc.proconfig` and fails for any definer function whose path does not end in `pg_temp`.
The downgrade restores the earlier path.

Downgrade of `0007`: restores the table-level `UPDATE` grant, the invoker trigger function, the
0005 guard and policies, and drops the two new functions and the index.

Amended 2026-11-27 (security review of `0007`):

- **Invoker triggers too.** `events_child_guard()` fires inside the definer
  `events_release_left_people()`, so it runs there as the owner, and its own `search_path`
  replaces the definer's; a temporary type could run code as the owner. `0007` also sets its
  path and revokes `PUBLIC`; the downgrade restores both. **Rule:** every new function,
  invoker triggers included, gets `pg_temp` last in its `search_path` and `REVOKE ALL ...
  FROM PUBLIC`. The `pg_proc` test covers every function of ours in `public` that sets a path,
  and every definer and trigger function.
- **Lifecycle timestamps.** `events_guard()` refuses, on UPDATE, any change of `created_at`
  (`opendong_event_created_at`) or `settled_at` (`opendong_event_settled_at`, until E5), a
  change of `cancelled_at` other than on the move to `cancelled`
  (`opendong_event_cancelled_at`), and a change of `finalized_at` other than on `scheduled ->
  finalized` (`opendong_event_finalized_at`), where the guard sets it from the database clock
  and ignores the caller's value. These names have no API error: the server never attempts
  such a write.

### Lifecycle of expenses

- An expense is created, edited and deleted only while its event is `scheduled`, in any phase
  (`upcoming`, `active`, `past`). In `draft`, `cancelled`, `finalized` and `settled` it is
  read-only (409 `not_editable`). Receipts are part of the expense and follow the same rule.
- Finalize locks the expenses. There is no reopen; a late receipt becomes an E5 correction.
- Visibility is `app_can_see_event()`, unchanged. A caller who cannot see the event gets 404
  `not_found` on every expense route, exactly like E3, before any other check that depends on
  the event.

### Permissions

| action | expense creator | named payer of the expense | organizer | group admin (can see the event) | other viewer of the event |
| --- | --- | --- | --- | --- | --- |
| list, read, history, receipt URLs | yes | yes | yes | yes | yes |
| create | any viewer | any viewer | any viewer | any viewer | any viewer |
| update, delete | yes | yes | yes | yes | no, 403 `not_expense_editor` |
| add, remove a receipt | yes | yes | yes | yes | no, 403 `not_expense_editor` |

A creator who can no longer see the event, or left the group, gets 404.

Amended 2026-11-27 (approved by the owner): **a named payer of an expense is an editor of it**
(update, delete, add and remove receipts). Without this, a person whom somebody else named as
payer could not leave, be removed or delete the account and had no way to change that.

- It counts per expense: a payer of one expense edits no other.
- The rights are those of the payer rows **as they are before the write**. A payer may remove
  themself in an update and is then no editor any more; somebody removed in an earlier version
  is none either. Nobody makes themself an editor by inserting a payer row: a child changes
  only together with a permitted write of its expense (`expense_children_guard`). So the
  server writes the expense row **first** and the payers and lines after it.
- The payer rows of a deleted expense stay, so its payers may repeat the delete (204).
- A payer therefore also changes or deletes what the creator wrote, including the other
  payers. The history shows who did it.

Order of checks on a write: 404 (group, event, expense), then 403, then 409 `not_editable`,
then 409 `stale_version`, then semantic 400s, then limit 409s. 422 body-schema failures and 429
do not depend on the event and may come first.

### Data model

All tables are `FORCE ROW LEVEL SECURITY` and owned by `opendong_owner`. Every reference is a
composite key that starts with `group_id`, so it cannot leave its group.

**`0008_expenses`**

- `expenses`
  - `id uuid` (chosen by the client), `group_id`, `event_id`.
  - `PRIMARY KEY (event_id, id)`: an id is unique **inside one event**. `UNIQUE (group_id,
    event_id, id)` is the target of the children. `FOREIGN KEY (group_id, event_id)
    REFERENCES events (group_id, id)`, no cascade.
  - `title text` 1..64, `category text` in the list below, `kind text` in (`lump`,
    `itemised`).
  - `amount bigint` (the total) `CHECK (amount BETWEEN 1 AND 1000000000000)`;
    `adjustment bigint NOT NULL DEFAULT 0` within ±1000000000000, `CHECK (kind = 'itemised' OR
    adjustment = 0)`.
  - `created_by_person_id` `(group_id, ...)` to `group_people`.
  - `create_hash bytea` (32 bytes), `version integer >= 1`, `change_action text` in
    (`created`, `updated`, `deleted`, `receipt_added`, `receipt_removed`),
    `change_txid xid8`, `created_at`, `updated_at`, `deleted_at timestamptz NULL`.
  - Index `(event_id, created_at DESC, id)`.
- `expense_payers(group_id, event_id, expense_id, person_id, amount bigint)`,
  `PRIMARY KEY (event_id, expense_id, person_id)`, amount in 1..1000000000000, FKs to the
  expense and to `group_people`; index `(group_id, person_id)`. There is deliberately no FK to
  `event_attendees`: payers of a deleted expense must not pin an attendance.
- `expense_lines(id uuid, group_id, event_id, expense_id, position integer, name text, amount
  bigint, quantity integer NULL, unit_price bigint NULL)`
  - `PRIMARY KEY (id)`, `UNIQUE (group_id, event_id, expense_id, id)`, `UNIQUE (event_id,
    expense_id, position) DEFERRABLE INITIALLY DEFERRED`.
  - `position` 1..100, `name` 1..64, `amount` and `unit_price` 1..1000000000000, `quantity`
    1..100000, `CHECK (quantity IS NULL OR unit_price IS NULL OR quantity * unit_price =
    amount)`.
- `expense_revisions(group_id, event_id, expense_id, version, action, actor_person_id, at,
  snapshot jsonb)`, `PRIMARY KEY (event_id, expense_id, version)`, FKs to the expense and the
  actor, index `(group_id, actor_person_id)`. `snapshot` holds `title`, `category`, `kind`,
  `amount`, `adjustment`, `payers [{person_id, amount}]`, `lines [{id, name, amount, quantity,
  unit_price}]` in position order and `receipts [{id, line_id}]`. It holds person ids, never
  names, phone numbers, object keys or URLs.

**`0009_expense_receipts`**

- `expense_receipts(id uuid, group_id, event_id, expense_id, line_id uuid NULL, object_key
  text, byte_size integer, width integer, height integer, uploaded_by_person_id, created_at)`
  - `PRIMARY KEY (id)`, `UNIQUE (object_key)`, index `(event_id, expense_id)`.
  - `object_key` must match `receipts/<uuid>.jpg` (a `CHECK`), so a receipt row can never make
    the server sign another kind of object. `byte_size` 1..5242880, `width` and `height`
    1..2048.
  - FKs to the expense and the uploader, and `(group_id, event_id, expense_id, line_id)
    REFERENCES expense_lines (...) ON DELETE SET NULL (line_id)`.
- Required of the `expense_commit` body of `0009` (added 2026-11-28; `0008` refuses both
  actions): compared with the receipts in the snapshot of the previous revision, a version
  `receipt_added` has inserted **exactly one** receipt row and removed none, and a version
  `receipt_removed` has deleted **exactly one** and inserted none. So no receipt action records
  a version in which nothing happened to a receipt.
  That body also keeps from `0008` (a) the check that no payer's account has
  `users.deleted_at` set, as its own statement after the `FOR SHARE` on `group_people`, and
  (b) the per-event count of expenses only when `TG_TABLE_NAME = 'expenses' AND
  TG_OP = 'INSERT'` (a receipt row raises neither count).

Categories (fixed, the app translates them): `food`, `drinks`, `groceries`, `transport`,
`fuel`, `accommodation`, `tickets`, `entertainment`, `supplies`, `other`. Adding one later
needs a migration and a contract change; clients show an unknown value as `other`.

### Money

- Integer toman only. The API accepts JSON integers; a float (also `1.0`), a string or a
  boolean is 422. No float exists in the server, the database or the app.
- `lump`: the client sends `amount`; there are no lines and no adjustment.
- `itemised`: the client sends 1..100 lines and an optional signed `adjustment` (tax, service,
  discount; default 0). The server computes `amount = sum(line amounts) + adjustment`; it must
  be in range (400 `invalid_amount`). The client does not send the total.
- A line is a name and an amount greater than 0, which is authoritative. `quantity` and
  `unit_price` are optional and independent; when both are given their product must equal
  the amount (400 `invalid_line`).
- Payers: 1..20 entries, each person once, amount greater than 0, and **the sum equals the
  total** (400 `payer_sum_mismatch`). A payer is an attending person of the event who is an
  active member with an account: no dependent, no guest, no non-attending bearer (400
  `invalid_payer`).
- No per-line participants and no shares: E5 computes dong.

### Limits

| limit | value | when exceeded |
| --- | --- | --- |
| total, line amount, payer amount, unit price | 1 .. 1,000,000,000,000 toman | 422, or 400 `invalid_amount` for a computed total |
| adjustment | -1,000,000,000,000 .. 1,000,000,000,000 | 422 |
| quantity | 1 .. 100,000 | 422 |
| lines per itemised expense | 100 | 422 |
| payers per expense | 20 | 422 |
| live expenses per event | 300 | 409 `limit_reached` |
| expense rows per event, deleted ones included | 1,000 | 409 `limit_reached` |
| versions of one expense: update and receipt upload refused beyond version 200 | 200 | 409 `limit_reached` |
| receipts per expense | 5 | 409 `limit_reached` |
| receipt upload | 5 MiB | 413 `too_large` |
| expense creations per user per hour (replays count) | 100 | 429 |
| expense updates per user per hour | 200 | 429 |
| receipt uploads per user per hour | 30 | 429 |

The largest event total is 300 x 10^12 = 3 x 10^14, below 2^53 - 1 (safe for JSON and Dart
integers); 100 lines of 10^12 stay far inside `bigint`, and SQL `sum()` of `bigint` is
`numeric`. Rate limits fail closed (Redis down: 503), as before. Deleting an expense or a
receipt is never refused by a version or rate limit.

### Create, update, delete, history

- **Idempotent create.** The client generates the expense UUID once per form and reuses it on
  every retry. The server stores `create_hash`: SHA-256 of a canonical JSON of the cleaned
  create body (sorted keys; title, category, kind, amount or null, adjustment, payers sorted
  by person id, lines in order without ids). Inside the event lock, after the 404 check:
  - no row `(event_id, id)`: create, 201;
  - a live row, created by the caller, same hash: **200** with the current expense (which may
    have been edited since), nothing written, also when the event is no longer `scheduled`;
  - any other existing row (different body, another creator, or deleted): 409
    `expense_id_conflict`.

  Because the key is `(event_id, id)`, the same id used in an event the caller cannot see, in
  this or another group, collides with nothing: the caller gets an ordinary 201 in their own
  event (or 404 for an event they cannot see). Nothing reveals that the id exists elsewhere.
- **Update** is `PUT` with the whole expense and `version`. A different current version is 409
  `stale_version`; the app reloads. Success increments the version. Lines carry an optional
  `id`: a line with the id of a current line keeps its identity (and its receipts), a line
  without one is new, a current line not listed is removed. An id that is not a line of this
  expense, or is repeated, is 400 `invalid_line`. Receipts of a removed line (also when the
  kind changes to `lump`) are **not deleted**: they stay on the expense with `line_id` null.
- **Delete** is soft: `DELETE ...?version=N` sets `deleted_at` (409 `stale_version` for
  another version), removes the receipt rows and queues their objects. Deleting an already
  deleted expense answers 204 (an editor who can see the event; retry-safe). A deleted
  expense is final: no restore, no further change; reading or updating it is 404. Its payer
  and line rows and its history stay.
- **History.** Every create, update, delete, receipt upload and receipt removal increments the
  version and leaves exactly one revision with that version, the acting person, the time, the
  action and the snapshot after the change. Every viewer of the event can read it, also for a
  deleted expense. It is paged (newest first, `Next-Cursor`).
- **List.** Not paged (bounded by 300 live and 1,000 rows). It returns `total` (sum of the
  amounts of live expenses), `expense_count`, `can_add` and the summaries, newest first;
  `include_deleted=true` adds deleted ones, which never count in the total. The total lives
  here only; no E3 response changes shape.

### Payers who leave, attendance and cancel

Invariant: **every payer of a live expense in a `draft` or `scheduled` event attends it and is
an active member with an account.** Guards (all `SECURITY DEFINER`, so row visibility cannot
make them pass; a row trigger sees rows already changed by the same statement, under which an
invoker's visibility could already be gone):

| guard (trigger) | fires on | refuses with |
| --- | --- | --- |
| `event_attendees_keep_payers` | `BEFORE DELETE OR UPDATE OF person_id, event_id` on `event_attendees`, for a person who is a payer of a live expense of that event | `opendong_attendee_is_payer` |
| `group_people_keep_payers` | `BEFORE UPDATE OF left_at, kind, user_id` on `group_people`, when the row leaves or stops being that member, and is a payer of a live expense in a draft or scheduled event | `opendong_member_is_payer` |
| `users_keep_payers` | `BEFORE UPDATE OF deleted_at` on `users`, on deletion, for the same condition over all the user's person rows | `opendong_member_is_payer` |
| `events_keep_expenses` | `BEFORE UPDATE OF status` on `events`, to `cancelled`, while a live expense exists | `opendong_event_has_expenses` |

Concurrency: an attendance change waits on the event lock that `event_attendees_guard` (first
by trigger name) takes; a cancel holds the event row it updates; a leave holds the person row
it updates, which the commit check of an expense locks `FOR SHARE`. Each guard queries after
that lock.

API effect: `PUT attendees` that drops a payer answers 409 `attendee_is_payer` (`PATCH` of an
attendance changes only overrides and cannot drop anyone; there is no attendance `DELETE`);
leave, member removal and account deletion answer 409 `member_is_payer` and write nothing
(account deletion rolls back as a whole); cancel answers 409 `event_has_expenses`, and
`can_cancel` is false while a live expense exists. The service pre-checks where the caller can
see the rows (attendees, cancel). For leave, removal and account deletion the **database guard
is the check** (a removing admin may not see the event), mapped by the one handler.

**Why a live-expense event always keeps an organizer and is never cancelled by a leaver.**
A live expense has at least one payer (deferred check below), and by the invariant every payer
is an attending active member. `group_people_keep_payers` fires when `left_at` is set, before
`events_release_left_people()` runs, so none of those payers is among the people who left.
Therefore, in every open event with a live expense, at least one attending active member
remains, and the heir query of the release function finds one:

- the leaver is the organizer and not a payer: the role goes to an attending member (the
  longest-standing, at worst a payer); the event is neither cancelled nor deleted;
- the leaver is the organizer and nobody else with an account attends: then every payer would
  have to be the leaver, so the leaver is a payer and leaving is refused before the release
  runs. A live-expense event with "no other attending member" and a leaver who is not a payer
  cannot exist, whether or not the leaver attends;
- dependents leaving with a member are never payers;
- a draft cannot hold an expense (writes need `scheduled`, and no event returns to draft), so
  the release never deletes an event with expense rows;
- deleted expenses do not count: such an event follows ADR-0005 (handover, or cancel).

If a bug ever broke the argument, `events_keep_expenses` fires inside the release function too
and the whole leave rolls back with 409 `event_has_expenses`. The server tests check each case.

### Database enforcement of the expense rules

Lock order for every writer: group row (`FOR NO KEY UPDATE`, as in E3), then event row
(`FOR UPDATE`), then rows below it. Reads of one expense or the list hold the event `FOR
SHARE`. A writer that skips the group lock can at worst be aborted by deadlock detection.

The guards rely on `READ COMMITTED` (the server's level): each query inside a trigger sees
what was committed while it waited for a lock. `expenses_guard` and the four guards of the
previous section therefore raise (unnamed, a 500) under any other isolation level, where an
old snapshot could hide a concurrent payer.

1. `expenses_guard` (invoker, `BEFORE INSERT OR UPDATE` on `expenses`):
   - locks the event row `FOR UPDATE` and requires status `scheduled`
     (`opendong_expense_not_editable`; an event the caller cannot read counts as read-only).
     This serialises all writers of an event even if one skips the service. The app may lock it
     because the `events` UPDATE `USING` is visibility only and the app holds an `UPDATE`
     privilege on the table; changing either breaks expense writes by non-managers;
   - INSERT: version 1, action `created`, not deleted;
   - UPDATE: `id`, `group_id`, `event_id`, creator, `create_hash`, `created_at` unchanged; a
     deleted row is final; exactly `version + 1`; one write of the row per transaction; action
     `deleted` exactly when `deleted_at` becomes set; `deleted` and `receipt_*` change no
     content column; `updated` and `receipt_added` refused beyond version 200
     (`opendong_expense_revisions`);
   - sets `change_txid = pg_current_xact_id()` and `updated_at`, whatever the caller sent.
2. `expense_children_guard` (invoker, `BEFORE INSERT OR UPDATE OR DELETE` on payers, lines and
   receipts): the parent expense must have been inserted or updated **by this transaction**
   (`change_txid`), the event must be `scheduled`, keys do not move, and the parent's action
   must fit: payers and lines `created` or `updated`; receipt INSERT `receipt_added`; receipt
   DELETE `receipt_removed` or `deleted`; receipt UPDATE only the foreign key's `line_id ->
   NULL` during `updated`. So a child cannot change without a new version, a revision, and the
   permission that updating the parent needs.
3. `expense_commit` (`SECURITY DEFINER`, `CREATE CONSTRAINT TRIGGER ... DEFERRABLE INITIALLY
   DEFERRED`, `AFTER INSERT OR UPDATE` on `expenses` and `AFTER INSERT OR UPDATE OR DELETE` on
   payers, lines and receipts). It reads the expense as it is now and:
   - for a live expense requires 1..20 payers with `sum = amount`; `lump` without lines;
     `itemised` with 1..100 lines and `sum(lines) + adjustment = amount`
     (`opendong_expense_sum`); every payer attending (`opendong_expense_payer`) and an active
     member, their `group_people` rows locked `FOR SHARE`, so a concurrent leave either waits
     and then sees the payer, or wins and makes this check fail; at most 5 receipts, 300 live
     expenses and 1,000 rows per event (`opendong_expense_limit`);
   - for a deleted expense requires that no receipt row is left;
   - writes the revision of the current version: actor `app_current_person_id()` (NULL raises),
     `at = now()`, the snapshot; `ON CONFLICT (event_id, expense_id, version) DO UPDATE ...
     WHERE` the snapshot differs. Only this transaction can reach that row, because any later
     change needs a new version.

   The trigger is on all four tables so that `SET CONSTRAINTS ALL IMMEDIATE` can only make the
   check stricter: every later change of a child fires it again.
4. The four guards of the previous section.
5. `expense_receipts_queue_object` (invoker, `AFTER DELETE` on `expense_receipts`): inserts the
   key into `pending_object_deletes` (`ON CONFLICT DO NOTHING`, no conflict target, as the
   outbox does). A receipt row cannot disappear without its object being queued.

Amended 2026-11-27 (as built in `0008`):

- **No timestamp of the caller.** On `INSERT`, `expenses_guard` sets `created_at` and
  `updated_at` from the database clock and refuses a `deleted_at` that is not NULL. When
  `deleted_at` becomes set, the guard sets it from the database clock. Values of the caller are
  ignored, as for `updated_at`. `expense_revisions.at` is written by the definer function only.
- **The editor is judged on committed rows.** The UPDATE policy reads payers, organizer and
  role with the snapshot of the statement. A writer that skips the event lock could so start a
  statement while still a payer, wait for the row, and write after another transaction removed
  them. `expenses_guard` therefore selects the row again, `FOR NO KEY UPDATE`, in a new query:
  the same policy, judged on what is committed now and before any child of this write changes.
  It raises `insufficient_privilege` (unnamed, a 500). The server always locks the event first
  and never meets it.
- **"By this transaction"** means `change_txid` is the current transaction id **and**
  `updated_at = now()`, both for `expense_children_guard` and for "one write per transaction".
  After a logical restore into another cluster a stored `change_txid` can be given out again;
  the time of the transaction does not come back.
- **What `0009` replaces.** `expense_children_guard` already holds the rules of receipt rows;
  `0009` only attaches it, and the `expense_commit` trigger, to `expense_receipts`. The `0008`
  bodies of `expense_commit` and `app_expense_list_extras` do not read that table (it does not
  exist): the snapshot has `receipts: []`, the count is 0, and the two receipt rules of the
  commit check (at most 5; none left on a deleted expense) come with the `0009` body.
- **Every run of `expense_commit` checks its expense in full.** It fires once per changed row. Skipping a
  run because the revision already matches the expense would be wrong: with `SET CONSTRAINTS`
  switched to immediate and back, a payer row can be removed, the attendance or membership of
  that person removed while no guard protects it, and the same row inserted again. A test
  covers this. The cost is bounded by the limits. Measured on a development machine with 20
  payers and 100 lines: the 141 queued checks of a create-sized change take about 0.4 s (0.5 s
  with 1,000 rows in the event); whole requests take about 0.8 to 1.5 s for a create, 1 s for
  an update that changes every row, and 1.7 s for one that replaces every line (241 checks).
  The row policies account for much of the rest. The group and event locks are held that long.

Amended 2026-11-28 (security review of `0008`): `expense_commit` refuses `receipt_added` and `receipt_removed` (`opendong_expense_receipt_action`, no API error) and counts the expenses of the event only for an inserted expense; the race of a direct account deletion with a write that names the user is closed in both orders: `users_keep_payers` first locks the user's active member rows `FOR NO KEY UPDATE` (needs `UPDATE` on `group_people`) and so waits for a commit check that locked first, and `expense_commit`, after its own lock on those rows, refuses in a later statement a payer whose `users.deleted_at` is set (it locks no user), which also refuses naming an account deleted earlier; `expenses_guard` locks the group before the event, which orders inserts, while an `UPDATE` holds its row before any row trigger runs and can still deadlock if it skipped the group lock.

### Row-level security and grants

Every new table has `ENABLE` and `FORCE ROW LEVEL SECURITY` and the owner policy
`TO opendong_owner USING (true) WITH CHECK (true)`. Let **V** be

```sql
group_id = app_current_group_id() AND (SELECT app_is_group_member())
AND app_can_see_event(event_id)
```

`app_current_group_id()` uses `NULLIF`, so an empty setting matches no row.

| table | policies for `opendong_app` | grants to `opendong_app` |
| --- | --- | --- |
| `expenses` | SELECT `V`; INSERT check `V AND created_by_person_id = (SELECT app_current_person_id())`; UPDATE using `V AND editor`, check `V`; no DELETE | `SELECT`, `INSERT`; `UPDATE (title, category, kind, amount, adjustment, version, change_action, deleted_at)` |
| `expense_payers` | SELECT `V`; INSERT check `V`; DELETE `V` | `SELECT`, `INSERT`, `DELETE` |
| `expense_lines` | SELECT, INSERT, UPDATE, DELETE `V` | `SELECT`, `INSERT`, `DELETE`; `UPDATE (position, name, amount, quantity, unit_price)` |
| `expense_revisions` | SELECT `V` only | `SELECT` only: no `INSERT`, `UPDATE` or `DELETE` |
| `expense_receipts` | SELECT `V`; INSERT check `V AND uploaded_by_person_id = (SELECT app_current_person_id())`; DELETE `V` | `SELECT`, `INSERT`, `DELETE` |

`editor` is: the caller's person is the creator, or the organizer of the event
(`EXISTS` on `events`), or an admin (`EXISTS` on `group_people` for
`app_current_person_id()` with `role = 'admin'`). Both subqueries run under the caller's RLS;
no definer function is needed. `SELECT` is table level everywhere, which `INSERT ... ON
CONFLICT` needs. The foreign key action on `line_id` runs as the table owner and needs no grant.

Amended 2026-11-27: `editor` is also true when a row of `expense_payers` **of this expense**
(matched by `group_id`, `event_id` and the expense id) names `app_current_person_id()`. This
subquery also runs under the caller's RLS. The policies of `expense_payers` are **V** and never
read `expenses`, so there is no policy recursion; keep it that way. The policy applies to
`SELECT ... FOR UPDATE` on `expenses` too, so the server never locks an expense row: it locks
the event.

### SECURITY DEFINER functions

All are owned by `opendong_owner` (which owns the tables, so it holds table-level privileges,
and passes `FORCE RLS` through the owner policies), follow the conventions above, and read the
caller only from `app_current_user_id()` / `app_current_group_id()`.

| function (migration) | exact need (as owner) | `EXECUTE` for the app |
| --- | --- | --- |
| `app_current_person_id()` (0007) | `SELECT group_people` | yes |
| `app_event_counts(uuid[])` (0007) | `SELECT events, event_attendees, event_guests`; calls `app_can_see_event` | yes |
| `events_count_open()` (0007, changed) | `SELECT, UPDATE groups` | no (trigger) |
| `expense_commit()` (0008; replaced 0009) | `SELECT expenses, expense_payers, expense_lines, expense_receipts, event_attendees, group_people, users`; `FOR SHARE` on `group_people` (`UPDATE`); `SELECT, INSERT, UPDATE expense_revisions` | no (trigger) |
| `event_attendees_keep_payers()` (0008) | `SELECT expenses, expense_payers` | no (trigger) |
| `group_people_keep_payers()` (0008) | `SELECT events, expenses, expense_payers` | no (trigger) |
| `users_keep_payers()` (0008) | `SELECT group_people, events, expenses, expense_payers` | no (trigger) |
| `events_keep_expenses()` (0008) | `SELECT expenses` | no (trigger) |
| `app_expense_list_extras(p_event_id uuid) RETURNS TABLE (expense_id uuid, payers jsonb, line_count integer, receipt_count integer)` (0008; replaced 0009), `STABLE` | `SELECT expense_payers, expense_lines, expense_receipts, expenses`; returns nothing unless `app_can_see_event(p_event_id)`, evaluated once | yes |
| `my_expense_paid_export()` (0008), `STABLE` | `SELECT group_people, expenses, expense_payers` | yes |
| `my_expense_entry_export()` (0008), `STABLE` | `SELECT group_people, expense_revisions` | yes |
| `object_delete_pending(integer)` (0003; replaced 0009) | `SELECT, DELETE pending_object_deletes`; `SELECT users, expense_receipts` | yes (as before) |

`app_expense_list_extras` exists for the same reason as `app_event_counts`: counting lines and
receipts of a whole event under per-row policies would call the visibility rule once per child
row. Reads of a single expense use the policies. `app_can_see_event()` and
`events_release_left_people()` are not changed.

**`object_delete_pending` in 0009.** Today it drops a queued key that `users.avatar_key` still
points to. It must also drop a key that `expense_receipts.object_key` points to, before it
returns anything; otherwise a lost commit answer after an upload would let the sweeper delete a
receipt in use. The owner policy on `expense_receipts` is what lets it see those rows under
`FORCE RLS`; a test covers this. The 0009 downgrade refuses while a receipt exists; otherwise
it drops the table and restores the 0003 body (amended 2026-11-28, second note of that day
below). The 0008 downgrade drops the expense tables, their triggers and functions (expense
data is lost).

### Receipts

- Images only. Input JPEG, PNG or WebP, detected from the content, at most 5 MiB and the
  existing 25-megapixel decompression limit. The server applies the EXIF orientation,
  re-encodes to JPEG with the longer side at most 2048 px, transparent areas white, first
  frame only, and **no metadata** (EXIF, GPS, ICC, XMP, comments). The app downscales to 2048
  px before upload; the server does not rely on it. Decoding shares the avatar concurrency
  bound and never writes the upload to disk.
- A receipt is uploaded to an existing expense, optionally with `?line_id=` for one of its
  lines (400 `invalid_line` otherwise). The multipart body has the single part `file`.
- Upload order: authenticate and check membership, rate limit, then a short transaction that
  checks visibility, editor, `scheduled`, line and count **before the body is read**; read
  under the size limit; re-encode; `put` under a random key `receipts/<uuid4>.jpg`; in a second
  transaction lock, check everything again, bump the version (`receipt_added`) and insert the
  row. Any failure after `put` queues the key (deleted at once only when no row can point to
  it, as for avatars; when a row may point to it and queueing fails too, the object stays).
- Removing a receipt, or soft-deleting its expense, deletes the row and queues the object in
  the same transaction; the server then deletes it at once, and the sweeper retries failures.
  The history keeps the receipt id.
- URLs are presigned GET URLs valid at most 300 seconds, created only after the visibility
  check and only inside an expense response (`expenseGet`, create, update, upload, removal).
  The list returns counts, the history returns ids; neither has URLs. No response has a key
  as a field of its own and the server never logs one, but a client **does** learn a key: it
  is the path of the presigned URL. So no protection rests on a key being secret; see the
  checks and unique constraints in the note on the security review below.

### Error codes

| status | code | meaning | database name |
| --- | --- | --- | --- |
| 400 | `invalid_expense_title` | title rules (those of display names, 1..64) | |
| 400 | `invalid_line` | line name, quantity x unit price, unknown or repeated line id | |
| 400 | `invalid_amount` | computed total out of range | |
| 400 | `invalid_payer` | repeated payer, or not an attending active member with an account | `opendong_expense_payer` (as 400) |
| 400 | `payer_sum_mismatch` | payers do not add up to the total | `opendong_expense_sum` (as 400) |
| 400 | `unsupported_image`, `invalid_cursor` | as before | |
| 403 | `not_expense_editor` | viewer who is not creator, a named payer, organizer or admin (amended 2026-11-27) | |
| 404 | `not_found` | group, event, expense or receipt unknown or not visible; deleted expense | |
| 409 | `not_editable` | event not `scheduled` | `opendong_expense_not_editable` |
| 409 | `stale_version` | the expense changed meanwhile | |
| 409 | `expense_id_conflict` | create with a used id and not an exact replay | |
| 409 | `limit_reached` | a count limit | `opendong_expense_limit`, `opendong_expense_revisions` |
| 409 | `attendee_is_payer` | attendance change drops a payer | `opendong_attendee_is_payer` |
| 409 | `member_is_payer` | leave, removal or account deletion of a payer | `opendong_member_is_payer` |
| 409 | `event_has_expenses` | cancel with live expenses | `opendong_event_has_expenses` |
| 413 | `too_large` | upload over 5 MiB | |

From `0007`: `opendong_organizer` is 400 `invalid_organizer`; `opendong_finalize_date`,
`_attendees`, `_bearer`, `_sponsor` are 409 `event_not_started`, `no_attendees`,
`invalid_bearer`, `invalid_sponsor`.

App 0.2.1 shows unknown codes as a general error and ignores unknown JSON fields. No existing
response loses or retypes a field.

### Data export

`GET /v1/me/export` gains two top-level keys (`format_version` stays 1). Both cover every
membership of the caller, also left ones and events they can no longer see, and contain no
other person's id, name or amount, no receipt image or URL, and no object key.

- `expenses_paid`: one entry per expense (deleted ones included) with the caller as payer:
  `group_id, event_id, expense_id, title, category, my_amount, created_at, deleted_at`.
- `expense_entries`: one entry per revision whose actor is the caller: `group_id, event_id,
  expense_id, version, action, at`, and `content`, which is the caller's own writing for
  `created` and `updated` (`title, category, kind, amount, adjustment, lines [{name, amount,
  quantity, unit_price}]`, `my_paid_amount` or null) and null for the other actions.

### App

- Online only: expenses, history and receipts are not written to the local database or a disk
  cache. Image memory cache is cleared on logout; temporary files of the picker and the
  downscaled copy are deleted after the upload.
- `FLAG_SECURE` on every expense and receipt screen.
- No notifications (E6). No shares, dong or balances (E5).

### Tests the server changes must include

Run as the app role (`SET ROLE opendong_app` or the app connection); a superuser bypasses RLS
and proves nothing.

Visibility and IDOR, on **every** expense route (a route table checked against the contract):

1. a non-attending member and a non-attending admin get 404, byte-identical to an unknown id;
2. a user of a second group gets 404 with the first group's ids and with their own group's id;
3. an event, expense, line or receipt id of another event or group under this URL is 404 (400
   `invalid_line` for a line), and nothing changes;
4. a draft is 404 for everyone but its organizer, who gets 409 `not_editable` on writes;
5. the effective bearer of an attending person reads and adds, cannot edit another's expense
   (403), and cannot be a payer;
6. a viewer who is not creator, a named payer, organizer or admin gets 403 on update, delete
   and receipts; a creator who lost visibility gets 404;
7. after organizer transfer, attendance change or leaving, the former viewer gets 404 and no
   new URL;
8. create with an id used in an invisible event and in another group: ordinary result, no
   difference from an unused id; replay, changed body, other creator, deleted row.

Database, direct SQL as the app role:

9. SELECT returns nothing and writes fail for another group, an invisible event, and empty
   `app.user_id` / `app.group_id`;
10. `app_expense_list_extras` and `app_event_counts` return nothing for invisible events; the
    export functions return only the caller's rows;
11. no `UPDATE`/`DELETE`/`INSERT` on revisions, no `DELETE` on expenses, no `UPDATE` of
    immutable columns, `groups.open_events`, payers or receipts; `has_function_privilege` is
    false for every trigger function and for `PUBLIC`;
12. sums: wrong payer sum, wrong line sum, lines on a lump, no payer, non-attending or
    dependent payer fail at commit, also with `SET CONSTRAINTS ALL IMMEDIATE`; a child write
    without a parent write in the transaction fails; a non-editor cannot change a child;
13. every write leaves exactly one revision with the right actor and final snapshot;
14. concurrency, repeated, through the API and in two raw sessions: payer insert against leave,
    attendance removal, cancel and finalize; two creates with one id; two updates of one
    version; sixth receipt in parallel. No result breaks the invariant and none is a 500;
15. every guard: attendance delete and `person_id` update; leave, removal, account deletion,
    `users.deleted_at` set directly; cancel; `events_release_left_people()`; the organizer
    cases of "Why a live-expense event always keeps an organizer"; all pass again after the
    expense is deleted;
16. `0007`: open-events column grant and count; forged organizer on INSERT and transfer; the
    release function still hands over; each finalize precondition; `finalized -> settled`
    refused; the equivalence and call-count checks of (d);
17. receipts: metadata and GPS gone, size and format limits, key `CHECK`, line detach on edit,
    object queued on removal and expense delete, sweeper never returns a key in use, URL
    lifetime at most 300 s.

Amended 2026-11-27:

- Test 4: in a draft only a create can answer 409 `not_editable`. A draft holds no expense, so
  an update or delete there names none and answers 404.
- Tests 5 and 6, with payers as editors: an effective bearer who does not attend still cannot
  be a payer (400 `invalid_payer`), so cannot become an editor of another's expense that way
  (403). The viewer of test 6 is not a payer of the expense.
- Added: a payer edits and deletes; removes themself and gets 403 on the next write; a viewer
  cannot insert or delete payer rows, with or without first attempting to write the expense;
  the creator of one expense cannot use that write for rows of another; a payer removed while
  their own statement waits writes nothing. Through the API and, as the app role, in SQL.
- A repeated delete of a deleted expense by a viewer who is no editor answers 403.

Amended 2026-11-28 (as built in `0009`):

- **Two more trigger functions**, both invoker, never granted. `expense_receipts_stamp()`
  (`BEFORE INSERT`) sets `created_at` from the database clock and ignores the caller's value;
  the list above had no place for that, because `expense_children_guard` is not replaced.
  `expense_receipts_queue_object()` is item 5 of "Database enforcement".
- **The outbox gets no new privilege.** The queue trigger needs only the `INSERT` grant and
  policy that `0003` gave the app role: `ON CONFLICT DO NOTHING` without a conflict target
  needs no `SELECT` privilege or policy.
- **`object_delete_pending` filters twice.** Its `DELETE` and its `SELECT` take separate
  snapshots, so an entry for a live key committed between them would have been returned. The
  `SELECT` now leaves out referenced keys too. The columns that point to a stored object are
  `users.avatar_key` and `expense_receipts.object_key`; a migration that adds one must add it
  to this function.
- **The receipt rules of `expense_commit`** compare the ids of the receipt rows with those in
  the revision of `version - 1` (without one, every row counts as new). A deleted expense with
  a receipt left, or a version whose changes do not fit its action, is refused as
  `opendong_expense_receipt_action` (no API error); a sixth receipt as
  `opendong_expense_limit`. With `SET CONSTRAINTS ALL IMMEDIATE` set first, a receipt version
  is refused as soon as the expense row is written: stricter, and the server does not do it.
- **Stored size.** An image at 2048 px with much noise can exceed 5 MiB at quality 85. The
  server then encodes it at 70, 50 or 30, and answers 400 `unsupported_image` if even that
  is too large.
- **Removing a receipt** checks in this order: expense (404), editor (403), the receipt on
  this expense (404), status (409). So a repeated removal answers 404 also after the event
  was closed.
- **Uploading** names no `version`: the second transaction takes the current one.

Amended 2026-11-28 (security review of `0009`):

- **A key is not a secret, so each key column is constrained.** The app role may write
  `users.avatar_key` of its own row. With injected SQL a user could point it at a receipt key
  or at another user's avatar key, read from a presigned URL: the server would sign that
  object and, when the avatar was replaced or removed or the account deleted, delete it at
  once without asking the database whether it is in use. `0009` therefore adds
  `CHECK (avatar_key IS NULL OR avatar_key ~ '^avatars/<uuid>[.]jpg$')` and makes the index
  `users_avatar_key` unique. Receipts have had both since the table exists
  (`receipts/<uuid>.jpg`, `UNIQUE (object_key)`). A violation has no API error (500).
  Postgres leaves `Failing row contains` and `Key (...) already exists` out of the error when
  row-level security applies to the writing role, so neither the row nor the key reaches a
  log; this rests on `users` and `expense_receipts` keeping row-level security (tested). A
  role that bypasses it, a superuser, does get them.
- **A second line in the service.** A value read from a key column is deleted, or queued by
  the service, only with the prefix of its kind (`avatars/`, `receipts/`); anything else is
  kept and logged as a problem without the value.
- **An unknown end of an upload keeps the object.** If the connection drops during `COMMIT`,
  queueing the key usually fails too. Only a caller that knows no row can point to the key
  then deletes the object at once; otherwise it stays as an orphan.
- **The downgrade refuses to lose receipts.** While `expense_receipts` has a row, it fails
  before changing anything. Dropping the table would lose the images, and after a new upgrade
  `expense_commit` would refuse every change of an expense whose latest revision lists them.
  With an empty table no live expense is in that state, so there is no second check: every
  change of a receipt row runs `expense_commit`, which writes the latest revision from the
  rows there are. Only the owner or a superuser going around the triggers (`TRUNCATE`,
  disabled triggers) could produce it. An empty table needs no queueing.

## E5 hooks

- At finalize E5 reads, in the finalize transaction with the event row locked, the live
  expenses (`deleted_at IS NULL`): each `expense_payers` row credits the payer's `Member`
  account with its amount, and the expense totals debit `Event:e`. The database guarantees
  that the two sums are equal and that each payer was an attending active member.
- Shares come from the attendance snapshot and guest modes (ADR-0005); the payer need not be a
  bearer.
- Finalized expenses are immutable and never deleted; corrections are ledger entries. A late
  receipt is such a correction, designed in E5.
- The payer guards cover only `draft` and `scheduled`. After finalize, the E5 balance guard
  decides whether someone may leave.
- E5 replaces `events_guard()` to allow `finalized -> settled` through its own definer path.
- Group-wide sums can pass 2^53 only beyond about 9,000 expenses of the maximum amount.

## Consequences

- The money invariants hold for any writer using the app role, at the price of several triggers
  and one revision write per change. A data repair by the owner must respect or disable them.
- **Any viewer can name any attending member as payer**, and that member then cannot leave,
  be removed or delete the account until the expense is edited or deleted (by its creator, the
  organizer or a seeing admin) or the event is finalized; the event cannot be cancelled
  meanwhile. The history shows who did it. Accepted for v1; to be revisited (see the threat
  model). Amended 2026-11-27: the named person is an editor too, so can lift the block
  themself, as long as they can see the event, which an attending payer can.
- A removing admin who cannot see the event learns from `member_is_payer` that the member paid
  something in some open event.
- Cancelling an event with expenses means deleting them first; the audit stays.
- Receipt upload is not idempotent: a retried request may add a second copy, bounded by 5.
- A crash between `put` and commit can leave an unreferenced object (as for avatars).
- Receipts, titles and line names stay after the uploader or author deletes the account: they
  are the group's record. The account's name disappears, since history stores ids only.
- A presigned URL keeps working for up to 5 minutes after access is lost.
- The database now judges "today" for finalize with its own clock; server tests with an
  injected clock must use dates the real clock has reached. Existing tests that set `settled`
  by SQL must disable the trigger as the superuser. Migration tests and the test reset list
  need the new objects.

## Alternatives considered

- **Visibility rule 4, so a non-attending payer sees the event:** a fourth rule widens who can
  read guests, places and amounts, and lets anyone grant access by naming a payer. Rejected:
  payers must attend.
- **Rules only in the service:** the definer release function and any SQL below the service
  would bypass them.
- **Invoker guard triggers:** under RLS they could find nothing and pass.
- **Sum checks only on the expense row:** `SET CONSTRAINTS ... IMMEDIATE` would let later child
  changes go unchecked.
- **Audit rows written by the service:** it could forge the actor or skip a row.
- **Globally unique expense ids:** a unique violation would reveal an id used in an event the
  caller cannot see.
- **`PATCH` of single payers or lines:** partial updates make the sum rules order-dependent; a
  whole-expense `PUT` with a version is simple and safe.
- **Client-sent total for itemised expenses:** two sources for one number.
- **Hard delete; reopen of a finalized event:** both rewrite what members saw.
- **Per-line participants:** not needed for a first version; E5 can add them.
- **Event total in the event responses:** needs a sum per listed event; the expense list
  carries it.
