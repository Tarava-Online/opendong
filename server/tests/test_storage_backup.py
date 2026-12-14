"""The backup of the object store, with a fake S3 client (no network)."""

import io
import subprocess
import sys
import tarfile
from collections.abc import Iterator
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest
from botocore.exceptions import ClientError, EndpointConnectionError
from botocore.response import StreamingBody
from botocore.stub import Stubber

from app.storage import backup
from tests.conftest import S3_SETTINGS, SERVER_DIR

MODIFIED = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)
DATABASE_URL = "postgresql://u:db-password@127.0.0.1:1/db"
BUCKET = "private-bucket-name"
ENDPOINT = "https://store.invalid"
SECRET_KEY = "very-secret-key"


def _client_error(code: str) -> ClientError:
    message = f"{ENDPOINT} {BUCKET} {SECRET_KEY} avatars/a.jpg"
    return ClientError({"Error": {"Code": code, "Message": message}}, "GetObject")


class FakeS3:
    """Only the two reads of the backup: any other call is an ``AttributeError``."""

    def __init__(self, objects: dict[str, bytes], page_size: int = 1000) -> None:
        self.objects = objects
        self.page_size = page_size
        self.errors: dict[str, Exception] = {}
        self.list_error: Exception | None = None
        self.reads: list[str] = []

    def get_paginator(self, operation: str) -> "FakeS3":
        assert operation == "list_objects_v2"
        return self

    def paginate(self, *, Bucket: str) -> Iterator[dict[str, Any]]:
        assert Bucket == BUCKET
        keys = list(self.objects)
        for start in range(0, max(len(keys), 1), self.page_size):
            if self.list_error and start:
                raise self.list_error
            page = keys[start : start + self.page_size]
            yield (
                {"Contents": [{"Key": k, "LastModified": MODIFIED} for k in page]} if page else {}
            )

    def get_object(self, *, Bucket: str, Key: str) -> dict[str, Any]:
        assert Bucket == BUCKET
        self.reads.append(Key)
        if Key in self.errors:
            raise self.errors[Key]
        return {"Body": io.BytesIO(self.objects[Key])}


def _members(data: bytes) -> dict[str, bytes]:
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:") as archive:  # "r:" = uncompressed
        return {m.name: archive.extractfile(m).read() for m in archive.getmembers()}


@pytest.fixture
def run(monkeypatch: pytest.MonkeyPatch, capsysbinary: pytest.CaptureFixture[bytes]):
    """Run ``main`` against a fake client; returns the exit code, stdout and stderr."""
    monkeypatch.setenv("OPENDONG_DATABASE_URL", DATABASE_URL)

    def _run(client: FakeS3) -> tuple[int, bytes, str]:
        store = SimpleNamespace(client=client, bucket=BUCKET)
        monkeypatch.setattr(backup, "build_s3_store", lambda settings: store)
        code = backup.main()
        out, err = capsysbinary.readouterr()
        return code, out, err.decode()

    return _run


def _assert_no_details(stderr: str, *keys: str) -> None:
    for value in (BUCKET, ENDPOINT, "store.invalid", SECRET_KEY, "db-password", "Traceback", *keys):
        assert value not in stderr


def test_tar_holds_every_object_under_its_key(run) -> None:
    long_key = "receipts/" + "a" * 150 + ".jpg"  # longer than a plain ustar name
    objects = {"avatars/a.jpg": b"\xff\xd8one", "receipts/b.jpg": b"x" * 70_000, long_key: b""}
    code, out, err = run(FakeS3(objects))
    assert code == 0
    assert _members(out) == objects
    assert err == "backed up 3 objects, skipped 0 deleted meanwhile\n"
    with tarfile.open(fileobj=io.BytesIO(out), mode="r:") as archive:
        member = archive.getmember("avatars/a.jpg")
    assert (member.mtime, member.mode) == (int(MODIFIED.timestamp()), 0o600)


def test_every_page_is_read(run) -> None:
    objects = {f"avatars/{i}.jpg": str(i).encode() for i in range(7)}
    code, out, _ = run(FakeS3(objects, page_size=3))
    assert code == 0
    assert _members(out) == objects


def test_the_boto3_paginator_follows_the_continuation_token() -> None:
    from app.settings import Settings
    from app.storage.setup import build_store

    store = build_store(Settings(database_url=DATABASE_URL, **S3_SETTINGS))
    out = io.BytesIO()
    with Stubber(store.client) as stub:
        stub.add_response(
            "list_objects_v2",
            {
                "IsTruncated": True,
                "NextContinuationToken": "next",
                "Contents": [{"Key": "a", "LastModified": MODIFIED}],
            },
            {"Bucket": store.bucket},
        )
        stub.add_response(
            "get_object",
            {"Body": StreamingBody(io.BytesIO(b"A"), 1)},
            {"Bucket": store.bucket, "Key": "a"},
        )
        stub.add_response(
            "list_objects_v2",
            {"IsTruncated": False, "Contents": [{"Key": "b", "LastModified": MODIFIED}]},
            {"Bucket": store.bucket, "ContinuationToken": "next"},
        )
        stub.add_client_error(
            "get_object",
            "NoSuchKey",
            http_status_code=404,
            expected_params={"Bucket": store.bucket, "Key": "b"},
        )
        counts = backup.write_backup(store.client, store.bucket, out)
        stub.assert_no_pending_responses()
    assert counts == backup.Counts(written=1, vanished=1)
    assert _members(out.getvalue()) == {"a": b"A"}


def test_an_empty_bucket_gives_a_valid_tar(run) -> None:
    code, out, err = run(FakeS3({}))
    assert code == 0
    assert len(out) >= 1024  # the end marker, not an empty file
    assert _members(out) == {}
    assert err.startswith("backed up 0 objects")
    # deploy/backup-objects.sh verifies with the system's tar.
    subprocess.run(["tar", "-tf", "-"], input=out, check=True, capture_output=True)  # noqa: S607


def test_the_restore_command_of_the_deploy_readme(
    run, monkeypatch: pytest.MonkeyPatch, capsysbinary: pytest.CaptureFixture[bytes]
) -> None:
    """The documented Python code, as written, on a tar of the backup."""
    objects = {"avatars/a.jpg": b"a", "receipts/b.jpg": b"b" * 30_000}
    _, archive, _ = run(FakeS3(objects))
    readme = (SERVER_DIR.parent / "deploy" / "README.md").read_text(encoding="utf-8")
    command = "docker compose exec -T api python -c '\n"
    code = readme.split(command)[1].split("\n' < ")[0]
    assert "'" not in code  # it is single-quoted in the shell

    puts: list[dict[str, Any]] = []
    store = SimpleNamespace(
        client=SimpleNamespace(put_object=lambda **kwargs: puts.append(kwargs)), bucket=BUCKET
    )
    monkeypatch.setattr("app.storage.setup.build_s3_store", lambda settings: store)
    monkeypatch.setattr(sys, "stdin", SimpleNamespace(buffer=io.BytesIO(archive)))
    exec(compile(code, "restore", "exec"), {})  # noqa: S102 - code of this repository
    assert {p["Key"]: p["Body"] for p in puts} == objects
    assert {(p["Bucket"], p["ContentType"]) for p in puts} == {(BUCKET, "image/jpeg")}
    assert capsysbinary.readouterr().out == b"restored 2 objects\n"


def test_a_vanished_object_is_skipped(run) -> None:
    client = FakeS3({"avatars/a.jpg": b"a", "avatars/gone.jpg": b"g", "avatars/c.jpg": b"c"})
    client.errors["avatars/gone.jpg"] = _client_error("NoSuchKey")
    code, out, err = run(client)
    assert code == 0
    assert _members(out) == {"avatars/a.jpg": b"a", "avatars/c.jpg": b"c"}
    assert err == "backed up 2 objects, skipped 1 deleted meanwhile\n"
    _assert_no_details(err, "avatars/")


def test_unsafe_keys_are_skipped_and_counted(run) -> None:
    bad = ["/etc/owned", "../owned", "avatars/../../owned", "avatars/x..jpg"]
    client = FakeS3(dict.fromkeys(bad, b"bad") | {"avatars/ok.jpg": b"ok"})
    code, out, err = run(client)
    assert code == 0
    assert _members(out) == {"avatars/ok.jpg": b"ok"}
    assert client.reads == ["avatars/ok.jpg"]
    assert "warning: skipped 4 objects with an unsafe key\n" in err
    _assert_no_details(err, "owned", "avatars/")


@pytest.mark.parametrize(
    "error",
    [
        _client_error("AccessDenied"),
        _client_error("NoSuchBucket"),
        EndpointConnectionError(endpoint_url=ENDPOINT),
        OSError(f"{ENDPOINT} {SECRET_KEY}"),
        RuntimeError(f"{BUCKET} avatars/b.jpg"),
    ],
)
def test_a_failed_read_fails_the_run_without_details(run, error: Exception) -> None:
    client = FakeS3({"avatars/a.jpg": b"a", "avatars/b.jpg": b"b"})
    client.errors["avatars/b.jpg"] = error
    code, _, err = run(client)
    assert code == 1
    assert err == f"object backup failed ({type(error).__name__})\n"
    _assert_no_details(err, "avatars/")


def test_a_failed_later_page_fails_the_run(run) -> None:
    client = FakeS3({"avatars/a.jpg": b"a", "avatars/b.jpg": b"b"}, page_size=1)
    client.list_error = _client_error("InternalError")
    code, _, err = run(client)
    assert code == 1
    assert err == "object backup failed (ClientError)\n"


def test_a_body_that_breaks_off_fails_the_run(run) -> None:
    client = FakeS3({"avatars/a.jpg": b"a"})
    # Shorter than announced, as when the connection drops during the read.
    client.get_object = lambda **_: {"Body": StreamingBody(io.BytesIO(b"a"), 5)}
    code, _, err = run(client)
    assert code == 1
    assert err == "object backup failed (IncompleteReadError)\n"


@pytest.mark.parametrize(
    ("overrides", "failure"),
    [
        ({}, "EndpointConnectionError"),  # port 1: connection refused
        ({"OPENDONG_S3_BUCKET": ""}, "StorageConfigError"),
        ({"OPENDONG_S3_SECRET_KEY_FILE": "/nonexistent/secret-file"}, "FileNotFoundError"),
    ],
)
def test_the_command_prints_a_class_name_and_nothing_else(
    overrides: dict[str, str], failure: str
) -> None:
    """The real command in its own process: libraries and logging included."""
    env = {"OPENDONG_DATABASE_URL": DATABASE_URL}
    env |= {f"OPENDONG_{name.upper()}": value for name, value in S3_SETTINGS.items()}
    if "OPENDONG_S3_SECRET_KEY_FILE" in overrides:
        del env["OPENDONG_S3_SECRET_KEY"]  # the variable would win over the file
    result = subprocess.run(  # noqa: S603 - a fixed command
        [sys.executable, "-m", "app.storage.backup"],
        cwd=SERVER_DIR,
        env=env | overrides,
        capture_output=True,
        timeout=60,
        check=False,
    )
    assert result.returncode == 1
    assert result.stderr.decode() == f"object backup failed ({failure})\n"
    # A failure before or during the listing writes no complete archive.
    assert result.stdout == b""
