# Sourced by backup.sh and backup-objects.sh, in deploy/.
# Backups are encrypted with age when secrets/backup_recipients exists: one public key (age1...)
# per line. The private key is never needed here and must not be on this server (README.md,
# "Encrypted backups"). Nothing falls back to a plain backup without saying so.
recipients=secrets/backup_recipients
suffix=""
fail() { echo "$0: $1" >&2; exit 1; }

# Without access to the directory a missing file and a hidden one look the same.
[ -r secrets ] && [ -x secrets ] || fail "cannot read deploy/secrets: run this as its owner"
if [ -e "$recipients" ] || [ -L "$recipients" ]; then
  [ -s "$recipients" ] && [ -r "$recipients" ] || fail "$recipients is empty or not readable"
  command -v age >/dev/null || fail "age is not installed"
  ! grep -q 'AGE-SECRET-KEY' "$recipients" ||
    fail "$recipients holds a private key; put the public key (age1...) there"
  age -R "$recipients" </dev/null >/dev/null || exit 1
  suffix=".age"
fi

# Call with the backup directory before writing: encryption that was on must not end silently.
check_plain() {
  [ -z "$suffix" ] || return 0
  if [ -n "$(find "$1" -maxdepth 1 -name 'opendong-*.age' -print -quit)" ]; then
    fail "$1 holds encrypted backups but $recipients is missing; restore it, or move them away"
  fi
  echo "$0: this backup is NOT encrypted (README.md, \"Encrypted backups\")" >&2
}

# Standard input to standard output, encrypted when it is switched on.
seal() { if [ -n "$suffix" ]; then age -R "$recipients"; else cat; fi; }
