# Sourced by backup.sh and backup-objects.sh, in deploy/.
# Backups are encrypted with age when secrets/backup_recipients exists and is not empty: one
# public key (age1...) per line. The private key is never needed here and must not be on this
# server (README.md, "Encrypted backups").
recipients=secrets/backup_recipients
suffix=""
if [ -s "$recipients" ]; then
  # Never fall back to a plain backup because the tool is missing or the file is wrong.
  command -v age >/dev/null || { echo "$0: age is not installed" >&2; exit 1; }
  if grep -q 'AGE-SECRET-KEY' "$recipients"; then
    echo "$0: $recipients holds a private key; put the public key (age1...) there" >&2
    exit 1
  fi
  age -R "$recipients" </dev/null >/dev/null || exit 1
  suffix=".age"
fi

# Standard input to standard output, encrypted when it is switched on.
seal() { if [ -n "$suffix" ]; then age -R "$recipients"; else cat; fi; }
