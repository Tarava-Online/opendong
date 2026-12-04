# 0003. Password reset by a code sent to a verified email

- Status: Accepted
- Date: 2026-11-24
- Supersedes: the "Recovery without SMS" section of [ADR-0002](0002-auth-without-sms.md)
  and the recovery-code rows of its rate-limit and database tables. Everything else in
  ADR-0002 stays in force.

## Context

ADR-0002 replaced SMS reset with a recovery code shown once at sign-up. Before any of it
shipped, the maintainer decided (2026-11-24) that users will forget or lose such a code,
and that the app should instead collect an email at the first login after sign-up and send
a reset code there. SMS stays out (cost, provider dependency, SIM-swap risk). The project is
self-hosted, so the mail transport must be the operator's choice and must not need a
specific provider.

## Decision

We will drop the recovery code and use a verified email for password reset.

### Collecting the email

- A new account has no email (`Me.email` is null). Right after sign-up, and on every login
  while `email` is null, the app shows an email step before anything else: enter an
  address, receive a 6-digit code, enter it. The step can be resent but not skipped.
- The server does not block other endpoints while the email is missing: a mail outage
  must not lock users out of their data. The step is enforced by the app.
- `PUT /v1/me/email {email, current_password?}` stores the address as `pending_email` and
  emails it a code. `POST /v1/me/email/verify {code}` moves it to `email` and sets
  `email_verified_at`. The old verified email stays in use until the new one is verified.
- Changing an existing verified email needs `current_password` (403 `wrong_password`,
  shared per-user lockout), and a notice goes to the old address after the change.
- Addresses are trimmed, the domain is lower-cased and the syntax is checked
  (`email-validator`, no DNS lookup); a bad address answers 400 `invalid_email`.
  Addresses are **not unique**: two accounts may use one email, so setting an address never
  reveals another account.
- The email is visible only to its user, is part of the export, and is erased on deletion
  (E1 profile work). It is never logged.

### Codes

- 6 decimal digits from `secrets.randbelow`, valid 10 minutes, at most 5 wrong tries, then
  void. A new code for the same purpose and user replaces the old one; a used code is
  deleted.
- Codes live in Redis only, as SHA-256 of `purpose | user id | code`, with the try counter
  and a TTL of 10 minutes. Purposes: `verify_email` and `reset_password`. No table and no
  migration is needed for them, and a Redis loss only means "ask for a new code".
- Input accepts Persian and Arabic-Indic digits and spaces; comparison is constant-time.

### Reset flow

1. `POST /v1/auth/recover/request {phone}` always answers 202 with no body. The server
   looks the number up through `auth_recovery_lookup(phone)`, which now returns
   `(user_id, email)` only for a non-deleted account with a verified email. When there is
   one, it creates a code and sends it in a background task after the response, so neither
   the answer nor its timing reveals whether the number has an account or an email.
2. `POST /v1/auth/recover {phone, code, new_password, device}` checks the code, sets the
   password, revokes every session, opens a session for the calling device and returns
   `{tokens, user}`. A notice goes to the email. A wrong, expired or missing code answers
   401 `invalid_credentials` and counts toward the per-number lockout.

### Mail transport

- `OPENDONG_MAIL_BACKEND` is required: `smtp` or `console`. The server refuses to start
  without it.
- `smtp`: `OPENDONG_SMTP_HOST`, `OPENDONG_SMTP_PORT`, `OPENDONG_SMTP_USERNAME`,
  `OPENDONG_SMTP_PASSWORD_FILE`, `OPENDONG_MAIL_FROM`, and `OPENDONG_SMTP_TLS`
  (`starttls` by default, or `tls`; plain text is not offered). It is sent with the
  standard library's `smtplib` in a worker thread, with a 10-second timeout. The provider is
  chosen at deployment (E14).
- `console`: for development only. It prints the message to standard output, and the
  server logs a warning at startup that codes are being printed.
- Messages are short plain text in Persian and English: the code, how long it is valid,
  and "ignore this if you did not ask". They contain no links. A send failure is logged
  without the address or the code; the user simply asks again.

### Rate limits (replace the recovery rows of ADR-0002)

| Action | Limit |
| --- | --- |
| Reset request: per number / per IP | 3 / 10 per hour |
| Reset confirm (`/v1/auth/recover`): per number | the login lockout of ADR-0002 |
| Email set (`PUT /v1/me/email`): per user | 3 per hour |
| Email verify: per user | 10 per hour (on top of the 5 tries per code) |

Redis errors answer 503 `unavailable` (fail closed), as in ADR-0002.

### Database changes to `0002_auth` (not yet applied anywhere)

- `users`: drop `recovery_hash`; add `email text`, `email_verified_at timestamptz`,
  `pending_email text`. The live-account check no longer needs a recovery hash.
- `auth_signup(phone, password_hash, display_name)` loses its recovery argument.
- `auth_recovery_lookup(phone)` returns `(user_id, email)` of a non-deleted account whose
  email is verified, or no row. Ownership, `search_path`, `REVOKE` and grants stay as in
  ADR-0002.
- `POST /v1/me/recovery-code` is removed from the contract.

## Consequences

- Users no longer have to keep a code safe. Reset works as long as they can read their
  email, which is what most people expect.
- Whoever controls the user's mailbox can reset the password. Mitigations: the code is
  short-lived and limited, a reset revokes every other session, and both a reset and an
  email change send a notice to the email.
- A user without a verified email (who left the app during the email step, or whose mail
  never arrived) cannot reset a forgotten password. The app asks again at every login
  until it is done.
- The server needs a working mail transport in production. An operator must configure
  one; a missing setting stops the server instead of failing silently.
- Email addresses are new personal data: visible only to the user, exported, erased on
  deletion and never logged.

## Alternatives considered

- **Keep the recovery code** (ADR-0002): no outside dependency, but users lose such codes.
  Rejected by the maintainer.
- **Both recovery code and email**: two reset paths double the attack surface and the
  screens. Not worth it before launch.
- **Magic link instead of a code**: needs a public URL and deep links, and links in mail
  train users to click links. A typed code works the same on every client.
- **Unique email per account**: would allow email login later, but `PUT /v1/me/email` would
  then reveal whether an address belongs to another account. Not needed for reset.
- **Codes in a database table**: needs RLS and another `SECURITY DEFINER` function for the
  pre-auth path. Redis already holds short-lived security state with TTLs.

## Amendment 2026-11-24

From the security review of the implementation. Where it differs from the text above, this
section wins.

- `PUT /v1/me/email` **always** needs `current_password`, also for the first address (403
  `wrong_password`, shared per-user lockout). Without it, whoever holds an access token of an
  account with no verified email could set their own address, verify it and reset the
  password, taking over the account.
- An outstanding reset code is deleted when the password is changed, a new email is
  verified or the password is reset.
- Reset confirm (`/v1/auth/recover`) is also limited per IP: 20 per 5 minutes. A successful
  reset clears the per-number login lockout.
- The `console` mail backend is refused at startup unless `OPENDONG_DEBUG=true`.

## Amendment 2026-12-03

Where it differs from "Messages are short plain text" above, this section wins.

- Each message is `multipart/alternative`: the same short plain text as before, plus an HTML
  part in the app's theme (right-to-left, light and dark colours).
- Still no links, and nothing is loaded from outside: no remote images, fonts or tracking.
  The only image is the logo, carried inside the message and referenced with `cid:`.
- Only the code is inserted into a message; no name, number or address.
