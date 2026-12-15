# Threat model

Status: Draft v1 (2026-11-24), owner epic E0. Derived from `docs/epic-plan.md` sections 4 and 6.
Updated 2026-11-27 for expenses and receipts (E4, ADR-0006), 2026-11-28 for payers as editors,
for invite codes kept on the creating phone (ADR-0004), and for the map picker's place search
and location permission (ADR-0005, section 3.8), and 2026-12-04 for the chat design
(ADR-0010, section 3.9), and 2026-12-06 for the event guest (ADR-0012, section 3.10).
Updated 2026-12-03 for the shared files of events (ADR-0009).
All mitigations are `planned` until the named epic ships; the status column is updated then.

Method: assets and trust boundaries first, then one STRIDE-style table per actor
(S spoofing, T tampering, R repudiation, I information disclosure, D denial of service,
E elevation of privilege).

## 1. Scope and assets

| Asset | Where it lives | Why it matters |
| --- | --- | --- |
| Money ledger and fund | Postgres (server), drift/SQLCipher cache (phone) | Integrity: wrong numbers mean real debts between friends |
| Balances, dong shares, settlement plans | Derived from the ledger | Reveals who owes whom |
| Expenses, line items and their history | Postgres | Integrity: they become the ledger; reveals who spent what, where |
| Phone numbers | Postgres, phone cache | Identifier and PII; used for login (not verified, ADR-0002) |
| Event media (receipts, photos, video, music) | S3-compatible object store | Private photos; receipts show spending |
| Shared files of an event (photos with place and time of capture, music, documents) | Object store; metadata and a tiny preview in Postgres; one mirror in the backups; copies on phones that saved them | Private content. Music and documents keep all their metadata, which can hold a name or a location. They stay after their uploader deletes the account |
| Chat | Postgres; in transit through Redis channels; encrypted cache on the phone | Private conversation; names of deleted accounts stay on old messages |
| Live location | Redis (last point, TTL) | Physical safety |
| Bank SMS | On the phone only, never sent | Contains account data |
| Credentials and refresh tokens | Argon2id hashes in Postgres; refresh token in Keystore-backed storage | Account takeover |
| Release signing key and CI secrets | Protected CI environment, maintainer machines | Malicious signed updates |

Out of scope: the security of the user's Android OS, what the push networks do beyond what
they can see, and physical attacks on a server host.

## 2. Trust boundaries

| Boundary | Crossing | Control |
| --- | --- | --- |
| B1 Phone and API | Internet, TLS | TLS only, cleartext disabled, short-lived tokens (E1) |
| B2 API and Postgres/Redis/object store | Private network | RLS with non-owner role, least-privilege credentials, presigned URLs (E3, E13) |
| B3 API and push provider | Outbound notification to a user-supplied URL | Content-free encrypted payloads, origin allowlist (ADR-0008) |
| B4 Self-hosting operator and users | Operator controls the server | Honest disclosure, no secrets in app, data export and delete (E1, E14) |
| B5 CI/GitHub and the public | Pull requests, releases | SHA-pinned actions, CODEOWNERS, DCO, protected environments (E0) |

## 3. Actors

### 3.1 Malicious group member

Holds a valid account and belongs to one or more groups. Wants to read other events,
change the ledger, or act as someone else.

| Threat | Impact | Mitigation | Enforced in | Status |
| --- | --- | --- | --- | --- |
| IDOR: request another event's expenses, chat or gallery by id (I) | Disclosure of private data | RLS on every group/event table plus service checks; the chat tables have no application grant at all (section 3.9); IDOR tests with a second user and group | Postgres, API (E3, E8, E13) | planned E3, E8, E13 |
| Edit or delete someone else's expense or payment (T) | Wrong debts | Ownership and role checks in the API and in RLS: the editors of an expense are its creator, a person named as its payer (who can therefore also change what the creator wrote, including the other payers), the organizer and a seeing admin; soft delete; append-only ledger entries with audit trail | API, DB constraints (E4, E5) | planned E4, E5 |
| Change an expense without a trace, or deny a change (T, R) | Dispute | Revision written by the database in the same transaction, with actor and snapshot; the app role cannot insert, change or delete it | Postgres triggers (E4) | planned E4 |
| Wrong sums or a payer who is not there, through a race, a bug or injected SQL (T) | Wrong debts | Deferred sum and payer checks, event row lock, guards on attendance, leaving, account deletion and cancel, all below the service; locked after finalize | Postgres (E4) | planned E4 |
| Forge the organizer or the open-event count, or finalize an unfit event, below the service (T, E) | Gain edit rights, freeze wrong bearers | Column grant, organizer rules and finalize preconditions in the database | Postgres (E4, `0007`) | planned E4 |
| Name another member as payer to block their leaving, account deletion or the cancel (T, D) | Member held in a group or event | History shows who did it; the named payer is an editor of that expense and, like the creator, the organizer or a seeing admin, edits or deletes it; finalize ends the block. Residual risk, see section 4 | API (E4) | planned E4 |
| Probe whether an expense id exists in another event (I) | Disclosure of hidden events | Ids are unique per event only; every hidden resource answers the same 404 | API, DB key (E4) | planned E4 |
| Deny a payment, or forge a confirmation (R, S) | Dispute, loss | Recipient confirms payments; debtor accepts creditor-entered debts | API (E5) | planned E5 |
| Record, confirm or change a fund transfer of others, or spend reserved or missing money, through the API, a race, a bug or injected SQL under the caller's own identity (T, E) | Wrong balances, loss | The application role only reads the fund and journal tables; definer functions check the caller, lock the group, require read committed and hold the reservations and invariants; a decided transfer is final | Postgres (E5, `0011`) | database shipped with `0011`; routes planned E5 |
| Take the custodian role, or change it while the fund holds money or waits for a confirmation (E, T) | Control of the fund view and of confirmations | Deferred database guard on every change of the custodian; with cash only the offered member takes over; a new custodian voids an open offer | Postgres (E5, `0011`) | database shipped with `0011` |
| Read cash, others' deposits or others' transfers (I) | Reveals who owes whom | Row-level security: own sides, the recorded custodian, and for fund kinds the current custodian; the overview only for the current custodian. Every member sees who is offered the role | Postgres (E5, `0011`) | database shipped with `0011`; routes planned E5 |
| Call the release of a deleted account to drop pending transfers one does not want (T) | A claim or a refund disappears | The release acts on the caller alone and commits only in a transaction that deletes that account; only the owner writes its marker column | Postgres (E5, `0011`) | shipped with `0011` |
| Guess object keys or reuse presigned URLs (I) | Media leak | Random UUID keys, URLs of 5 minutes or less, access check before signing; receipt keys constrained to their own prefix in the database | API, object store (E4, E9, E13) | planned E4, E9, E13 |
| Keep reading an event after being removed (I, E) | Continued disclosure | Membership checked per request and on WebSocket subscribe; revoked on removal; for chat also section 3.9. What was already on the phone stays until the app learns of the loss and wipes it | API, RLS (E2, E8) | planned E2, E8 |
| Upload hostile files or oversized media (T, D) | Server abuse, malware spread | MIME sniffing, size and pixel limits, re-encoding, EXIF/GPS stripping; 5 receipts per expense, upload and expense rate limits | API (E4, E9) | planned E4, E9 |
| Share a malicious or disguised file with the others (T, E) | Malware on a member's phone | Type from content only, from a short list; executables, application packages, plain ZIP, macro projects and video refused; photos re-encoded; every download an attachment with a safe type from the store's host; names rewritten; nothing is executed, extracted or rendered on the server. Not a malware scan: a crafted file can be valid as two types, and office containers carry entries nobody inspects | API, database constraints, object metadata (E9) | server shipped with `0018` |
| Read, delete or add files of an event one may not see, or skip the quotas, below the service (I, T, D) | Disclosure, loss, full disks | RLS read only; writes only through definer functions that check visibility, attendance, status, role and the quotas under locks; keys of their own form | Postgres (E9, `0018`) | shipped with `0018` |
| Fill the storage of an event, group or server, or hold the API's memory with slow uploads (D) | No more uploads for others | 20 MiB per file, 500 files and 200 MiB per event, 1 GiB per group, a server quota; 200 uploads and 600 download URLs per user per hour; three uploads per process, one per user and two per client address, 600 s per body, given up after 30 s without a byte or under 16 KiB/s after 60 s | API, Postgres (E9) | server shipped with `0018` |
| Spam invites or API calls (D) | Availability | Per-user and per-IP rate limits in Redis | API (E1, E13) | planned E1 |

### 3.2 Stolen or unlocked phone

| Threat | Impact | Mitigation | Enforced in | Status |
| --- | --- | --- | --- | --- |
| Read the local cache from storage (I) | Financial data exposed | drift on SQLCipher, key in Android Keystore | App (E0, E1) | planned E0 |
| Use the open app to act as the owner (S, E) | Account misuse | Optional biometric unlock; refresh token in Keystore-backed storage | App (E1) | planned E1 |
| Shoulder-surf or screenshot money screens (I) | Disclosure | `FLAG_SECURE` always on expense and receipt screens (E4); setting on other money screens | App (E4, E13) | planned E4, E13 |
| Read an invite code kept on the creating phone, and join or pass on the invite (I, E) | A stranger joins the group | Keystore-backed storage, one entry, no backup; only the codes created on that phone; deleted on logout, session expiry and revocation, and pruned when the active list shows the invite ended; codes expire after 7 days, have a use limit and can be revoked by any admin; never logged (ADR-0004, amended 2026-11-28). Residual: anyone using the unlocked app of an admin can see them, but that person could also create a new code | App (E2) | planned E2 |
| Read cached expenses or receipt files from the phone (I) | Financial data exposed | Expenses are online only: no database or disk cache; temporary upload files deleted. Since 0.11.1 loaded pictures (receipts, covers, profile pictures) and downloaded shared photos are kept in the app's private storage, not encrypted by the app, outside backups, and deleted when the session ends | App (E4) | planned E4 |
| Stolen refresh token reused elsewhere (S) | Persistent access | Rotation, device binding, reuse revokes the family, "log out other devices" | API (E1) | planned E1 |
| Restore app data from a backup onto another device (I) | Data copy | `allowBackup=false` | App manifest (E0) | planned E0 |
| Bank SMS content read from the app database (I) | Account data exposure | Raw SMS never stored or sent; only confirmed expenses kept | App (E7) | planned E7 |

### 3.3 Curious operator of a self-hosted instance

The operator controls the server, database, object store and logs. Without end-to-end
encryption, **the operator can read chat messages, amounts, balances, phone numbers,
receipts and photos, and the last live location points.** Users must trust the operator
they join. This model does not claim otherwise.

What the operator cannot see: the user's password (only an Argon2id hash is stored), raw
bank SMS (never leaves the phone), and the phone's local encryption key.

| Threat | Impact | Mitigation | Enforced in | Status |
| --- | --- | --- | --- | --- |
| Read ledger, chat and media directly in the database or store (I) | Full disclosure to the operator | Not prevented in v1; disclosed in the privacy policy and self-hosting guide; E2EE considered later | Documentation (E13, E14) | planned E13, E14 |
| Read photos, receipts, files or chat from a copy of the disk, the bucket, the store's credentials or a backup (I) | Full disclosure to whoever holds the copy | Every object encrypted with its own key, bound to its name; the media key is in no backup; database dump and image tar encrypted to a key that is not on the server (ADR-0015). Residual: whoever controls the running server has the media key; the database files themselves are not encrypted; plain copies made before | API, deploy kit | done; switched on per deployment |
| Capture passwords at login (I, S) | Account takeover | Argon2id server-side; users warned that a hostile operator can alter the server | API (E1) | planned E1 |
| Alter ledger entries silently (T) | Wrong debts | Append-only entries with audit trail; members see history | DB, API (E5) | planned E5 |
| Keep data after account deletion (R) | Privacy breach | Account deletion and JSON export from the profile; documented retention | API (E1, E13) | planned E1, E13 |
| Leave backups or logs with personal data (I) | Secondary leak | Logs avoid amounts, names and phone numbers; backup guidance | Server, docs (E13, E14) | planned E13, E14 |
| Misconfigured instance: open ports, default credentials (E) | Remote compromise | Hardened example deployment, no default secrets, startup refuses weak config | Deployment docs (E14) | planned E14 |

### 3.4 Malicious contributor PR or supply chain attack

| Threat | Impact | Mitigation | Enforced in | Status |
| --- | --- | --- | --- | --- |
| Backdoor hidden in a pull request (T) | Compromised app or server | Required review, CODEOWNERS on security-sensitive paths, branch ruleset on `main` | GitHub settings (E0) | planned E0 |
| Malicious or hijacked CI action (T, E) | Secret theft, tampered builds | Only GitHub-owned `actions/*`, each pinned to a full 40-character commit SHA | CI config, repo setting (E0) | planned E0 |
| Workflow abuse from forks: `pull_request_target`, broad token (E) | Secret exfiltration | No `pull_request_target`; least-privilege `permissions:`; release secrets only in a protected environment on tag workflows | CI config (E0) | planned E0 |
| Vulnerable or typosquatted dependency (T) | Code execution | Lock files, Dependabot, osv-scanner, pip-audit, Semgrep, Bandit, Flutter dependency audit | CI (E0) | planned E0 |
| Unclear contribution provenance (R) | Licence or legal dispute | DCO sign-off on every commit (see developercertificate.org) | CI check (E0) | planned E0 |
| Tampered release APK (T) | Malware distributed | Signed releases, published SHA-256 sums, reproducible-build check later | Release pipeline (E14) | planned E14 |

### 3.5 Leaked secrets or deployment details in the public repo

| Threat | Impact | Mitigation | Enforced in | Status |
| --- | --- | --- | --- | --- |
| Commit a credential, key or token (I) | Compromise | gitleaks pre-commit hook and in CI; ignore rules for `.env*`, `key.properties`, `*.jks`, `google-services.json` | Repo, CI (E0) | planned E0 |
| Hostnames, IPs or server paths in code, docs or history (I) | Targeting of real deployments | Placeholders only (`https://api.example.org`; exception: the public project website in the README); review check; all settings from environment | Review, CI (E0) | planned E0 |
| API URL or tile key compiled into the APK (I) | Readable by anyone with the APK | Never compile a secret into the app; URL treated as public; tile keys scoped and rotatable | Build config (E0, E14) | planned E0, E14 |
| Personal email in commit metadata (I) | Privacy loss | GitHub noreply address for commits | Contributor setup (E0) | planned E0 |
| Secret already pushed (R) | Persistent exposure | Rotate first, then rewrite history if needed; incident steps in `SECURITY.md` | Process (E0) | planned E0 |

### 3.6 Network attacker

| Threat | Impact | Mitigation | Enforced in | Status |
| --- | --- | --- | --- | --- |
| Read or modify traffic (I, T) | Disclosure, tampering | TLS only; Android cleartext traffic disabled | App manifest, deployment (E0, E14) | planned E0, E14 |
| Forged server via a bad certificate on a hostile network (S) | Credential theft | Standard certificate validation; pinning not used in v1 because operators choose their own server | App (E1) | planned E1 |
| Replay of captured tokens (S) | Session hijack | Access token 10 minutes, rotating refresh token | API (E1) | planned E1 |
| Credential stuffing and brute force on login or the emailed reset code (S, D) | Account takeover | Argon2id, per-phone and per-IP rate limits, progressive lockout, generic login errors, constant-time dummy hash | API (E1) | planned E1 |
| Eavesdrop on WebSocket chat or location (I) | Disclosure | WSS only; chat: one-time ticket in the first frame, nothing secret in the URL, access checked on every subscribe (ADR-0010) | API (E8, E10) | planned E8, E10 |
| Intercept presigned media URLs (I) | Media leak | HTTPS object store, URLs of 5 minutes or less | Object store (E9) | planned E9 |

### 3.7 Push notifications

The provider (a UnifiedPush server, later FCM) sees endpoints, timing and an encrypted payload.
The endpoint URL comes from the user's phone and the server calls it. Design: ADR-0008; the
built-in receiver, where the app itself reads the operator's push server, ADR-0013.

| Threat | Impact | Mitigation | Enforced in | Status |
| --- | --- | --- | --- | --- |
| Read amounts or names from payloads (I) | Financial disclosure | Payload holds only a kind and ids, encrypted with Web Push (RFC 8291); content fetched over the authenticated API | Sender (E6) | planned E6 |
| Infer the social graph from notification timing and volume (I) | Metadata leak | Accepted; no Google services in this phase | Flavors (E0, E6) | planned E6 |
| Spoof a notification to the user (S) | Phishing | Fixed generic text; unreadable or unknown messages are ignored; the app fetches real content and ignores ids it cannot see | App (E6) | planned E6 |
| Redirect another user's pushes (E) | Notification hijack | A subscription belongs to the caller's own session and is removed when the session is revoked | Database functions and trigger (E6) | planned E6 |
| Make the server call an internal or foreign host with a crafted endpoint (T, E) | Server-side request forgery | `https` only, exact origin allowlist set by the operator, restricted path, checked again before each send, no redirects, certificate verification | API and sender (E6) | planned E6 |
| Flood a member with notices by repeating an action (D) | Nuisance | Identical notices are coalesced and held back for 10 minutes; subscribe and ledger actions are rate limited | Database functions, API (E6) | planned E6 |
| Flood the shared notice queue with many devices of one user (D) | Late or lost notices for others | At most 10 subscriptions per user, the newest kept; subscribe and ledger actions are rate limited | Database functions, API (E6) | planned E6 |
| A hostile or hijacked push server, or someone who knows the topic, feeds the built-in receiver (T, S, D) | False notifications, a crash or a drained battery | Only the operator's `app_server`, `https`, no redirects, timeouts, answer and message size caps; only messages that decrypt with the phone's keys and are a valid payload count; one generic notification | App (ADR-0013) | done |
| The background job leaks or breaks the session (I, E) | Token theft, revoked session | The job has no token, API client or session code; a test checks its imports | App (ADR-0013) | done |
| Keys and topic of a past session stay on the phone (I) | Reading or showing another account's notices | Secure storage under own names; removed on switch off, logout, account deletion, expiry and new login; the job ends itself without them | App (ADR-0013) | done |
| Periodic polling shows the phone's address and the times to the push server and a CDN (I) | Metadata leak | Accepted; stated in the privacy text; no identifier of the account is sent | Operator, privacy text | accepted |

### 3.8 Map services and the location permission

Two third parties see requests from the phone: the map tile server and, since DONG-62, a
Nominatim geocoder (by default the public OpenStreetMap one). Both are set at build time. The
app asks for the coarse (approximate) location permission, for the map picker only.

| Threat | Impact | Mitigation | Enforced in | Status |
| --- | --- | --- | --- | --- |
| The tile server learns which area a user looks at, with their IP; with "my location" that area is where they are (I) | Rough location disclosed to a third party | Said on the picker; the map moves to the user only with the permission | App (E3) | accepted for the pilot |
| Cached map tiles on the phone show which places were looked at, including where the user is (I) | Places of events or the user disclosed to someone with the phone | Cached only for the public OpenStreetMap server, whose policy requires it; app-private cache directory, `allowBackup=false`, about 50 MB; deleted on logout, account deletion and session expiry (best effort) | App | accepted |
| The geocoder receives the search text (addresses, names of places), the app language, the client IP and timing (I) | Where users plan to meet, linked to an IP | Said on the picker; sent only on submit; no position or view box; own HTTP client without our token, headers or API address; HTTPS only, redirects not followed; neither query nor URL logged or cached on disk; operator can set or break `MAP_SEARCH_URL` | App (E3) | accepted; the picker and the privacy notice name the search server; switching it without an app update is open (DONG-52) |
| The location permission is used to track the user (I) | Physical safety | No background permission; one fix per request (or the last known position of the phone, at most a day old), timeout 30 s, stopped when the picker closes; kept in memory for the open screen only; not stored, logged or sent to our server; no Google Play services | App manifest, app (E3) | shipped with DONG-62 |
| The user's own position becomes the event's place without them meaning it (I) | Home address shown to attendees | The pin is never placed automatically: the user taps the map or picks a result, then confirms | App (E3) | shipped with DONG-62 |
| A hostile or broken geocoder returns crafted results (T, S) | Misleading names, bad points | Parsed defensively: coordinate range checks, at most 5 results, names capped and stripped of control and bidirectional characters, shown as plain text; the user confirms the point on the map | App (E3) | shipped with DONG-62 |

### 3.9 Chat

One conversation per event, readable by whoever sees the event, writable by the same people while the event is open (an effective bearer who does not attend included).
Design: ADR-0010 and `contract/chat-ws.md`.

| Threat | Impact | Mitigation | Enforced in | Status |
| --- | --- | --- | --- | --- |
| IDOR across conversations, groups or by message id: read, edit, delete, react, pin or reply to a message of a conversation one cannot see (I, T) | Disclosure or change of private messages | No grant or policy for the application role; every module function checks access to the named conversation first and looks the message up inside it (the export filters on the caller as sender, the summaries check per row); host functions that take another user are not executable by the application role; every hidden thing answers the same 404; IDOR tests with a second user and group | Postgres, API (E8) | planned E8 |
| The visibility of an event drifts between events, expenses, the ledger and chat, or the redefinition of `app_can_see_event()` widens it (I, E) | Disclosure of hidden events and their chat | One predicate `event_visible_to()`, not executable by the application role, with `app_can_see_event()` as a wrapper; the change is behaviour preserving, covered by the existing suites and a comparison test; needs the owner's approval | Postgres (E8) | planned E8 |
| Write into a draft or cancelled event, or without being able to see the event (T, E) | Unwanted messages | Posting right checked by the database function under the conversation lock | Postgres, API (E8) | planned E8 |
| A write or mention that waits behind an account deletion commits after it (T, I) | Data of a deleted account comes back, or its id stays visible | Every write locks the caller's user row (and newly mentioned ones) before the conversation and checks access again under the lock; the release runs as a trigger inside the deletion | Postgres (E8) | planned E8 |
| Read a deleted or edited-away body anywhere: table, revision, response, frame, export, reply, log, phone cache (I) | Content thought gone is disclosed | Body set to NULL, mentions and reactions deleted, no revision table, no content hash; exports and errors carry no old text; clients purge on the tombstone. Residual: database files until vacuum, write-ahead logs and backups keep it, backups for their retention period of 14 days; a restore brings it back; a phone that stays offline keeps its copy; anyone may have copied or screenshotted it | Postgres, app (E8) | planned E8 |
| A reply preview keeps the quoted text after deletion (I) | Deleted content survives | Previews are joined at read time and never stored; clients refresh cached previews on every change, purge on a tombstone and remember its id | Postgres, app (E8) | planned E8 |
| A late history page or response, arriving after a delete was applied, puts the old body back (I) | Deleted content reappears on the phone | Client sync rules: catch up from the page's `rev` before storing; tombstone and hidden ids are remembered; tests for each case | App (E8) | planned E8 |
| Normal reordering or a failed reply makes the client wipe its cache and unsent messages (D) | Lost messages | Reload only when `changes` confirms a lower head, never dropping the outbox; only a 404 on a conversation read or subscribe wipes | App (E8) | planned E8 |
| Steal or replay the WebSocket credential, or find it in proxy logs (S, I) | Read another user's chat | Random one-time ticket, 30 s, stored hashed, consumed atomically, bound to user and session, sent only inside the TLS stream | API (E8) | planned E8 |
| Subscribe to a conversation of others, or keep a subscription after rights changed (E, I) | Continued or foreign disclosure | Access checked on every subscribe; each published change is delivered only to the audience computed after its commit | API (E8) | planned E8 |
| Keep receiving after logout, revoked session or account deletion (E, I) | Continued disclosure | The revocation is published on the user's channel and the gateway closes that session's sockets at once; session re-checked every 25 s as the backstop; the app wipes its cache. Residual: if the publish is lost (Redis failure), messages reach the revoked session for up to 30 s | API, app (E8) | planned E8 |
| Keep receiving after leaving, removal or losing sight of the event (E, I) | Continued disclosure | Each message is delivered only to the audience computed after its commit; access re-checked every 25 s; the socket closes; the app wipes its cache. Residual: typing and read positions for up to 30 s | API, app (E8) | planned E8 |
| Flood a conversation, open many sockets, hold unauthenticated connections or spam typing (D) | Nuisance, cost, outage | Rate limits per user and conversation, 5 sockets per user, 5 s to authenticate, frame size (explicit maximum on the ASGI server) and rate limits, bounded send buffer, typing throttled on the server and never stored. No cap on stored messages | API, proxy (E8) | planned E8 |
| Spoof names or order with control and bidirectional characters, or hostile mention ranges (S, T) | Misleading display | Body and mention ranges validated by the server; shown as plain text, no links resolved automatically | API, app (E8) | planned E8 |
| Use mentions to learn whether a user id exists, is a member or deleted their account (I) | Enumeration of non-members | Anything that is not a reader of this conversation gets the same `invalid_mention`; `sender_deleted` only for accounts that wrote in it; `members` lists readers only | Postgres (E8) | planned E8 |
| The name of a deleted account stays on its messages (I) | Personal data retained after deletion | Owner decision. Kept per conversation in one table, the name only where the account wrote (a row without a name where it only reacted, was mentioned or pinned), written only by a trigger inside a deletion; the id is sent only in the `sender_deleted` item, which tells clients to drop it; privacy text says so and tells the user to delete messages first. Text in which others mention the account stays | Postgres, documentation (E8, E13) | planned E8 |
| A backup restore brings back deleted messages and reuses revisions (I, T) | Reappearing content, stale caches | Operator runbook (ADR-0010): export the later deletions before restoring and re-apply them, else accept the residual and tell members; clients reload a conversation whose head is lower than theirs, keeping the outbox. Residual: the backup alone cannot say what was deleted; a client whose position the new head has passed keeps stale entries until reload | App, documentation (E8, E14) | planned E8 |
| Reach Redis and read or forge published messages or tickets (I, S) | Disclosure, false content on screens | Redis on a private network with authentication, used by the API only; channels never logged; nothing persisted by pub/sub; the database stays the source of truth | Deployment (E8, E14) | planned E8, E14 |
| Message text in server, database, proxy or app logs and crash reports (I) | Secondary leak | Bound parameters hidden in errors, check violations without content, no frame logging, no body in app logs | Server, app, documentation (E8) | planned E8 |
| Activity metadata inside a conversation: typing, "seen", the counter advancing on another user's private hide (I) | Others learn when someone is active | Only the highest read position of others is exposed; a private change is an empty frame without identity or message | API (E8) | planned E8 |
| The operator reads messages (I) | Full disclosure to the operator | Not prevented in v1 (spec D9: TLS and encryption at rest); disclosed in the privacy text | Documentation (E8, E13) | planned E8, E13 |
| Read the cached chat or outbox from the phone (I) | Private conversation exposed | Encrypted app-private store compiled from source, excluded from backup, wiped with its key on logout, expiry and deletion, deleted content overwritten (`secure_delete`, WAL truncated, no full text index). Residual: old encrypted flash blocks | App (E8) | planned E8 |

### 3.10 Event guest with an account

A person with an account who is invited to one event without joining the group reads and
chats there (ADR-0012, proposed). All rows are `planned` and apply only when ADR-0012 is accepted.

| Threat | Impact | Mitigation | Enforced in | Status |
| --- | --- | --- | --- | --- |
| A guest reads expenses, the ledger, the people list or other events because the visibility predicate was widened for them (I, E) | Disclosure of the group's money and members | `event_visible_to()` and `app_can_see_event()` stay unchanged; a separate `event_guest_can_read()` is used only by the chat functions and a narrow event view; the new tables have no privilege or policy for the application role | Postgres | planned |
| Guess or reuse an event guest code (S, E) | Unwanted reader in a private conversation | 50-bit code stored as an HMAC, 7 days, one use under a row lock, revoke, the failed-code limiter of ADR-0004 shared with group codes, one 404 `invalid_invite` for every failure | Postgres, API | planned |
| Free invitations used to avoid paying for chat or media (E) | Lost revenue | Organizer-only invites; cap of 20 per event and 30 guest events per account; guest chat needs an unlocked conversation; guest media counts as the organizer's and needs the organizer's active `media` entitlement | Postgres, API | planned |
| A guest keeps access after removal, leaving, the end of the event or account deletion (I) | Continued disclosure | Access is computed on every call from the row and the event dates; the 25-second session re-check closes sockets; the audience is computed after each commit | Postgres, API | planned |
| A guest learns names of children or non-attending members (I) | Privacy | Only attending members' names and photos; dependents and account-less guests as counts; no phone, email, card or IBAN | Postgres | planned |
| A code or invite flood to enumerate events or exhaust Redis (D) | Nuisance, cost | Per user, per event and per address rate limits that fail closed | API | planned |

## 4. Residual and accepted risks

| Risk | Decision |
| --- | --- |
| No end-to-end encryption in v1: the operator can read chat, amounts and media | Accepted for v1 (spec D9: TLS and encryption at rest, ADR-0015). E2EE reconsidered later. |
| API URL is readable from the APK | Accepted. The URL is public by design; authorization never depends on hiding it. |
| Phone numbers are not verified: anyone can register a number they do not own (ADR-0002) | Accepted. The number is a label among friends; group access is by invitation (E2), so a squatted number gains no group data. |
| Sign-up answers 409 for a taken number, revealing that it has an account | Accepted; per-IP sign-up rate limit. Login and recovery do not reveal it. |
| A user who loses both password and access to their verified email (or never verified one) loses the account | Accepted; the app asks for the email at every login until verified; otherwise they create a new account and are re-invited (E2). |
| Whoever controls the user's mailbox can reset the password | Accepted; codes last 10 minutes with 5 tries, reset revokes every other session, resets and email changes send a notice to the email (ADR-0003). |
| Push provider sees metadata (timing, device token) | Accepted; content-free payloads limit it to metadata. |
| Rooted device or malware on the phone defeats local protections | Accepted; out of scope. |
| Group members can screenshot or forward what they legitimately see | Accepted; cannot be prevented. |
| Deleted and edited chat text stays in backups for up to 14 days, and a deleted account's name stays on its old messages (ADR-0010) | Name: owner decision. Both stated in the privacy text. |
| A person added to an event later, or becoming a bearer, reads the whole chat history (ADR-0010) | Accepted; stated in the privacy text. |
| A message can commit in the same instant as its event is cancelled or its sender stops attending (ADR-0010 locks) | Accepted; avoids deadlocks with event deletion. |
| Any viewer of an event can name an attending member as payer, which blocks that member's leaving, removal and account deletion, and the event's cancel, until the expense is changed or the event finalized (ADR-0006) | Accepted for v1; the named member is an editor of the expense and can lift the block; the history names the author. Revisit before a public release (account deletion must not depend on others). |
| A removing admin who cannot see an event learns from `member_is_payer` that the member paid something in an open event | Accepted; no event, amount or name is revealed. |
| Receipt images, titles and line names stay after their author deletes the account; a receipt can show personal data | Accepted: they are the group's record. Editors can remove a receipt while the event is scheduled; disclose in the privacy policy (E13). |
| A receipt URL keeps working for up to 5 minutes after access is lost | Accepted; short lifetime. |
| Shared files stay available after their uploader deletes the account, with the metadata kept in music and documents, and keep counting against the quotas; the deleted person can no longer remove them (ADR-0009) | Accepted (owner decision 2026-12-03). Delete them before the account; afterwards the organizer or an admin who sees the event can. The privacy notice must say so. |
| Shared photos keep the place and time they were taken, also on phones that save them and wherever they are forwarded; music and documents keep all their metadata | Accepted (owner decision 2026-12-03). The privacy notice must say so. |
| Files saved on a phone stay after logout, deletion of the file or loss of access; a download URL works for up to 5 minutes | Accepted. |
| One member can fill an event, five events a group, five groups the server; `group_storage_full` and `server_storage_full` tell that others use space, not who | Accepted. |
| Group-wide netting: a member may be told to pay someone they shared no event with, and the changing plan reveals something about others' balances (ADR-0007) | Accepted (owner decision 2026-11-28); a member sees only their own transfers. |
| The settlement plan is computed in the service from all balances, so the per-caller filter of transfers rests on the service, not on row-level security | Accepted; one function, dedicated tests. |
| The database does not recompute the weighted split: a compromised service could misdistribute an event's total. It is not limited to the people who attended: the application role can write bearer overrides, so it can also charge an eligible member who did not attend | Payers and the total are enforced in the database, and only a bearer or a sponsor of the event can be charged; who may become a bearer is not. Database enforcement of that is open (DONG-67). |
| Row-level security and the fund functions trust the user and group that the service sets. A compromised service, or injected SQL, can act as any member: record and confirm transfers, offer and accept the custodian role, and read what that member reads | Accepted. The database still holds the money invariants (cash, free cash and deposits never negative, a balanced append-only journal, final decisions, the custodian guard), so it cannot create or lose money in the journal, but it can state payments that never happened. |
| A transfer in which the custodian is also the member is confirmed on their word alone: a custodian can record a deposit of their own that never happened, which pays their debts in the journal | Accepted (ADR-0007): the custodian holds the real money for the group and is trusted with it; the journal shows who recorded it. |
| The custodian sees all deposits and what the fund owes; an admin can offer the custodian role to themself and gain that view | Accepted; the offer is visible to members. |
| A transfer with a person who left or deleted the account is confirmed on the active side's word alone | Accepted (owner decision 2026-11-28): that person can confirm nothing; the journal shows who stated it, and nothing is written off. |
| Fund error codes tell admins and organizers a little about the fund's state | Accepted; no amounts, and only the custodian creates refunds and payouts. |

## 5. Review triggers

Update this document when any of these happens:

- a new epic adds a data type, an endpoint class, a third-party service or a permission;
- the auth flow, token lifetimes or RLS design change;
- the push, map-tile or object-store provider model changes, or an SMS channel is added;
- E2EE, a hosted service or a new distribution channel is introduced;
- a security incident, vulnerability report or penetration test finding (E13);
- before every release candidate (E14), and at least once a year.
