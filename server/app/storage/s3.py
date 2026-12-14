"""S3-compatible ``ObjectStore`` (boto3). Network calls run in a worker thread."""

import asyncio
import logging
from collections.abc import Callable
from typing import Any, Protocol

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

from app.storage import ObjectStoreError

logger = logging.getLogger("opendong.storage")

# At DEBUG these libraries log requests: headers with the credential, object keys and bodies.
for _name in ("boto3", "botocore", "s3transfer", "urllib3"):
    logging.getLogger(_name).setLevel(logging.WARNING)

CONNECT_TIMEOUT_SECONDS = 3
READ_TIMEOUT_SECONDS = 10
# For the writes of shared files, up to 20 MiB (ADR-0009).
UPLOAD_READ_TIMEOUT_SECONDS = 60


class ObjectBody(Protocol):
    """The content of an object, read from the network as it is asked for."""

    def read(self, amt: int | None = None) -> bytes: ...

    def close(self) -> None: ...


class S3ObjectStore:
    def __init__(
        self, *, endpoint_url: str, bucket: str, region: str, access_key: str, secret_key: str
    ) -> None:
        self.bucket = bucket
        config = Config(
            signature_version="s3v4",
            s3={"addressing_style": "path"},  # self-hosted stores have no per-bucket DNS
            connect_timeout=CONNECT_TIMEOUT_SECONDS,
            read_timeout=READ_TIMEOUT_SECONDS,
            retries={"total_max_attempts": 2, "mode": "standard"},
            # The newer default checksums are not understood by every compatible store.
            request_checksum_calculation="when_required",
            response_checksum_validation="when_required",
        )
        session = boto3.session.Session()

        def client(settings: Config) -> Any:
            return session.client(
                "s3",
                endpoint_url=endpoint_url,
                region_name=region,
                aws_access_key_id=access_key,
                aws_secret_access_key=secret_key,
                config=settings,
            )

        self.client = client(config)
        self.upload_client = client(config.merge(Config(read_timeout=UPLOAD_READ_TIMEOUT_SECONDS)))

    async def _call(self, operation: Callable[..., Any], **params: Any) -> None:
        try:
            await asyncio.to_thread(operation, **params)
        except (BotoCoreError, ClientError, OSError) as exc:
            # Class name only: botocore messages contain the endpoint, bucket and key.
            logger.warning("object store request failed (%s)", type(exc).__name__)
            raise ObjectStoreError("object store request failed") from None

    async def put(
        self, key: str, data: bytes, content_type: str, content_disposition: str | None = None
    ) -> None:
        client, extra = self.client, {}
        if content_disposition is not None:
            client, extra = self.upload_client, {"ContentDisposition": content_disposition}
        await self._call(
            client.put_object,
            Bucket=self.bucket,
            Key=key,
            Body=data,
            ContentType=content_type,
            **extra,
        )

    async def delete(self, key: str) -> None:
        await self._call(self.client.delete_object, Bucket=self.bucket, Key=key)

    def get(self, key: str) -> tuple[ObjectBody, int] | None:
        """The content and size of one object, or None when it is gone. Blocking: call it, and
        read the body, in a worker thread. Raises the errors of botocore."""
        try:
            response = self.client.get_object(Bucket=self.bucket, Key=key)
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") == "NoSuchKey":
                return None
            raise
        return response["Body"], response["ContentLength"]

    def presigned_get_url(
        self,
        key: str,
        expires_in: int,
        *,
        content_disposition: str | None = None,
        content_type: str | None = None,
    ) -> str:
        params = {"Bucket": self.bucket, "Key": key}
        if content_disposition is not None:
            params["ResponseContentDisposition"] = content_disposition
        if content_type is not None:
            params["ResponseContentType"] = content_type
        return self.client.generate_presigned_url("get_object", Params=params, ExpiresIn=expires_in)
