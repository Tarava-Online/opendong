# 0007. Ledger, fund, dong engine and settlement

- Status: Accepted (product rules approved 2026-11-28; revised after an independent design
  review the same day)
- Date: 2026-11-28
- Amends: ADR-0005 (reopen, guest accounts, `settled`), ADR-0006 (finalize is no longer final)

## Context

Epic E5 turns the expenses of ADR-0006 into debts: each person's share of an event (the
"dong"), one running balance per member and group, an optional shared fund held by one member
(the custodian), debts between two members outside events, payments, and a list of suggested
transfers that settles everything.

Two shipped rules limit the design. A member who may not see an event (ADR-0005) learns nothing
about it, admins included. And the service is not the only writer: a service bug or an injected
statement runs as `opendong_app`, so money rules live in the database (ADR-0006).

A group-wide balance mixes money of events and of people that a given member may not know
about. Netting must therefore see everything while each caller sees only their own part.

## Decision

### Words and signs

- **Balance** of a member is what the group owes them: positive means they receive, negative
  means they owe. It excludes their deposit.
- **Deposit** of a member is their unused money in the fund (never negative).
- **Cash** is the money the custodian holds (never negative).
- In the database every journal line has a signed `amount`: debit positive, credit negative.
  So `balance(u) = -sum(member lines of u)`, `deposit(u) = -sum(deposit lines of u)` and
  `cash = sum(fund lines)`.
- Every entry sums to zero, so for a group always `cash = sum(deposit) + sum(balance)`.
- **Free cash** is `cash - sum(deposit)`, equal to `sum(balance)`: what the fund still owes to
  creditors. It is never negative.

### Dong engine

A pure function in `server/app/ledger/engine.py`: no database, clock or float. Its behaviour is
fixed by shared vectors in `contract/test-vectors/dong.json`.

Input: attendances `(person_id, weight, bearer_person_id)` with effective values (ADR-0005),
guests `(guest_id, weight, mode, sponsor_person_id)`, and the summed payments per payer
`(person_id, amount)` over the live expenses. At least one attendance; otherwise it is an error.

1. `C` is the sum of the payments.
2. **Split** (used twice): to split an integer `T >= 0` over participants with weights `w`,
   `W = sum(w)`, each gets `floor(T * w / W)`; the `T - sum(floors)` units that remain go one
   each to the largest `(T * w) mod W`, ties by id ascending (the lowercase canonical UUID
   string).
3. Split `C` over all attendances and all guests.
4. The sum of the shares of `shared` guests is split again, once, over the attendances only.
   `self` and `sponsor` guests take no part of it.
5. A bearer's **charge** is the final shares of the attendances they bear plus the shares of
   the guests they sponsor.
6. A person's event **net** is `paid - charged`, over all payers and bearers.
7. **Guest dues.** The share of a `self` guest stays inside the event. Guests are taken by id
   ascending; each guest's share is assigned to the creditor (positive net) with the largest
   remaining net, ties by id, `min(guest remainder, creditor remainder)` at a time. The
   positive nets always cover the guest shares. `guest_held(c)` is the total assigned to `c`.

The group ledger receives, per person, `paid`, `charged` and `guest_held`. Their effect on the
balance is `paid - charged - guest_held`, and these effects sum to zero over the event.

Largest inputs: `C <= 3 * 10^14` and `w <= 1000`, so `C * w` fits a signed 64-bit integer.

There is no second implementation in the app. The app reads the numbers from
`GET .../events/{event_id}/dong`, which computes them for a `scheduled` event from the live
values (a preview) and for a `finalized` one from the snapshot.

### Guest dues are not ledger accounts

A `self` guest has no account and nobody could confirm their payments in the group. Putting
them into netting could also tell a creditor of another event the guest's name. So a guest due
is a row of `event_guest_dues(id, group_id, event_id, guest_id, creditor_person_id, amount,
received_at)`. Everyone who sees the event sees the dues. Only the creditor marks one as
received, or removes the mark. A due is paid in full or not at all in v1. It changes no
balance and never blocks leaving. This replaces the "event-scoped account" of ADR-0005.

### Journal

- `ledger_entries(id, group_id, kind, event_id, transfer_id, debt_id, reverses_entry_id,
  actor_person_id, change_txid, created_at)`; `kind` in `event`, `event_reversal`, `cover`,
  `cover_reversal`, `deposit`, `refund`, `payout`, `payment`, `debt`. `created_at` and
  `change_txid` (`pg_current_xact_id()`) come from the database; "by this transaction" means
  the id matches and `created_at = now()`, as for expenses (ADR-0006). `reverses_entry_id` is unique: an entry is reversed at most once.
- `ledger_lines(id, entry_id, group_id, account, person_id, component, amount)`; `account` in
  `member`, `deposit`, `fund`, `event`. `member` and `deposit` lines have a `person_id`, the
  others do not. `component` is `paid`, `charged` or `guest_held` on lines of an event entry
  and NULL otherwise. `amount <> 0`: a zero share or amount writes no line.
- **Balanced:** a deferred constraint trigger requires at least two lines per entry and a sum
  of zero.
- **Append-only:** triggers refuse `UPDATE` and `DELETE` on both tables for every role, and
  lines may only be added by the transaction that created the entry. A correction is a new
  entry.
- An event entry has, per payer, a `member` credit (`paid`); per bearer a `member` debit
  (`charged`); per creditor with guest dues a `member` debit (`guest_held`); and for each of
  these the opposite `event` line, so the `event` account is zero.

### One write door

`opendong_app` gets **no** `INSERT`, `UPDATE` or `DELETE` on any table of this ADR. Every
write is a `SECURITY DEFINER` function that:

1. reads the caller only from `app_current_user_id()` and `app_current_group_id()` (both
   empty-safe through `NULLIF`) and requires an active member (`app_current_person_id()`);
2. locks the group row `FOR NO KEY UPDATE` first, and the event row after it where there is
   one (the order of ADR-0006), so all ledger writes of a group are serial;
3. reads balances and states **in later statements**, after the lock, so it judges committed
   data;
4. raises `check_violation` with a constant message and an `opendong_` constraint name, which
   the single handler of ADR-0006 maps to an API error;
5. has `SET search_path = pg_catalog, public, pg_temp` and `REVOKE ALL ... FROM PUBLIC`.

Internal writers (the event posting without caller checks, used by the backfill; the cover
step) are never granted to the application.

### Finalize and posting

The service keeps the steps of ADR-0005 (checks, snapshot, status), computes the engine result
and calls `ledger_post_event(event_id, charges, guest_dues)` in the same transaction. The
function does not trust its arguments with anything it can derive:

- the event is `finalized` and has no entry that is not reversed; the caller is its organizer
  or an admin, and `app_can_see_event()` is true;
- the `paid` lines come from `expense_payers` of the live expenses, never from the caller;
- each charged person is a snapshot bearer of an attendance or the sponsor of a `sponsor`
  guest of this event, appears once, with a charge of at least 0;
- each guest due names a `self` guest of this event and a payer, with a positive amount; the
  dues of a creditor do not exceed `max(0, paid - charged)`;
- charges plus guest dues equal the total of the live expenses.

The database does not recompute the weighted split. So a compromised service could distribute
a total wrongly **among the people already in the event**, but could not invent a payer, a
total or an outsider. A deferred check on `events` requires that a `finalized` event with live
expenses has such an entry at commit. An event with no live expense posts nothing.

Finalize needs no acceptance from the people charged (owner decision). They see the result,
and a mistake is fixed by reopening.

**Events finalized before `0010`** (self-hosted instances on 0.3.0) are posted by the
migration with a copy of the version 1 engine that lives in the migration (later engine
changes never alter a replay; a test runs the shared vectors against the copy) and the same
internal writer, without fund cover. A payer or
bearer who has left since then keeps that balance. An upgrade test starts from a database with
a finalized event that has expenses.

### Fund

**Custodian.** `groups.custodian_person_id` (ADR-0004). While cash is not zero or a fund
transfer is pending, the application cannot change it directly (409 `custodian_has_cash` or
`pending_fund_transfers`). The guard is a deferred `SECURITY DEFINER` constraint trigger (an
invoker trigger would see only the caller's own journal lines and so no cash). At commit it
allows a change only when cash is zero and nothing is pending, or inside the offer-accept
function (the statement runs as the owner), or when the old custodian's `users.deleted_at` is
set. With cash and nothing pending, an admin creates an **offer** (`fund_custodian_offers`,
one per group), and only the offered member accepts it, which moves the role. Accepting
checks again, after the group lock, that no fund transfer is pending (409
`pending_fund_transfers`). The old custodian keeps the right to read the fund
transfers recorded under their name. A custodian with cash cannot leave or be removed. Without
a custodian no deposit, refund or payout can be recorded (409 `no_custodian`).

**Fund first.** A member's deposit pays their debt from events automatically:

```
personal(u) = the effect of accepted personal debts on balance(u)
paid_net(u) = confirmed payments sent by u minus confirmed payments received by u
open_pd(u)  = min(0, personal(u) + max(0, paid_net(u)))      -- personal debt not yet paid
due(u)      = max(0, -(balance(u) - open_pd(u)))
cover(u)    = min(deposit(u) - pending refunds of u, due(u))
```

Example: u owes 100 personally and 50 from an event and pays 100 directly. The payment goes
against the personal debt first, so 50 of event debt remains and can be covered.

A positive `cover(u)` posts a `cover` entry: debit `deposit` of u, credit `member` of u. It
runs (a) at finalize, for every person in the event entry, and the entry records the event;
(b) when a deposit of u is confirmed, and (c) when a pending refund of u is rejected or
cancelled; (b) and (c) record no event. `due` is never larger than the net debt and never
includes an unpaid personal debt. A direct payment counts against personal debts first,
because it is not allocated.

The result is free cash: the fund now owes it to creditors, and the settlement plan lists
"fund to creditor" transfers first.

### Transfers

One table, `ledger_transfers(id, group_id, kind, from_person_id, to_person_id,
custodian_person_id, amount, note, status, created_by_person_id, create_hash, created_at,
decided_at)`. The primary key is `(group_id, id)`.

| kind | money moves | confirmer | entry when confirmed (debit / credit) |
| --- | --- | --- | --- |
| `payment` | member to member | the receiver | `member` receiver / `member` sender |
| `deposit` | member to fund | the custodian | `fund` / `deposit` of the member |
| `refund` | fund to member, from their deposit | the member | `deposit` of the member / `fund` |
| `payout` | fund to member, from their balance | the member | `member` receiver / `fund` |

Note the signs: a payment of `X` from a to b raises `balance(a)` by `X` and lowers
`balance(b)` by `X`, so the receiver's line is the debit.

- The creator is one of the two sides. A fund side is the current custodian. A `refund` and a
  `payout` are created by the custodian only. If the creator is the confirmer, the transfer is
  confirmed at once; otherwise it is `pending`.
- The confirmer of a `deposit` is the recorded `custodian_person_id`, and only while that
  person still holds the role.
- `pending` goes to `confirmed` or `rejected` (by the confirmer) or `cancelled` (by the
  creator). The three are final. There is no reversal: a wrong confirmation is corrected by a
  debt that the receiver enters as debtor, a wrong deposit by a refund, a wrong refund by a
  new deposit.
- Both sides of a `payment` are members with an account, and different people; the creator is
  always active. Any amount in range is allowed (see the plan for how pending ones count).
- **A side that is no longer active** (it left, or deleted the account) can confirm nothing.
  So (owner decision 2026-11-28) a transfer recorded by the active side with such a person is
  `confirmed` at once: the receiver records "I received", the payer records "I paid", and the
  custodian records a refund of that person's deposit or a payout of their credit (the only
  way to move money to them). `created_by_person_id` shows who stated it. The usual amount
  limits of fund kinds apply. Nothing is written off. A side can only become inactive with
  pending items through account deletion, which cancels them (below).
- **Reservations.** A pending refund reserves part of the deposit (cover cannot use it); a
  new refund needs `amount <= deposit - pending refunds`. A pending payout reserves free
  cash and the receiver's credit; a new payout needs `amount <= balance(receiver) - pending
  payouts to the receiver` and `amount <= free cash - pending payouts`. At confirmation only the invariants are checked again (`deposit >= 0`, `free cash
  >= 0`, `cash >= 0`; 409 `fund_insufficient`), because the money has already changed hands.
- If the custodian is also the member of a fund transfer, they are creator and confirmer.

### Personal debts

`ledger_debts(id, group_id, debtor_person_id, creditor_person_id, amount, note, status,
created_by_person_id, create_hash, created_at, decided_at)`, primary key `(group_id, id)`.
Both people are active when it is created. Entered by the debtor it is `accepted` at once. Entered by the creditor it is `pending` until
the debtor accepts or rejects it; the creditor may cancel it while pending. An accepted debt
posts `member` debtor / `member` creditor. It is never edited or deleted; the opposite debt,
entered by the former creditor as debtor, undoes it. Only the two people can read it.

### Reopen

The organizer, or an admin who can see the event, may return a `finalized` event to
`scheduled` (`ledger_reopen_event`). In one transaction it writes reversals of the event entry
and of the `cover` entries made at that finalize, deletes the guest dues, clears
`finalized_at` and the attendance snapshot, and sets the status. Expenses become editable
again, and a later finalize posts anew. Order inside the function: checks on people and
guest dues; reversal entries; status to `scheduled`; then the snapshot is cleared (the child
guard refuses attendee updates while finalized); then the cover step runs for every person in
the reversed entries; the fund condition is checked **last**. So if a payout already used the
covered money, the members who now owe it can first pay it back as a deposit; the cover step
of the reopen takes it and the reopen goes through. It is refused when:

| condition | error |
| --- | --- |
| the organizer, an attendee, a bearer override, a sponsor, or anyone with a line in a reversed entry is no longer an active member or person of the group, or their account is deleted | 409 `member_left` |
| a guest due is marked received (the creditor removes the mark first) | 409 `guest_due_received` |
| after the reversal, free cash minus pending payouts would be negative, or cash would not cover the restored deposits | 409 `fund_insufficient` |
| the group already has 500 draft or scheduled events | 409 `limit_reached` |

Covers made by later deposits stay. If they paid a debt that the reversal removes, that member
becomes a creditor and the fund pays them back.

`events_guard()` allows `finalized -> scheduled` only when the statement runs as the owner
and an `event_reversal` entry for that event was written by this transaction. The application
role cannot do it with a plain `UPDATE`, which a test proves. `finalized -> settled` stays
removed, and `settled` is not used in v1 (owner decision): "paid" is something the app shows
from balances, not a stored state.

`0010` also closes two gaps left by `0007`: on `INSERT` the database refuses lifecycle
timestamps of the caller, and `cancelled_at` comes from the database clock.

### Settlement plan

A pure function with vectors in `contract/test-vectors/settlement.json`. Input: the balance of
each member and the free cash `F` (what the fund pays out), with `sum(balances) = F`.

Before the call, pending items are applied so that nobody is told to pay twice, but a pending
item can only **shrink** what is open and never creates new debt or credit. Oldest first
(`created_at`, id):

- a pending `payment` counts as `min(amount, remaining debt of the sender, remaining credit
  of the receiver)`, never below 0. So an unconfirmed claim cannot make its sender a creditor,
  redirect other people's payments or reveal cards;
- a pending `payout` counts as `min(amount, remaining credit of the receiver, remaining F)`;
- a pending `deposit` counts as the cover it would cause: `min(amount, remaining due,
  remaining debt of the member)` raises the member's balance and `F` (an older pending payment
  may already have cleared the debt). The plan may then list a fund payment that the custodian can
  record only after confirming the deposit.

The same adjusted balances are used by `app_settlement_inputs()` and the payee check. People
with a non-zero balance are included whether or not they are still active. In step 1 the fund
pays active creditors first, then inactive ones. Output: transfers `(from, to, amount)`.

1. The fund pays creditors, active ones first, then largest first (ties by id), until `F` is
   used.
2. **Exact pairs:** debtors by debt descending (ties by id); each is matched with the
   lowest-id creditor of exactly that amount, if there is one.
3. **Greedy:** the largest debtor pays the largest creditor (ties by id) the smaller of the
   two amounts, until all are zero.

Each step settles at least one party and the last settles two, so there are at most `n - 1`
transfers for `n` parties with a non-zero amount, the fund included. The fund never receives,
nobody pays someone on the same side, and the same input gives the same output. A suggestion
is not binding: any payment moves the balances and the plan is computed again.

A person who left or deleted their account with an open balance stays in the netting (a
deleted account is shown as "deleted member"). The active side settles with them by the rule
for inactive sides above.

Amended 2026-12-16 (DONG-134): **households in the answer.** Shares go to the bearer, but a
payer's amount and a personal debt stay with the named person, so two people of one household
can be on opposite sides and the plan can pair them. `settlementMine` marks such a transfer
`household` (both sides are active members with the same live bearer). The app shows it last
and says that no money may need to move. It is recorded as an ordinary payment with the
ordinary confirmation; nothing is posted by itself.

- **The mark is never an input of the plan.** A member names their bearer alone, without the
  other's consent (ADR-0004, R1). A first version set households off before everyone else; its
  security review showed that a debtor could name any creditor as bearer, be paired with them,
  and read their exact balance and card. Pairing by household needs a consent step first.
  Amended 2026-12-16 (DONG-135, [ADR-0017](0017-bearer-consent.md)): a bearer now accepts, but
  that is consent to pay, not to show a balance or a card. The mark stays a label.
- Rejected: one merged balance per household, paid to the bearer. The journal, the pending
  adjustment, the payee check and the open-state guard are all per person, so a payment to a
  bearer who is in debt would leave both people open and neither could leave the group.
  Merging in the journal would show a personal debt to the bearer.

### Who sees what

| data | the member | custodian | admin | other members |
| --- | --- | --- | --- | --- |
| own balance, deposit, journal lines | yes | own | own | no |
| plan transfers they pay or receive | yes | own, and all fund payouts | own | no |
| cash, free cash, each member's deposit, pending fund transfers | no | yes | no | no |
| balances of other members, the whole plan | no | no | no | no |
| a payment (transfer) | its two sides | its two sides; fund transfers as custodian | no extra | no |
| a personal debt | its two sides | no extra | no extra | no |
| dong table and guest dues of an event | whoever sees the event (ADR-0005) | no extra | no extra | no |
| who the custodian is | all active members | | | |

**Enforcement.** Row-level security is the narrow rule "own rows": `ledger_lines` where
`person_id = app_current_person_id()`; `ledger_entries` where such a line exists (the lines
policy never reads entries, so there is no recursion); `ledger_transfers` where the caller is
`from`, `to` or `custodian_person_id`, or is the current custodian and the kind is a fund
kind; `ledger_debts` where the caller is debtor or creditor; `event_guest_dues` where
`app_can_see_event(event_id)`. Every policy also has `group_id = app_current_group_id()` and
the membership test. All tables have `FORCE ROW LEVEL SECURITY` and the owner policy.

Everything that crosses people goes through definer functions with a fixed column list:

| function | returns | limit enforced inside |
| --- | --- | --- |
| `app_settlement_inputs()` | per person: balance with pending transfers applied; free cash | active member of the bound group |
| `app_fund_overview()` | cash, free cash, deposits per person | caller is the current custodian, else nothing |
| `app_payee_account(person_id)` | card and IBAN | see below |
| `app_member_open_state(person_id)` | one boolean: balance, deposit, pending item or custodian cash | the person themself, or an admin |

The fund overview carries totals and deposits only: no movement list and no event id or name. A journal line returned to its owner carries the event's name only when
`app_can_see_event()` is true for them (after a reopen a former bearer may have lost sight).

`app_settlement_inputs()` returns all balances of the group to the application role, because
the plan is computed in the service. The row filter that gives a caller only their own
transfers is therefore **in the service**; this is the one place where privacy does not rest
on the database, and it gets its own tests. Computing the plan in SQL was rejected (below).

### Payment accounts (DONG-37)

A member's card and IBAN are shown (a) to a member whom the **current plan** tells to pay
them, inside that plan transfer (this includes the custodian for a fund-to-member transfer
of the plan), and (b) for the custodian's own account, to every active member of the group,
for deposits. The service applies the plan rule. `app_payee_account()` additionally
requires, in the database, one of: the target is the custodian; the caller's balance is
negative and the target's is positive; or the caller is the current custodian, the target's
balance is positive and free cash minus pending payouts is positive (all with pending items
applied). Both are active members of the bound group. It never returns a deleted account's data.

### Leaving, removal, account deletion

A member has an **open state** when their balance or deposit is not zero, they are a side of a
pending transfer or debt, they are offered the custodian role, or they are the custodian and
cash is not zero. Leaving or removal with an open state is 409 `open_balance` (409
`custodian_has_cash` for the custodian's cash), enforced by a trigger on `group_people`. A
removing admin learns only that something is open. The trigger is a deferred `SECURITY
DEFINER` constraint trigger, so it judges all rows at commit.

Account deletion with an open state in any group is 409 `balance_not_zero` unless
`confirm_balance` is true (the field of 0.1.0; the service decides). Today the service leaves
all groups first and sets `users.deleted_at` afterwards, and clears the custodian before
`left_at`; because both guards are deferred, they see `deleted_at` at commit and let this
path through. Before `left_at` is set (afterwards the person can call nothing), a deletion
calls `ledger_release_deleted_member()`, which cancels the pending transfers (also those the
person holds as custodian), debts and offers of the person; the deferred guard makes sure it
is only effective in a transaction that also deletes the account. A leave or removal needs no
such step, because a pending item is part of the open state and blocks it. Their journal lines stay and
are shown as "deleted member". If they held the fund, the group is left without a custodian
and cash stays in the journal until an admin offers the role and it is accepted (until then
no fund transfer can be recorded). The payer
rules of ADR-0006 are unchanged and still come first.

### Limits and errors

Amounts are 1..1,000,000,000,000 toman. Notes are optional, 1..120 characters, cleaned like
display names. A user creates at most 100 transfers and debts per hour (429, replays count)
and has at most 50 pending items created by them in a group (409 `limit_reached`). Creates are
idempotent by a client UUID as for expenses (200 on an exact replay by the same creator, else
409 `id_conflict`).

| status | code | meaning |
| --- | --- | --- |
| 400 | `invalid_party` | wrong sides for the kind, same person, not an eligible member, or the caller is not a side |
| 403 | `not_confirmer`, `not_creator`, `not_creditor`, `not_debtor` | the action belongs to someone else |
| 403 | `not_custodian` | refund or payout by someone other than the custodian |
| 403 | `not_offered` | accepting an offer made to someone else |
| 409 | `invalid_transition` | an offer while the fund holds no cash |
| 403 | `not_admin` | reopen or custodian offer without the right |
| 404 | `not_found` | unknown or not visible |
| 409 | `not_pending` | the transfer, debt or offer is already decided |
| 409 | `id_conflict` | a used id and not an exact replay |
| 409 | `no_custodian`, `custodian_has_cash`, `pending_fund_transfers`, `fund_insufficient` | fund rules |
| 409 | `member_left`, `guest_due_received`, `not_finalized` | reopen |
| 409 | `open_balance`, `balance_not_zero` | leave, removal, account deletion |
| 409 | `limit_reached` | a count limit |

### Export

`GET /v1/me/export` gains `ledger_lines`, `transfers` and `debts`: the caller's own side
(group, kind, amount, direction, status, times, and the note when the caller wrote it), for
all their memberships, without any other person's id or name.

### Statements

Amended 2026-12-02 (owner decision, DONG-74). Two PDF downloads, drawn by the server
(`app/ledger/statement.py`, reportlab with the Vazirmatn font and Arabic shaping, because the
Dart `pdf` package could not be checked for Persian here). They read through the same services
and policies as the lists, so no new privacy path exists:

- `GET /v1/groups/{g}/ledger/me/statement?lang=fa|en`: the caller's own balance and deposit,
  journal lines, transfers and personal debts, with the names of the people on them.
- `GET /v1/groups/{g}/fund/statement?lang=fa|en`: the current custodian only (403
  `not_custodian`, admins included). A summary sheet (cash, free cash, every person's deposit)
  and one sheet per person with the deposits, refunds and payouts recorded under the custodian's
  name. It has **no** balance, personal debt or payment between other members: the custodian
  may not see those (table above). The owner asked for a custodian statement with everything;
  this narrower form was chosen and approved the same day, and the full form stays rejected
  unless the privacy text of the site changes first.

Both refuse past 3,000 rows in all (409 `limit_reached`, checked before drawing), allow 5 a
hour per user (429, like the data export), draw off the event loop and are sent with
`Cache-Control: no-store`. A member's statement keeps only rows the caller is a side of: a
custodian can read every fund transfer, but those are in the fund statement.

Names come from `group_member_profiles()`, so only active members have one; a person who has
left prints as a former member. Journal lines of a payment, deposit, refund, payout or personal
debt carry its two sides (`parties`), read from that row under its own policy.
Dates are Solar Hijri in `fa`. A preview of an event that is not finalized never enters a
statement or the plan: the settlement tab only points at such events.

### Migrations

| Migration | Content |
| --- | --- |
| `0010_ledger` | journal, guest dues, event posting, reopen, guard changes, lifecycle timestamps, backfill |
| `0011_fund` | transfers (fund kinds), cover, custodian offer and guard, fund overview, fund checks in reopen |
| `0012_debts_payments` | personal debts, `payment` transfers |
| `0013_settlement_access` | settlement inputs, payee account, open-state guards, export functions |
| `0014_people_hardening` | a set `left_at` of `group_people` cannot change again |
| `0015_transfer_receipts` | the optional receipt photo of a transfer |

Every downgrade refuses while the data it would drop exists. They are rolled out together.
The server version and contract become 0.4.0 with the change that serves the last route.

Amended 2026-11-28 (as built in `0010`):

- **An event that posted nothing is reopened too.** It has no entry to reverse, so
  `events_guard()` allows `finalized -> scheduled` to the owner when no event entry stands
  **and** either an `event_reversal` entry of this transaction exists or the event has no live
  expense. The update may change `status`, `finalized_at` (to NULL) and `updated_at` only.
- **Entries without an actor.** `actor_person_id` is NULL for the entries the backfill
  writes: nobody acted. The backfill posts events with status `finalized` only (`settled`
  was never set by a server).
- **Internal functions are invoker functions.** `ledger_write_event` (the posting without
  caller checks), `ledger_reverse_entry` and `ledger_lock_event` (the first steps of the
  write door) run as the owner because their callers do, and the application role has
  neither `EXECUTE` on them nor a write privilege they would need.
- **Names.** The due mark is `ledger_mark_guest_due(event_id, due_id, received)`. The posted
  `component` amounts of the dong view come from `app_event_posted_lines(event_id)`: for
  whoever sees the event (the dong row of "Who sees what"), the person, component and amount
  of each `member` line of the standing event entry, and nothing else. It belongs to the
  table of definer functions under "Enforcement".
- **Also checked.** The balanced trigger requires the `event` lines of an entry to sum to
  zero. A posting is refused when the payer rows and the totals of the live expenses differ,
  and when a pair of guest and creditor appears twice. `charges` lists no payer or other
  person who is not a bearer or sponsor, not even with 0; the server leaves out zeros.
- **A reopen can take the caller's view away** (an admin who saw the event as a former
  bearer). The reopen is committed and the answer is 204 without a body, not the event.
- A bearer whose share is 0 has no journal line; the dong view lists them with zeros.

Amended 2026-11-28 (as built in `0011`):

- **The fund side of a transfer** is NULL in `from_person_id` or `to_person_id`;
  `custodian_person_id` says who held the fund (the shape of `Transfer` in the contract). A
  create names the member only.
- **Offers.** A change of the custodian to another member voids the standing offer, so an old
  offer cannot take the fund from a custodian who was set directly while it was empty. Clearing
  the custodian keeps the offer. The current custodian cannot be offered the role. The row
  does not keep who made the offer.
- **A repeat of a decision** by the person who may make it succeeds and writes nothing, as in
  the contract. A custodian who is no longer an active member counts as no custodian.
- **A decided transfer is final** by a trigger, for every role.
- **Reopen.** The cover it reverses is every standing `cover` entry that records the event.
  The two fund conditions are one comparison: free cash is cash minus all deposits, so free
  cash minus pending payouts of at least 0 also means that cash covers the restored deposits.
  The cover step of a reopen records no event.
- **Custodian guard.** A deferred definer trigger cannot see at commit who ran the statement,
  so the `WHEN` clause of the trigger leaves out statements of the owner; PostgreSQL evaluates
  it at the `UPDATE`. Every other role is judged, the superuser included, and each change of a
  transaction by itself. The one statement of the owner that changes the custodian is in
  `ledger_accept_custodian_offer()`.
- **Release.** `ledger_release_deleted_member()` sets the new column
  `group_people.ledger_released_at` of the caller. A deferred trigger on it requires at commit
  that `users.deleted_at` is the time of this transaction. The application role loses the
  table-wide `INSERT` and `UPDATE` on `group_people` and gets them on every column of before,
  so that only the owner writes the new one. A cancelled refund frees deposit, so the release
  runs the cover step for it too.

### Tests

Property tests: every split sums to its total; every event entry and the whole journal sum to
zero; `cash = sum(deposit) + sum(balance)` and free cash `>= 0` after any sequence of
operations; applying the whole plan zeroes all balances and free cash; at most `n - 1`
transfers. Golden vectors are synthetic for now. Vectors that reproduce the owner's
spreadsheet are required before the epic is done.

Database tests run as `opendong_app`: no direct write on any ledger table; empty session
settings return nothing; a second group, a non-attending member, an admin and the custodian
each see exactly the matrix above; an IDOR test for every route; concurrent confirmations and
a reopen racing a payout.

Amended 2026-11-28 (security review of `0010`): the database also requires read committed for
every status change of an event. With an older snapshot, the commit check of a finalize and
the refusal to cancel an event with live expenses would not see an expense committed
meanwhile. A reopen that removes the caller's own view of the event is saved and answers 204
without a body, as an organizer transfer does (ADR-0005).

Amended 2026-11-28 (security review of `0011`): the custodian guard's deletion exception
covers only clearing the role (new custodian NULL) in the transaction that deletes the old
custodian's account. A new custodian must be an active member. The application role cannot
change `users.deleted_at` once it is set, and updates only the `group_people` columns it uses
(never `id`, `group_id`, `kind`, `user_id` or `joined_at`).

Amended 2026-11-29 (as built in `0013`):

- **Pending items are applied in the database.** `app_settlement_inputs()` and the payee check
  share the internal invoker function `ledger_adjusted_state(group_id)`, the SQL form of
  `apply_pending()`; a differential test compares the two. Pending refunds are left out there.
  The function returns one row, free cash and the non-zero adjusted balances, or none.
- **The custodian's payee condition** reads the same adjusted free cash: pending payouts are
  already taken from it (they are not subtracted again), and the cover of a pending deposit is
  in it, so every fund transfer of the plan carries its payee.
- **Open state.** The custodian recorded on a pending fund transfer is a side of it. The
  internal `ledger_open_state()` serves the guard and `app_member_open_state()`, which returns
  NULL (not false) to anyone but the person or an admin, and for a person who is not an active
  member of the bound group.
- **The guard** judges every role, for members only (a dependent has no ledger). It lets a row
  pass when `users.deleted_at` is the time of this transaction. It locks the group row, so a
  leave must lock the group before the person rows, as every path of the server does; a
  statement that does not can end in a detected deadlock, which also refuses.
- **A custodian with a pending fund transfer and no cash** who leaves or is removed is still
  answered `pending_fund_transfers`: the custodian guard of `0011` judges first.
- **Account deletion.** The server asks per group, under the group lock and before the
  release, and refuses after it has left every group, so that the payer rules answer first.
  The refusal rolls everything back.
- **The plan in the server.** The inputs, the custodian and the caller's confirmed balance and
  deposit are read in one statement. Each payee account is a later call of
  `app_payee_account()`, which judges again, so a change in between can only leave it out.
- **Export.** The definer functions are `my_ledger_line_export()`, `my_transfer_export()` and
  `my_debt_export()`. A ledger line carries group, kind, account, signed amount and time. The
  recorded custodian of a fund transfer who is neither side of it gets the direction
  `held_as_custodian`.

Amended 2026-11-29 (security review of `0013`): the open-state guard lets an account deletion
through only for a member it has released (`ledger_released_at` of this transaction).

Amended 2026-11-29 (owner decision): golden vectors from the owner's spreadsheet are not
needed. The synthetic vectors suffice, and the epic does not wait for them.

Amended 2026-12-02 (follow-up of the `0013` review, DONG-68): `0014_people_hardening` adds a
trigger that refuses every UPDATE changing a `left_at` which is already set (to NULL or to
another value), for every role through DML. The open-state guard judges only the step from active to left,
so clearing the time and setting it again would have been judged against a later state. The
two writers of the service only set `left_at` on an active row. Owner decision: account
deletion keeps counting only the active memberships. A person who has left can call nothing,
so a balance recorded on that row later (for example by a reopen) could never be cleared by
them; the active side settles with a "deleted member" by the rule above. The migration ships
with `0010` to `0013`.

Amended 2026-12-02 (owner decision, DONG-75): **receipts of transfers.** A transfer of any kind
takes one optional photo (`0015_transfer_receipts`, table `transfer_receipts`), with the image
rules, limits and object key rules of ADR-0006.

- **Who sees it:** a side, and nobody else (owner decision 2026-12-02). This is narrower than
  who reads the transfer: the current custodian who is not the recorded one reads a fund
  transfer of an earlier custodian, but is told of no photo (`receipt_id` is null, the photo
  answers 404) and gets no URL. A fund receipt is often a bank slip, and a new custodian needs
  the amounts, not the earlier images. The row-level policy asks `ledger_transfers` and adds
  the condition on the sides.
- **Who adds it:** a side, while the transfer is `pending` or `confirmed`. A side is
  `from_person_id`, `to_person_id` or the recorded `custodian_person_id` (also a former
  custodian). The current custodian who is not the recorded one adds nothing.
- **Who removes it:** its uploader, while the transfer is `pending`. After a decision the photo
  is part of the record and stays, also when the transfer was rejected or cancelled and after
  an account is deleted. A transfer that is `confirmed` at once keeps its photo from the start.
- The application role only reads the table; `ledger_add_transfer_receipt()` and
  `ledger_remove_transfer_receipt()` lock the group and judge again. Keys have their own form,
  `transfer-receipts/<uuid>.jpg`, and `object_delete_pending()` protects them. The downgrade
  refuses while a receipt exists.
- The data export does not contain images, as for expense receipts.

## Consequences

- Balances are always derived from an append-only journal; any number can be explained line
  by line to its owner.
- A member may be told to pay someone they never shared an event with, and learns from it that
  this person is owed at least that much. Over time the changing plan of a member reveals
  something about others' balances. Accepted (owner decision, group-wide netting).
- The custodian sees every deposit and every amount the fund owes. A deposit that drops
  through cover tells them an event was probably finalized with that person in it.
- Fund errors reveal a little: `custodian_has_cash` and `pending_fund_transfers` tell an admin
  that the fund is in use, and a reopen refused with `fund_insufficient` tells the organizer
  that the fund cannot restore the deposits. Only the custodian creates refunds and payouts, so
  other members cannot probe the amounts.
- An admin can offer the custodian role to themself while another member holds cash, and so
  gain the fund view, without the old custodian agreeing. Accepted: the handover of real money
  happens outside the app, and the offer is visible to members.
- Naming a member as payer or bearer still needs no consent; now it also moves balances at
  finalize. Reopen is the remedy.
  Amended 2026-12-16 (DONG-135, [ADR-0017](0017-bearer-consent.md)): a member's live bearer and a
  dependent's guardian now change only when the named person accepts. Finalize itself still asks
  nobody, and a guest's sponsor needs no consent.
- Leaving a group now needs a zero balance, so one member's open item can delay another's
  leaving until it is confirmed, rejected or cancelled.

## Alternatives considered

- **Netting per event:** nothing crosses events, but friends would make many more transfers
  and the fund could not be shared.
- **Every member sees all balances** (common in similar apps): simplest, and it breaks
  ADR-0005 and the privacy of personal debts.
- **Ledger accounts for `self` guests:** would let netting name a guest to people outside the
  event, and nobody could confirm for the guest.
- **Settlement in SQL, returning only the caller's rows:** keeps the filter in the database,
  but puts the algorithm in `plpgsql` where its vectors and property tests are much harder.
- **The application inserts journal rows under RLS:** a policy cannot check that a set of
  rows is balanced and correct; one write door per operation can.
- **Reversal of confirmed transfers:** another state and its abuse cases; the opposite debt
  already corrects a mistake with the right person's consent.
- **No reopen, corrections by personal debts:** one wrong weight would need many manual debts.
- **A Dart copy of the engine:** two implementations of money rules, while the app is online
  only for expenses.
