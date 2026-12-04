"""Object storage dispatcher (R2 or Azure Blob) selected by MAIL_STORAGE_BACKEND."""

from __future__ import annotations

from hysp_mail.config.settings import get_settings
from hysp_mail.storage.physical_account import UnknownPhysicalAccount, purge_credentials


class ObjectSizeExceeded(ValueError):
    """A bounded object fetch exceeded its verified byte limit."""


def _managed_backend(backend: str | None, physical_account: str | None) -> str:
    """Managed calls require an explicit account, verified by the client itself."""
    selected = backend if backend is not None else configured_backend()
    if backend is not None:
        if not physical_account:
            raise UnknownPhysicalAccount("Recorded physical storage account is unknown")
        if selected != configured_backend():
            raise UnknownPhysicalAccount("Configured storage backend does not match recorded backend")
    elif physical_account is not None:
        raise UnknownPhysicalAccount("Physical account requires an explicit backend")
    return selected


def _use_azure_blob() -> bool:
    return get_settings().MAIL_STORAGE_BACKEND.strip().lower() == "azure_blob"


def fetch_eml(
    bucket: str,
    object_key: str,
    *,
    backend: str | None = None,
    physical_account: str | None = None,
    max_bytes: int | None = None,
) -> bytes:
    if max_bytes is not None and (physical_account is None or not 0 <= max_bytes <= 10 * 1024 * 1024):
        raise ValueError("Bounded fetch requires a managed account and a valid byte limit")
    selected = _managed_backend(backend, physical_account)
    if selected == "azure_blob":
        from hysp_mail.storage import azure_blob_client

        if physical_account is None:
            return azure_blob_client.fetch_eml(bucket, object_key)
        if max_bytes is not None:
            return azure_blob_client.fetch_eml(bucket, object_key, expected_physical_account=physical_account, max_bytes=max_bytes)
        return azure_blob_client.fetch_eml(bucket, object_key, expected_physical_account=physical_account)
    if selected == "r2":
        from hysp_mail.storage import r2_client

        if physical_account is None:
            return r2_client.fetch_eml(bucket, object_key)
        if max_bytes is not None:
            return r2_client.fetch_eml(bucket, object_key, expected_physical_account=physical_account, max_bytes=max_bytes)
        return r2_client.fetch_eml(bucket, object_key, expected_physical_account=physical_account)
    raise ValueError("Unsupported storage backend")


def list_object_keys_page(
    bucket: str,
    prefix: str,
    *,
    limit: int = 100,
    continuation_token: str | None = None,
    backend: str | None = None,
    physical_account: str | None = None,
) -> tuple[list[str], str | None]:
    """List at most ``limit`` keys, refusing a mismatched physical account."""
    if not 1 <= limit <= 1000:
        raise ValueError("limit must be between 1 and 1000")
    if backend is not None:
        if not physical_account:
            raise UnknownPhysicalAccount("Recorded physical storage account is unknown")
        credentials = purge_credentials(backend, physical_account)
        if backend == "azure_blob":
            from hysp_mail.storage import azure_blob_client

            return azure_blob_client.list_object_keys_page(
                bucket,
                prefix,
                limit=limit,
                continuation_token=continuation_token,
                purge_connection_string=credentials.connection_string,
                expected_physical_account=physical_account,
            )
        from hysp_mail.storage import r2_client

        return r2_client.list_object_keys_page(
            bucket,
            prefix,
            limit=limit,
            continuation_token=continuation_token,
            purge_credentials=credentials,
            expected_physical_account=physical_account,
        )
    if physical_account is not None:
        raise UnknownPhysicalAccount("Physical account requires an explicit backend")
    if configured_backend() == "azure_blob":
        from hysp_mail.storage import azure_blob_client

        return azure_blob_client.list_object_keys_page(bucket, prefix, limit=limit, continuation_token=continuation_token)
    from hysp_mail.storage import r2_client

    return r2_client.list_object_keys_page(bucket, prefix, limit=limit, continuation_token=continuation_token)


def configured_backend() -> str:
    backend = get_settings().MAIL_STORAGE_BACKEND.strip().lower()
    if backend not in {"r2", "azure_blob"}:
        raise ValueError("Unsupported storage backend")
    return backend


def list_object_keys(bucket: str, prefix: str = "") -> list[str]:
    if _use_azure_blob():
        from hysp_mail.storage import azure_blob_client

        return azure_blob_client.list_object_keys(bucket, prefix)
    from hysp_mail.storage import r2_client

    return r2_client.list_object_keys(bucket, prefix)


def get_object_metadata(bucket: str, object_key: str, *, backend: str | None = None, physical_account: str | None = None) -> dict:
    selected = _managed_backend(backend, physical_account)
    if selected == "azure_blob":
        from hysp_mail.storage import azure_blob_client

        if physical_account is None:
            return azure_blob_client.get_object_metadata(bucket, object_key)
        return azure_blob_client.get_object_metadata(bucket, object_key, expected_physical_account=physical_account)
    if selected == "r2":
        from hysp_mail.storage import r2_client

        if physical_account is None:
            return r2_client.get_object_metadata(bucket, object_key)
        return r2_client.get_object_metadata(bucket, object_key, expected_physical_account=physical_account)
    raise ValueError("Unsupported storage backend")


def default_inbound_bucket() -> str:
    settings = get_settings()
    if _use_azure_blob():
        return (settings.AZURE_BLOB_CONTAINER or "").strip()
    return (settings.R2_INBOUND_BUCKET or "").strip()


def put_eml(bucket: str, object_key: str, raw: bytes, *, metadata: dict[str, str] | None = None) -> None:
    if _use_azure_blob():
        from hysp_mail.storage import azure_blob_client

        azure_blob_client.put_eml(bucket, object_key, raw, metadata=metadata)
        return
    from hysp_mail.storage import r2_client

    r2_client.put_eml(bucket, object_key, raw, metadata=metadata)


def delete_object(bucket: str, object_key: str, *, backend: str | None = None, physical_account: str | None = None) -> None:
    """Delete an object; managed callers must supply the recorded account."""
    if backend is not None:
        if not physical_account:
            raise UnknownPhysicalAccount("Recorded physical storage account is unknown")
        credentials = purge_credentials(backend, physical_account)
        if backend == "azure_blob":
            from hysp_mail.storage import azure_blob_client

            azure_blob_client.delete_object(
                bucket, object_key, purge_connection_string=credentials.connection_string, expected_physical_account=physical_account
            )
            return
        from hysp_mail.storage import r2_client

        r2_client.delete_object(bucket, object_key, purge_credentials=credentials, expected_physical_account=physical_account)
        return
    if physical_account is not None:
        raise UnknownPhysicalAccount("Physical account requires an explicit backend")
    if configured_backend() == "azure_blob":
        from hysp_mail.storage import azure_blob_client

        azure_blob_client.delete_object(bucket, object_key)
        return
    from hysp_mail.storage import r2_client

    r2_client.delete_object(bucket, object_key)
