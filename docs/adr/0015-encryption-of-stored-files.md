# 0015. Encryption of stored files and backups

- Status: Proposed
- Date: 2026-12-14
- Amends: [0006](0006-expenses-receipts.md), [0009](0009-event-shared-files.md) (how files are
  stored and downloaded; what may be uploaded, seen and deleted does not change)

(0014 is reserved for live location, DONG-110.)

## Context

The specification asks for encryption at rest (D9, quoted by [0010](0010-chat-module.md)), but
the server relied on the operator for it: photos, receipts and shared files lie in the object
store as they are, and so do the daily backups. Whoever gets a copy of the disk, a snapshot of
the host, a backup or the credentials of the store can look at every picture. Cutting files into
pieces does not help; the store already does that, and the pieces can be read.

## Decision

### Stored files

With a **media key** the API encrypts every object before it goes to the store and decrypts it
while it sends it. The format is in `app/storage/sealed.py`: a random AES-256 key per object,
wrapped by a key derived from the media key, and AES-256-GCM over chunks of 256 KiB. The object's
name and the number and end of the chunks are authenticated, so an object cannot be changed, cut
off or put in the place of another. The store sees no file name and no content type either.

- `OPENDONG_MEDIA_KEYS` holds one key per line. The first encrypts, all decrypt, so a key can be
  replaced. No key: files are stored as before. New servers of the deploy kit get a key.
- The wrapped key travels in the object. There is no migration, and the mirror and the tar of the
  backups copy encrypted objects without knowing a key.
- With a key the API never serves a plain object: somebody who can write to the bucket cannot
  plant a picture. Files stored earlier are encrypted once by `app.storage.encrypt`, with the API
  stopped.

### Downloads

A presigned URL of the store would give encrypted bytes. The API answers instead with
`<OPENDONG_PUBLIC_URL>/v1/media/<token>`. The token names one object, its type and its download
name, is encrypted and authenticated, and lives as long as the presigned URL did (5 minutes). It
is the permission, and the query parameter `v` is not: it is an HMAC of the object key, the same in
every URL of one object, so that the app can keep a picture it has loaded (0.11.1). The access check happens before it is handed out, and the request carries no
bearer token. The app needs no change, because it loads the URLs it is given. A file is decrypted
chunk by chunk, so a download holds about half a MiB; at most 200 run at once per process and
40 per client address, and one that does not move for 30 seconds is broken off together with its connection.

No client uses the store any more, so it no longer needs a public host, and `http` inside the
deployment's own network is accepted for it.

### Backups

The database dump holds names, phone numbers, amounts, chat and the tiny previews of photos. With
`secrets/backup_recipients` (public keys of [age](https://age-encryption.org)) the dump and the
tar of the images are encrypted before they reach the disk. The private key stays with the
operator, off the server.

### What it does not protect against

The running server holds the media key. Whoever controls it, the operator included, can read the
files, and so can a CDN or proxy that ends TLS in front of the API while a file passes. This is
not end-to-end encryption and must not be described as such. Losing every copy of the media key
loses every stored file.

## Alternatives considered

- **Encryption of the disk.** Good against a stolen disk, nothing for backups, the store's
  credentials or other programs on the host, and not possible without rebuilding a live server.
- **Encryption by the store (SSE-C).** The backups would read plain files again or need every key.
- **Decryption on the phone.** Needs an app release and breaks older versions. The key would come
  through the same API, so it protects little more.
- **End-to-end encryption.** The only answer to a curious operator, but the server could not
  check the type of a file, re-encode photos or make previews; a new member needs the key from
  another phone, and a lost phone can mean lost files. Left for a later decision.

## Consequences

- Downloads use the API's processor and bandwidth instead of the store's.
- The operator must keep the media key and the private backup key apart from the backups.
- Plain copies made earlier (old backups, the mirror, free disk blocks) remain until they expire
  or are removed.
- The privacy text may say that stored files and backups are encrypted once both are switched on
  and the old backups are gone.
