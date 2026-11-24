#!/usr/bin/env bash
# Install the pinned osv-scanner release into the tool cache and print its bin directory.
set -euo pipefail
# shellcheck source=tool/install/lib.sh
. "$(dirname "${BASH_SOURCE[0]}")/lib.sh"

VERSION="2.7.1"
ASSET="osv-scanner_linux_amd64"
URL="https://github.com/google/osv-scanner/releases/download/v${VERSION}/${ASSET}"
PINNED_SHA256="fb7dab19a8bd9bbe5c3189f09d4b7ee1820c9553a23bac202648a56efd2f6ee8"
EXPECTED_SHA256="${EXPECTED_SHA256:-$PINNED_SHA256}"

DEST="$TOOL_CACHE/osv-scanner-$VERSION"
if [ -x "$DEST/osv-scanner" ]; then
  announce_bin_dir "$DEST"
  exit 0
fi

mkdir -p "$TOOL_CACHE"
work="$(mktemp -d "$TOOL_CACHE/tmp.XXXXXX")"
trap 'rm -rf "$work"' EXIT

log "downloading osv-scanner $VERSION"
fetch "$URL" "$work/$ASSET"
verify_sha256 "$work/$ASSET" "$EXPECTED_SHA256" || die "refusing to install: checksum mismatch"

mkdir -p "$DEST.partial"
install -m 0755 "$work/$ASSET" "$DEST.partial/osv-scanner"
rm -rf "$DEST"
mv "$DEST.partial" "$DEST"
announce_bin_dir "$DEST"
