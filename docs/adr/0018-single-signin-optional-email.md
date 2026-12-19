# 0018. One sign-in page, optional email, and automatic joining of waiting invites

- Status: Accepted
- Date: 2026-12-19

## Context

Signing up took two screens (sign-in and sign-up), a mandatory email step before the app opened
(ADR-0003, enforced by the app only) and then a start page that led with creating a group. In
practice a person who had been invited by a friend, by number (ADR-0004), still had to find the
invitation, and many people ended up creating a second group next to the one they were meant to
join. The mandatory email also kept people out of the app before they had seen anything of it.

The server already behaves the way a single page needs: `POST /v1/auth/login` answers `401
invalid_credentials` the same way for a wrong password and for an unknown number, and
`POST /v1/auth/signup` answers `409 phone_unavailable` when the number has an account. Nothing in
the server or the contract has to change.

## Decision

We will make sign-in and sign-up one page, `/login`, with a phone number and a password. The
button always tries to sign in. When the answer is `invalid_credentials` the page says that the
number or the password is not right and offers "create an account with this number", which opens
the same card with a name and a password confirmation and signs up with the same number and
password. It never guesses which of the two cases it is, because the server must not reveal it. If
sign-up answers `phone_unavailable`, the page says that the number is already registered, links to
password recovery and goes back to signing in. `/signup` forwards to `/login`.

We will make the email optional. The app no longer holds a signed-in user on the email page; that
page is an ordinary one, reached from the profile and from a dismissible card on the events home
("add an email so you can recover your password"). "Later" hides the card for 7 days; the time is
kept in the device's secure storage next to the other session values and dropped with the session.
This amends ADR-0003: the requirement of a verified email was only ever enforced by the app, and
it is removed. Without a verified email there is no way to recover a forgotten password, and the
sign-up card, the recovery page and the security page say so in plain words.

We will accept the phone invites that wait for the number of a NEW account automatically, once,
right after sign-up and only then. The invites are read with the existing `GET /v1/me/invites` and
accepted one by one with the existing accept route; the first error stops the run and is shown.
The first group joined becomes the current one and the app opens on the events with a note; an
account with no waiting invite goes to the start page, which now leads with the invite code and
offers "create a new group" as a secondary action. A person who signs in to an existing account
accepts nothing automatically. This amends ADR-0004: the numbers are not verified (no SMS), so
anyone who registers a number first sees the invites sent to it; that is the same exposure as
accepting the invite by hand, and an invite stays something an admin chose to send to that number.

Inviting by number takes several numbers at once (one per line, or separated by a comma, a Persian
comma, a semicolon or a space). The app checks each one's shape, sends them one by one with the
existing one-number route, and says how many went through and how many entries were not numbers. A
rate limit stops the run and says how many were sent.

## What is NOT decided

- An SMS code for a forgotten password, which would let an account without an email recover. It
  needs a provider, a cost model and its own abuse limits, and comes in a separate ADR. Until then
  an account without a verified email that forgets its password is lost.
- Verifying phone numbers. They stay unverified, as in ADR-0002.
- Whether the server should cap how many invites wait for one number.

## Consequences

- A new person types a number and a password once, and lands in the group that invited them.
- An account made without an email cannot recover its password. The reminder card, shown until an
  email is verified, is the only mitigation; people who dismiss it carry that risk knowingly.
- "Wrong number or password" and "no account yet" look the same to the page, so a mistyped
  password on a real account shows the create button too. Creating then fails with
  `phone_unavailable`, which is answered with the recovery link instead of a second account.
- Auto-join makes the exposure of unverified numbers a little more visible: someone who registers
  another person's number first joins the groups that invited it. Groups should invite numbers they
  know, as before.
- Creating an account has its own server limit (5 per hour per IP), separate from the sign-in
  limits; a person who hits it keeps the create card open and can try again later.

## Alternatives considered

- Keep two pages and a mandatory email. Rejected: it is the friction this decision removes.
- Ask "do you have an account?" first. Rejected: an extra step for everyone, and a person often does
  not remember.
- Ask the server whether the number exists. Rejected: it would reveal who has an account.
- Accept waiting invites on every sign-in. Rejected: an existing account may have left a group, or
  declined an invite on purpose; automatic joining is only a first-step convenience.
- Ask before accepting each waiting invite. Rejected for new accounts: the start page already shows
  them with accept and decline for anyone who would rather decide, and auto-join stops at the
  first error.
