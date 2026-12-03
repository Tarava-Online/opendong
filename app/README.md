# Dongino app (Flutter, Android)

Themed, RTL-first app: accounts, profile, groups and events. Design tokens:
`../docs/design/tokens.md`.

## Requirements

Flutter 3.44 (stable), JDK 21, Android SDK (`ANDROID_HOME`). No emulator is needed
for the checks below.

## Run and test

```sh
cd app
flutter pub get          # also generates lib/l10n/gen (git-ignored)
flutter analyze
flutter test             # unit, theme, widget and golden tests
flutter test --update-goldens   # only when the look changed on purpose
```

## Build-time configuration

Copy `env.example.json` to e.g. `env.dev.json` (git-ignored via `env.*.json`) and set
`API_BASE_URL` to your own server. Pass it to every run/build:

```sh
flutter run --flavor foss --dart-define-from-file=env.dev.json
```

`MAP_TILE_URL` is the `https://` `{z}/{x}/{y}` template of the map picker; empty or
unset means the public OpenStreetMap server (read its tile usage policy before shipping
to many users). The tile server learns which area a user looks at. Tiles from the public
OpenStreetMap server are cached in the app's private cache directory, as its policy
requires (HTTP cache headers, 7 days without them, at most about 50 MB), and deleted when
the session ends; tiles from any other server are not cached.

`MAP_SEARCH_URL` is the `https://` address of the map picker's place search, a server
with the [Nominatim search API](https://nominatim.org/release-docs/latest/api/Search/).
Empty or unset means the public `https://nominatim.openstreetmap.org/search`; an
unusable value (not `https://`, no host) hides the search field. Redirects are not
followed. The geocoder receives the search text, the app language, the client's IP
address and a User-Agent naming the app; it never receives the API token, our headers
or the user's position. The public server's
[usage policy](https://operations.osmfoundation.org/policies/nominatim/) allows light
use only: the app searches only on submit, never while typing, at most once a second.
Run or rent your own geocoder before shipping to many users.

The map picker asks for the location permission to move the map to the user (Android's
own location service, no Google Play services). The position is not stored or sent to
the Dongino server; the tile server still learns which area is then shown.

Push notifications use [UnifiedPush](https://unifiedpush.org/), with no Google service:
the phone needs a distributor app such as ntfy, set to a server the operator allows
(see [ADR-0008](../docs/adr/0008-push-notifications.md)). The user turns them on per
device in the profile screen, which also asks for the notification permission. The
notification text is fixed and carries no content.

Shared files of an event ([ADR-0009](../docs/adr/0009-event-shared-files.md)) are
downloaded only when tapped and saved to Pictures, Music or Download, in a `Dongino`
folder, through MediaStore. Only Android 9 and older ask for the storage permission.
Photos are picked with the system's document picker, not the photo picker, and the app
asks for `ACCESS_MEDIA_LOCATION` so that they keep the place they were taken; Android
can still remove it, depending on the version and where the photo was picked from.

An empty `API_BASE_URL` shows a "server not configured" banner in debug builds.
Anything compiled into an APK can be read by whoever has the APK: never put a secret
in the env file.

## Run against a development server over adb

For an emulator or a USB device and a server listening on the development machine,
forward the API port and the object-store port (avatar URLs point at it):

```sh
adb reverse tcp:8000 tcp:8000
adb reverse tcp:3900 tcp:3900
```

Create `env.dev.json` (untracked: `env.*.json` is git-ignored):

```json
{"API_BASE_URL": "http://127.0.0.1:8000"}
```

then `flutter run --debug --flavor foss --dart-define-from-file=env.dev.json`.

Plain `http://` works only in **debug** builds and only for `127.0.0.1` and
`localhost` (`android/app/src/debug/res/xml/network_security_config.xml` and
`AppConfig.usableBaseUrl`). Every other address, and every release build, needs
`https://`; the app treats a refused address as "server not configured".

## Flavors

| flavor | purpose |
| --- | --- |
| `foss` | no Google services |
| `play` | Google Play build (FCM arrives in a later epic) |
| `bazaar` | Cafe Bazaar build: the only one with in-app purchases (ADR-0011) |

All use `io.github.opendong.dongino`; debug builds add `.debug` and the label
«دونگینو دیباگ».

The `bazaar` flavor adds the Poolakey billing library (Apache-2.0, `bazaarImplementation`
only, fetched from JitPack for that group alone), the `PAY_THROUGH_BAZAAR` permission and
a Kotlin bridge (`src/bazaar/.../BillingBridge.kt`, channel `dongino/billing`). `foss` and
`play` get a no-op bridge and neither the library nor the permission. Build it with
`--dart-define=BILLING=bazaar`, which turns on the purchase screen (profile → paid
features); without the define, or in another flavor, there is no way to buy.
`tool/build_release.sh --flavor bazaar` does both. Purchase tokens are never stored on
the phone: a purchase the server has not confirmed is restored from Bazaar's own record.

```sh
flutter build apk --debug   --flavor foss --dart-define-from-file=env.example.json
flutter build apk --debug   --flavor play --dart-define-from-file=env.example.json
flutter build apk --release --flavor foss --dart-define-from-file=env.dev.json
flutter build apk --debug   --flavor bazaar --dart-define=BILLING=bazaar --dart-define-from-file=env.example.json
```

## Event chat (phase 1: text, delete, realtime)

Each event has a chat, opened from the «گفت‌وگو» tab of the event screen
(`/events/:eventId/chat`). The client is the reusable package
`packages/chat_kit` (ADR-0010); the app only supplies what the package asks for,
in `lib/chat/`:

| file | what it is |
| --- | --- |
| `chat_transport.dart` | `ChatTransport` on the app's Dio client (so the auth interceptor adds the bearer token and refreshes it). Every HTTP failure becomes a `ChatFailure`; no token or text is ever put in a URL |
| `chat_socket.dart` | `wss://<api host>/v1/chat/ws` on the kit's `WebSocketChannelFactory`. The one-time ticket is requested over HTTPS and sent in the first frame |
| `chat_auth.dart` | `ChatAuth`: user id, `sessionEnded`, `refresh()` through the interceptor |
| `chat_providers.dart` | Riverpod: `chatSessionProvider` (one socket manager per signed-in session), `chatControllerProvider` (one `ChatController` per `ConversationRef(tenantId: groupId, kind: 'event', subjectId: eventId)`) |
| `chat_strings.dart`, `chat_theme.dart` | `ChatStrings` from the ARB files (Persian first, Jalali dates) and a `ChatTheme` from the app's tokens, light and dark |

The screen is `lib/features/chat/event_chat_screen.dart`.

Seams:

- **`chatStoreProvider`** is the one place that decides where messages and the
  outbox are kept. Phase 1 returns `MemoryChatStore`: nothing is written to disk
  and the queue does not survive a restart. The encrypted store (E8-5c) replaces
  this provider only; call `store.conversationsWithOutbox()` at start-up there to
  resume queued sends.
- **`chatCacheEvictorProvider`** is a no-op until images (phase 2).
- **`chatSocketFactoryProvider`** is what tests override.

The session ends in three ways (logout, expiry or revocation, account
deletion), all of which move `authControllerProvider` out of `signedIn`.
`chatSessionProvider` watches that, so the socket is closed, the controllers are
told the session is over and the store is wiped without changing those paths.
The chat never logs or prints message text, names or drafts.

## Release signing

Copy `android/key.properties.example` to `android/key.properties` (git-ignored) and fill
in your keystore path, passwords and alias. Without that file the release build is
signed with the debug key and Gradle prints a warning, so such an APK is for local
testing only. Never commit a keystore or `key.properties`.

## Release builds

Release APKs must be signed with the project's release key; the build tooling refuses
to fall back to the debug key.

**Local.** Create the key once (keep the output directory outside the repository):

```sh
tool/make_release_key.sh ~/dongino-release-key   # prints the SHA-256 fingerprint
tool/build_release.sh --key-properties ~/dongino-release-key/key.properties \
  --env-file env.prod.json --flavor all --out dist
```

`env.prod.json` is a dart-define file with an `https://` `API_BASE_URL`. The script
verifies each APK with `apksigner`, rejects the Android debug certificate and writes
`dist/dongino-<version>-<flavor>.apk` plus `dist/SHA256SUMS`.

**CI.** `.github/workflows/release.yml` runs on a `v*` tag push (builds, then creates a
GitHub release with the APKs and `SHA256SUMS`) and on manual dispatch (builds and
uploads the `dongino-release` artifact only). It needs these secrets in the protected
`release` environment (a maintainer approves each run; only `main` and `v*` tags may use it):
`ANDROID_KEYSTORE_B64`, `ANDROID_KEYSTORE_PASSWORD`, `ANDROID_KEY_ALIAS`,
`ANDROID_KEY_PASSWORD` and `APP_API_BASE_URL`. `APP_MAP_TILE_URL` and
`APP_MAP_SEARCH_URL` are optional secrets of the same environment; they become
`MAP_TILE_URL` and `MAP_SEARCH_URL`. `tool/make_release_key.sh` prints the exact
`gh secret set` commands that load them from the generated files (add `--env release`).
The build fails early if one is empty.

**Check the fingerprint.** Compare the signer of a downloaded APK with the fingerprint
published by the maintainers:

```sh
apksigner verify --print-certs dongino-<version>-foss.apk | grep 'SHA-256 digest'
sha256sum -c SHA256SUMS
```

## Fonts and icons

Vazirmatn, IBM Plex Sans Arabic and Material Symbols are bundled in `assets/fonts/`
together with their licences (SIL OFL 1.1 / Apache 2.0). Nothing is loaded from the
network. Add icons as `const IconData` in `lib/theme/app_icons.dart` so release builds
can tree-shake the icon font.
