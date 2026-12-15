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
cp env.example .env          # then edit: mail, public address, proxy hops
./make-secrets.sh            # random passwords, JWT, invite and media keys (nothing is printed)
./set-secret.sh smtp_password
./set-secret.sh placeholders # empty files for secrets you do not use (billing stays off; see below)
docker compose config -q     # must print nothing: every secret file listed in compose.yaml exists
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

Publish one HTTPS host, for example `api.example.org` → port 8000, and set it as
`OPENDONG_PUBLIC_URL`. The apps load photos and files from its `/v1/media/` with short-lived
addresses. The object store needs no public host
([Encryption of stored files](#encryption-of-stored-files)).

Only a server **without** a media key needs a second one, for example `s3.example.org` → port
3900, as `OPENDONG_S3_ENDPOINT_URL`: the apps then load photos from the store itself with signed
URLs, and the server uploads to that address.

- Do not let a CDN cache or rewrite `/v1/media/` or the S3 host; signed URLs break when the path
  or query changes.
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
- **Object store with a public host** (no media key). The server writes through
  `OPENDONG_S3_ENDPOINT_URL`, so the S3 host and its proxy must accept a 20 MiB `PUT` too. Let the S3 host add `X-Content-Type-Options: nosniff`.
  Every shared file is stored as an attachment; a download must answer with that
  `Content-Disposition` header. Check it once on your store.
- **Space.** All shared files together take at most 5 GiB
  (`OPENDONG_FILES_SERVER_QUOTA_BYTES`; `0` switches uploads off). Size the store
  (`./init-storage.sh` defaults to 20 GB) and the backup disk for that on top of the images.
- **Memory.** The API holds an upload in memory and receives three at a time per process, which
  can take a few hundred MiB.

## Encryption of stored files

With a key in `secrets/media_keys` the API encrypts every photo, receipt and shared file before it
stores it ([ADR-0015](../docs/adr/0015-encryption-of-stored-files.md)). A copy of the disk, of the
bucket or of the backups then shows nothing. It is not end-to-end encryption: the running server
holds the key, so you can still read the files, and your privacy text should say so.

**Copy `secrets/media_keys` to a safe place outside the server, and not next to the backups.
Without it no stored file can ever be opened again.**

A new server has a key from `./make-secrets.sh`. On a server that already has files:

1. Update the code, run `./set-secret.sh placeholders` and `docker compose build api`.
2. Back up with `./backup.sh` and `./backup-objects.sh` (and `./backup-files.sh`).
3. Set `OPENDONG_PUBLIC_URL` in `.env`.
4. `./encrypt-media.sh` creates the key, stops the API, encrypts every file and starts the API.
5. Open a photo in the app. Then set `OPENDONG_S3_ENDPOINT_URL=http://garage:3900`, run
   `docker compose up -d api`, check again and remove the public S3 host from your proxy.
6. Move the mirror `<backup directory>/files` away: its plain files differ from the encrypted ones
   and the next run would refuse them. Delete it and the older plain backups when you no longer
   need them; until then they show every picture.

To replace the key, put a new one (`openssl rand -hex 32`) on the **first** line, keep the old one
on the second, and run `./encrypt-media.sh`. Then move the mirror away and run a new one
(`./backup-files.sh`): the files have the same size under both keys, so the old mirror would keep
those of the old key and call them current. Keep the old key as long as any backup made with it
exists. To go back to plain files, stop the API, make the store public again (above), run
`docker compose run --rm --no-deps api python -m app.storage.encrypt --decrypt`, empty
`secrets/media_keys`, start the API and move the mirror away.

Download URLs (`/v1/media/<token>`) open a file without a login for 5 minutes. The API keeps them
out of its own log; if your proxy writes an access log, leave this path out of it.

## Push notifications

Push is off while `OPENDONG_PUSH_ALLOWED_ORIGINS` is empty. It uses UnifiedPush: each phone needs
a distributor app such as [ntfy](https://ntfy.sh), or the app receives by itself (below), and the
API posts a short encrypted message to the address handed out. The API accepts and calls only addresses on the origins you list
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
  `NTFY_PROXY_TRUSTED_HOSTS` in `.env` to its addresses or ranges, or its address counts as the
  client's;
- a CDN must not cache `/<topic>/json`: ntfy sends no `Cache-Control`, so check that a poll is
  passed through.

**Without a second app.** Name your own push server, one of the allowed origins:

```sh
OPENDONG_PUSH_APP_ORIGIN=https://push.example.org
```

Then `docker compose up -d api`. A phone without a distributor app gets notices by turning them on
in Open Dong; the app asks your push server about every 15 minutes, and Android often delays that
to much longer ([ADR-0013](../docs/adr/0013-built-in-push-receiver.md)). Your push server, and a
CDN in front of it, then see the phone's address and those times: say so in your privacy text.
Leave it empty to offer distributor apps only. A value that is not an allowed origin stops the
API from starting.

For notices at once, the user installs the ntfy app, sets its **default server** to your URL, and
then turns notifications on in Open Dong.

The bundled ntfy allows anonymous reading and writing of topics `up*` only, so anyone who finds
it can use it for UnifiedPush. It has no web UI, sign-up, login or attachments. It keeps messages
for 24 hours: a phone that is offline longer misses them. The per-address limits are in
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

### Encrypted backups

The database dump holds names, phone numbers, amounts and chat. To encrypt it and the tar of the
images, install [age](https://age-encryption.org) (`apt install age`), create a key pair **on your
own computer** and give the server only the public key:

```sh
age-keygen -o dongino-backup.key      # on your computer; prints the public key, age1...
echo 'age1...' > secrets/backup_recipients   # on the server, in deploy/
```

New backups then end in `.age`. To open one, on your computer:
`age -d -i dongino-backup.key <file>.age > <file>`. Without `dongino-backup.key` they cannot be
opened, so keep two copies of it, none of them on the server. The backup fails instead
of writing a plain one when age is missing, when the file is empty or unreadable, or when it is
gone while the directory holds encrypted backups. Plain backups made before stay until they
expire.

The mirror is not encrypted by age. With a media key its files are encrypted already, as they are
in the bucket; without one they are plain, with the metadata that the files carry. It is a single
copy: it protects against losing the server only once it is copied elsewhere, encrypted.

**A backup on the same server does not protect you against losing the server.** Copy the
directory to another machine. It holds personal data: keep the copies private, and encrypted
where the backup itself is not. An image that a user deleted (or that went with a deleted
account) stays in the backups made before, until they expire after `KEEP_DAYS`; apply the same
limit to your copies.

Back up `deploy/secrets/` once, separately and encrypted: without `jwt_private_key` every user
must sign in again, without `invite_code_key` outstanding invite codes stop working, and without
`media_keys` **every stored photo and file is lost**, also the ones in the backups.

### Restoring

Compare and restore the database dump and the image tar **from the same night**. They are not
one snapshot: an upload or deletion between the two runs can leave an image that no row points
to, or a row whose image is missing.

To restore the images, start `garage` and `api` (on a new server, follow
[First start](#first-start), including `./init-storage.sh`, and restore the database too).
Decrypt an `.age` file first (above), and put the `media_keys` of that time in place. If the
backup is older than the encryption, run `./encrypt-media.sh` after the restore: until then its
pictures do not open. Check the
archive with `tar -tf <file>`, then run this in `deploy/` with the path of your file
on the last line. It uploads each member of the tar under its name, as `image/jpeg` (the only
type the server stores). It replaces objects that have the same key and deletes nothing, so an
older tar also brings back images that were deleted since. If it fails, it can be run again.

```sh
docker compose exec -T api python -c '
import sys, tarfile
from app.settings import Settings
from app.storage.setup import build_s3_store

try:
    store = build_s3_store(Settings())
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

The restore never deletes, so a mirror taken after a file was deleted (or newer than the database
dump you restored) brings back objects that have no row in `event_files`. They are invisible to
the app but use disk. The restore script has no database role, so this is a manual check (not
automated): after the restore, list the keys of the bucket under `event-files/` and compare them
with `SELECT object_key FROM event_files`. Queue every key that is in the bucket only, as the
database owner, and the outbox deletes them:

```sql
INSERT INTO pending_object_deletes (key) VALUES ('event-files/<uuid>.<ext>') ON CONFLICT DO NOTHING;
```

Do it before the app takes traffic, and only for keys that start with `event-files/`.

## Products on sale (paid modules)

Cafe Bazaar still answers price details for a product that is switched off in its panel, so the
server has its own list. `OPENDONG_BILLING_SKUS` in `.env` names the products that can be bought,
comma separated: `chat_unlock`, `media_30d`, `media_90d`, `media_180d`, `media_365d`. Empty
means all of them; an unknown name stops the API from starting. The app offers only these, and no
purchase can be started for another. A purchase already paid keeps working, and can still be
bound, restored and refreshed. After a change: `docker compose up -d api`.

## Refund sweep (paid modules)

Only for a server that sells the paid modules on Cafe Bazaar (ADR-0011) and has the Bazaar API
token. A refund used to be noticed only when the app asked the server to refresh, and a patched
app never does. The `billing-sweep` service, in the `billing` profile, asks Bazaar about the
purchases that are due and records the refunds, whatever the app does.

It is a **bounded scheduled check, not continuous polling**: a one-time purchase is asked about
once a day for its first 30 days and then once every 30 days, a subscription by the rules of the
app's refresh, at most 200 purchases per run (`--limit`), 0.2 s apart. The run stops at the first
Bazaar outage or refusal of the API token, and writes nothing for the purchase that failed. It
runs as the schema owner (the same secret as `migrate`); the API itself never gets a function
that returns the purchase tokens of every account.

`compose.yaml` lists `secrets/bazaar_api_token` as a top-level secret for every server, billing
or not, and Compose may refuse **every** service while a listed file is missing.
`./set-secret.sh` (any name, and `./set-secret.sh placeholders` alone) therefore creates an
**empty** `secrets/bazaar_api_token` with mode 600 when it is absent. An empty file means billing
is not configured (the server treats a file of size 0 as no token), so nothing changes until you
store the real token.

The sweep counts every call against the same server-wide cap as the API
(`OPENDONG_BAZAAR_CALLS_PER_HOUR`, default 300 per hour, one Redis counter), so it also reads the
Redis URL secret. When the cap is reached it ends with `stopped=cap` (exit `1`); the next hour's
run continues.

```sh
./set-secret.sh bazaar_api_token       # once; the per-app token from the Bazaar panel
docker compose --profile billing run --rm billing-sweep               # one run, prints one line
docker compose --profile billing run --rm billing-sweep \
    python -m app.billing.cli sweep --dry-run --limit 5               # asks Bazaar, writes nothing
```

The output is one line, `sweep: due=N checked=N refunded=N failed=N` (plus `stopped=<reason>`
when it ended early), never a token. Exit `0` done, `1` the database failed or Bazaar was
unavailable, refused the token or hit the call cap, `2` no token file, no Redis URL or a bad
option. Run it hourly from cron, under `flock` so a slow run is never started twice:

```cron
17 * * * * root flock -n /run/opendong-sweep.lock sh -c 'cd /opt/opendong/repo/deploy && docker compose --profile billing run --rm billing-sweep' >> /var/log/opendong-billing-sweep.log 2>&1
```

A run with nothing due makes no Bazaar call. Run `migrate` first: the sweep functions are part of
migration `0019_billing`.

### The entitlement switch (chat gating)

Whether the server acts on entitlements (a conversation must be unlocked by its organizer's chat
purchase, and a member must hold chat to post: ADR-0011, "Chat rules") is **not** an environment
variable. It is one row of the database (`billing_config`, migration `0020_chat_gating`), default
**off**, which only the schema owner can change, with the same service as the sweep (it has the
owner URL and the token file):

```sh
docker compose --profile billing run --rm billing-sweep python -m app.billing.cli enforce status
docker compose --profile billing run --rm billing-sweep python -m app.billing.cli enforce on
docker compose --profile billing run --rm billing-sweep python -m app.billing.cli enforce off
```

`enforce on` is refused (exit `2`, nothing changed) while `secrets/bazaar_api_token` is empty: a
server whose database says "on" and has no token refuses to start. The database gate reads the
flag on every call, so the flip counts at once, with no restart; only the `enforced` flag that
`/billing/products` and `/billing/entitlements` report is cached for five seconds in each API
process. An old `OPENDONG_ENTITLEMENT_ENFORCED` in the environment has no effect any more; the
API logs a warning if it is still set, and **refuses to start** if it is set to a true value
while the database says off (run `enforce on` first, then unset it). Turn it on only on
the pilot, after the apps that sell chat are out. Turning it off again makes every conversation
postable as before (the stored unlocks stay and apply again the next time it is on).

### Rolling out migrations 0019 and 0020

Migration `0019_billing` is not released yet and is edited in place; a database that already ran
an earlier draft of it must be downgraded (it refuses while a purchase or a grant exists) and
upgraded again. `0020_chat_gating` only adds two tables and five functions and replaces two
functions of `0018_chat` (`chat_access`, `chat_audience`); with the switch off (its default) they
answer exactly as before, so it is safe to apply before the code that uses it. Order:

1. `./set-secret.sh placeholders`, then `docker compose config -q` (and again with
   `--profile billing config -q`): both must print nothing. A missing secret file shows up here
   and not as a refusal of every service in the middle of the update.
2. `docker compose build api`, then `docker compose run --rm migrate`.
3. `docker compose up -d api`, then the `readyz` check from [First start](#first-start).
4. For billing: `./set-secret.sh bazaar_api_token`, then a `--dry-run --limit 5` sweep.

## Secrets

`deploy/secrets/` is mode 0700. The files inside are 0644 so the containers, which run as
different users, can read their mounted copies. Never commit this directory or `.env`.

## Seasonal skin

The apps can wear a skin the server offers (colours, a greeting and a picture), without an app
update. Put `skin.json` (start from `skin.example.json`) and, if wanted, one PNG or WebP picture
(at most 512 KiB and 1024 pixels a side, named in `banner.image`) in `deploy/skin/`. Copy the
picture first, then `skin.json` through a temporary name and `mv`. No restart is needed. Check it:

    docker compose exec api python -m app.skin.cli /srv/skin

The files must be readable by everyone (mode 0644), because the API does not run as their
owner, and animated pictures are not served.

A second picture with the same limits can be named in `cover`: the app offers it as the cover of a
new event. A server older than 0.11.1 refuses a `skin.json` that has it.

`from` and `to` are calendar days on the phone, at most 45 of them. The colours for credit and
debt cannot be changed, and a palette that is not readable is not served. Remove `skin.json` to
withdraw it.
