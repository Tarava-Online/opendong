# Running your own Open Dong server

`compose.yaml` runs one server: the API, PostgreSQL 16, Redis and a single-node Garage object
store for profile photos and receipts. You bring a host with Docker Compose v2, a domain, an
HTTPS reverse proxy and an SMTP account. Every value specific to your server lives in two
untracked places: `deploy/.env` (settings) and `deploy/secrets/` (one file per secret). The meaning of each
`OPENDONG_*` variable is in [server/README.md](../server/README.md#configuration).

## First start

```sh
cd deploy
cp env.example .env          # then edit: mail, S3 address, proxy hops
./make-secrets.sh            # random passwords, JWT key, invite key (nothing is printed)
./set-secret.sh smtp_password
docker compose up -d postgres redis garage
./init-storage.sh            # Garage layout, private bucket, API key pair into secrets/
docker compose run --rm migrate
docker compose up -d api
curl -fsS http://127.0.0.1:8000/readyz
```

`docker compose build` (or the first `up`) builds the server image from `../server`. To update,
pull the new code, then `docker compose build api`, `docker compose run --rm migrate` and
`docker compose up -d api`. Read the server's release notes first: some versions must be
migrated before the new code starts.

## Mail

The server sends plain-text codes over SMTP (`OPENDONG_MAIL_BACKEND=smtp`). Any provider works:
your own mail server or a transactional mail service with an SMTP relay.

1. Verify the sender's domain with the provider (SPF and DKIM records, DMARC recommended).
2. Create SMTP credentials that may only send, ideally only for that domain.
3. Set `OPENDONG_SMTP_HOST`, `OPENDONG_SMTP_PORT`, `OPENDONG_SMTP_TLS` (`tls` for port 465,
   `starttls` for 587), `OPENDONG_SMTP_USERNAME` and `OPENDONG_MAIL_FROM` in `.env`, and store
   the password with `./set-secret.sh smtp_password`.
4. `docker compose up -d api`, then set an email in the app: the code should arrive within a
   minute. Failures are logged by the API without the address or the code
   (`docker compose logs api`).

## Reverse proxy and HTTPS

Publish two HTTPS hosts, for example `api.example.org` → port 8000 and `s3.example.org` →
port 3900. The S3 host must be public: the apps load photos from it with short-lived signed
URLs, and the server uploads to it, so `OPENDONG_S3_ENDPOINT_URL` is that HTTPS address.

- Do not let a CDN cache or rewrite the S3 host; signed URLs break when the path or query
  changes.
- Set `OPENDONG_TRUSTED_PROXY_HOPS` to the number of proxies that append to
  `X-Forwarded-For` (1 for one proxy, 2 for a CDN in front of it). Rate limits use that
  address.
- Add HSTS at the proxy. The API sets its other security headers itself.
- Only the proxy should reach ports 8000 and 3900: keep `BIND_ADDRESS=127.0.0.1`, or the
  Docker bridge gateway if the proxy runs in a container.

## Backups

Two scripts, each taking the backup directory and deleting only its own files older than
`KEEP_DAYS` (default 14) after a successful run:

- `./backup.sh <directory>` writes a `pg_dump` of the database (`opendong-<UTC time>.dump`).
- `./backup-objects.sh <directory>` writes every object of the bucket, the receipt and avatar
  images, to an uncompressed tar (`opendong-objects-<UTC time>.tar`). It reads them through the
  running `api` container with the API's own settings and keys, so that container must be up and
  built from a version that has `app.storage.backup`. A failed run exits non-zero, leaves no
  file behind and deletes no older backup. It reports counts only; an object deleted while the
  backup runs is skipped, and so is a key that is absolute or contains `..` (with a warning).

Run both daily from cron, the database first and the images right after it:

```cron
15 3 * * * /path/to/deploy/backup.sh /path/to/backups
30 3 * * * /path/to/deploy/backup-objects.sh /path/to/backups
```

**A backup on the same server does not protect you against losing the server.** Copy the
directory to another machine. It holds personal data, receipts included, in plain form: keep
the copies private and encrypted. An image that a user deleted (or that went with a deleted
account) stays in the backups made before, until they expire after `KEEP_DAYS`; apply the same
limit to your copies.

Back up `deploy/secrets/` once, separately and encrypted: without `jwt_private_key` every user
must sign in again, and without `invite_code_key` outstanding invite codes stop working.

### Restoring

Compare and restore the database dump and the image tar **from the same night**. They are not
one snapshot: an upload or deletion between the two runs can leave an image that no row points
to, or a row whose image is missing.

To restore the images, start `garage` and `api` (on a new server, follow
[First start](#first-start), including `./init-storage.sh`, and restore the database too).
Check the archive with `tar -tf <file>`, then run this in `deploy/` with the path of your file
on the last line. It uploads each member of the tar under its name, as `image/jpeg` (the only
type the server stores). It replaces objects that have the same key and deletes nothing, so an
older tar also brings back images that were deleted since. If it fails, it can be run again.

```sh
docker compose exec -T api python -c '
import sys, tarfile
from app.settings import Settings
from app.storage.setup import build_store

try:
    store = build_store(Settings())
    count = 0
    with tarfile.open(fileobj=sys.stdin.buffer, mode="r|") as archive:
        for member in archive:
            if member.isfile():
                store.client.put_object(
                    Bucket=store.bucket,
                    Key=member.name,
                    Body=archive.extractfile(member).read(),
                    ContentType="image/jpeg",
                )
                count += 1
except Exception as exc:
    sys.exit(f"restore failed ({type(exc).__name__})")
print(f"restored {count} objects")
' < /path/to/opendong-objects-<UTC time>.tar
```

The automated tests run this Python code against a fake store. It has not been tried against a
real Garage, so rehearse a restore on a spare server before you depend on it.

## Secrets

`deploy/secrets/` is mode 0700. The files inside are 0644 so the containers, which run as
different users, can read their mounted copies. Never commit this directory or `.env`.
