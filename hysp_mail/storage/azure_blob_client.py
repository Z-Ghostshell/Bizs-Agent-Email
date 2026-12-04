"""Azure Blob Storage client for fetching raw .eml files."""

from __future__ import annotations

import hashlib
import logging
from threading import Lock

from azure.core.exceptions import HttpResponseError
from azure.storage.blob import BlobServiceClient, ContentSettings

from hysp_mail.config.settings import get_settings
from hysp_mail.storage.object_store import ObjectSizeExceeded
from hysp_mail.storage.physical_account import UnknownPhysicalAccount, azure_account_from_connection_string

logger = logging.getLogger(__name__)

_client: BlobServiceClient | None = None
_client_config_digest: bytes | None = None
_client_lock = Lock()


def _get_client(*, expected_physical_account: str | None = None) -> BlobServiceClient:
    global _client, _client_config_digest
    with _client_lock:
        conn = (get_settings().AZURE_STORAGE_CONNECTION_STRING or "").strip()
        if expected_physical_account is not None and (
            not expected_physical_account or azure_account_from_connection_string(conn) != expected_physical_account
        ):
            raise UnknownPhysicalAccount("Configured Azure client does not match recorded physical account")
        if not conn:
            raise RuntimeError("AZURE_STORAGE_CONNECTION_STRING is not configured")
        # The opaque digest invalidates the cached client on account or credential
        # rotation without storing the connection string in module-level state.
        digest = hashlib.sha256(conn.encode("utf-8")).digest()
        if _client is None or _client_config_digest != digest:
            _client = BlobServiceClient.from_connection_string(conn)
            _client_config_digest = digest
        return _client


def _purge_client(connection_string: str, account: str) -> BlobServiceClient:
    """Build a noncached, account-verified client for one purge operation."""
    if azure_account_from_connection_string(connection_string) != account:
        raise UnknownPhysicalAccount("Azure purge credentials do not match recorded account")
    return BlobServiceClient.from_connection_string(connection_string)


def _container_name(bucket: str) -> str:
    if bucket:
        return bucket
    settings = get_settings()
    container = (settings.AZURE_BLOB_CONTAINER or "").strip()
    if not container:
        raise RuntimeError("AZURE_BLOB_CONTAINER is not configured")
    return container


def fetch_eml(bucket: str, object_key: str, *, expected_physical_account: str | None = None, max_bytes: int | None = None) -> bytes:
    if max_bytes is not None and (expected_physical_account is None or max_bytes < 0):
        raise ValueError("Bounded fetch requires a managed account and a nonnegative limit")
    container = _container_name(bucket)
    client = _get_client(expected_physical_account=expected_physical_account)
    logger.debug("Fetching %s/%s from Azure Blob", container, object_key)
    blob = client.get_blob_client(container=container, blob=object_key)
    if max_bytes is None:
        return blob.download_blob().readall()
    # Range the GET itself: the Azure downloader otherwise prefetches up to 32 MiB
    # during construction, even if read() is later limited to max_bytes + 1.
    if max_bytes == 0:
        try:
            downloader = blob.download_blob(offset=0, length=1)
        except HttpResponseError as exc:
            if exc.status_code != 416:
                raise
            # An empty Azure blob responds 416 to a byte range. Reconfirm the
            # exact blob's length; a vanished or changed object cannot be empty.
            if blob.get_blob_properties().size != 0:
                raise ObjectSizeExceeded("Managed object length changed during fetch") from exc
            return b""
    else:
        downloader = blob.download_blob(offset=0, length=max_bytes + 1)
    if downloader.size > max_bytes:
        raise ObjectSizeExceeded("Managed object exceeds verified byte limit")
    raw = downloader.read(max_bytes + 1)
    if len(raw) > max_bytes:
        raise ObjectSizeExceeded("Managed object exceeds verified byte limit")
    return raw


def list_object_keys_page(
    bucket: str,
    prefix: str,
    *,
    limit: int = 100,
    continuation_token: str | None = None,
    expected_physical_account: str | None = None,
    purge_connection_string: str | None = None,
) -> tuple[list[str], str | None]:
    """Fetch a single bounded Azure blob page and its opaque continuation token."""
    if not 1 <= limit <= 1000:
        raise ValueError("limit must be between 1 and 1000")
    if purge_connection_string is not None:
        if expected_physical_account is None:
            raise UnknownPhysicalAccount("Azure purge account is required")
        client = _purge_client(purge_connection_string, expected_physical_account)
    else:
        client = _get_client(expected_physical_account=expected_physical_account)
    container = _container_name(bucket)
    pager = (
        client.get_container_client(container)
        .list_blobs(name_starts_with=prefix)
        .by_page(continuation_token=continuation_token, results_per_page=limit)
    )
    page = next(pager, [])
    keys = [blob.name for blob in page]
    if len(keys) > limit or any(not key.startswith(prefix) for key in keys):
        raise RuntimeError("Invalid object listing response")
    token = pager.continuation_token
    if token is not None and (not token or token == continuation_token):
        raise RuntimeError("Object listing did not advance")
    return keys, token


def list_object_keys(bucket: str, prefix: str = "") -> list[str]:
    container = _container_name(bucket)
    client = _get_client()
    keys: list[str] = []
    for blob in client.get_container_client(container).list_blobs(name_starts_with=prefix or None):
        keys.append(blob.name)
    return keys


def get_object_metadata(bucket: str, object_key: str, *, expected_physical_account: str | None = None) -> dict:
    container = _container_name(bucket)
    client = _get_client(expected_physical_account=expected_physical_account)
    props = client.get_blob_client(container=container, blob=object_key).get_blob_properties()
    return {
        "ContentLength": props.size,
        "Metadata": props.metadata or {},
        "LastModified": props.last_modified,
    }


def put_eml(bucket: str, object_key: str, raw: bytes, *, metadata: dict[str, str] | None = None) -> None:
    """Upload raw RFC822 bytes to Azure Blob Storage."""
    container = _container_name(bucket)
    client = _get_client()
    logger.debug("Putting %s/%s to Azure Blob (%d bytes)", container, object_key, len(raw))
    blob = client.get_blob_client(container=container, blob=object_key)
    blob.upload_blob(
        raw,
        overwrite=True,
        content_settings=ContentSettings(content_type="message/rfc822"),
        metadata=metadata or {},
    )


def delete_object(bucket: str, object_key: str, *, expected_physical_account: str | None = None, purge_connection_string: str | None = None) -> None:
    """Delete blob from Azure. Treat not-found as success."""
    from azure.core.exceptions import ResourceNotFoundError

    if purge_connection_string is not None:
        if expected_physical_account is None:
            raise UnknownPhysicalAccount("Azure purge account is required")
        client = _purge_client(purge_connection_string, expected_physical_account)
    else:
        client = _get_client(expected_physical_account=expected_physical_account)
    container = _container_name(bucket)
    blob = client.get_blob_client(container=container, blob=object_key)
    try:
        blob.delete_blob()
    except ResourceNotFoundError:
        return
