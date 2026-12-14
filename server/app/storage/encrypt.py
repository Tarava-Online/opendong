"""Encrypt the objects that are already in the bucket, or decrypt them again (ADR-0015).

``python -m app.storage.encrypt`` encrypts every plain object and re-encrypts those of an older
media key with the first one. ``--decrypt`` turns everything back into plain objects, for a return
to a server without media keys. Stop the API first: it reads encrypted objects only.

Objects are replaced one by one and each is checked before it is written, so a run that breaks off
can simply be repeated. Output is counts and exception class names only.
"""

import argparse
import logging
import sys
import warnings
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from app.settings import Settings
from app.storage.encrypted import SEALED_CONTENT_TYPE
from app.storage.mirror import CONTENT_TYPES, PREFIX
from app.storage.sealed import MAGIC, MediaKeys, SealError
from app.storage.setup import build_media_keys, build_s3_store


@dataclass
class Counts:
    changed: int = 0
    current: int = 0


def convert(client: Any, bucket: str, keys: MediaKeys, *, decrypt: bool = False) -> Counts:
    counts = Counts()
    names = [
        listed["Key"]
        for page in client.get_paginator("list_objects_v2").paginate(Bucket=bucket)
        for listed in page.get("Contents", [])
    ]
    for name in names:
        body = client.get_object(Bucket=bucket, Key=name)["Body"]
        try:
            stored = body.read()
        finally:
            body.close()
        sealed = stored.startswith(MAGIC)
        # Raises for an object of an unknown key: it must not be encrypted a second time.
        plain = keys.unseal(name, stored) if sealed else stored
        if (decrypt and not sealed) or (not decrypt and sealed and keys.is_current(stored)):
            counts.current += 1
            continue
        extra = {"ContentDisposition": "attachment"} if name.startswith(PREFIX) else {}
        if decrypt:
            content = plain
            content_type = CONTENT_TYPES.get(name.rpartition(".")[2], SEALED_CONTENT_TYPE)
        else:
            content, content_type = keys.seal(name, plain), SEALED_CONTENT_TYPE
            if keys.unseal(name, content) != plain:
                raise SealError("the encrypted object does not open")
        client.put_object(Bucket=bucket, Key=name, Body=content, ContentType=content_type, **extra)
        counts.changed += 1
    return counts


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.storage.encrypt")
    parser.add_argument("--decrypt", action="store_true")
    args = parser.parse_args(argv)
    try:
        settings = Settings()
        keys = build_media_keys(settings)
        if keys is None:
            print("no media key is set: nothing was changed", file=sys.stderr)
            return 1
        store = build_s3_store(settings)
        counts = convert(store.upload_client, store.bucket, keys, decrypt=args.decrypt)
    except Exception as exc:  # noqa: BLE001 - no message and no traceback may be printed
        print(f"conversion failed ({type(exc).__name__}); it can be repeated", file=sys.stderr)
        return 1
    done = "decrypted" if args.decrypt else "encrypted"
    print(f"{done} {counts.changed} objects, {counts.current} already were", file=sys.stderr)
    return 0


if __name__ == "__main__":
    # Log records and warnings of the libraries can name the endpoint or a key.
    logging.disable(logging.CRITICAL)
    warnings.simplefilter("ignore")
    sys.exit(main())
