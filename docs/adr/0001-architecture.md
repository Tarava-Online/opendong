# 0001. Architecture and technology baseline

- Status: Accepted
- Date: 2026-11-24

## Context

Open Dong (Dongino) is an open-source Android app and a self-hostable server for splitting
the costs of friend gatherings. It handles money, phone numbers, photos, chat and live
location, and the repository is public from the first commit. Anyone must be able to run
their own server, so the stack has to be small, well known and free of required
proprietary services. See `docs/epic-plan.md` sections 4 to 6 and `docs/threat-model.md`.

## Decision

- **Monorepo.** One repository with `app/`, `server/`, `contract/openapi.yaml`, `docs/`
  and `tool/`.
- **Contract first.** `contract/openapi.yaml` is the single source of the API. The server
  has a conformance test; the app uses a hand-written dio client.
- **App.** Flutter, Android only (minSdk 26), Material 3, RTL first. State with Riverpod.
  Local cache with drift on SQLCipher, key in the Android Keystore. Fonts bundled.
- **Flavors.** `foss` (no Google services, UnifiedPush) and `play` (adds FCM in E6).
  Application id `io.github.opendong.dongino` for both; debug builds add `.debug`.
- **Server.** FastAPI, SQLAlchemy 2, Alembic.
- **Database.** Postgres 16. Row-level security on every group and event table, with a
  non-owner application role, `FORCE ROW LEVEL SECURITY`, and `NULLIF` guards on session
  variables so an empty string never matches.
- **Redis** for rate limits and WebSocket fan-out.
- **Media.** S3-compatible object store accessed with presigned URLs of at most 5 minutes
  and random UUID keys.
- **Realtime.** WebSocket for chat and live location.
- **Push.** A server-side `Notifier` interface: UnifiedPush in `foss`, FCM in `play`.
  Payloads are content-free ("open event X").
- **Maps.** flutter_map with a configurable tile URL.
- **SMS.** A pluggable `SmsProvider` interface; a console provider for development.
- **Money.** Integer minor units only, never floating point.
- **Licence.** AGPL-3.0-or-later for the whole monorepo.
- **CI.** GitHub Actions. Only GitHub-owned actions (`actions/*`), each pinned to a full
  commit SHA. `tool/ci.sh` runs the same gates locally.
- **Configuration.** Build-time values come from untracked env files locally and from CI
  secrets or variables in releases; the repo ships only placeholder examples. Server
  settings come from environment variables or secret files.

## Consequences

- One pull request can change contract, server and app together, and CI can check them
  together.
- RLS protects data even when a service check is forgotten, but every new table needs a
  policy and a test, and migrations need the app role's grants reviewed.
- Android-only keeps the app small; iOS users are not served.
- Two flavors mean two push paths to test; E0 ships them as empty shells.
- Self-hosters must run Postgres, Redis and an object store; the self-hosting guide (E14)
  has to make this simple.
- Values compiled into the APK are public; no secret may be built into the app.
- AGPL requires anyone running a modified server to publish their changes. Some companies
  will avoid the project because of it.
- Allowing only GitHub-owned actions limits convenience but removes a large supply-chain
  risk.

## Alternatives considered

- **App framework:** native Kotlin with Jetpack Compose (better platform fit, but no path
  to iOS and a second UI stack to maintain); React Native (a large JavaScript dependency
  tree is a bigger supply-chain surface). Flutter was chosen for RTL and Persian text
  support and one codebase.
- **State management:** Bloc (more boilerplate); Provider (superseded by Riverpod).
- **Backend:** Django (heavier, tied to its own ORM and patterns); Node with NestJS (no
  strong reason over Python here); Go (fast, but slower to iterate on this domain).
  FastAPI fits an OpenAPI contract-first workflow.
- **Database isolation:** checks only in the service layer (one missed check is an IDOR);
  a schema or database per group (operationally heavy for a small self-hosted install).
  RLS adds a second enforcement layer at low cost.
- **Cache and fan-out:** an in-process cache (does not support WebSocket fan-out across
  workers).
- **Media:** files in Postgres or on the app server disk (hard to scale and back up); a
  proprietary cloud store (breaks self-hosting).
- **Push:** FCM only (simplest, but every notification passes through a Google service and
  `foss` could not work); polling (battery cost, delay). UnifiedPush plus FCM with
  content-free payloads keeps a provider from seeing financial data.
- **Maps:** a proprietary maps SDK (key and tracking concerns, not usable in `foss`).
- **Money:** floating point or decimal strings (rounding errors in split calculations).
- **Licence:** GPL-3.0 for the app and AGPL for the server (more complex); Apache-2.0
  (allows closed hosted forks).
- **CI actions:** third-party actions pinned by tag (tags can be moved).
- **Configuration:** committed config files (leaks deployment details in a public repo).
