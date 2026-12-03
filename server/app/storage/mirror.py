"""One incremental copy of the shared files of events in a directory, and its restore
(ADR-0009).

``python -m app.storage.mirror <directory>``, run by ``deploy/backup-files.sh`` with the
settings and secret files of the API. It only lists and reads the bucket.

- ``<directory>/event-files/`` holds one file per object, named like its key. Objects never
  change, so a file with the listed size is current. A new one is written through a temporary
  file.
- A file whose key is gone from the bucket moves to ``<directory>/deleted/`` and is removed
  from there ``KEEP_DAYS`` days later (default 14).
- An object that cannot be copied does not stop the others. A mirrored file whose object has
  another size is kept as it is. Both are reported by their position in the listing.
- Nothing moves or is removed unless the whole listing and every copy succeeded and no size
  differed. Nor when the listing is empty while the mirror holds files, or lacks more than
  half of them and more than 10, unless ``--force-empty`` says so.

``--restore`` uploads ``<directory>/event-files/`` to the bucket instead, each file with the
content type of its extension and as an attachment.

Output is counts and exception class names only: never a key, a name or an endpoint.
"""

import argparse
import logging
import os
import re
import sys
import time
import warnings
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, cast

from botocore.exceptions import ClientError

from app.events.filetypes import TYPES
from app.settings import Settings
from app.storage.s3 import S3ObjectStore
from app.storage.setup import build_store

PREFIX = "event-files/"
DELETED = "deleted"
DEFAULT_KEEP_DAYS = 14
_CHUNK = 1024 * 1024
# More mirrored files than this, and more than half of them, missing: nothing moves.
_MAX_MISSING = 10
_MAX_POSITIONS = 20  # printed
CONTENT_TYPES = {kind.extension: kind.content_type for kind in TYPES}
# The form of the keys, a CHECK of migration 0018: nothing else becomes a path.
_NAME = re.compile(
    r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\."
    f"({'|'.join(CONTENT_TYPES)})"
)


class EmptyListing(Exception):
    """The bucket lists no file while the mirror holds some."""


@dataclass
class Counts:
    copied: int = 0
    current: int = 0
    moved: int = 0  # to deleted/
    removed: int = 0  # from deleted/
    vanished: int = 0  # deleted between the listing and the read
    unsafe: int = 0  # a key of another form
    held_back: int = 0  # missing from the listing, too many to move
    # Positions in the listing, from 1: no key is ever printed.
    failed: list[int] = field(default_factory=list)
    mismatched: list[int] = field(default_factory=list)

    @property
    def complete(self) -> bool:
        return not (self.failed or self.mismatched or self.held_back)


def _listing(client: Any, bucket: str, counts: Counts) -> dict[str, int]:
    """name: size of every shared file. Raises before anything is touched."""
    found = {}
    pages = client.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=PREFIX)
    for page in pages:
        for listed in page.get("Contents", []):
            name = listed["Key"].removeprefix(PREFIX)
            if listed["Key"].startswith(PREFIX) and _NAME.fullmatch(name):
                found[name] = listed["Size"]
            else:
                counts.unsafe += 1
    return found


def _files(directory: Path) -> list[Path]:
    return [path for path in directory.iterdir() if _NAME.fullmatch(path.name)]


def _copy(client: Any, bucket: str, name: str, size: int, target: Path) -> bool:
    """Write one object through a temporary file; False when it is gone."""
    try:
        response = client.get_object(Bucket=bucket, Key=PREFIX + name)
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "NoSuchKey":
            return False
        raise
    body = response["Body"]
    part = target.with_name(f".{name}.part")
    try:
        written = 0
        with part.open("wb") as out:
            while chunk := body.read(_CHUNK):
                out.write(chunk)
                written += len(chunk)
            out.flush()
            os.fsync(out.fileno())
        if written != size:
            raise OSError("an object has another size than listed")
        part.replace(target)
    finally:
        body.close()
        part.unlink(missing_ok=True)
    return True


def _mirror_one(
    client: Any, bucket: str, directory: Path, name: str, size: int, counts: Counts, position: int
) -> None:
    target = directory / PREFIX.rstrip("/") / name
    earlier = directory / DELETED / name
    existing = target if target.is_file() else earlier
    if existing.is_file():
        # Objects never change: a copy of another size is not overwritten.
        if existing.stat().st_size != size:
            counts.mismatched.append(position)
            return
        if existing == earlier:  # it is in the bucket again
            earlier.replace(target)
        counts.current += 1
    elif _copy(client, bucket, name, size, target):
        counts.copied += 1
    else:
        counts.vanished += 1


def mirror(
    client: Any,
    bucket: str,
    directory: Path,
    *,
    keep_days: int = DEFAULT_KEEP_DAYS,
    force_empty: bool = False,
    now: float | None = None,
) -> Counts:
    counts = Counts()
    current, deleted = directory / PREFIX.rstrip("/"), directory / DELETED
    for path in (current, deleted):
        path.mkdir(mode=0o700, parents=True, exist_ok=True)
    listed = _listing(client, bucket, counts)
    if not listed and not force_empty and _files(current):
        raise EmptyListing
    # Judged before the copies, which would add to the mirrored files.
    mirrored = _files(current)
    missing = [path for path in mirrored if path.name not in listed]
    for position, (name, size) in enumerate(listed.items(), 1):
        try:
            _mirror_one(client, bucket, directory, name, size, counts, position)
        except Exception:  # noqa: BLE001 - one bad object must not stop the others
            counts.failed.append(position)
    if not force_empty and len(missing) > _MAX_MISSING and 2 * len(missing) > len(mirrored):
        counts.held_back = len(missing)
    if not counts.complete:
        return counts
    now = time.time() if now is None else now
    for path in missing:
        gone = deleted / path.name
        path.replace(gone)
        os.utime(gone, (now, now))  # KEEP_DAYS counts from here
        counts.moved += 1
    for path in _files(deleted):
        if now - path.stat().st_mtime > keep_days * 86400:
            path.unlink()
            counts.removed += 1
    return counts


def restore(client: Any, bucket: str, directory: Path) -> int:
    """Upload every file of the mirror. Replaces equal keys and deletes nothing."""
    count = 0
    for path in sorted(_files(directory / PREFIX.rstrip("/"))):
        client.put_object(
            Bucket=bucket,
            Key=PREFIX + path.name,
            Body=path.read_bytes(),
            ContentType=CONTENT_TYPES[path.suffix.removeprefix(".")],
            # The name of the file is in the database.
            ContentDisposition="attachment",
        )
        count += 1
    return count


def _report_problems(counts: Counts) -> None:
    for positions, what in (
        (counts.failed, "objects could not be copied"),
        (counts.mismatched, "mirrored files differ in size and were kept"),
    ):
        if positions:
            shown = ", ".join(str(p) for p in positions[:_MAX_POSITIONS])
            print(f"error: {len(positions)} {what} (listing positions {shown})", file=sys.stderr)
    if counts.held_back:
        print(
            f"error: {counts.held_back} mirrored files are missing from the listing, more than "
            "half (--force-empty accepts it)",
            file=sys.stderr,
        )
    if not counts.complete:
        print("nothing was moved or removed", file=sys.stderr)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.storage.mirror")
    parser.add_argument("directory", type=Path)
    parser.add_argument("--restore", action="store_true")
    parser.add_argument("--force-empty", action="store_true")
    args = parser.parse_args(argv)
    os.umask(0o077)  # the mirror holds personal data
    action = "restore" if args.restore else "backup"
    try:
        store = cast(S3ObjectStore, build_store(Settings()))
        if args.restore:
            count = restore(store.upload_client, store.bucket, args.directory)
            print(f"restored {count} shared files", file=sys.stderr)
            return 0
        keep_days = int(os.environ.get("KEEP_DAYS") or DEFAULT_KEEP_DAYS)
        counts = mirror(
            store.client,
            store.bucket,
            args.directory,
            keep_days=keep_days,
            force_empty=args.force_empty,
        )
    except EmptyListing:
        print(
            "shared file backup refused: the bucket lists no file but the mirror holds some; "
            "nothing was changed (--force-empty accepts an empty bucket)",
            file=sys.stderr,
        )
        return 1
    except Exception as exc:  # noqa: BLE001 - no message and no traceback may be printed
        print(f"shared file {action} failed ({type(exc).__name__})", file=sys.stderr)
        return 1
    if counts.unsafe:
        print(f"warning: skipped {counts.unsafe} objects with another key", file=sys.stderr)
    print(
        f"shared files: copied {counts.copied}, current {counts.current}, "
        f"moved to deleted {counts.moved}, removed {counts.removed}, "
        f"skipped {counts.vanished} deleted meanwhile",
        file=sys.stderr,
    )
    _report_problems(counts)
    return 0 if counts.complete else 1


if __name__ == "__main__":
    # Log records and warnings of the libraries can name the endpoint or a key.
    logging.disable(logging.CRITICAL)
    warnings.simplefilter("ignore")
    sys.exit(main())
