"""Write every object of the bucket to standard output as one uncompressed tar stream.

``python -m app.storage.backup``, run by ``deploy/backup-objects.sh`` with the settings and
secret files of the API. It only lists and reads. Standard output carries the tar and nothing
else. Standard error gets counts and exception class names only: the messages of botocore
contain the endpoint, the bucket and the keys.
"""

import io
import logging
import sys
import tarfile
import warnings
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any, BinaryIO, cast

from botocore.exceptions import ClientError

from app.settings import Settings
from app.storage.s3 import S3ObjectStore
from app.storage.setup import build_store


@dataclass
class Counts:
    written: int = 0
    vanished: int = 0  # deleted between the listing and the read
    unsafe: int = 0  # a key that must not become a path


def _listing(client: Any, bucket: str) -> Iterator[dict[str, Any]]:
    for page in client.get_paginator("list_objects_v2").paginate(Bucket=bucket):
        yield from page.get("Contents", [])  # an empty bucket has no "Contents"


def _read(client: Any, bucket: str, key: str) -> bytes | None:
    """The content of one object, or None when it is gone."""
    try:
        response = client.get_object(Bucket=bucket, Key=key)
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "NoSuchKey":
            return None
        raise
    body = response["Body"]
    try:
        return body.read()
    finally:
        body.close()


def write_backup(client: Any, bucket: str, out: BinaryIO) -> Counts:
    """One tar member per object, named by its key. Holds one object in memory at a time.

    Any failure but a vanished object raises, and then the tar gets no end marker.
    """
    counts = Counts()
    with tarfile.open(fileobj=out, mode="w|") as archive:
        for listed in _listing(client, bucket):
            key = listed["Key"]
            if key.startswith("/") or ".." in key:
                counts.unsafe += 1
                continue
            data = _read(client, bucket, key)
            if data is None:
                counts.vanished += 1
                continue
            member = tarfile.TarInfo(key)
            member.size = len(data)
            member.mtime = int(listed["LastModified"].timestamp())
            member.mode = 0o600
            archive.addfile(member, io.BytesIO(data))
            del data  # before the next object is read
            counts.written += 1
    out.flush()
    return counts


def main() -> int:
    try:
        store = cast(S3ObjectStore, build_store(Settings()))
        counts = write_backup(store.client, store.bucket, sys.stdout.buffer)
    except Exception as exc:  # noqa: BLE001 - no message and no traceback may be printed
        print(f"object backup failed ({type(exc).__name__})", file=sys.stderr)
        return 1
    if counts.unsafe:
        print(f"warning: skipped {counts.unsafe} objects with an unsafe key", file=sys.stderr)
    print(
        f"backed up {counts.written} objects, skipped {counts.vanished} deleted meanwhile",
        file=sys.stderr,
    )
    return 0


if __name__ == "__main__":
    # Log records and warnings of the libraries can name the endpoint or a key.
    logging.disable(logging.CRITICAL)
    warnings.simplefilter("ignore")
    sys.exit(main())
