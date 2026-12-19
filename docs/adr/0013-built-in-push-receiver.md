# 0013. A built-in receiver for push notifications

- Status: Accepted
- Date: 2026-12-07 (design approved by the owner on 2026-12-03)
- Amends: [0008](0008-push-notifications.md) ("a user without a distributor app gets no
  notifications; there is no other fallback")
- Amended 2026-12-16: an optional instant mode with a foreground service (see "Instant mode"),
  and one notification per category instead of one in all.

## Context

ADR-0008 needs a second app (a UnifiedPush distributor such as ntfy) with one setting changed in
it. Most people will not do that, and the Cafe Bazaar build may not ask them to install another
app. Google services are not an option in the `foss` and `bazaar` builds, and the server and push
server must keep working when only the domestic network is up.

## Decision

The app can be its own distributor. The sender, the payload, the subscription API, the allowed
endpoints and the database stay exactly as ADR-0008 has them.

### Server and API

The operator may name one of the allowed origins as their own push server with
`OPENDONG_PUSH_APP_ORIGIN`. A value that is not in `OPENDONG_PUSH_ALLOWED_ORIGINS` stops the
start. `GET /v1/me/push` then also returns `app_server`, that origin; otherwise the field is left
out. The app cannot tell by itself which allowed server is the operator's, and it must not poll a
public one. Without `app_server` the app behaves as in ADR-0008. There is no migration.

### Registration

The app makes a topic (`up` and 12 random letters and digits from a secure random source) and a
Web Push key pair with an auth secret, and subscribes with the endpoint
`<app_server>/<topic>?up=1`. Origin, topic and keys are kept in secure storage under their own
names, apart from the session. They are removed when the user turns notifications off, logs out,
deletes the account, the session expires, a new login happens, or the server stops naming that
`app_server`. A changed `app_server` means a new topic and new keys.

### Receiving

A periodic job (AndroidX WorkManager, every 15 minutes at most, only with a network), and one
check when the app is opened or comes back, read
`GET <app_server>/<topic>/json?poll=1&since=<time of the newest message read, or "all">`.

- The job holds no token and has no access to the API client or the session (a test checks its
  imports, as for ADR-0008).
- `https` only, no redirects, a 10 second connect and 20 second total timeout, at most 256 KiB
  of one answer (the complete lines of it).
- Messages are dropped without a word when they are not for the topic, were read before, are
  larger than 4096 bytes, cannot be decrypted (RFC 8291) or are not a valid ADR-0008 payload.
- One generic notification is shown for the newest valid message of each category: updates
  (finalized events and payments), chat messages (`chat_message`) and shared files
  (`event_files`). Each category has its own Android channel and notification id, so that each
  can be muted and none replaces another. A read that is asked for while one runs is done once
  more after it.
- A job that finds no stored subscription cancels itself.

### Instant mode (2026-12-16)

While the built-in receiver is in use, the user may switch on "instant notifications". It is off
by default and per device.

- A foreground service keeps one WebSocket open: `wss://<app_server host>/<topic>/ws`, with no
  headers of the app and no token. Like the read, it follows no redirect. ntfy's HTTP streams
  (`/<topic>/json`, `/<topic>/sse`) are not used: a CDN in front of the push server was measured
  to buffer them, while it passes the WebSocket.
- A frame only says that it is time to read. `open` (after every connect) and `message` frames
  of the own topic start the same read as above; nothing from a frame is shown or trusted.
  Frames that are not text or are over 16 KiB are ignored.
- No frame for 3 minutes (the server sends a keepalive about every 45 seconds), an error or a
  close: reconnect after 5 seconds, doubling to at most 10 minutes, with up to 20 percent
  jitter. The delay starts over after a connection that lived 2 minutes, and when the network
  comes back.
- The service watches the default network. When one becomes available, a running wait ends at
  once; an open connection is kept unless it has been silent for more than 60 seconds. However
  often the network changes, connects are at least 5 seconds apart.
- The connection is Dart code in a Flutter engine without a screen. Like the job, it has no
  access to the API client or the session.
- The service type is `specialUse`. `dataSync` is stopped after 6 hours a day and may not be
  started from `BOOT_COMPLETED` since Android 15, and `remoteMessaging` is meant for carrying
  text messages from one device to another. Google Play reviews a `specialUse` declaration.
- The service comes back after a reboot, after an app update and when the app is opened. It
  ends when instant mode or notifications are switched off, with the session, and when the
  subscription is gone or has another topic.
- The periodic job stays scheduled as the fallback.

### Choosing

Without a distributor app the built-in receiver is used without asking. With one, the user picks:
the app (instant) or Dongino itself (delayed). A phone already subscribed through a distributor
app is not moved. The settings say that delivery can be 15 minutes or more late and that a
battery restriction can stop it. The app does not ask to be exempted from battery optimization.
The Bazaar build never asks for another app: it hides the setting when nothing can deliver.

## Consequences

- Without instant mode delivery is not instant. Android stretches periodic work to hours when
  the phone is idle, and the battery savers of some makers, or a force stop, end it until the app
  is opened.
- Instant mode costs a permanent notification and more battery. Some makers stop foreground
  services anyway, and a phone in deep sleep can notice a dead connection late.
- With instant mode the push server (and a CDN in front of it) sees a constant connection from
  the phone: its address, every change of it and when the phone is online. The privacy text must
  say so.
- With instant mode every phone holds one subscription open. ntfy limits the open subscriptions
  per client address, and phones behind one mobile-network address share it. Behind a CDN ntfy
  sees the CDN's addresses unless it is set up to read the client's address from a header it can
  trust. The operator must make the limit fit the number of users, in both cases.
- While notifications are on without a distributor app, the phone contacts the push server about
  every 15 minutes, so that server (and a CDN in front of it) sees its address and the times.
  The privacy text must say so.
- A message older than the push server's cache time is lost; the deploy kit keeps 24 hours, which
  matches the sender's `TTL`.
- Whoever knows the topic can read the encrypted messages and publish to it. What they publish
  cannot be encrypted for this phone without its keys, which only the phone and the server hold,
  so it is ignored.
- A session revoked from another device keeps polling until the app is next opened. The server
  sends it nothing any more.
- New Android permissions come with WorkManager: `RECEIVE_BOOT_COMPLETED`, `WAKE_LOCK`,
  `ACCESS_NETWORK_STATE`, `FOREGROUND_SERVICE` and `FOREGROUND_SERVICE_SHORT_SERVICE`. Instant mode
  adds `FOREGROUND_SERVICE_SPECIAL_USE` and declares `FOREGROUND_SERVICE`,
  `RECEIVE_BOOT_COMPLETED` and `ACCESS_NETWORK_STATE` itself. The app starts no foreground service unless instant mode is on.

## Alternatives considered

- **FCM.** Needs Google services and does not work in the `foss` and `bazaar` builds.
- **Asking for the battery-optimization exemption.** Left for later; many users would refuse and
  stores limit who may ask.
