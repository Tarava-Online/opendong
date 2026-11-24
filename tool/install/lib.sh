# shellcheck shell=bash
# Shared helpers for tool/install/*.sh. Source this file; do not execute it.
#
# Contract of every installer:
#   - downloads into ${TOOL_CACHE:-$HOME/.cache/opendong-tools}
#   - refuses to extract/use anything whose SHA-256 differs from the pinned value
#     (the pinned value can be overridden with EXPECTED_SHA256, which exists mainly
#     so the refusal path can be tested)
#   - is idempotent: a second run only prints the bin directory
#   - prints the directory containing the tool on stdout (last line); logs go to stderr

TOOL_CACHE="${TOOL_CACHE:-$HOME/.cache/opendong-tools}"

log() { printf '%s\n' "$*" >&2; }
die() { log "error: $*"; exit 1; }

# fetch <url> <dest>
fetch() {
  curl --fail --silent --show-error --location --proto '=https' --tlsv1.2 \
    --retry 3 --output "$2" "$1"
}

# verify_sha256 <file> <expected>
verify_sha256() {
  local file="$1" expected="$2" actual
  actual="$(sha256sum "$file" | cut -d' ' -f1)"
  if [ "$actual" != "$expected" ]; then
    log "SHA-256 mismatch for $(basename "$file")"
    log "  expected: $expected"
    log "  actual:   $actual"
    return 1
  fi
}

# Ending a step with this on stdout lets GitHub Actions put the tool on PATH.
announce_bin_dir() {
  local dir="$1"
  if [ -n "${GITHUB_PATH:-}" ]; then
    printf '%s\n' "$dir" >>"$GITHUB_PATH"
  fi
  printf '%s\n' "$dir"
}
