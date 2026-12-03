# Running your own Open Dong server

`compose.yaml` runs one server: the API, PostgreSQL 16, Redis and a single-node Garage object
store for profile photos, receipts, event covers and the shared files of events, plus an
optional ntfy server for
[push notifications](#push-notifications). You bring a host with Docker Compose v2, a domain, an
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
- Only the proxy should reach ports 8000 and 3900 (and 8090 with push): keep
  `BIND_ADDRESS=127.0.0.1`, or the Docker bridge gateway if the proxy runs in a container.

### Shared files of events

Members upload files of up to 20 MiB through the API, which inspects them before it stores
them ([ADR-0009](../docs/adr/0009-event-shared-files.md)). Check these before you rely on it:

- **Body size.** The API host must accept a request of 22 MiB. nginx allows 1 MiB by default
  (`client_max_body_size 22m`). In Traefik there is no limit unless a `buffering` middleware is
  used; then `maxRequestBodyBytes` must be at least 22020096.
- **Time to send it.** Traefik's `transport.respondingTimeouts.readTimeout` covers the whole
  request including the body and defaults to 60 s, which cuts a large upload on a slow
  connection. Set it to at least 600 s on the entry point of the API host (it applies to every
  router of that entry point):
  `--entryPoints.websecure.transport.respondingTimeouts.readTimeout=600s`. Give other proxies
  the same time to read the body (nginx: `client_body_timeout`, `proxy_read_timeout`).
- **CDN.** A CDN in front of the API has its own limits for the upload size, for the time of a
  request body and for the answer of the origin. It must pass the body on without caching. If
  it cannot, the API host must bypass it.
- **Object store.** The server writes through `OPENDONG_S3_ENDPOINT_URL`, so the S3 host and its
  proxy must accept a 20 MiB `PUT` too. Let the S3 host add `X-Content-Type-Options: nosniff`.
  Every shared file is stored as an attachment; a download must answer with that
  `Content-Disposition` header. Check it once on your store.
- **Space.** All shared files together take at most 5 GiB
  (`OPENDONG_FILES_SERVER_QUOTA_BYTES`; `0` switches uploads off). Size the store
  (`./init-storage.sh` defaults to 20 GB) and the backup disk for that on top of the images.
- **Memory.** The API holds an upload in memory and receives three at a time per process, which
  can take a few hundred MiB.

## Push notifications

Push is off while `OPENDONG_PUSH_ALLOWED_ORIGINS` is empty. It uses UnifiedPush: each phone needs
a distributor app such as [ntfy](https://ntfy.sh), and the API posts a short encrypted message to
the address that app hands out. The API accepts and calls only addresses on the origins you list
([ADR-0008](../docs/adr/0008-push-notifications.md)). It needs a server version that has push.

To run your own ntfy next to the API:

1. Publish a third HTTPS host, for example `push.example.org` → port 8090.
2. Set these in `.env`. Both addresses are the same, without a path or trailing slash.
   `COMPOSE_PROFILES` makes every later `docker compose` command include ntfy.

   ```sh
   NTFY_BASE_URL=https://push.example.org
   OPENDONG_PUSH_ALLOWED_ORIGINS=https://push.example.org
   COMPOSE_PROFILES=push
   ```

3. `docker compose up -d ntfy api`
4. `curl -fsS https://push.example.org/v1/health` should report `"healthy":true`. The API
   container must be able to reach this public address too.

The proxy in front of ntfy:

- must allow long-lived connections: pass WebSocket upgrades, do not buffer streaming responses,
  and keep idle timeouts well above ntfy's 45 second keepalive (a few minutes);
- must set `X-Forwarded-For` and be the only way to reach port 8090. Otherwise all clients share
  one rate limit, or can pick their own address. With a second proxy or a CDN in front, also set
  `NTFY_PROXY_TRUSTED_HOSTS` to its addresses on the `ntfy` service (in a
  `compose.override.yaml`), or its address counts as the client's.

On each phone, the user installs the ntfy app, sets its **default server** to your URL, and then
turns notifications on in Open Dong.

The bundled ntfy allows anonymous reading and writing of topics `up*` only, so anyone who finds
it can use it for UnifiedPush. It has no web UI, sign-up, login or attachments. It keeps messages
for 6 hours: a phone that is offline longer misses them. The per-address limits are in
`compose.yaml`; the API sends everything from one address, so raise them if ntfy answers it with
`429`. The `ntfydata` volume needs no backup.

**The public server.** A user who changes nothing in the ntfy app gets an address on
`https://ntfy.sh`, which your API refuses unless you list it:

```sh
OPENDONG_PUSH_ALLOWED_ORIGINS=https://push.example.org,https://ntfy.sh
```

Then those users receive notices too. Tell them that the public server sees when a notice is sent,
the addresses that connect and the encrypted message, though not its content. Its own usage limits
apply to your server. You can also list only `https://ntfy.sh` and run no ntfy yourself.

To switch push off, empty `OPENDONG_PUSH_ALLOWED_ORIGINS` and remove `COMPOSE_PROFILES`, then run
`docker compose up -d api` and `docker compose --profile push stop ntfy`.

## Backups

Three scripts, each taking the backup directory and deleting only its own files older than
`KEEP_DAYS` (default 14) after a successful run:

- `./backup.sh <directory>` writes a `pg_dump` of the database (`opendong-<UTC time>.dump`).
- `./backup-objects.sh <directory>` writes the images of the bucket (receipts, avatars, event
  covers), every object outside `event-files/`, to an uncompressed tar
  (`opendong-objects-<UTC time>.tar`). It reads them through the
  running `api` container with the API's own settings and keys, so that container must be up and
  built from a version that has `app.storage.backup`. A failed run exits non-zero, leaves no
  file behind and deletes no older backup. It reports counts only; an object deleted while the
  backup runs is skipped, and so is a key that is absolute or contains `..` (with a warning).

- `./backup-files.sh <directory>` keeps **one incremental mirror** of the shared files of events
  in `<directory>/files`: `event-files/` holds one copy of each object, `deleted/` those that
  are gone from the bucket, for `KEEP_DAYS` more days (to undo a deletion, move the file back
  and restore). It copies only what is missing, in a one-off `api` container that runs as the
  calling user, which must be able to use Docker. An object that cannot be copied does not stop
  the others, and a mirrored file whose object has another size is kept: both are reported by
  their position in the listing. Then, and after a failed listing, nothing moves or is removed
  and the run exits non-zero. The same when the bucket is empty, or lacks more than half of the
  mirrored files and more than 10; if they really were deleted, run it once with
  `--force-empty`. It reports counts and positions only.

Run all three daily from cron, the database first:

```cron
15 3 * * * /path/to/deploy/backup.sh /path/to/backups
30 3 * * * /path/to/deploy/backup-objects.sh /path/to/backups
45 3 * * * /path/to/deploy/backup-files.sh /path/to/backups
```

The mirror holds the shared files in plain form, with the metadata that the files carry. It is a
single copy: it protects against losing the server only once it is copied elsewhere,
encrypted.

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

To restore the shared files, start `garage` and `api` as above and run this in `deploy/` with
the path of the mirror. It uploads every file of `event-files/` with the content type of its
extension and as an attachment (the original name is in the database), replaces equal keys and
deletes nothing. `deleted/` is not restored.

```sh
docker compose run --rm --no-deps -T --user "$(id -u):$(id -g)" \
  -v /path/to/backups/files:/mirror:ro api python -m app.storage.mirror --restore /mirror
```

This too has been tried against a fake store only: rehearse it.

## Secrets

`deploy/secrets/` is mode 0700. The files inside are 0644 so the containers, which run as
different users, can read their mounted copies. Never commit this directory or `.env`.
