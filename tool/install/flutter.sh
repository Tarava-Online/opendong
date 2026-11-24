#!/usr/bin/env bash
# Install the pinned Flutter SDK into the tool cache and print its bin directory.
set -euo pipefail
# shellcheck source=tool/install/lib.sh
. "$(dirname "${BASH_SOURCE[0]}")/lib.sh"

VERSION="3.44.6"
ASSET="flutter_linux_${VERSION}-stable.tar.xz"
URL="https://storage.googleapis.com/flutter_infra_release/releases/stable/linux/${ASSET}"
PINNED_SHA256="a6320fd72e9a2690c08e2a6a70874a30cb120dee7c78f49d2c628bd7c9e20525"
EXPECTED_SHA256="${EXPECTED_SHA256:-$PINNED_SHA256}"

DEST="$TOOL_CACHE/flutter-$VERSION"
if [ -x "$DEST/flutter/bin/flutter" ]; then
  announce_bin_dir "$DEST/flutter/bin"
  exit 0
fi

mkdir -p "$TOOL_CACHE"
work="$(mktemp -d "$TOOL_CACHE/tmp.XXXXXX")"
trap 'rm -rf "$work"' EXIT

log "downloading Flutter $VERSION"
fetch "$URL" "$work/$ASSET"
verify_sha256 "$work/$ASSET" "$EXPECTED_SHA256" || die "refusing to install: checksum mismatch"

mkdir -p "$DEST.partial"
tar -xJf "$work/$ASSET" -C "$DEST.partial"
rm -rf "$DEST"
mv "$DEST.partial" "$DEST"
announce_bin_dir "$DEST/flutter/bin"
