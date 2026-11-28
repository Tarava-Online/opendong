# Open Dong (دونگینو) — product spec and epic plan

Status: **APPROVED for E0** (2026-11-24). Later epics may refine it.
The UI follows the project's design mockup ("Dongino" design system); any number or formula
shown in the mockup is illustrative only — this spec wins.

> This repository is meant to become public. It must never contain hostnames, IP addresses,
> server paths, API base URLs, keys or provider credentials of any deployment. Deployment
> values reach builds and servers only through untracked env files and CI secrets/variables.

## 1. Problem

Friends run gatherings (دورهمی) and trips together. One person (مادرخرج) pays up front,
others buy forgotten items, families pay for spouses and children, guests join, some people
keep a deposit in a shared fund (صندوق). Today this is done in a spreadsheet: no shared
view, no history, no clear "who pays whom".

Open Dong is an open-source Android app plus a self-hostable server that keeps one ledger
per friend group, computes each person's share (دونگ) per event with weights, and suggests
the fewest transfers to settle up.

## 2. Glossary

| Term | Meaning |
| --- | --- |
| Group | A circle of friends with fixed members, one currency, one ledger, one fund. |
| Member | A user account in a group. |
| Dependent | A person without an account (child, spouse without phone), managed by a member. |
| Household | A member plus the people whose share they bear (spouse, children). |
| Sponsor (bearer) | The member who pays a participant's share. Default: the participant. |
| Weight (ضریب) | Share multiplier, stored as per-mille integer: adult 1000, toddler e.g. 500. |
| Event (برنامه/دورهمی) | Name, date range, optional location, attendees, expenses, chat, gallery. |
| Guest | Event-only participant, not a group member. Paid by self, by a sponsor, or shared. |
| Organizer | Creator of the event; usually the مادرخرج. Can cancel / finalize. |
| Expense | A purchase in an event: one or more payers (attending members), lump sum or line items, receipts (ADR-0006). |
| Fund (صندوق) | Group money held by a custodian; members deposit into it. |
| Ledger | Append-only double-entry journal of the group. Balances are derived, never stored. |
| Personal debt | A debt between two members outside any event, netted in settlement. |
| Settlement plan | Suggested transfers (payer → payee, amount) that zero all balances. |

## 3. Requirements map

| # | Requirement | Epic |
| --- | --- | --- |
| 1 | People, families, sponsors, children, profiles | E1 (profile), E2 |
| 2 | Weights < 1 | E2, E5 |
| 3 | Guests: self / sponsor / shared | E3, E5 |
| 4 | Several payers per event | E4 |
| 5 | Fund + overall ledger | E5 |
| 6 | Dong per event | E5 |
| 7 | Event name/date/location, gallery, music, live location | E3, E9, E10 |
| 8 | Lump or itemised purchases, receipt image | E4 |
| 9 | Attendee selection per event | E3 |
| 10 | Group chat per event (reply, emoji, image) | E8 |
| 11 | Per-member push notification of amounts | E6 |
| 12 | Bank SMS → expense suggestion (opt-out) | E7 |
| 13 | Organizer cancels / finalizes | E3, E5 |
| 14 | Personal debts outside events | E5 |
| 15 | Suggested payments (who pays whom) | E5 |
| 16 | Record payments, partial, several debts at once | E5 |
| 17 | Event data visible only to attendees | E3, E13 |
| 18 | Share dong, photos, files to social apps | E11 |
| 19 | Phone + password login, saved credentials, change password | E1 |
| 20 | Per-user reports | E12 |

## 4. Architecture

- **Monorepo** `opendong`: `app/` (Flutter), `server/` (FastAPI), `contract/openapi.yaml`
  (single source of the API; server conformance test + hand-written dio client),
  `docs/` (ADRs, threat model), `tool/` (scripts that mirror CI locally).
- **App**: Flutter, Android only (minSdk 26), Material 3, RTL first, Persian + English
  strings (ARB). Fonts Vazirmatn + IBM Plex Sans Arabic **bundled** (no font CDN at
  runtime). Material Symbols as a bundled font. State: Riverpod. Local cache: drift on
  SQLCipher (financial data encrypted at rest; key in Android Keystore).
- **Build configuration**: the API base URL and any map-tile key come from
  `--dart-define-from-file=<untracked env file>` locally and from CI secrets/variables in
  release builds. The repo ships only `env.example.json` with placeholder values.
  Note: values compiled into a released APK can be read by anyone who has the APK; never
  compile a secret into the app.
- **Build flavors**: `foss` (no Google services: UnifiedPush, OSM-compatible maps) and
  `play` (adds FCM). Bank-SMS reading only in `foss` until Google Play's SMS policy is cleared.
- **Server**: FastAPI + SQLAlchemy 2 + Alembic, Postgres 16 with **RLS** on every
  event/group table (non-owner app role, `NULLIF` guards on session variables), Redis (rate
  limits, WebSocket fan-out), S3-compatible object store (MinIO or Garage) for media with
  short-lived presigned URLs, WebSocket for chat and live location. All settings from
  environment variables or secret files; no deployment value in the repo.
- **Push**: server-side `Notifier` interface with UnifiedPush (ntfy) and FCM backends;
  payload carries no amounts or names — only "open event X" (content is fetched over the
  authenticated API), so a push provider never sees financial data.
- **Maps**: flutter_map with a configurable tile URL.
- **No SMS**: accounts use phone number + password without verification (ADR-0002); a
  6-digit code sent to a verified email resets the password (ADR-0003, decided 2026-11-24).
- **CI**: GitHub Actions (tests, scanners, debug APK); `tool/ci.sh` runs the same gates
  locally.

## 5. Money and the dong engine (E5 core)

All amounts are **integers** in the group's minor unit (default currency IRT/toman, integer).
No floats anywhere, in the app or the server. Expense amounts, their limits and the payer
sums are fixed in ADR-0006; expenses are written only while the event is scheduled.

### 5.1 Per-event share

1. Attendees `p` with weight `w_p` (per-mille) and bearer `b(p)` (sponsor or self).
2. Guests: mode `self` (own bearer, weight as given), `sponsor` (bearer = chosen member),
   `shared` (guest's share is spread over the non-guest attendees by weight).
3. Event cost `C = Σ expenses`. Share `s_p = C · w_p / W` using the **largest remainder
   method** so `Σ s_p = C` exactly; ties broken by stable participant id.
4. Bearer charge `d_b = Σ s_p for b(p)=b`. Paid `c_b = Σ b's payer amounts` over the
   event's expenses (an expense can have several payers; a payer who bears nobody has `d_b = 0`).
5. Event net `n_b = c_b − d_b` (positive = is owed). This is the "dong per event" view.
   Optional later: per-expense participant subset (e.g. items not everyone consumed).

### 5.2 Ledger (double entry, append-only)

Accounts per group: `Member:u`, `Deposit:u` (u's money in the fund), `Fund` (cash held by
the custodian), `Event:e` (clearing). Every posting is a balanced journal entry; corrections
are reversal entries, never updates or deletes.

- Amount paid by u in an expense (on finalize, one per payer): Dr `Event:e` / Cr `Member:u`.
- Share charged to bearer b: Dr `Member:b` / Cr `Event:e` (event clears to zero).
- **Fund first**: on finalize, b's charge is covered from `Deposit:b` up to its
  balance; the fund then owes that amount to the event's creditors, so the settlement plan
  lists "Fund custodian → creditor" transfers before member-to-member ones.
- Deposit by u to the custodian: Dr `Fund` / Cr `Deposit:u`.
- Personal debt "a owes b X": Dr `Member:a` / Cr `Member:b`. Entered by the debtor it takes
  effect at once; entered by the creditor it is **pending until the debtor accepts**.
- Payment a → b of X: Dr `Member:b` / Cr `Member:a`, pending until **b confirms receipt**.
  Partial payments and one payment covering several debts need no allocation: they move the
  net balance. Per-event "paid / partly paid" status is derived FIFO for display only.

### 5.3 Settlement suggestions

Input: net `Member:*` balances of the group (+ fund cash as a payer). Output: transfers.
Algorithm: (1) fund pays creditors first; (2) exact-amount pairs; (3) greedy largest debtor
→ largest creditor. At most n−1 transfers; property tests check Σ = 0 and no transfer
between two people of the same sign. Users may lock a preferred payee (e.g. "pay the
مادرخرج"); the algorithm re-runs around locks. A person may get several transfers.

## 6. Security and privacy baseline (open source from day one)

Threat model (`docs/threat-model.md`, E0): a malicious group member, a stolen phone, a
curious operator of a self-hosted instance, a contributor PR that adds a backdoor, leaked
secrets or deployment details in a public repo.

Repo and supply chain
- No secret or deployment detail in git: `.env*`, `env.*.json` (except `env.example.json`),
  `key.properties`, `*.jks`, `google-services.json`, tile keys, hostnames and server paths.
  gitleaks pre-commit hook + gitleaks CLI in CI.
- `SECURITY.md` with private vulnerability reporting; `CODEOWNERS`; branch ruleset on
  `main` (PR required, no force push, required status checks).
- Only GitHub-owned actions (`actions/*`), each pinned to a full commit SHA (org policy); workflow `permissions:` set to
  least privilege; no `pull_request_target`; release secrets only in a protected
  environment used by tag-triggered workflows.
- Pinned dependencies with lock files; Dependabot alerts + osv-scanner; Semgrep, Bandit,
  pip-audit on the server; `flutter analyze` and dependency audit on the app.
- Release APKs are signed; SHA-256 sums published; reproducible-build check for F-Droid later.
- Commits use the GitHub noreply address.

Auth (E1)
- Sign-up = phone number (any valid number, **not verified**, no SMS) + password. Login =
  phone + password. The app collects and verifies an email right after sign-up; password
  reset sends a 6-digit code to it (ADR-0002, ADR-0003, decided 2026-11-24).
- Argon2id password hashes; per-phone and per-IP rate limits and
  progressive lockout; generic login errors (sign-up reveals a taken number: accepted).
- Access token 10 min (JWT, EdDSA) + rotating refresh token bound to a device id; reuse of
  an old refresh token revokes the whole family; "log out other devices".
- Saving credentials = Android Autofill / Credential Manager hints on the login form; the app
  never stores the password itself, only the refresh token in Keystore-backed secure
  storage. Optional biometric unlock.

Authorization and privacy (E3, E13)
- Every event resource (expenses, receipts, chat, gallery, music, location) is readable only
  by that event's attendees (+ the effective bearer of any attending person, ADR-0005 as
  amended 2026-11-26);
  enforced by Postgres RLS **and** service checks; IDOR tests with a second user and group.
- Media: MIME sniffing, size limits, EXIF/GPS stripped from photos server-side, presigned
  URLs ≤ 5 min, object keys are random UUIDs.
- Live location: opt-in per event, time-boxed (default 2 h, max 24 h), foreground-service
  notification while sharing, server keeps only the last point with a TTL.
- Bank SMS (E7): parsed **on the device only**; raw SMS never leaves the phone; off by
  default, one switch to disable; only a user-confirmed expense is sent.
- Android: `allowBackup=false`, cleartext traffic disabled, `FLAG_SECURE` on money screens
  (setting; always on for expense and receipt screens, ADR-0006), minimal permissions requested
  at the moment of use. Expenses are online only (no local cache).
- Account deletion and data export (JSON) from the profile; privacy policy in the repo.

## 7. Epics

| Epic | Scope | Depends on |
| --- | --- | --- |
| E0 Foundation & OSS security baseline | repo hygiene, licence, ADRs, threat model, CI, flavors, design tokens, release signing | — |
| E1 Auth & profile | phone+password (no SMS), verified email + reset code, tokens, autofill, change password, profile, delete/export | E0 |
| E2 Groups, households, members | groups, invites, households, dependents, weights | E1 |
| E3 Events & attendance | create/edit, attendees, guests, location, lifecycle (cancel/finalize), visibility | E2 |
| E4 Expenses & receipts | multi-payer, lump/itemised, receipt images, categories | E3 |
| E5 Ledger, fund & dong engine | ledger, fund, per-event dong, personal debts, settlement plan, payments | E3, E4 |
| E6 Push notifications | UnifiedPush + FCM, per-member amount notices, reminders | E1 |
| E7 Bank-SMS expense suggestions | on-device parser, opt-in, upcoming-event match | E4 |
| E8 Event chat | WebSocket chat, reply, reactions, images, unread | E3 |
| E9 Gallery & music | photo/video gallery, music upload, in-app player, save to phone | E3 |
| E10 Live location sharing | opt-in, time-boxed, map | E3 |
| E11 Social sharing | share dong card, photos, files via Android share sheet | E5, E9 |
| E12 Reports | per-user reports | E5 |
| E13 Privacy & security hardening | RLS/IDOR suite, security review, pen test, privacy policy | all |
| E14 Release & self-hosting | release pipeline, store listings (F-Droid, Bazaar, Myket), self-hosting guide | E0… |

MVP = E0–E6 + E13 subset (usable for a real gathering). Then E8, E9, E7, E10, E11, E12.

## 8. Open decisions (recommended answer first)

- D9 Chat encryption: TLS + encryption at rest in v1; end-to-end encryption later.
- D10 Distribution: GitHub Releases + F-Droid (`foss`) + Bazaar/Myket; Google Play later (SMS policy).

Decided: repo and GitHub org `opendong`; product name دونگینو / Dongino; CI on GitHub Actions.
Decided 2026-11-28 (ADR-0007): D4 netting across the whole group ledger, each member sees only
their own part; D5 the receiver confirms a payment, and a creditor-entered personal debt needs
the debtor's acceptance. Where section 5 and ADR-0007 differ, the ADR wins.

Decided 2026-11-24: D1 applicationId `io.github.opendong.dongino` for both flavors (debug builds add the `.debug` suffix); D2 licence AGPL-3.0-or-later for the whole monorepo; D6 flavors `foss` + `play`, push per flavor: UnifiedPush (ntfy) in `foss`, FCM in `play`.
