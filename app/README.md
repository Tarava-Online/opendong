# Dongino app (Flutter, Android)

Empty, themed, RTL-first shell. Design tokens: `../docs/design/tokens.md`.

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

An empty `API_BASE_URL` shows a "server not configured" banner in debug builds.
Anything compiled into an APK can be read by whoever has the APK: never put a secret
in the env file.

## Flavors

| flavor | purpose |
| --- | --- |
| `foss` | no Google services |
| `play` | Google Play build (FCM arrives in a later epic) |

Both use `io.github.opendong.dongino`; debug builds add `.debug` and the label
«دونگینو دیباگ».

```sh
flutter build apk --debug   --flavor foss --dart-define-from-file=env.example.json
flutter build apk --debug   --flavor play --dart-define-from-file=env.example.json
flutter build apk --release --flavor foss --dart-define-from-file=env.dev.json
```

## Release signing

Copy `android/key.properties.example` to `android/key.properties` (git-ignored) and fill
in your keystore path, passwords and alias. Without that file the release build is
signed with the debug key and Gradle prints a warning, so such an APK is for local
testing only. Never commit a keystore or `key.properties`.

## Fonts and icons

Vazirmatn, IBM Plex Sans Arabic and Material Symbols are bundled in `assets/fonts/`
together with their licences (SIL OFL 1.1 / Apache 2.0). Nothing is loaded from the
network. Add icons as `const IconData` in `lib/theme/app_icons.dart` so release builds
can tree-shake the icon font.
