#!/usr/bin/env bash
# Install the pinned gitleaks release into the tool cache and print its bin directory.
set -euo pipefail
# shellcheck source=tool/install/lib.sh
. "$(dirname "${BASH_SOURCE[0]}")/lib.sh"

VERSION="8.30.1"
ASSET="gitleaks_${VERSION}_linux_x64.tar.gz"
BASE_URL="https://github.com/gitleaks/gitleaks/releases/download/v${VERSION}"
PINNED_SHA256="551f6fc83ea457d62a0d98237cbad105af8d557003051f41f3e7ca7b3f2470eb"
EXPECTED_SHA256="${EXPECTED_SHA256:-$PINNED_SHA256}"

DEST="$TOOL_CACHE/gitleaks-$VERSION"
if [ -x "$DEST/gitleaks" ]; then
  announce_bin_dir "$DEST"
  exit 0
fi

mkdir -p "$TOOL_CACHE"
work="$(mktemp -d "$TOOL_CACHE/tmp.XXXXXX")"
trap 'rm -rf "$work"' EXIT

log "downloading gitleaks $VERSION"
fetch "$BASE_URL/$ASSET" "$work/$ASSET"
fetch "$BASE_URL/gitleaks_${VERSION}_checksums.txt" "$work/checksums.txt"

# 1) the hard-coded constant (or the test override), 2) the checksum file of the release.
verify_sha256 "$work/$ASSET" "$EXPECTED_SHA256" || die "refusing to install: pinned checksum mismatch"
published="$(awk -v a="$ASSET" '$2 == a { print $1 }' "$work/checksums.txt")"
[ -n "$published" ] || die "no checksum for $ASSET in the release checksum file"
verify_sha256 "$work/$ASSET" "$published" || die "refusing to install: release checksum file mismatch"

mkdir -p "$work/extract"
tar -xzf "$work/$ASSET" -C "$work/extract" gitleaks
mkdir -p "$DEST.partial"
install -m 0755 "$work/extract/gitleaks" "$DEST.partial/gitleaks"
rm -rf "$DEST"
mv "$DEST.partial" "$DEST"
announce_bin_dir "$DEST"
