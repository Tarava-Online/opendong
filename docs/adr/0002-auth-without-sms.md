# 0002. Authentication without SMS: phone + password, recovery code, rotating tokens

- Status: Accepted; recovery partly superseded by [0003](0003-email-recovery.md)
- Date: 2026-11-24

## Context

E1 needs sign-up, login, password reset, sessions and a profile. The first draft verified
phone ownership with an SMS one-time code. The maintainer decided against SMS: no SMS
provider, no per-message cost, no provider that sees phone numbers and codes, and a
self-hoster needs nothing extra to run the server. This replaces the `SmsProvider` bullet
of ADR-0001. An account is created with a phone
number and a password; the number is an identifier that friends recognise, not a verified
channel.

Constraints from ADR-0001 and the threat model: Postgres RLS with a non-owner app role,
`NULLIF` guards on session settings, Redis for rate limits, Argon2id, short-lived access
tokens, rotating refresh tokens with reuse detection, no secrets or deployment values in
the repository.

## Decision

### Accounts and identifiers

We will accept any valid phone or mobile number (Python `phonenumbers`, default region
`IR`, `is_valid_number` true, fixed-line and mobile both allowed). Input may use local
Iranian forms and Persian or Arabic-Indic digits; we store and return E.164. The number is
**not verified**. It is unique among non-deleted accounts.

Passwords are 8 to 128 Unicode code points and must not equal the number's digits (in
E.164 or local form). We will not add composition rules. Hashes use Argon2id
(`argon2-cffi`, profile RFC 9106 low-memory: t=3, m=64 MiB, p=4), verified in a worker
thread; on a successful login a hash with outdated parameters is re-hashed.

### Recovery without SMS

Sign-up returns a **recovery code**: 100 random bits (`secrets`), Crockford base32, five
groups of four (`7KQ2-M9XD-1F4A-ZPRT-0WEB`). Only its Argon2id hash is stored. The app
shows it once, offers copy and share, and asks the user to keep it. Input is normalised
(upper case, dashes and spaces dropped, `O`→`0`, `I`/`L`→`1`).

`POST /v1/auth/recover` with number + recovery code + new password sets the password,
revokes every session, opens a session for the calling device and returns a **new**
recovery code. A signed-in user can issue a new code (`POST /v1/me/recovery-code`,
password required). A user who loses both password and code loses the account; they can
create a new one (group admins re-invite them from E2 on).

### Tokens and sessions

- A **session** is one device of one user (`device_id` is a random UUID the app creates
  once per install). At most one active session per (user, device); a new login on the
  same device revokes the old one. The session is also the refresh-token family.
- **Access token**: JWT signed with Ed25519 (`EdDSA`, PyJWT + `cryptography`), 600 s.
  Header `kid` = first 16 hex characters of SHA-256 over the raw public key. Claims:
  `iss` (setting, default `opendong`), `aud` = `opendong-api`, `sub` = user id,
  `sid` = session id, `iat`, `exp`. The private key is a PKCS#8 PEM read from
  `OPENDONG_JWT_PRIVATE_KEY_FILE`; `OPENDONG_JWT_PREVIOUS_PUBLIC_KEYS_FILE` may hold older
  public keys (PEM bundle) that still verify during a rotation. Algorithm is pinned; `none`
  and HMAC are refused.
- Every authenticated request verifies the JWT **and** checks in the database that the
  session is not revoked and the user is not deleted, so "log out other devices",
  password change and deletion take effect at once.
- **Refresh token**: `odr1_` + 32 random bytes in base64url. Stored as SHA-256 (the token
  has full entropy, so a slow hash is not needed). Idle lifetime 30 days: each refresh
  issues a new token with a new 30-day expiry and marks the old one used.
- **Reuse detection**: presenting a used token revokes the session, except when the same
  device presents the token that was replaced less than 30 s ago (a lost response): then we
  rotate again and invalidate the token issued in between. A wrong `device_id` revokes the
  session. The app runs at most one refresh at a time.

### Rate limits and lockout (Redis)

Redis keys use the SHA-256 of the normalised number, never the raw number.

| Action | Limit |
| --- | --- |
| Login, recover: per number | progressive lockout: after 5 consecutive failures lock 60 s, each further failure doubles it, max 1 h; success resets |
| Login: per client IP | 20 attempts per 5 min |
| Sign-up: per client IP | 5 per hour |
| Recover: per number / per IP | 5 / 10 per hour (on top of the lockout) |
| Refresh: per client IP | 60 per minute |
| Password confirmations of a signed-in user (change password, recovery code, delete) | shared per-user lockout, same curve as login |
| Export: per user | 5 per hour |

Lockout applies to unknown numbers too, so it does not reveal whether an account exists.
The answer is 429 `rate_limited` with `Retry-After`. If Redis is unreachable, these
endpoints answer 503 `unavailable` (fail closed). The client IP is the peer address, or
the address `OPENDONG_TRUSTED_PROXY_HOPS` positions from the right of `X-Forwarded-For`
(default 0 = ignore the header; taking the left-most entry is client-spoofable). Optionally, a
CDN's client-address header replaces that address, only when it is inside the CDN's configured
ranges (`server/README.md`).

Login compares against a fixed dummy Argon2id hash when the number is unknown, so the time
does not reveal existence. Login errors are one code, `invalid_credentials`.

### Database and RLS

Migration `0002_auth` (run as `opendong_owner`) creates:

- `users`: `id uuid pk default gen_random_uuid()`, `phone_e164 text` (NULL after deletion),
  `password_hash text`, `recovery_hash text`, `display_name text`, `avatar_key text`,
  `payment_card text`, `iban text`, `created_at`, `updated_at`, `password_changed_at`
  (timestamptz, `now()`), `deleted_at timestamptz`. Unique index on `phone_e164` where
  `deleted_at IS NULL`.
- `sessions`: `id uuid pk`, `user_id uuid fk`, `device_id uuid`, `device_name text`,
  `platform text`, `created_at`, `last_seen_at`, `revoked_at`, `revoke_reason text`.
  Unique index on `(user_id, device_id)` where `revoked_at IS NULL`.
- `refresh_tokens`: `id uuid pk`, `session_id uuid fk on delete cascade`, `user_id uuid`,
  `token_hash bytea unique`, `created_at`, `expires_at`, `used_at`, `replaced_by uuid`.

All three tables have RLS **enabled and forced**. Policies:

- For `opendong_app`: `users.id = app_current_user_id()`; `sessions.user_id` and
  `refresh_tokens.user_id = app_current_user_id()` (both `USING` and `WITH CHECK`). An
  unset or empty `app.user_id` is NULL through the existing `NULLIF` helper and matches no
  row.
- For `opendong_owner`: one permissive policy per table `USING (true) WITH CHECK (true)`.
  `FORCE` applies RLS to the table owner too, and the pre-auth functions below run as the
  owner.

Grants to `opendong_app`: `SELECT, UPDATE` on `users` (no `INSERT`, no `DELETE`);
`SELECT, INSERT, UPDATE` on `sessions` and `refresh_tokens`. Every grant is table-level.

Before a user is known there is no `app.user_id`, so four narrow `SECURITY DEFINER`
functions do the lookups. Each is owned by `opendong_owner`, has
`SET search_path = pg_catalog, public`, schema-qualifies every table, is `REVOKE`d from
`PUBLIC` and `GRANT EXECUTE`d only to `opendong_app`:

| Function | Returns |
| --- | --- |
| `auth_signup(phone, password_hash, recovery_hash, display_name)` | new user id, or NULL if the number is taken (`ON CONFLICT DO NOTHING`) |
| `auth_login_lookup(phone)` | `(user_id, password_hash)` of the non-deleted account, or no row |
| `auth_recovery_lookup(phone)` | `(user_id, recovery_hash)` of the non-deleted account, or no row |
| `auth_refresh_lookup(token_hash)` | token id, session id, user id, device id, `expires_at`, `used_at`, `replaced_by`, the session's `revoked_at`, the user's `deleted_at` |

Everything after the lookup (create a session, insert or mark tokens, change a hash,
revoke sessions) runs in a `user_session(user_id)` transaction that sets only
`app.user_id`, under the `opendong_app` policies. The API never builds SQL from strings.

### Profile, photo, export, deletion

- `payment_card` (16 digits, Luhn) and `iban` (`IR` + 24 digits, ISO 13616 mod 97) are
  visible only to the user until E5 decides who may see them (DONG-37).
- Avatars: content-sniffed JPEG/PNG/WebP up to 5 MiB, decompression-bomb limit, re-encoded
  by Pillow to JPEG of at most 512 px with no metadata, stored in the S3-compatible store
  under `avatars/<random uuid>.jpg`, served by presigned GET URLs valid 300 s.
- Export: JSON of the user's own data, never hashes or tokens. Later epics add keys.
- Deletion (password required): erase number, name, photo object, card, IBAN, hashes; set
  `deleted_at`; revoke all sessions. The row stays so future ledgers stay balanced. A
  `BalanceGuard` hook returns 0 until E5 wires it (DONG-37).

## Consequences

- No SMS provider, cost or third party; a self-hoster needs only Postgres, Redis and an
  object store.
- Anyone can register a number they do not own. The number is a label among friends; group
  membership (E2) is by invitation, so a squatted number gains no access to a group.
  The real owner of the number cannot sign up while it is squatted; they use another
  number or ask the instance operator.
- Sign-up answers 409 for a taken number, which reveals that the number has an account.
  Accepted; limited by the per-IP sign-up limit. Login and recovery do not reveal it.
- A user who loses both password and recovery code cannot recover the account.
- Every authenticated request costs one indexed session lookup.
- Four `SECURITY DEFINER` functions must stay minimal; every new column they return needs
  a security review.

## Alternatives considered

- **SMS one-time codes** (first draft): proves number ownership, but needs a paid provider
  that sees numbers and codes, and was rejected by the maintainer.
- **Auth tables without RLS**, accessed only by the auth module: simpler, but one missing
  `WHERE user_id = …` exposes every hash. Rejected.
- **A separate `BYPASSRLS` auth role**: an operator-created role with broad power; one more
  credential to manage. Rejected in favour of the four owner-run functions.
- **Admin-assisted reset only** (no recovery code): needs groups (E2) and trust in an
  admin; kept as a later addition, not the only path.
- **Slow hash for refresh tokens**: unnecessary for 256-bit random tokens.
