# tool/

- `git-hooks/pre-commit`: runs gitleaks on staged changes; enable with `git config core.hooksPath tool/git-hooks`.
- `ci.sh`: runs the CI gates (`secrets`, `server`, `deps`, `app`, optional `apk`); the GitHub Actions jobs call the same script.
- `versions.env`: tool versions (uv, semgrep) shared by `ci.sh` and the workflow.
- `install/lib.sh`: helpers shared by the installers (download, SHA-256 check, cache directory).
- `install/flutter.sh`: installs the pinned Flutter SDK into the tool cache after verifying its SHA-256.
- `install/gitleaks.sh`: installs the pinned gitleaks release after verifying its SHA-256 and the release checksum file.
- `make_release_key.sh`: generates a new PKCS12 release keystore, `key.properties` and password files in a directory you choose, and prints the certificate fingerprint and the `gh secret set` commands.
- `build_release.sh`: builds signed release APKs for `foss` and/or `play` from a `key.properties` and a dart-define JSON, verifies the signer is not the debug key, that only the two ARM ABIs are inside and that the size is under the limit, and writes `SHA256SUMS`.
- `install/osv-scanner.sh`: installs the pinned osv-scanner binary after verifying its SHA-256.
