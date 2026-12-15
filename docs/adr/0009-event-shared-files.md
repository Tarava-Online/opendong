# 0009. Shared files of an event

- Status: Accepted (product rules approved by the owner, 2026-12-03)
- Date: 2026-12-03

## Context

Members of an event want to share photos, music and documents with the others who were there
(epic E9, DONG-88). Until now the server stores only images that it re-encodes to JPEG
(avatars, receipts of expenses and transfers), at most 5 MiB each. Shared files are larger,
most of them cannot be re-encoded, and there are many more of them. That changes five things:
what may be uploaded, how much, how it is backed up, how it is downloaded and what the proxy in
front of the server must allow.

Fixed by the owner: every event has a shared files section; whoever may see the event lists and
downloads; attending members with an account upload; the uploader, the organizer and a group
admin who sees the event delete; everybody else gets 404. 20 MB per file, 200 MB per event,
1 GB per group, 5 GB per server. No video. No automatic download. The in-app player and chat are
not part of this decision.

Units are binary, as for the existing 5 MiB limit: 20 MiB = 20,971,520 bytes per file, 200 MiB
per event, 1 GiB per group and 5 GiB per server.

## Decision

### Accepted types

The type is decided from the content alone. The file name and the part's `Content-Type` are
never used to decide it. Anything not in this table is refused with 400 `unsupported_file`,
which includes every executable format (ELF, PE, Mach-O, DEX, Java class), APK, plain ZIP
archives and video.

| kind | type | recognised by | stored `content_type` | extension |
| --- | --- | --- | --- | --- |
| `photo` | JPEG, PNG, WebP | the three Pillow decoders of `app/me/images.py` | `image/jpeg` (always re-encoded) | `jpg` |
| `music` | MP3 | an optional ID3v2 tag, then several consecutive valid MPEG layer III frame headers | `audio/mpeg` | `mp3` |
| `music` | M4A | ISO BMFF `ftyp` at offset 4 and **only audio tracks** (every `hdlr` of a track is `soun`) | `audio/mp4` | `m4a` |
| `music` | Ogg | `OggS` pages whose streams are all Vorbis or Opus (Theora is video) | `audio/ogg` | `ogg` |
| `file` | PDF | `%PDF-` at offset 0 | `application/pdf` | `pdf` |
| `file` | DOCX, XLSX, PPTX | ZIP with `[Content_Types].xml` and `word/document.xml`, `xl/workbook.xml` or `ppt/presentation.xml`, and no `vbaProject.bin` (macros) | the OOXML media type | `docx`, `xlsx`, `pptx` |
| `file` | text | valid UTF-8 (a BOM is allowed) without NUL or other control characters than tab, CR and LF | `text/plain; charset=utf-8` | `txt` |

- The checks run in the order of the table; text is last, because it matches the most.
- **Plain ZIP archives are refused** (decided by the owner, 2026-12-03). DOCX, XLSX and PPTX are
  ZIP containers and stay accepted when they pass the checks below; any other ZIP is
  `unsupported_file`.
- Office containers: the ZIP local header is at offset 0 (no self-extracting prefix), only the
  central directory is read, **nothing is ever extracted**, and more than 10,000 entries is
  refused. A container is also refused when it has a macro project, or is an application
  package: `AndroidManifest.xml`, `classes*.dex` or `META-INF/MANIFEST.MF` at its root, or an
  entry ending in `.apk`.
- An empty file is `unsupported_file`.
- Parsing runs off the event loop, never with an external program, and any parser error is a
  refusal, not a 500.

### Photos

Re-encoded as in ADR-0006, with a longer side of at most **2560 px**: EXIF orientation applied
(the written file says orientation 1), transparency turns white, only the first frame of an
animation is kept, and trailing data (the video of a "motion photo") disappears. **Where and
when a photo was taken are kept** (decided by the owner, 2026-12-03: everybody was there). The
server writes a new EXIF block from a fixed list, read from the upload: the GPS IFD,
`DateTime`, `DateTimeOriginal`, `DateTimeDigitized` and their offset and sub-second tags.
Every other tag (camera make, model and serial numbers, owner name, maker note, comments, the
embedded thumbnail), XMP and ICC are dropped. A value that cannot be parsed is dropped, never
a reason to refuse. The app keeps the same tags when it downscales. Since 2026-12-14 the sender can
choose "remove photo location" when adding: the app then re-encodes every photo without the GPS tags
before it sends it, so the server never gets the place; the time stays. Avatars, receipts and
event covers are unchanged: all their metadata is removed. The decompression limit stays 25 million pixels; the app downscales to
2560 px before it uploads, so only another client meets it. A photo that cannot be decoded or is
too large in pixels is 400 `unsupported_image`.

For each photo the server also makes a **preview**: longer side at most 32 px, blurred, JPEG,
**at most 3072 bytes** (quality is lowered until it fits). It is stored in the database row and
sent inline in the list, so listing needs no object request and no download.

Music and documents are stored **byte for byte**. Their metadata, which can hold a name or a
location, is not removed (accepted by the owner, 2026-12-03).

### File names

The name of the multipart part is only a label. It is never part of an object key or of a path
on the server. It is never a reason to refuse; the server rewrites it:

1. keep what follows the last `/` or `\`; normalise to NFC;
2. drop control, format (ZWNJ U+200C and ZWJ U+200D stay), surrogate, private-use and
   unassigned characters, which removes bidirectional overrides; drop `< > : " | ? *`;
3. collapse white space; strip leading dots and spaces and trailing dots and spaces;
4. remove the last extension and cut the rest to 100 characters **and** 180 UTF-8 bytes (a
   Persian letter takes two; Android allows 255 bytes for a name);
5. use `file` when nothing is left, and append the extension of the sniffed type.

So `invoice.apk` with PDF content is `invoice.pdf`. Names are not unique. The app treats a name
as untrusted and applies the same rules again before it writes to the phone.

### Object keys

Every object has the key `event-files/<uuid>.<extension>`, with a random UUID made by the
server and different from the file's id. Nothing a user sends is part of it. The database
enforces:

- `CHECK`: `object_key` matches `^event-files/<uuid>[.](jpg|mp3|m4a|ogg|pdf|txt|docx|xlsx|pptx)$`;
- `CHECK`: `kind`, `content_type`, the extension of `object_key` and the extension of `name` are
  one row of the table above;
- `UNIQUE (object_key)`.

So no row can make the server sign or delete an avatar, a receipt or an event cover, and no key
of this table fits their columns.

Objects are written with `Content-Type` as above and
`Content-Disposition: attachment; filename*=UTF-8''<percent-encoded name>` as object metadata,
so every download is an attachment with a safe type, whatever the client does. The presigned
download URL also signs `ResponseContentDisposition` (the same attachment value) and
`ResponseContentType` (the stored type), so the headers do not depend on the store returning the
stored metadata.
`ObjectStore.put` gains the disposition. Content is immutable: there is no replace and no
rename.

### Data model (migration `0023_event_files`)

Migration number **0018**: `0017` is the event cover, built in parallel. `down_revision` is the
revision of `0017`.

`event_files`, owned by `opendong_owner`, `ENABLE` and `FORCE ROW LEVEL SECURITY`:

| column | rules |
| --- | --- |
| `id uuid` | primary key, made by the server, never chosen by a client, never reused |
| `group_id`, `event_id` | `FOREIGN KEY (group_id, event_id) REFERENCES events (group_id, id) ON DELETE CASCADE` |
| `uploaded_by_person_id` | `FOREIGN KEY (group_id, uploaded_by_person_id) REFERENCES group_people (group_id, id)` |
| `upload_id uuid`, `upload_sha256 bytea` | retry safety; `UNIQUE (event_id, uploaded_by_person_id, upload_id)`; 32 bytes |
| `kind`, `content_type`, `name` | as above; `name` 1..120 characters, no `/`, `\` or control character |
| `byte_size integer` | 1..20,971,520, the stored size |
| `object_key text` | as above |
| `preview bytea` | not null exactly for `photo`; `octet_length` 1..3072 |
| `created_at timestamptz` | from the database clock |

Indexes: `(event_id, created_at DESC, id)`, `(group_id)`, `(group_id, uploaded_by_person_id)`.
A trigger refuses every `UPDATE`.

`upload_id` is chosen by the app, one per chosen file, and sent again on a retry. The same
uploader, event and `upload_id` with the same received bytes answers 200 with the stored file;
other bytes answer 409 `upload_id_conflict`. A retry after the file was deleted creates a new
file with a new id. This keeps the file id server-made, which immutability on the phone needs.

### Lifecycle and permissions

| action | who (must see the event, else 404) | event status |
| --- | --- | --- |
| list, download URL | every viewer | any |
| upload | an active member who is in `event_attendees` of the event, else 403 `not_attendee` | `scheduled`, `finalized`, `settled`; else 409 `not_editable` |
| delete | the uploader, the organizer, a group admin; else 403 `not_file_editor` | any |

- Visibility is `app_can_see_event()` of ADR-0005, unchanged. The organizer or an admin who
  does not attend cannot upload; a bearer who does not attend cannot upload.
- **Upload opens when the event is published and never closes, except on a cancelled event**
  (decided by the owner, 2026-12-03): `scheduled`, `finalized` and `settled` take uploads, so
  members may share files long after the event. A draft and a cancelled event take none.
  Listing, downloading and deleting existing files work in every status. Files are not money
  records and are not part of the finalize lock or the snapshot.
- A person who leaves the group or the event keeps no access they would not otherwise have;
  their files stay with the event.
- **Media rule (ADR-0011, "Media rules"; DONG-106).** With entitlements enforced, a new upload
  also needs an active `media` entitlement of the uploader that counts in the event: their own,
  or a grant of the event's own group (a grant of another group gives nothing). Without it the
  answer is 403 `media_not_paid`. This amends the paragraph above: upload opens at publication
  and never closes, but is for paying accounts. The rule is one SQL function
  (`media_upload_reason`, migration `0022_media_gating`) called from the upload path before the
  body is read. `locked` (an event the caller cannot see) answers 404 like any other invisible
  event. With enforcement off nothing changes. The rule gates only new uploads: **listing,
  downloading and deleting are never gated**, and a replay of a stored `upload_id` still answers
  200. The list says what the app should show: `upload_block` is `"not_paid"` when money is the
  one thing in the way, and `can_upload` is then false. The event guest exception (DONG-113) and
  the day-15 deletion of ADR-0011 are not part of this ADR's code.
- Order of checks on an upload: 404, 403 `not_attendee`, replay of a stored `upload_id`, 409
  `not_editable`, 403 `media_not_paid`, 409 limits, then the body (413, 422, 400), then the
  limits again at commit. 429 and a 503 of a busy server may come before all of them.

### Quotas

| limit | value | error (409) |
| --- | --- | --- |
| files of one event | 500 | `limit_reached` |
| bytes of one event | 200 MiB | `event_storage_full` |
| bytes of all events of a group | 1 GiB | `group_storage_full` |
| bytes of all events on the server | 5 GiB, `OPENDONG_FILES_SERVER_QUOTA_BYTES` | `server_storage_full` |

The sum is over `byte_size` of existing rows; previews, avatars, receipts and covers do not
count. `0` for the server setting switches uploads off. Deleting frees the space at once.

The server quota is a safety net, not a plan: a pilot server with a small disk can set a lower
`OPENDONG_FILES_SERVER_QUOTA_BYTES` (for example 1 GiB) in `.env` and restart the API. Files
already stored stay when it is lowered below the bytes in use; new uploads are refused with
`server_storage_full` until deletions bring the sum back under it.

**Race-free enforcement.** The only way to add a row is `event_file_add()`. In one `READ
COMMITTED` transaction (it raises under any other level) it:

1. locks the group row `FOR NO KEY UPDATE`, then the event row `FOR SHARE` (the lock order of
   ADR-0006), and checks visibility, attendance and status in **later statements**;
2. checks the count and the event and group sums, which no other upload of the group can change
   while the group row is held;
3. takes a transaction advisory lock dedicated to shared files, always last, checks the server
   sum and inserts.

No counter column: sums are computed from the rows, so no deletion path can make them drift.

The object is written **before** this transaction, so no lock is held during a slow upload. A
pre-check without locks refuses a full quota before the body is read (using `Content-Length`),
and a refusal at commit queues the object, as `stored_object` already does. The store can
therefore exceed the quota for a short time by the uploads in flight, which the limits below
bound.

### Upload limits and server resources

| limit | value | answer |
| --- | --- | --- |
| file | 20 MiB (body: file plus 16 KiB) | 413 `too_large` |
| uploads per user per hour, replays and refusals count | 200 | 429 `rate_limited` |
| download URLs per user per hour | 600 | 429 `rate_limited` |
| uploads being received by one API process | 3, 1 per user and 2 per client address | 503 `unavailable` |
| time to receive one body | 600 s | 503 `unavailable` |
| pause in a body | 30 s without a byte | 503 `unavailable` |
| average rate of a body, judged after the first 60 s | at least 16 KiB/s | 503 `unavailable` |

Rate limits fail closed, as before, and are counted before the body is read. The upload is read
by `read_upload` with this size limit, in memory only, after authentication and the checks
above. A slot is taken before the body is read. Three slots need a few hundred MiB at the peak.
The object store client uses a read timeout of at least 60 s for these writes (10 s today).
Deleting is never rate limited.

The pause, the rate and the limit per address keep a few accounts from holding every slot with
very slow bodies. The client address is the one the rate limits by IP use, so behind a proxy
`OPENDONG_TRUSTED_PROXY_HOPS` must be right: otherwise all clients share one address and two
slots. Users behind one carrier NAT share the two slots too, and a body slower than the rate
cannot be uploaded. Several addresses can still fill the slots.

### Several files at once

A member can select several files in one go. The API does not change: **one request uploads one
file**. The app queues them and sends them one after another, each with its own `upload_id`,
and shows the progress of each.

- A refused file (400, 413, 409 `upload_id_conflict`) is marked as failed and the queue goes on.
- A full quota (409 `event_storage_full`, `group_storage_full`, `server_storage_full` or
  `limit_reached`) stops the queue.
- 429 pauses it for `Retry-After`; a 503 or a lost answer is retried with the same
  `upload_id`.

The limit of 200 uploads per hour lets a batch of photos through.

### Listing and downloading

`GET .../files` returns metadata only: id, kind, name, content type, size, sender, time, whether
the caller may delete, and for photos the preview. It is paged, newest first (`limit` 1..100,
default 50, `Next-Cursor`), and says whether the caller may upload and how full the event is. It
contains no URL.

`GET .../files/{file_id}/download` is asked when the user taps a file. It checks visibility and
returns a presigned URL valid for 5 minutes. The store checks the expiry when a request
starts, so a running download finishes; a resumed one asks for a new URL.

The app downloads nothing by itself. It saves a song or a document to the Music or Download
folder, in a folder named `Dongino`, remembers the file id with the saved item, and does not
fetch it again while that item exists. This is why ids and content never change. A deleted file
stays on phones that saved it.

Since 0.11.1 a downloaded photo stays in the app's private storage and is shown there: a grid with
the blurred previews, "download all", and one photo on the whole screen. The sender's own copy is
kept without a download. These copies go at logout, and a photo deleted from the event leaves a
phone when its list is opened again. "Save to phone" copies a photo to the gallery folder
`Dongino`; that copy stays. The event screen forbids screenshots for the account numbers on it;
the photo screens allow them.

### Deletion paths

A row of `event_files` cannot disappear without its object being queued: an `AFTER DELETE`
trigger `event_files_queue_object` inserts the key into `pending_object_deletes`, as for
receipts. Every path goes through it:

| path | how |
| --- | --- |
| delete of a file | `event_file_remove()` deletes the row; the API then deletes the object at once, and the sweeper retries a failure |
| delete of an event (only drafts: `eventDelete`, `events_release_left_people()`, an operator's statement) | `ON DELETE CASCADE`; the row trigger fires for cascaded rows. A draft never has files under the upload rule; the cascade covers it if that changes |
| account deletion | **deletes no file** (below), so it queues nothing |
| a failed or refused upload | `stored_object` queues the key |

`TRUNCATE` fires no row trigger; nothing in the application truncates. Groups are never deleted
today; a future group deletion must delete events or files row by row.

**Account deletion.** The files the account uploaded **stay available** to everyone who may see
their event (decided by the owner, 2026-12-03), as receipts do. The person row stays, so the
rows keep their uploader; the sender's name is then null and the app shows a deleted member.
Whoever wants their files gone deletes them **before** deleting the account; afterwards the
organizer or an admin who sees the event can delete them. The **privacy notice and the threat
model must state** that shared files, with the metadata kept in music and documents, remain
after account deletion.

The data export gains `files_uploaded`: group id, event id, file id, kind, name, size and time
of the caller's files, without content.

**`object_delete_pending` must also protect `event_files.object_key`.** `0018` replaces the
function. Its body must keep **every** column named by earlier migrations, including the event
cover of `0017`; replacing it from the `0015` body would silently drop that protection. A test
queues the key of a live object of each kind and requires that none is returned.

### Row-level security, grants and functions

Let **V** be

```sql
group_id = app_current_group_id() AND (SELECT app_is_group_member())
AND app_can_see_event(event_id)
```

`app_current_group_id()` uses `NULLIF`, so an empty setting matches no row.

- Policies: `event_files_owner TO opendong_owner USING (true) WITH CHECK (true)`;
  `event_files_select FOR SELECT TO opendong_app USING (V)`. No other policy.
- Grants to `opendong_app`: `SELECT` only. No `INSERT`, `UPDATE` or `DELETE`: as for transfer
  receipts, writes go through definer functions, so quota, status and role rules cannot be
  skipped by a service bug.

| function | does | `EXECUTE` for the app |
| --- | --- | --- |
| `app_event_file_usage(p_event_id, p_size, p_server_quota)`, `STABLE` definer | count and bytes of the event, bytes of the group, and whether `p_size` more bytes would pass the server quota (a boolean: the total of the server is never returned); nothing unless `app_can_see_event(p_event_id)` | yes |
| `event_file_add(...)` definer | the steps under "Quotas", with the media rule of ADR-0011 judged again after the replay branch and before the limits (`media_not_paid` 403, `locked` not found); the uploader is `app_current_person_id()`, never a parameter; takes the server quota from the service | yes |
| `event_file_remove(p_event_id, p_file_id)` definer | lock the group; `not_found` unless the caller sees the event and the file is of it; require uploader, organizer or admin; delete; return the key | yes |
| `event_files_queue_object()` invoker trigger | outbox | no |
| `event_files_guard()` invoker trigger | refuses `UPDATE`, stamps `created_at` | no |
| `my_event_file_export()`, `STABLE` definer | the caller's own files for the export | yes |

All follow the conventions of ADR-0006: `search_path = pg_catalog, public, pg_temp`,
schema-qualified names, `REVOKE ALL ... FROM PUBLIC`, the caller read only from
`app_current_user_id()` and `app_current_group_id()`. The owner holds table-level `SELECT` on
everything the functions read. Refusals are named check violations mapped in `app/errors.py`:

| constraint name | API |
| --- | --- |
| `opendong_file_not_found` | 404 `not_found` |
| `opendong_file_not_attendee` | 403 `not_attendee` |
| `opendong_file_not_editor` | 403 `not_file_editor` |
| `opendong_file_not_editable` | 409 `not_editable` |
| `opendong_file_limit` | 409 `limit_reached` |
| `opendong_file_event_full` | 409 `event_storage_full` |
| `opendong_file_group_full` | 409 `group_storage_full` |
| `opendong_file_server_full` | 409 `server_storage_full` |
| `opendong_file_upload_id` | 409 `upload_id_conflict` |

The downgrade refuses, and changes nothing, while `event_files` has a row.

Tests of the server task, as the application role: a member of the group who may not see the
event (plain member and admin) gets 404 on all four routes; a member of another group gets 404
with either group id; an empty session setting reads nothing; a direct `INSERT` or `DELETE` is
refused; concurrent uploads at the edge of each quota never exceed it; every deletion path
leaves the key in the outbox; draft and cancelled events refuse an upload and still serve and
delete their files.

### Backups

Today `app.storage.backup` writes every object into a new tar each day and keeps 14: 5 GiB of
shared files would cost up to 70 GiB.

- The daily tar **skips the prefix `event-files/`**.
- A second script keeps **one incremental mirror** of that prefix in the backup directory. It
  copies keys that are not there yet (objects are immutable, so a present file with the right
  size is current), writes each through a temporary file, and moves files whose key is gone
  from the bucket into a `deleted/` folder, from which they are removed after `KEEP_DAYS`. So
  there is one copy of each object, and a deletion by mistake can be undone for as long as with
  the tar. A failed or partial listing changes nothing; so does an empty listing while the
  mirror is not empty, unless the operator forces it.
- It runs after the database dump, like the object backup. It only lists and reads the bucket
  and prints counts, never keys.
- Restore uploads the mirror with the content type of each extension and
  `Content-Disposition: attachment` (the original name is in the database).
- The mirror holds personal data in plain form, and being a single copy it protects against
  losing the server only once it is copied elsewhere, encrypted.

### Proxy, CDN and storage

The upload goes through the API (the content must be inspected), so the **API host** has to
accept about 21 MiB:

- Traefik: the entry point's `transport.respondingTimeouts.readTimeout` covers reading the whole
  request **including the body and defaults to 60 s**, which cuts a 20 MiB upload below about
  350 KiB/s. Set it to at least 600 s on the entry point of the API host (it applies to every
  router of that entry point). If a `buffering` middleware is used, `maxRequestBodyBytes` must
  be at least 22,020,096; without one there is no body limit.
- Other proxies: allow a 22 MiB body (nginx defaults to 1 MiB) and the same time to send it.
- A CDN in front of the API: check its upload size limit, the time it allows for a request body
  and for the origin's answer, and that it passes the body on without caching. Some CDNs and
  plans are below these values; then the upload host must bypass the CDN.
- The server writes to the object store through `OPENDONG_S3_ENDPOINT_URL`, so the S3 host
  must also accept a 20 MiB `PUT`. It should add `X-Content-Type-Options: nosniff`. A CDN must
  not cache or rewrite it (as today).
- Operators size the object store and the backup disk for the server quota on top of the
  images (`init-storage.sh` defaults to 20 GB).

## Consequences

- The server now stores files it cannot sanitise. It never executes, extracts or renders them,
  and serves them only as attachments from the store's host, but a member can still share a
  malicious document with the others. Content sniffing narrows types, it is not a malware scan,
  a crafted file can be valid as two types, and an office container can carry entries that are
  not inspected.
- Shared photos keep the place and time they were taken, also on every phone that saves them
  and wherever they are forwarded. The privacy notice and the threat model must say so. Music
  and documents keep all their metadata.
- A group member learns from `group_storage_full` or `server_storage_full` that others use
  space, not who or what.
- One member can fill an event, five events fill a group, five groups fill the server. The
  admin's only remedy for a group is deleting files in events they can see.
- Shared files outlive their uploader's account and go on counting against the quotas. The
  deleted person can no longer remove them.
- At 200 uploads an hour one user can send up to about 3.9 GiB an hour; the quotas bound what is
  kept.
- Downloads leave the app: they stay on the phone after logout, event cancel, deletion of the
  file or loss of access.
- A URL keeps working for up to 5 minutes after access is lost, as for receipts.
- Previews are in the database and so in every database dump until it expires.
- The API process holds uploads in memory; a small server serves three at a time.
- Follow-up: server, app, backup script and restore, `deploy/README.md`, the threat model (new
  data type; section 3.1 and 4) and the privacy notice, both of which must state that shared
  files remain after account deletion. The server does not rely on Garage returning the
  stored `Content-Disposition`: the presigned URL signs the response headers (see above).

## Alternatives considered

- **Presigned upload straight to the store:** spares the proxy and the API's memory, but the
  server would publish or have to re-read content it never checked, and size and quota would be
  enforced after the fact.
- **Client-chosen file id, as for expenses:** after a delete the same id could come back with
  other content, and a phone would keep showing its old copy.
- **Quota counters on `events`, `groups` and a server row:** cheaper to read, but every deletion
  path, cascades included, must keep them right. The sums are small at these limits.
- **`INSERT` and `DELETE` grants with RLS and triggers:** the quota needs sums over events the
  caller may not see, so a definer function is needed anyway; one write door is simpler to
  review.
- **Delete a person's files with their account:** erases their photos and documents, but takes
  shared memories away from the others. The owner chose to keep them.
- **Decide the type from the extension or the client's type:** both are chosen by the sender.
- **Tar shared files daily with the images:** up to fourteen copies of the largest data.
- **Thumbnails fetched as objects:** a download per row, which the owner ruled out.
