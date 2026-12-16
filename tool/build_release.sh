#!/usr/bin/env bash
# Build signed release APKs for Dongino. Used locally and by .github/workflows/release.yml.
#
#   tool/build_release.sh --key-properties <file> --env-file <dart-define json>
#                         [--flavor foss|play|bazaar|all] [--out <dir>]
#
#   --key-properties  key.properties with storeFile (absolute), storePassword, keyAlias,
#                     keyPassword (see tool/make_release_key.sh)
#   --env-file        JSON passed to --dart-define-from-file; must contain an https
#                     API_BASE_URL
#   --flavor          foss, play, bazaar or all (default: all = foss and play)
#   --out             output directory (default: <repo>/dist)
#
# Writes <out>/dongino-<version>-<flavor>.apk and <out>/SHA256SUMS. Fails when a signing
# input is missing, when an APK turns out to be signed with the Android debug key, when it
# does not hold exactly the two ARM ABIs, or when it is larger than MAX_APK_MB.
# Needs: flutter (PATH or FLUTTER_ROOT), jq, unzip, and the Android SDK (ANDROID_HOME) for apksigner.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
CALLER_DIR="$PWD"
# People download the APK over mobile data. Raise this only on purpose.
MAX_APK_MB=35

die() { printf 'error: %s\n' "$*" >&2; exit 1; }
usage() { sed -n '2,16p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//' >&2; exit 2; }

abs_path() {
  case "$1" in
    /*) printf '%s\n' "$1" ;;
    *) printf '%s/%s\n' "$CALLER_DIR" "$1" ;;
  esac
}

KEY_PROPS="" ENV_FILE="" FLAVOR="all" OUT="$ROOT/dist"
while [ "$#" -gt 0 ]; do
  case "$1" in
    --key-properties) [ "$#" -ge 2 ] || usage; KEY_PROPS="$2"; shift 2 ;;
    --env-file) [ "$#" -ge 2 ] || usage; ENV_FILE="$2"; shift 2 ;;
    --flavor) [ "$#" -ge 2 ] || usage; FLAVOR="$2"; shift 2 ;;
    --out) [ "$#" -ge 2 ] || usage; OUT="$(abs_path "$2")"; shift 2 ;;
    -h|--help) usage ;;
    *) die "unknown argument: $1 (see --help)" ;;
  esac
done

[ -n "$KEY_PROPS" ] || die "--key-properties is required"
[ -n "$ENV_FILE" ] || die "--env-file is required"
KEY_PROPS="$(abs_path "$KEY_PROPS")"
ENV_FILE="$(abs_path "$ENV_FILE")"
[ -f "$KEY_PROPS" ] || die "key.properties not found: $KEY_PROPS"
[ -f "$ENV_FILE" ] || die "env file not found: $ENV_FILE"

case "$FLAVOR" in
  foss|play|bazaar) FLAVORS=("$FLAVOR") ;;
  all) FLAVORS=(foss play) ;; # bazaar is built on request only (ADR-0011)
  *) die "--flavor must be foss, play, bazaar or all" ;;
esac

command -v jq >/dev/null 2>&1 || die "jq not found on PATH"
command -v unzip >/dev/null 2>&1 || die "unzip not found on PATH"

# --- validate inputs -----------------------------------------------------------------------
api_url="$(jq -r 'if (.API_BASE_URL | type) == "string" then .API_BASE_URL else empty end' "$ENV_FILE" 2>/dev/null)" \
  || die "env file is not valid JSON: $ENV_FILE"
[ -n "$api_url" ] || die "env file has no non-empty API_BASE_URL"
case "$api_url" in
  https://?*) ;;
  *) die "API_BASE_URL must start with https://" ;;
esac

prop() { grep -m1 "^$1=" "$KEY_PROPS" | cut -d= -f2- || true; }
for key in storeFile storePassword keyAlias keyPassword; do
  [ -n "$(prop "$key")" ] || die "key.properties has no value for $key"
done
store_file="$(prop storeFile)"
case "$store_file" in
  /*) ;;
  *) die "storeFile in key.properties must be an absolute path" ;;
esac
[ -f "$store_file" ] || die "keystore not found: $store_file"

TARGET_PROPS="$ROOT/app/android/key.properties"
[ ! -e "$TARGET_PROPS" ] \
  || die "app/android/key.properties already exists. Move it away first: this script installs its own copy for the build and deletes it afterwards, so it never touches yours."

# --- toolchain -----------------------------------------------------------------------------
if ! command -v flutter >/dev/null 2>&1; then
  if [ -n "${FLUTTER_ROOT:-}" ] && [ -x "$FLUTTER_ROOT/bin/flutter" ]; then
    export PATH="$FLUTTER_ROOT/bin:$PATH"
  else
    die "flutter not found: put it on PATH or set FLUTTER_ROOT (tool/install/flutter.sh installs it)"
  fi
fi

sdk="${ANDROID_HOME:-${ANDROID_SDK_ROOT:-}}"
[ -n "$sdk" ] || die "ANDROID_HOME is not set (needed to find apksigner)"
APKSIGNER="$(find "$sdk"/build-tools -mindepth 2 -maxdepth 2 -name apksigner 2>/dev/null | sort -V | tail -n1)"
[ -n "$APKSIGNER" ] || die "apksigner not found under $sdk/build-tools"

version="$(sed -n 's/^version:[[:space:]]*\([^+[:space:]]*\).*/\1/p' "$ROOT/app/pubspec.yaml" | head -n1)"
[ -n "$version" ] || die "cannot read version from app/pubspec.yaml"
# A release tag must match the app version, or the APKs carry the wrong name and versionCode.
if [ "${GITHUB_REF_TYPE:-}" = tag ] && [ "${GITHUB_REF_NAME:-}" != "v$version" ]; then
  die "tag ${GITHUB_REF_NAME} does not match app/pubspec.yaml version $version (expected v$version)"
fi

# --- build ---------------------------------------------------------------------------------
cleanup() { rm -f "${TARGET_PROPS:?}"; }
trap cleanup EXIT
install -m 600 "$KEY_PROPS" "$TARGET_PROPS"

mkdir -p "$OUT"
APKS=()
for flavor in "${FLAVORS[@]}"; do
  printf '==> building %s release\n' "$flavor"
  # Only the bazaar build turns the purchase screen on.
  billing=()
  [ "$flavor" = bazaar ] && billing=(--dart-define=BILLING=bazaar)
  # The app turns purchases on only when the flavor and BILLING agree. Refuse a
  # mismatch, including a BILLING key smuggled in through the env file.
  env_billing="$(jq -r 'if has("BILLING") then (.BILLING | tostring) else "" end' "$ENV_FILE")"
  if [ "$flavor" = bazaar ]; then
    [ -z "$env_billing" ] || [ "$env_billing" = bazaar ] \
      || die "BILLING in the env file is '$env_billing'; the bazaar flavor needs BILLING=bazaar"
  else
    [ -z "$env_billing" ] || die "BILLING is set in the env file but the $flavor flavor never sells"
  fi
  (cd "$ROOT/app" && flutter build apk --release --target-platform android-arm,android-arm64 --flavor "$flavor" ${billing[@]+"${billing[@]}"} --dart-define-from-file="$ENV_FILE")
  built="$ROOT/app/build/app/outputs/flutter-apk/app-$flavor-release.apk"
  [ -f "$built" ] || die "expected APK not found: $built"
  name="dongino-$version-$flavor.apk"
  apk="$OUT/$name"
  cp "$built" "$apk"

  certs="$("$APKSIGNER" verify --print-certs "$apk")" || die "apksigner verification failed for $name"
  if printf '%s\n' "$certs" | grep -q 'CN=Android Debug'; then
    die "$name is signed with the Android debug certificate; refusing to keep it (delete $apk)"
  fi
  printf '%s\n' "$certs" | grep -E 'certificate (DN|SHA-256 digest)' | sed "s/^/$name: /"

  abis="$(unzip -Z1 "$apk" 'lib/*' | cut -d/ -f2 | sort -u | paste -sd' ')"
  [ "$abis" = "arm64-v8a armeabi-v7a" ] || die "$name has native code for '$abis', expected 'arm64-v8a armeabi-v7a'"
  bytes="$(stat -c %s "$apk")"
  [ "$bytes" -le $((MAX_APK_MB * 1000000)) ] || die "$name is $bytes bytes, over the limit of $MAX_APK_MB MB"
  printf '%s: %s bytes, %s\n' "$name" "$bytes" "$abis"
  APKS+=("$name")
done

(cd "$OUT" && sha256sum "${APKS[@]}" >SHA256SUMS)
printf '==> done: %s\n' "$OUT"
