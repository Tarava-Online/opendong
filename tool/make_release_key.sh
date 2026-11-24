#!/usr/bin/env bash
# Generate a new Android release signing key for Dongino.
#
#   tool/make_release_key.sh <output-dir>
#
# Creates in <output-dir> (mode 0700, files 0600):
#   release.p12         PKCS12 keystore (RSA 4096, valid 10000 days)
#   keystore.password   keystore password
#   key.password        key password (PKCS12 uses one password for store and key, so it
#                       holds the same value as keystore.password)
#   key.properties      input for tool/build_release.sh (absolute path to the keystore)
#
# Environment (optional):
#   KEY_ALIAS   key alias                (default: dongino-release)
#   KEY_DNAME   certificate distinguished name
#               (default: "CN=Open Dong, O=Open Dong contributors")
#
# Passwords are random, written only to the files above, never printed and never put on a
# command line. Back the directory up offline: losing the key means users cannot update.
set -euo pipefail

die() { printf 'error: %s\n' "$*" >&2; exit 1; }

[ "$#" -eq 1 ] || die "usage: tool/make_release_key.sh <output-dir>"
for tool in keytool openssl base64; do
  command -v "$tool" >/dev/null 2>&1 || die "$tool not found on PATH"
done

KEY_ALIAS="${KEY_ALIAS:-dongino-release}"
KEY_DNAME="${KEY_DNAME:-CN=Open Dong, O=Open Dong contributors}"

umask 077
mkdir -p "$1"
OUT="$(cd "$1" && pwd)"
KEYSTORE="$OUT/release.p12"
[ ! -e "$KEYSTORE" ] || die "$KEYSTORE already exists; refusing to overwrite a signing key"
for f in keystore.password key.password key.properties; do
  [ ! -e "$OUT/$f" ] || die "$OUT/$f already exists; use an empty directory"
done
chmod 700 "$OUT"

# 48 random characters from the base64 alphabet.
openssl rand -base64 36 | tr -d '\n' >"$OUT/keystore.password"
cp "$OUT/keystore.password" "$OUT/key.password"

keytool -genkeypair \
  -keyalg RSA -keysize 4096 -validity 10000 -storetype PKCS12 \
  -alias "$KEY_ALIAS" -dname "$KEY_DNAME" \
  -keystore "$KEYSTORE" \
  -storepass:file "$OUT/keystore.password" \
  -keypass:file "$OUT/key.password" >/dev/null 2>&1 \
  || die "keytool failed to generate the key"

{
  printf 'storeFile=%s\n' "$KEYSTORE"
  printf 'storePassword=%s\n' "$(cat "$OUT/keystore.password")"
  printf 'keyAlias=%s\n' "$KEY_ALIAS"
  printf 'keyPassword=%s\n' "$(cat "$OUT/key.password")"
} >"$OUT/key.properties"
chmod 600 "$KEYSTORE" "$OUT/keystore.password" "$OUT/key.password" "$OUT/key.properties"

fingerprint="$(keytool -list -v -keystore "$KEYSTORE" -storepass:file "$OUT/keystore.password" \
  -alias "$KEY_ALIAS" 2>/dev/null | grep -m1 'SHA256:' | sed 's/^[[:space:]]*//')"

cat <<MSG
Created in $OUT:
  $KEYSTORE
  $OUT/keystore.password
  $OUT/key.password
  $OUT/key.properties

Certificate fingerprint:
  $fingerprint

Back up $OUT offline (encrypted media, at least two copies). Never commit it.

GitHub secrets (run from a checkout of the repository, values are read from files):
  base64 -w0 "$KEYSTORE" | gh secret set ANDROID_KEYSTORE_B64
  gh secret set ANDROID_KEYSTORE_PASSWORD < "$OUT/keystore.password"
  gh secret set ANDROID_KEY_PASSWORD < "$OUT/key.password"
  printf '%s' '$KEY_ALIAS' | gh secret set ANDROID_KEY_ALIAS
  printf '%s' 'https://api.example.org' | gh secret set APP_API_BASE_URL   # your real API URL

Local release build:
  tool/build_release.sh --key-properties "$OUT/key.properties" --env-file <dart-define json>
MSG
