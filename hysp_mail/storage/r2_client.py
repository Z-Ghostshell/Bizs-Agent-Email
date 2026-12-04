"""S3-compatible client for fetching raw .eml from R2."""

from __future__ import annotations

import hashlib
import logging
from threading import Lock

import boto3
from botocore.client import BaseClient
from botocore.config import Config as BotoConfig

from hysp_mail.config.settings import get_settings
from hysp_mail.storage.object_store import ObjectSizeExceeded
from hysp_mail.storage.physical_account import PurgeCredentials, UnknownPhysicalAccount, r2_account_from_endpoint

logger = logging.getLogger(__name__)

_client: BaseClient | None = None
_client_config_digest: bytes | None = None
_client_lock = Lock()


def _purge_s3_client(credentials: PurgeCredentials, account: str) -> BaseClient:
    """Use a fresh, account-verified client for this purge call only.

    Do not put purge clients in the shared ingest cache. A credential rotation or
    account removal must take effect on the very next LIST/DELETE operation.
    """
    if credentials.backend != "r2" or credentials.physical_account != account or r2_account_from_endpoint(credentials.endpoint_url) != account:
        raise UnknownPhysicalAccount("R2 purge credentials do not match recorded account")
    if not credentials.access_key_id or not credentials.secret_access_key:
        raise UnknownPhysicalAccount("R2 purge credentials are incomplete")
    return boto3.client(
        "s3",
        endpoint_url=credentials.endpoint_url,
        aws_access_key_id=credentials.access_key_id,
        aws_secret_access_key=credentials.secret_access_key,
        config=BotoConfig(signature_version="s3v4"),
        region_name="auto",
    )


def _get_s3_client(*, expected_physical_account: str | None = None):
    global _client, _client_config_digest
    with _client_lock:
        s = get_settings()
        config = (s.R2_ENDPOINT_URL, s.R2_ACCESS_KEY_ID, s.R2_SECRET_ACCESS_KEY)
        if expected_physical_account is not None and (
            not expected_physical_account or r2_account_from_endpoint(s.R2_ENDPOINT_URL) != expected_physical_account
        ):
            raise UnknownPhysicalAccount("Configured R2 client does not match recorded physical account")
        if not all(config):
            raise RuntimeError("R2 credentials not configured (R2_ENDPOINT_URL, R2_ACCESS_KEY_ID, R2_SECRET_ACCESS_KEY)")
        # Store only an opaque fingerprint; no secret-bearing config tuple survives
        # in module globals, exception text, or repr. Rebuild on any rotation.
        digest = hashlib.sha256("\0".join(config).encode("utf-8")).digest()
        if _client is None or _client_config_digest != digest:
            _client = boto3.client(
                "s3",
                endpoint_url=s.R2_ENDPOINT_URL,
                aws_access_key_id=s.R2_ACCESS_KEY_ID,
                aws_secret_access_key=s.R2_SECRET_ACCESS_KEY,
                config=BotoConfig(signature_version="s3v4"),
                region_name="auto",
            )
            _client_config_digest = digest
        return _client


def fetch_eml(bucket: str, object_key: str, *, expected_physical_account: str | None = None, max_bytes: int | None = None) -> bytes:
    if max_bytes is not None and (expected_physical_account is None or max_bytes < 0):
        raise ValueError("Bounded fetch requires a managed account and a nonnegative limit")
    client = _get_s3_client(expected_physical_account=expected_physical_account)
    logger.debug("Fetching %s/%s from R2", bucket, object_key)
    response = client.get_object(Bucket=bucket, Key=object_key)
    body = response["Body"]
    try:
        if max_bytes is None:
            return body.read()
        content_length = response.get("ContentLength")
        if not isinstance(content_length, int) or isinstance(content_length, bool) or content_length < 0 or content_length > max_bytes:
            raise ObjectSizeExceeded("Managed object length is not safely bounded")
        raw = body.read(max_bytes + 1)
        if len(raw) > max_bytes:
            raise ObjectSizeExceeded("Managed object exceeds verified byte limit")
        return raw
    finally:
        body.close()


def list_object_keys_page(
    bucket: str,
    prefix: str,
    *,
    limit: int = 100,
    continuation_token: str | None = None,
    expected_physical_account: str | None = None,
    purge_credentials: PurgeCredentials | None = None,
) -> tuple[list[str], str | None]:
    """One bounded S3 listing request; never silently treat a failed listing as empty."""
    if not 1 <= limit <= 1000:
        raise ValueError("limit must be between 1 and 1000")
    params = {"Bucket": bucket, "Prefix": prefix, "MaxKeys": limit}
    if continuation_token is not None:
        params["ContinuationToken"] = continuation_token
    if purge_credentials is not None:
        if expected_physical_account is None:
            raise UnknownPhysicalAccount("R2 purge account is required")
        client = _purge_s3_client(purge_credentials, expected_physical_account)
    else:
        client = _get_s3_client(expected_physical_account=expected_physical_account)
    response = client.list_objects_v2(**params)
    keys = [obj["Key"] for obj in response.get("Contents", [])]
    if len(keys) > limit or any(not key.startswith(prefix) for key in keys):
        raise RuntimeError("Invalid object listing response")
    token = response.get("NextContinuationToken") if response.get("IsTruncated") else None
    if response.get("IsTruncated") and (not token or token == continuation_token):
        raise RuntimeError("Object listing did not advance")
    return keys, token


def list_object_keys(bucket: str, prefix: str = "") -> list[str]:
    """Return all object keys under the given prefix (paginated)."""
    client = _get_s3_client()
    keys: list[str] = []
    paginator = client.get_paginator("list_objects_v2")
    for page in paginator.paginate(Bucket=bucket, Prefix=prefix):
        for obj in page.get("Contents", []):
            keys.append(obj["Key"])
    return keys


def get_object_metadata(bucket: str, object_key: str, *, expected_physical_account: str | None = None) -> dict:
    """Return HeadObject metadata dict for a given key."""
    client = _get_s3_client(expected_physical_account=expected_physical_account)
    return client.head_object(Bucket=bucket, Key=object_key)


def put_eml(bucket: str, object_key: str, raw: bytes, *, metadata: dict[str, str] | None = None) -> None:
    """Upload raw RFC822 bytes to R2."""
    client = _get_s3_client()
    extra: dict = {"ContentType": "message/rfc822"}
    if metadata:
        extra["Metadata"] = metadata
    logger.debug("Putting %s/%s to R2 (%d bytes)", bucket, object_key, len(raw))
    client.put_object(Bucket=bucket, Key=object_key, Body=raw, **extra)


def delete_object(
    bucket: str, object_key: str, *, expected_physical_account: str | None = None, purge_credentials: PurgeCredentials | None = None
) -> None:
    """Delete object from R2. Treat NoSuchKey as success."""
    from botocore.exceptions import ClientError

    if purge_credentials is not None:
        if expected_physical_account is None:
            raise UnknownPhysicalAccount("R2 purge account is required")
        client = _purge_s3_client(purge_credentials, expected_physical_account)
    else:
        client = _get_s3_client(expected_physical_account=expected_physical_account)
    try:
        client.delete_object(Bucket=bucket, Key=object_key)
    except ClientError as exc:
        code = exc.response.get("Error", {}).get("Code", "")
        if code in ("NoSuchKey", "404"):
            return
        raise
