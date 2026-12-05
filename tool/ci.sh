#!/usr/bin/env bash
# Run the CI gates locally. GitHub Actions calls this same script for every gate, so a green
# local run means a green pipeline (apart from runner differences).
#
#   tool/ci.sh [gate...]      gates: secrets server deps app apk all
#   tool/ci.sh all --apk      all gates, plus the debug APK build
#
# Environment:
#   OPENDONG_TEST_DATABASE_URL  required by `server` (a disposable Postgres; not started here)
#   FLUTTER_ROOT                Flutter SDK dir, used when `flutter` is not on PATH
#   TOOL_CACHE                  where tool/install/*.sh keep downloaded tools
#   CI_SKIP_SEMGREP=1           skip semgrep (it needs network for its rule packs)
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
# shellcheck source=tool/versions.env
. "$ROOT/tool/versions.env"

declare -a NAMES=() RESULTS=() TIMES=()

say() { printf '\n==> %s\n' "$*"; }
warn() { printf 'warning: %s\n' "$*" >&2; }

# Put a pinned, checksum-verified tool on PATH via its installer.
use_tool() {
  local bin_dir
  bin_dir="$("$ROOT/tool/install/$1.sh")"
  export PATH="$bin_dir:$PATH"
}

find_flutter() {
  if command -v flutter >/dev/null 2>&1; then return 0; fi
  if [ -n "${FLUTTER_ROOT:-}" ] && [ -x "$FLUTTER_ROOT/bin/flutter" ]; then
    export PATH="$FLUTTER_ROOT/bin:$PATH"
    return 0
  fi
  echo "flutter not found: put it on PATH, set FLUTTER_ROOT, or run tool/install/flutter.sh" >&2
  return 1
}

online() {
  # Cheap reachability probe for the semgrep rule registry.
  timeout 5 bash -c 'exec 3<>/dev/tcp/semgrep.dev/443' >/dev/null 2>&1
}

gate_secrets() {
  use_tool gitleaks
  gitleaks git --config .gitleaks.toml --redact --no-banner .
}

gate_server() {
  if [ -z "${OPENDONG_TEST_DATABASE_URL:-}" ]; then
    echo "OPENDONG_TEST_DATABASE_URL is not set." >&2
    echo "Point it at a disposable local Postgres whose database name ends in _test, e.g." >&2
    echo "  postgresql+asyncpg://<user>:<password>@127.0.0.1:<port>/<name>_test" >&2
    echo "tool/ci.sh does not start Docker for you." >&2
    return 1
  fi
  command -v uv >/dev/null 2>&1 || { echo "uv $UV_VERSION is required (pip install uv==$UV_VERSION)" >&2; return 1; }
  local have
  have="$(uv --version | cut -d' ' -f2)"
  [ "$have" = "$UV_VERSION" ] || warn "uv $have found, CI uses $UV_VERSION"
  (
    cd server
    uv sync --frozen
    uv run ruff check .
    uv run ruff format --check .
    uv run pytest -q
    uv run bandit -q -r app
    uv run pip-audit
  )
  if [ "${CI_SKIP_SEMGREP:-0}" = "1" ]; then
    warn "semgrep skipped (CI_SKIP_SEMGREP=1)"
  elif [ -z "${GITHUB_ACTIONS:-}" ] && ! online; then
    warn "offline: semgrep skipped (its rule packs are fetched from the registry)"
  else
    (cd server && uv tool run "semgrep==$SEMGREP_VERSION" --config p/python --config p/secrets \
      --error --metrics=off .)
  fi
}

gate_deps() {
  use_tool osv-scanner
  osv-scanner scan source -L server/uv.lock -L app/pubspec.lock -L app/packages/chat_kit/pubspec.lock
}

gate_app() {
  find_flutter
  (
    cd app
    flutter pub get
    flutter analyze
    flutter test
  )
  local pkg
  for pkg in app/packages/*/; do
    (
      cd "$pkg"
      flutter pub get
      flutter analyze
      flutter test
    )
  done
}

gate_apk() {
  find_flutter
  (
    cd app
    flutter build apk --debug --flavor foss --dart-define-from-file=env.example.json
  )
}

run_gate() {
  local name="$1" start rc=0
  say "gate: $name"
  start=$SECONDS
  # A child process keeps errexit active inside the gate (it would be ignored in an `||` list)
  # while one failing gate does not abort the remaining ones.
  bash "${BASH_SOURCE[0]}" --run-gate "$name" || rc=$?
  NAMES+=("$name")
  TIMES+=("$((SECONDS - start))s")
  if [ "$rc" -eq 0 ]; then RESULTS+=("PASS"); else RESULTS+=("FAIL"); fi
}

usage() {
  sed -n '2,15p' "$0" | sed 's/^# \{0,1\}//'
}

main() {
  if [ "${1:-}" = "--run-gate" ]; then
    "gate_$2"
    exit 0
  fi
  local want_apk=0
  local -a gates=()
  [ "$#" -gt 0 ] || set -- all
  for arg in "$@"; do
    case "$arg" in
      all) gates+=(secrets server deps app) ;;
      secrets | server | deps | app) gates+=("$arg") ;;
      apk | --apk) want_apk=1 ;;
      -h | --help) usage; exit 0 ;;
      *) echo "unknown argument: $arg" >&2; usage >&2; exit 2 ;;
    esac
  done
  [ "$want_apk" -eq 0 ] || gates+=(apk)

  local seen=" " g
  for g in "${gates[@]}"; do
    case "$seen" in *" $g "*) continue ;; esac
    seen="$seen$g "
    run_gate "$g"
  done

  printf '\n%-10s %-6s %s\n' GATE RESULT TIME
  local i failed=0
  for i in "${!NAMES[@]}"; do
    printf '%-10s %-6s %s\n' "${NAMES[$i]}" "${RESULTS[$i]}" "${TIMES[$i]}"
    [ "${RESULTS[$i]}" = PASS ] || failed=1
  done
  exit "$failed"
}

main "$@"
