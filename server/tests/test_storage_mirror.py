"""The mirror of the shared files and its restore (ADR-0009), with a fake S3 client."""

import io
import os
import uuid
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from botocore.exceptions import ClientError

from app.storage import backup, mirror
from tests.test_storage_backup import BUCKET, DATABASE_URL, MODIFIED

DAY = 86400


def key(extension: str = "pdf") -> str:
    return f"event-files/{uuid.uuid4()}.{extension}"


class FakeS3:
    def __init__(self, objects: dict[str, bytes]) -> None:
        self.objects = objects
        self.reads: list[str] = []
        self.puts: list[dict[str, Any]] = []
        self.list_error: Exception | None = None
        self.read_error: Exception | None = None

    def get_paginator(self, operation: str) -> "FakeS3":
        assert operation == "list_objects_v2"
        return self

    def paginate(self, *, Bucket: str, Prefix: str = "") -> Iterator[dict[str, Any]]:
        listed = [
            {"Key": k, "Size": len(v), "LastModified": MODIFIED}
            for k, v in self.objects.items()
            if k.startswith(Prefix)
        ]
        yield {"Contents": listed} if listed else {}
        if self.list_error:
            raise self.list_error

    def get_object(self, *, Bucket: str, Key: str) -> dict[str, Any]:
        self.reads.append(Key)
        if self.read_error:
            raise self.read_error
        return {"Body": io.BytesIO(self.objects[Key])}

    def put_object(self, **params: Any) -> None:
        self.puts.append(params)


def names(directory: Path) -> set[str]:
    return {path.name for path in directory.iterdir()}


def base(name: str) -> str:
    return name.removeprefix("event-files/")


def run(client: FakeS3, directory: Path, **options: Any) -> mirror.Counts:
    return mirror.mirror(client, BUCKET, directory, **options)


def test_only_missing_objects_are_copied(tmp_path: Path) -> None:
    first, second = key(), key("mp3")
    client = FakeS3({first: b"one", "avatars/a.jpg": b"not here"})
    assert run(client, tmp_path) == mirror.Counts(copied=1)
    client.objects[second] = b"two"
    client.reads.clear()
    assert run(client, tmp_path) == mirror.Counts(copied=1, current=1)
    assert client.reads == [second]
    current = tmp_path / "event-files"
    assert names(current) == {base(first), base(second)}
    assert (current / base(first)).read_bytes() == b"one"


def test_a_deleted_object_is_kept_for_the_keep_days(tmp_path: Path) -> None:
    gone, kept = key(), key()
    client = FakeS3({gone: b"g", kept: b"k"})
    run(client, tmp_path, now=1000.0)
    del client.objects[gone]
    assert run(client, tmp_path, now=2000.0).moved == 1
    assert names(tmp_path / "deleted") == {base(gone)}
    assert run(client, tmp_path, now=2000.0 + 14 * DAY).removed == 0
    assert run(client, tmp_path, now=2001.0 + 14 * DAY).removed == 1
    assert names(tmp_path / "deleted") == set()
    assert names(tmp_path / "event-files") == {base(kept)}


def test_an_empty_listing_changes_nothing_unless_forced(tmp_path: Path) -> None:
    name = key()
    run(FakeS3({name: b"x"}), tmp_path)
    with pytest.raises(mirror.EmptyListing):
        run(FakeS3({}), tmp_path)
    assert names(tmp_path / "event-files") == {base(name)}
    assert run(FakeS3({}), tmp_path, force_empty=True).moved == 1


def test_a_failed_listing_changes_nothing(tmp_path: Path) -> None:
    old = key()
    run(FakeS3({old: b"x"}), tmp_path)
    client = FakeS3({key(): b"new"})
    client.list_error = ClientError({"Error": {"Code": "InternalError"}}, "List")
    with pytest.raises(ClientError):
        run(client, tmp_path)
    assert names(tmp_path / "event-files") == {base(old)}
    assert names(tmp_path / "deleted") == set()


def test_an_unreadable_object_does_not_stop_the_others(tmp_path: Path) -> None:
    old, bad, good = key(), key(), key()
    run(FakeS3({old: b"x"}), tmp_path)
    client = FakeS3({bad: b"bad", good: b"good"})
    read = client.get_object

    def get_object(*, Bucket: str, Key: str) -> dict[str, Any]:
        if Key == bad:
            raise ClientError({"Error": {"Code": "InternalError"}}, "Get")
        return read(Bucket=Bucket, Key=Key)

    client.get_object = get_object
    assert run(client, tmp_path) == mirror.Counts(copied=1, failed=[1])
    assert names(tmp_path / "event-files") == {base(old), base(good)}
    assert names(tmp_path / "deleted") == set()


def test_a_size_mismatch_keeps_the_mirrored_copy(tmp_path: Path) -> None:
    changed, gone = key(), key()
    run(FakeS3({changed: b"good copy", gone: b"g"}), tmp_path)
    client = FakeS3({changed: b"bad"})
    assert run(client, tmp_path) == mirror.Counts(mismatched=[1])
    assert client.reads == []
    assert (tmp_path / "event-files" / base(changed)).read_bytes() == b"good copy"
    assert names(tmp_path / "event-files") == {base(changed), base(gone)}


@pytest.mark.parametrize(
    ("total", "kept", "held"), [(22, 11, False), (23, 11, True), (10, 1, False)]
)
def test_too_many_missing_files_move_nothing(
    tmp_path: Path, total: int, kept: int, held: bool
) -> None:
    objects = {key(): b"x" for _ in range(total)}
    run(FakeS3(objects), tmp_path)
    left = dict(list(objects.items())[:kept])
    counts = run(FakeS3(left), tmp_path)
    missing = total - kept
    assert (counts.held_back, counts.moved) == ((missing, 0) if held else (0, missing))
    if held:
        assert len(names(tmp_path / "event-files")) == total
        assert run(FakeS3(left), tmp_path, force_empty=True).moved == missing


def test_other_keys_never_become_paths(tmp_path: Path) -> None:
    client = FakeS3({"event-files/../../owned": b"x", "event-files/x.pdf": b"x"})
    assert run(client, tmp_path) == mirror.Counts(unsafe=2)
    assert client.reads == []


def test_the_restore_uploads_attachments(tmp_path: Path) -> None:
    objects = {key("pdf"): b"p", key("m4a"): b"m"}
    run(FakeS3(objects), tmp_path)
    client = FakeS3({})
    assert mirror.restore(client, BUCKET, tmp_path) == 2
    assert {p["Key"]: p["Body"] for p in client.puts} == objects
    assert {p["ContentType"] for p in client.puts} == {"application/pdf", "audio/mp4"}
    assert {p["ContentDisposition"] for p in client.puts} == {"attachment"}


def test_the_command_prints_counts_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("OPENDONG_DATABASE_URL", DATABASE_URL)
    monkeypatch.delenv("KEEP_DAYS", raising=False)
    name = key()
    client = FakeS3({name: b"x"})
    fake = SimpleNamespace(client=client, upload_client=client, bucket=BUCKET)
    monkeypatch.setattr(mirror, "build_s3_store", lambda settings: fake)
    mask = os.umask(0o022)
    try:
        assert mirror.main([str(tmp_path)]) == 0
        err = capsys.readouterr().err
        assert err.startswith("shared files: copied 1,") and base(name) not in err
        client.read_error = RuntimeError(f"{BUCKET} {name}")
        added = key()
        client.objects[added] = b"y"
        assert mirror.main([str(tmp_path)]) == 1
        err = capsys.readouterr().err
        assert "error: 1 objects could not be copied (listing positions 2)\n" in err
        assert base(added) not in err and BUCKET not in err
        client.list_error = RuntimeError(f"{BUCKET} {name}")
        assert mirror.main([str(tmp_path)]) == 1
        assert capsys.readouterr().err == "shared file backup failed (RuntimeError)\n"
    finally:
        os.umask(mask)


def test_the_daily_tar_skips_the_shared_files() -> None:
    client = FakeS3({key(): b"shared", "avatars/a.jpg": b"a"})
    out = io.BytesIO()
    assert backup.write_backup(client, BUCKET, out) == backup.Counts(written=1)
    assert client.reads == ["avatars/a.jpg"]
