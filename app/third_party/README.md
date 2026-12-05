# third_party

## sqlite3mc: SQLite3 Multiple Ciphers (vendored, built from source)

Used by the encrypted chat store (`lib/chat/store/encrypted_chat_store.dart`,
ADR-0010 "Local store and erasure") through `package:sqlite3`.

| | |
| --- | --- |
| Project | SQLite3 Multiple Ciphers (utelle/SQLite3MultipleCiphers) |
| Version | 2.7.1, based on SQLite 3.54.1 |
| What is vendored | `sqlite3mc/sqlite3mc_amalgamation.c` and `.h`, `sqlite3.h`, `sqlite3ext.h` |
| Release zip sha256 | `d6bc59678e015c5ac6d3ec5d7b657c351230b36c8052b185e446c9d52ba01af0` |
| Checksums of the vendored files | `sqlite3mc/SHA256SUMS` (`cd sqlite3mc && sha256sum -c SHA256SUMS`) |
| Licences | `sqlite3mc/LICENSE` (MIT), `sqlite3mc/THIRD_PARTY_NOTICES.md`, `sqlite3mc/licenses/` (Apache-2.0, BSD-2-Clause botan, BSD-3-Clause sha2, CC0-1.0, ISC libsodium, MIT bearssl / libaegis / miniz, public domain md5) |

No binary is downloaded at build time: `pubspec.yaml` selects `source: source`
for `package:sqlite3`, so the hook compiles this C file (F-Droid safe).

### How the build is configured (and the temporary pin)

`pubspec.yaml` has a `hooks: user_defines: sqlite3:` block with
`source: source`, `path: third_party/sqlite3mc/sqlite3mc_amalgamation.c` and an
explicit `defines` list with `default_options: false`.

- **The pin `sqlite3: ">=3.0.0 <3.6.0"` (resolves to 3.5.2) is TEMPORARY.**
  Flutter 3.44.6 pins `meta` 1.18.0 and `sqlite3` 3.6.0 or later needs
  `record_use ^1.0.0`, which needs `meta ^1.19.0`, so `^3.9.2` does not resolve.
  Lift the pin (back to `^3.9.2`) when the Flutter SDK's `meta` pin allows it,
  and delete the `defines` list at the same time (see below).
- The commander's spike used `sqlite3` **3.9.2 with the default defines**. That
  is the configuration verified there; 3.5.2 with the list below is what this
  app builds and tests today.
- The explicit list is the 3.5.2 default list (`hook/`'s `description.dart`,
  `_defaultDefines`) minus `SQLITE_ENABLE_BATCH_ATOMIC_WRITE`, which SQLite3
  Multiple Ciphers rejects at compile time (`#error ... would be spilled to disk
  unencrypted`). `additional_flags` cannot undefine it: the hook puts flags
  before the `-D` defines on the compiler command line, so a `-U` there loses.
  On an upgrade of `package:sqlite3`, compare the new default list with this one.
- FTS5 is compiled in (it is in the defaults) but the store must never create an
  FTS or other virtual table: `secure_delete` does not scrub their shadow tables.

### How to bump the amalgamation

1. Download the new `sqlite3mc-<version>-amalgamation.zip` release from the
   SQLite3 Multiple Ciphers GitHub releases, on a machine you trust, and record
   the sha256 of the zip.
2. Replace the four vendored files and the licence files (`LICENSE`,
   `THIRD_PARTY_NOTICES.md`, `licenses/`) from the same release; regenerate
   `SHA256SUMS`; update the version and sha256 above.
3. `flutter pub get`, then `flutter test test/chat/store`: it checks
   `PRAGMA cipher`, wrong and missing keys, plaintext refusal, and the erasure
   scan with its negative controls.
4. Commit as `build(app): vendor SQLite3 Multiple Ciphers <version> amalgamation`.

### Android CI steps NOT done here (the commander runs them)

The host build through the hook is verified (`flutter test`). Android is not.
Before a release that contains the encrypted store:

1. Build the `foss` and `play` release APK/AAB on CI and check the build log:
   **no download** of a native binary (`github.com/simolus3/sqlite3.dart/releases`
   must not appear) and the C file is compiled for every shipped ABI
   (`armeabi-v7a`, `arm64-v8a`, `x86_64`; `x86` if shipped) at `minSdk` 26.
2. Unzip the artifact: `lib/<abi>/libsqlite3.so` exists for each ABI.
3. On a real device, a debug or profile build: open the chat once and confirm
   `PRAGMA cipher` is non-empty (the store refuses to open otherwise, so a chat
   that opens proves it) and that `chat/chat.db` in the app's private directory
   does not start with `SQLite format 3`.
4. 16 KB page alignment: run `zipalign -c -P 16 -v 4 app.apk` and check the ELF
   `LOAD` segment alignment of `libsqlite3.so` (`llvm-readelf -l`, `p_align`
   0x4000 or more); add `-Wl,-z,max-page-size=16384` through the hook's
   `additional_flags` if the NDK default is lower.
5. Keystore: the 256-bit database key lives in `flutter_secure_storage` under
   `chat_db_key`. Check on a device that it survives an app restart and is gone
   after sign-out (the store also deletes the database, `-wal` and `-shm`).

### Licence screen

The app has no licence screen (no `LicenseRegistry`, `showLicensePage` or
`AboutListTile` in `lib/`). When one is added, include the SQLite3 Multiple
Ciphers licence, the files in `sqlite3mc/licenses/`, and `package:sqlite3` (MIT).
