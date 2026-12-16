# 0005. Events, attendance and lifecycle

- Status: Accepted (approved 2026-11-25)
- Date: 2026-11-25
- Amended 2026-11-26 (DONG-53): visibility rule 3 covers the effective bearer of **any**
  attending person, not only of an attending dependent, because whoever pays must be able to
  see the event (migration `0006_event_bearer_visibility`).
- Amended 2026-11-27 (E4, [ADR-0006](0006-expenses-receipts.md), takes effect with migrations
  `0007` to `0009`, version 0.3.0). The text below describes 0.2.x where it differs:
  - cancel answers 409 `event_has_expenses` while a live expense exists;
  - replacing attendees without a payer of a live expense answers 409 `attendee_is_payer`;
  - leaving, removal and account deletion of such a payer in a draft or scheduled event answer
    409 `member_is_payer`, so a leaver never cancels an event that has live expenses;
  - the database requires the creator as organizer on insert, an attendee as new organizer,
    and checks the finalize preconditions itself;
  - `finalized -> settled` is blocked in the database until E5 adds its own path;
  - expenses are written only while the event is `scheduled`, never after finalize;
  - visibility is unchanged; the policies evaluate it less often, and the `open_events`
    counter is no longer writable by the application.

- Amended 2026-11-28 (DONG-62), the app's map picker; the server, the contract and the event
  fields are unchanged:
  - **My location.** The picker may move the map to the phone's position and draw it as a dot.
    It asks for `ACCESS_COARSE_LOCATION` and `ACCESS_FINE_LOCATION` (an approximate grant is
    enough, never in the background) when it opens without a point, and on the "my location"
    button. It uses Android's `LocationManager` behind a platform channel, not Google Play
    services, so the `foss` flavor stays free of them. One fix, at most 12 s, or one at most
    2 minutes old. The position is never placed as the pin by itself, and is not stored,
    logged or sent to our server.
  - **Place search.** The picker searches a Nominatim geocoder (build setting
    `MAP_SEARCH_URL`; the owner approved the public OpenStreetMap server for the pilot), only
    on submit, at most one request a second and never two at once, through its own HTTP
    client without our token or headers. The search text, the app language and the client's IP
    reach that third party; the user's position and the map area are not sent with it.
    Picking a result places the pin on its coordinates; its name is not copied into
    `location_label`. Our own geocoder is not required (DONG-52, below); the privacy notice
    of a deployment names the service.

- Amended 2026-11-28 (DONG-52), map services:
  - The tile and search servers are build settings (`MAP_TILE_URL`, `MAP_SEARCH_URL`); the
    public OpenStreetMap servers are the default, so running an own map server is not
    required.
  - Tiles from `tile.openstreetmap.org`, whose policy requires client caching, are cached in
    the app's private cache directory (server cache headers, 7 days without them, about
    50 MB) and deleted when the session ends. Other tile servers are not cached.

Amended 2026-11-28 by [ADR-0007](0007-ledger-fund-settlement.md): a finalized event can be
reopened; a `self` guest gets a guest due, not a ledger account; `settled` is unused in v1.

Amended 2026-12-03 (DONG-86, migration `0017_event_cover`): an event has an optional cover
image and the list carries a few more fields; see "Cover image and card fields" below.

## Context

Epic E3 adds the event (a gathering or trip) to the group of ADR-0004. An event has a name,
dates, an optional place, the people who attend, and guests who are not in the group. Later
epics hang expenses (E4), the ledger and the dong engine (E5), chat (E8), media (E9) and live
location (E10) on it, so its identity, lifecycle and visibility rules must be fixed now.

Requirement 17 says event data is visible only to attendees. The group is not the right
boundary: a group member who is not coming (and an admin) has no reason to read who attends,
where, or later what was spent. Visibility is therefore narrower than group membership and
needs its own enforcement, in Postgres row-level security and in the service (ADR-0001).

Weights and bearers live on `group_people` (ADR-0004) and can change at any time. A finished
event must not change when someone later changes their weight or bearer, so the event keeps a
snapshot at the moment it is finalized. ADR-0004 already says E3 and E5 copy weight and bearer
into each attendance at that point.

## Decision

### Data model

Three tables, all `FORCE ROW LEVEL SECURITY`, owned by `opendong_owner`. Ids are `uuid`
(`gen_random_uuid()`), like the group tables. Composite foreign keys `(group_id, …)` to
`group_people (group_id, id)` and `events (group_id, id)` mean a reference can never leave its
group (the pattern of migration 0004).

- `events(id, group_id, name, status, start_date, end_date, start_time, location_label,
  latitude, longitude, organizer_person_id, created_at, updated_at, published_at,
  cancelled_at, finalized_at, settled_at)`
  - `name` 1..64 characters; `status` in (`draft`, `scheduled`, `cancelled`, `finalized`,
    `settled`).
  - `start_date date NOT NULL`, `end_date date NULL` with `end_date >= start_date`; both within
    2000-01-01..2100-12-31 and at most 90 days apart. `start_time time NULL` is informational
    only; nothing in the lifecycle reads it (kept simple on purpose).
  - `location_label text NULL` (1..120), `latitude numeric(8,6)`, `longitude numeric(9,6)`
    (WGS84, `CHECK` ranges); a `CHECK` makes the two coordinates both null or both set. A
    label without coordinates and coordinates without a label are both allowed.
  - `organizer_person_id` references an active `kind = member` row of the same group.
  - Timestamps are `timestamptz`; `settled_at` is reserved for E5.
- `event_attendees(id, event_id, group_id, person_id, weight_override_permille,
  bearer_override_person_id, weight_permille_snapshot, bearer_person_id_snapshot, created_at)`
  - `UNIQUE (event_id, person_id)`; `person_id` is any group person, member or dependent.
  - `weight_override_permille` 1..1000 or NULL; `bearer_override_person_id` or NULL. NULL means
    "the live value of `group_people`" until finalize.
  - The two snapshot columns are NULL until finalize and then both set (`CHECK` both null or
    both not null).
- `event_guests(id, event_id, group_id, display_name, weight_permille, mode,
  sponsor_person_id, created_at)`
  - `display_name` is validated like a dependent's name (`clean_display_name`: 1..64 characters
    after trimming, no control characters, no bidirectional controls or BOM; ZWNJ U+200C and
    ZWJ U+200D are allowed); an invalid one is 400 `invalid_display_name`.
  - `weight_permille` 1..1000, `mode` in (`self`, `sponsor`, `shared`), and a `CHECK` that
    `sponsor_person_id IS NOT NULL` exactly when `mode = 'sponsor'`.

Events have no timezone column. v1 has one timezone for every group, `Asia/Tehran` (no DST),
held as a server constant; "today" in this ADR means the date there. A per-group timezone is a
later column on `groups`, not a change to this design.

### Lifecycle

Only five statuses are stored. `upcoming` and `active` are not: the API returns a derived
`phase` computed on every read from the status and today's date, so no cron job is needed and
nothing can be late.

| status | phase |
| --- | --- |
| `draft` | `draft` |
| `scheduled`, today < `start_date` | `upcoming` |
| `scheduled`, `start_date` <= today <= (`end_date` or `start_date`) | `active` |
| `scheduled`, today > (`end_date` or `start_date`) | `past` |
| `cancelled`, `finalized`, `settled` | the same word |

Allowed transitions; every other one is 409 `invalid_transition`:

| from | to | by | notes |
| --- | --- | --- | --- |
| (none) | `draft` | any active member | `POST /events`; the creator is the organizer |
| `draft` | `scheduled` | organizer or admin | publish |
| `draft`, `scheduled` | `cancelled` | organizer or admin | final |
| `scheduled` | `finalized` | organizer or admin | needs `start_date` <= today (409 `event_not_started`), at least one attendee (409 `no_attendees`) and valid effective bearers and sponsors (409 `invalid_bearer`, `invalid_sponsor`); writes the snapshot |
| `finalized` | `settled` | E5 only | reserved, not exposed by the E3 API |
| `draft` | (deleted) | organizer or admin | the only deletion; scheduled events are cancelled, never deleted |

There is no reopening of a finalized or cancelled event in v1. Edits (fields, attendees,
overrides, guests, organizer transfer) are allowed in `draft` and `scheduled` only; in any
other status they answer 409 `not_editable` and the event is read-only. A trigger on the three
tables enforces the same transition table and the read-only rule in the database, so a service
bug cannot rewrite a finalized event. Every write takes the event row `FOR UPDATE`, so a
finalize cannot interleave with an attendee change.

### Permissions

Visibility (next section) comes first: a caller who may not see the event gets 404 on every
route and never reaches the permission check. For a caller who can see it:

| action | organizer | group admin (can see the event) | other attendee or bearer |
| --- | --- | --- | --- |
| create event | any active member | any active member | any active member |
| read event | yes | yes | yes |
| edit fields, attendees, overrides, guests | yes | yes | no, 403 `not_admin` |
| publish, cancel, finalize, delete draft | yes | yes | no, 403 `not_admin` |
| transfer organizer | yes | yes | no, 403 `not_admin` |

An admin manages only events they can see. An admin who does not attend, is not the organizer
and bears no attending person gets 404, the same as for an unknown id. This is deliberate:
admin rights are about the group, not about reading every event's guest list and, later,
spending. A stuck event (organizer gone) is handled by the rules below, not by a super-user
route. A draft is visible to its organizer only (see below), so even an attending member or
admin cannot see or manage someone else's draft.

The organizer must be an active member (an account). They need not attend. Transfer
(`PUT /organizer`) names a member who is among the attendees (400 `invalid_organizer`
otherwise), in draft or scheduled. The old organizer may lose access by it (answer 204 without
body for that reason). When a member leaves or is removed, in the same transaction the
group code calls `events_release_left_people()` (below), which for their draft and scheduled
events hands the organizer role to the longest-standing other attending member with an
account, or, when none exists, deletes the draft or cancels the scheduled event.

### Attendees

- On create, an omitted `attendees` list preselects every active person of the group, all
  households, members and dependents, with no overrides; the organizer removes people. A given
  list, also an empty one, is used as given. `PUT /attendees` replaces the whole set; `PATCH
  /attendees/{person_id}` changes one attendance's overrides. Only active persons can be added.
- A weight override is 1..1000. A bearer override must be an **eligible bearer**: an active
  member of the group who bears their own share (`bearer_person_id = id`, ADR-0004), so there
  are no chains. The bearer may attend or not. Reason: the common case is a parent who stays
  home while the spouse and child come; the child's share is still the stay-at-home parent's
  to pay. Requiring attendance would force the app to add a phantom attendee.
- A bearer override is checked when set and again at finalize, because a bearer can later start
  bearing others or leave the group. A leaving member's overrides are cleared by
  `events_release_left_people()` (the live value applies again); a failure at finalize is 409
  `invalid_bearer` and the organizer fixes it, then retries.
- Amended 2026-12-16 (DONG-135, [ADR-0017](0017-bearer-consent.md)): an override that changes may
  name only the attendee themself, the dependent's guardian, the attendee's live bearer or the
  caller (403 `bearer_not_allowed`, also enforced by a trigger). When a member's bearer changes,
  the overrides of draft and scheduled events that name the previous bearer for that member and
  the dependents they guard are cleared.
- **Effective** weight and bearer are: the snapshot after finalize, else the override, else the
  live `group_people` value. The API returns the effective values and, separately, the
  overrides as set. Group edits never touch a finalized event.
- **Snapshot on finalize:** in the one transaction that sets `status = 'finalized'`, every
  attendance gets `weight_permille_snapshot` and `bearer_person_id_snapshot` set to its
  effective values (a single `UPDATE … FROM group_people`), then the status changes. After
  that every read returns the snapshot and `frozen = true`. In E5 the ledger postings join the
  same transaction.

### Guests

A guest is an event-only participant, not a `group_people` row: no account, no access, no
entry in the people list, and nothing that outlives the event's use. Modes:

- `self`: the guest bears their own share. E5 gives the guest their own ledger account for the
  event; no one else is charged.
- `sponsor`: `sponsor_person_id` is required and must be an eligible bearer who **attends**
  this event. The sponsor pays the guest's share. Removing that attendee while the guest names
  them is 409 `invalid_sponsor`.
- `shared`: the guest's share is spread over the non-guest attendees by weight (E5, spec
  section 5.1). `sponsor_person_id` is forbidden.

A guest carries its own weight (1..1000) and has no snapshot: guests are edited only in draft
or scheduled, and then frozen with the event. At most 50 guests per event. A sponsor who
leaves the group turns their guests to mode `self` through `events_release_left_people()`;
the other choice, leaving a dangling sponsor, would make finalize fail for something the
organizer did not do.

### Visibility and RLS

The rule: an event, its attendees and its guests are visible to the caller only when the
caller is an active member of the group (ADR-0004) **and** at least one of these holds:

1. the caller's person is the event's organizer;
2. the event is not a draft and the caller's person is an attendee (an attendee who is a
   member with an account);
3. the event is not a draft and the event has an attendee, member or dependent, whose
   effective bearer is the caller's person (effective bearer as defined above, so the snapshot
   after finalize).

   Amended 2026-11-26 (DONG-53): rule 3 was limited to attending dependents. A member who
   attends with another member as bearer (override or live) now makes the event visible to
   that bearer, who need not attend. Rules 1 and 2 and the draft rule below are unchanged.

A draft is visible to its organizer only. Without that, preselecting everyone on create would
publish a half-written event to the whole group; attendees see it from `scheduled` on.

Everyone else, group admins included, gets **404 `not_found`, never 403**, on every event route,
identical in body and timing class to a non-existent id. The list returns only events the
caller can see. Guests have no account and see nothing. 422 failures of the request body do
not depend on the event and may come first.

Enforcement has two layers:

1. **Service:** the route checks group membership as for groups (404 for a non-member), then
   loads the event through the group session. A missing row is the 404; the role check (403)
   runs only after the event is found.
2. **Postgres RLS:** on `events`, `event_attendees` and `event_guests` the `opendong_app`
   policies are
   - `events`: `USING (group_id = app_current_group_id() AND app_is_group_member() AND
     app_can_see_event(id))` for SELECT, UPDATE and DELETE; `WITH CHECK (group_id =
     app_current_group_id() AND app_is_group_member())` for INSERT and UPDATE. The check does
     not repeat the visibility test, otherwise an organizer transfer would fail its own
     `WITH CHECK` (the caller no longer sees the new row).
   - `event_attendees` and `event_guests`: the same `USING` with `app_can_see_event(event_id)`;
     INSERT `WITH CHECK` adds `app_can_see_event(event_id)`.
   - `app_current_group_id()` already applies `NULLIF` to the session setting, so an empty
     string matches no row (global checklist item 1). A separate `TO opendong_owner` policy
     `USING (true) WITH CHECK (true)` lets the definer functions see rows despite `FORCE`,
     as in migrations 0002 and 0004.
   - Grants: `SELECT, INSERT, UPDATE, DELETE` on the three tables to `opendong_app` (table
     level, so `INSERT … ON CONFLICT (event_id, person_id) DO UPDATE` can read the conflicting
     row). The policies leave DELETE to drafts only: the `events` DELETE policy adds
     `status = 'draft'`, and the status trigger refuses deleting attendees and guests of an
     event that is no longer a draft or scheduled.

Two `SECURITY DEFINER` functions, both owned by `opendong_owner` (who owns the tables and so
holds table-level `SELECT`), with `SET search_path = pg_catalog, public`, every table
schema-qualified, the caller read only from `app_current_user_id()`, `REVOKE ALL … FROM PUBLIC`
and `GRANT EXECUTE … TO opendong_app`:

- `app_can_see_event(p_event_id uuid) RETURNS boolean`, `STABLE`. It exists because RLS alone
  cannot answer: a policy on `events` that reads `event_attendees` while the policy of
  `event_attendees` reads `events` recurses, and an attendance's effective bearer needs
  `group_people` columns without extra policy gymnastics. It resolves the caller's person (the
  active `kind = member` row of `app_current_user_id()` in the event's group) and evaluates
  rules 1 to 3. It returns false when `app_is_group_member()` is false or the event is outside
  `app_current_group_id()`. Amended 2026-11-26 (DONG-53):
  `0006_event_bearer_visibility` replaces its body for the new rule 3; signature, attributes
  and grants are those of 0005.
- `events_release_left_people() RETURNS void`. Called by the group leave and remove routes in
  the same transaction, after they set `left_at`. It acts only on persons of
  `app_current_group_id()` that already have `left_at` set, so any caller's arguments (there
  are none) cannot touch anyone else: in draft and scheduled events it removes their
  attendances, clears bearer overrides that point at them, turns guests they sponsored to
  `self`, and hands over or ends the events they organized (see Permissions). It must be a
  definer function because the leaving member usually cannot see the events of their
  dependents (they are not attending and not the bearer).

No other new definer function is needed: names of members come from the existing
`group_member_profiles()`, dependents' names from `group_people`, and the finalize snapshot is
a plain `UPDATE` under the caller's own visibility.

IDOR tests the server task must include, as the app role (`SET ROLE opendong_app` or the app
connection; the superuser bypasses RLS and proves nothing): (a) a second user in the same group
who is not attending, once as a plain member and once as an admin, gets 404 on every route
(list excludes the event); (b) a user of a second group gets 404 with the first group's id and
with their own group's id; (c) the effective bearer of an attending person (a dependent, or a
member by override or by the live group value) sees the event and a bearer of nobody attending
does not; (d) a non-organizer attendee or bearer sees a draft as 404, and sees it after
publish; (e) after an organizer transfer the old organizer, if neither attending nor the
effective bearer of an attending person, gets 404; (f) a finalized event does not change when
the group's weights or bearers change, and its snapshot bearers keep seeing it.

Amended 2026-11-26 (DONG-53): (c) to (f) restated for the new rule 3.

### Cover image and card fields (DONG-86)

**Cover.** `PUT` and `DELETE .../events/{event_id}/cover`. The organizer or an admin who sees
the event sets it in every status but `cancelled` (409 `not_editable`), also after finalize,
and removes it in every status; others who see it get 403 `not_admin`, everyone else 404.
A cancelled event keeps its cover until a manager removes it (owner decision 2026-12-04).
The image is checked, re-encoded and stripped of metadata exactly as a receipt of
[ADR-0006](0006-expenses-receipts.md), under the same upload limit.

It lives in `event_covers` (one row per event, forced RLS), not in `events`, whose guard keeps a
finalized event read-only. The policies are the write door; there is no definer function for
it. The key is `event-covers/<random uuid>.jpg` (`CHECK` and `UNIQUE`). A trigger queues the key
of every deleted row in `pending_object_deletes`, and the foreign key to `events` cascades, so
every path that deletes an event (a deleted draft, and a draft that goes with its organizer on
leave, removal or account deletion) queues it. `object_delete_pending` protects live keys.

**Card fields.** The event summary and detail carry `cover_url` (signed, 300 s),
`expense_total`, `weight_total_permille` (attendees and guests), `attendee_preview` (the first
four) and `my_net` (finalized only: paid minus charged of the caller from the posted lines).
They come from `app_event_cards()`, a `SECURITY DEFINER` function for up to 100 events that
judges visibility once per event, like `app_event_counts()`; reading the same tables under the
policies would judge it for every row of a page. It returns nothing for an event the caller
cannot see, and of the ledger only the caller's own result. The downgrade of 0017 refuses while
a cover exists.

## Consequences

- Event data stays inside the people it concerns: a group member who is not coming learns
  nothing about the event, and neither does an admin. The cost is that an admin cannot fix an
  event they cannot see; the answer is that its organizer or any attending member who is an
  admin can, and that leaving members hand their events over.
- One definer function sits in every event policy. It is `STABLE` and uses primary-key and
  `(event_id)` index lookups; if profiles show it, the caller's person id can be cached in a
  session setting by `tenant_session`.
- Two definer functions join the nine of ADR-0004; each new column they return needs a security
  review (global gate, checklist items 1 to 4).
- The derived `phase` costs a date comparison per read and makes the list filter a SQL
  expression on `(now() AT TIME ZONE 'Asia/Tehran')::date`; there is nothing to schedule or
  repair.
- A finalized event cannot be corrected or reopened in v1. A mistake is fixed by a
  correction in the ledger (E5), not by editing the event.
- Whoever pays sees the event: a member who bears another attending member (a spouse with an
  account) sees it without attending, including its attendees, guests and place. Before
  finalize the live values decide, so a change of override or group bearer moves that access;
  after finalize the snapshot keeps it. Amended 2026-11-26 (DONG-53): this closes the open
  question about "bearer of any attending person". Who may name a live bearer is in
  ADR-0004.
- Accepted (2026-11-26, DONG-53): a person named as payer gets no consent prompt, they can
  simply see the event (consent for money is decided with E5), and a cancelled event, which
  has no snapshot, follows the live bearer.
  Amended 2026-12-16 (DONG-135, [ADR-0017](0017-bearer-consent.md)): a person becomes a member's
  live bearer only by accepting a request, and sees nothing new before that. The visibility rule
  itself is unchanged, and so is the line about cancelled events.
- Accepted 2026-11-27 (Behrang, DONG-54): an admin who becomes a member's payer can see and
  therefore manage that member's events, like any admin on events they can see.
- `app_can_see_event` and the group leave and remove routes become coupled: the group server
  code must call `events_release_left_people()` in the same transaction.
- Events accumulate, so the list is paged by an opaque cursor in a `Next-Cursor` response
  header (the body stays an array like the other lists); the other lists are bounded by the
  100-person and 20-invite limits and are not paged.
- Limits: 500 draft or scheduled events per group, 50 guests per event, 100 attendees (the
  group size), 30 event creations per user per hour.

## E4/E5 hooks

- No money field exists in E3: no expense, amount, balance or paid flag, on events, attendees
  or guests.
- E4 attaches expenses to `events (group_id, id)` and uses the same `app_can_see_event`
  predicate (money views for the effective bearer of any attending person, spec section 6 as
  amended 2026-11-26, DONG-53). Expenses may be added to a `scheduled` event and, per E4's own
  design, to a finalized one until E5 closes it; E3 does not decide that.
- E5 finalize posts to the ledger in the same transaction as the snapshot, reading
  `weight_permille_snapshot` and `bearer_person_id_snapshot` and the guests' modes. E5 sets
  `status = 'settled'` and `settled_at`; the E3 API never does. E3 exposes `settled` only so
  the enums are final.
- Once an event is finalized it is never deleted, because ledger entries reference it; a
  draft was never posted, so it can be.
- A `shared` guest has no ledger account; a `self` guest gets an event-scoped one in E5.

## Alternatives considered

- **Store `upcoming` and `active` and move events with a cron job:** a missed or late run
  shows a wrong state, a restore needs a repair step, and a self-hosted server gets a
  scheduler to operate. The phase is a pure function of status, dates and today.
- **Group admins see all events of the group:** simpler support story, but it exposes guest
  lists, places and later amounts of events the admin did not join, which spec requirement 17
  rules out. Admin rights stay about the group.
- **Guests as `group_people` rows:** every guest would pollute the people list, count toward
  the 100-person limit, need leaving and guardian rules, and carry a weight and bearer that
  the group edits. Guests are per event and disposable; a separate table is smaller.
- **Require bearers to attend:** forces a phantom attendee for a parent who pays from home.
- **Make drafts visible to preselected attendees:** an unfinished event would leak to the
  whole group at creation.
- **A per-attendance snapshot taken on every edit:** unneeded; a NULL override means "live"
  until finalize, and only finalize freezes.
- **A `403` for events the caller may not see:** it would confirm that the id exists.
