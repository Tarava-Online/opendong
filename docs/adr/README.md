# Architecture decision records

We use the format described by Michael Nygard: one short file per decision.

| ADR | Title | Status | Date |
| --- | --- | --- | --- |
| [0001](0001-architecture.md) | Architecture and technology baseline | Accepted | 2026-11-24 |
| [0002](0002-auth-without-sms.md) | Authentication without SMS: phone + password, recovery code, rotating tokens | Accepted; recovery superseded by 0003 | 2026-11-24 |
| [0003](0003-email-recovery.md) | Password reset by a code sent to a verified email | Accepted | 2026-11-24 |
| [0004](0004-groups-households-invites.md) | Groups, households, dependents, weights and invites | Accepted | 2026-11-25 |
| [0005](0005-events-attendance-lifecycle.md) | Events, attendance and lifecycle | Accepted; amended by 0006 and 0007 | 2026-11-25 |
| [0006](0006-expenses-receipts.md) | Expenses and receipts | Accepted; amended by 0007 | 2026-11-27 |
| [0007](0007-ledger-fund-settlement.md) | Ledger, fund, dong engine and settlement | Accepted | 2026-11-28 |
| [0008](0008-push-notifications.md) | Push notifications over UnifiedPush | Accepted; amended by 0013 | 2026-12-02 |
| [0009](0009-event-shared-files.md) | Shared files of an event | Accepted | 2026-12-03 |
| [0010](0010-chat-module.md) | Chat as a reusable module | Accepted | 2026-12-04 |
| [0011](0011-paid-modules-bazaar.md) | Paid modules on Cafe Bazaar: purchases and entitlements | Proposed | 2026-12-05 |
| [0012](0012-event-guest.md) | Event guest with an account: one event, no group membership | Proposed | 2026-12-06 |
| [0013](0013-built-in-push-receiver.md) | A built-in receiver for push notifications | Accepted | 2026-12-07 |
| [0015](0015-encryption-of-stored-files.md) | Encryption of stored files and backups | Proposed | 2026-12-14 |
| [0016](0016-games.md) | Party games in a group | Proposed | 2026-12-15 |
| [0017](0017-bearer-consent.md) | Consent before someone pays another person's share | Accepted | 2026-12-16 |
| [0018](0018-single-signin-optional-email.md) | One sign-in page, optional email, and automatic joining of waiting invites | Accepted; amends 0003 and 0004 | 2026-12-19 |

## Adding an ADR

1. Copy `template.md` to `NNNN-short-title.md`, where `NNNN` is the next unused number.
2. Fill it in. Use status `Proposed` until it is agreed in review.
3. Add a row to the table above.
4. Never rewrite an accepted ADR. Write a new one and mark the old one
   `Superseded by NNNN`.
