# Contributing

Thank you for helping with Open Dong. This file explains how to set up a development
environment and how changes are reviewed.

## Development setup

The app (`app/`) and the server (`server/`) have their own READMEs with setup steps. They
are added in later epics. Until then, the repository only holds the spec, the API contract
and the tooling.

## Developer Certificate of Origin (DCO)

We use the Developer Certificate of Origin instead of a contributor licence agreement. By
signing off a commit, you certify that you wrote the change or have the right to submit it
under the project's licence. The full text is at
<https://developercertificate.org>.

Sign off every commit with `-s`:

```sh
git commit -s -m "feat: add group ledger view"
```

This adds a `Signed-off-by:` line with your name and email address.

## Commit messages and pull requests

- Use [Conventional Commits](https://www.conventionalcommits.org): `feat:`, `fix:`,
  `docs:`, `chore:`, `test:`, `ci:`, `refactor:`.
- Keep one pull request per change. A change should be small enough to review in one sitting.
- We squash-merge pull requests, so the pull request title becomes the commit message on
  `main`. Write it as a Conventional Commit.

## Git hooks and secret scanning

Enable the shared pre-commit hook once per clone:

```sh
git config core.hooksPath tool/git-hooks
```

The hook runs [gitleaks](https://github.com/gitleaks/gitleaks) on staged changes. Install
gitleaks first. CI runs the same checks.

## CI

GitHub Actions runs five gates: `secrets` (gitleaks on the full history), `server` (ruff,
pytest, bandit, pip-audit, semgrep), `deps` (osv-scanner on the lock files), `app`
(`flutter analyze` and `flutter test`) and, on `main` only, `apk` (a debug build). Each job
calls `tool/ci.sh`, so you can run exactly the same gates locally:

```sh
export OPENDONG_TEST_DATABASE_URL='postgresql+asyncpg://<user>:<password>@127.0.0.1:<port>/<name>_test'
tool/ci.sh all          # secrets, server, deps, app
tool/ci.sh server       # a single gate
tool/ci.sh all --apk    # also build the debug APK
```

The script prints a summary table and exits non-zero if any gate failed. It does not start
a database for you: the server tests need a disposable local Postgres (see
`server/README.md`). Flutter is taken from `PATH` or `$FLUTTER_ROOT/bin`;
`tool/install/flutter.sh` installs the pinned SDK. gitleaks and osv-scanner are downloaded
on first use by `tool/install/*.sh`, which verify a pinned SHA-256 before installing.
Semgrep needs network access and is skipped with a warning when offline
(`CI_SKIP_SEMGREP=1` skips it explicitly).

## Secrets and deployment details

Never commit secrets or deployment details. That includes hosts, domains, server paths,
API keys, signing keys and provider credentials. Put them in untracked env files (for
example `env.<name>.json`, which is ignored by git) or in CI secrets. Use placeholders such
as `https://api.example.org` in examples and documentation. The one exception is the
project's public website address in the README; API and storage addresses stay out.

Private gitleaks patterns can go in `.gitleaks.local.toml`, which is ignored by git and
is also checked by the hook when it exists.

## Money

Money is stored as integer minor units only (for example, rials or cents as an integer).
Never use floating-point numbers for amounts, shares or balances.
