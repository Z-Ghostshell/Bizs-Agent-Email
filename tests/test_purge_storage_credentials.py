"""Purge-only storage routing must not widen managed ingestion or guess old accounts."""

from __future__ import annotations

import json
from unittest.mock import MagicMock, Mock

import pytest

from hysp_mail.config.settings import get_settings
from hysp_mail.storage import azure_blob_client, object_store, r2_client
from hysp_mail.storage.physical_account import UnknownPhysicalAccount, purge_credentials

R2_OLD = "a" * 32
R2_CURRENT = "b" * 32
AZURE_OLD = "mailarchive"
BUCKET = "same-bucket"
PREFIX = "managed/13/14/"
KEY = f"{PREFIX}inbound/15.eml"


def _r2_credentials(account: str, secret: str) -> dict[str, str]:
    return {
        "endpoint_url": f"https://{account}.r2.cloudflarestorage.com",
        "access_key_id": f"key-{account[:2]}",
        "secret_access_key": secret,
    }


def _azure_credentials(account: str, secret: str) -> dict[str, str]:
    return {"connection_string": f"AccountName={account};BlobEndpoint=https://{account}.blob.core.windows.net/;AccountKey={secret}"}


@pytest.fixture(autouse=True)
def active_r2(monkeypatch):
    monkeypatch.setenv("MAIL_STORAGE_BACKEND", "r2")
    env_names = {"endpoint_url": "R2_ENDPOINT_URL", "access_key_id": "R2_ACCESS_KEY_ID", "secret_access_key": "R2_SECRET_ACCESS_KEY"}
    for name, value in _r2_credentials(R2_CURRENT, "current-secret").items():
        monkeypatch.setenv(env_names[name], value)
    monkeypatch.delenv("MANAGED_MAIL_PURGE_STORAGE_CREDENTIALS", raising=False)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def _configure(monkeypatch, *, old_r2: dict | None = None, old_azure: dict | None = None):
    monkeypatch.setenv(
        "MANAGED_MAIL_PURGE_STORAGE_CREDENTIALS",
        json.dumps({"r2": {R2_OLD: old_r2} if old_r2 is not None else {}, "azure_blob": {AZURE_OLD: old_azure} if old_azure is not None else {}}),
    )


def test_same_bucket_different_r2_accounts_use_distinct_clients(monkeypatch):
    _configure(monkeypatch, old_r2=_r2_credentials(R2_OLD, "old-secret"))
    clients = {}

    def make_client(_kind, **kwargs):
        endpoint = kwargs["endpoint_url"]
        client = clients.setdefault(endpoint, Mock())
        client.list_objects_v2.return_value = {"Contents": [{"Key": KEY}], "IsTruncated": False}
        return client

    monkeypatch.setattr(r2_client.boto3, "client", make_client)
    old_url = _r2_credentials(R2_OLD, "old-secret")["endpoint_url"]
    current_url = _r2_credentials(R2_CURRENT, "current-secret")["endpoint_url"]
    assert object_store.list_object_keys_page(BUCKET, PREFIX, backend="r2", physical_account=R2_OLD) == ([KEY], None)
    object_store.delete_object(BUCKET, KEY, backend="r2", physical_account=R2_OLD)
    assert object_store.list_object_keys_page(BUCKET, PREFIX, backend="r2", physical_account=R2_CURRENT) == ([KEY], None)
    object_store.delete_object(BUCKET, KEY, backend="r2", physical_account=R2_CURRENT)
    assert set(clients) == {old_url, current_url}
    for client in clients.values():
        client.list_objects_v2.assert_called_once_with(Bucket=BUCKET, Prefix=PREFIX, MaxKeys=100)
        client.delete_object.assert_called_once_with(Bucket=BUCKET, Key=KEY)


def test_historical_azure_and_active_r2_route_to_separate_providers(monkeypatch):
    connection = _azure_credentials(AZURE_OLD, "azure-secret")["connection_string"]
    _configure(monkeypatch, old_azure={"connection_string": connection})
    azure_service = Mock()
    pager = MagicMock()
    blob = Mock()
    blob.name = KEY
    pager.__next__.side_effect = [[blob], StopIteration]
    pager.continuation_token = None
    azure_service.get_container_client.return_value.list_blobs.return_value.by_page.return_value = pager
    monkeypatch.setattr(azure_blob_client.BlobServiceClient, "from_connection_string", Mock(return_value=azure_service))
    r2_factory = Mock()
    r2_factory.return_value.list_objects_v2.return_value = {"Contents": [], "IsTruncated": False}
    monkeypatch.setattr(r2_client.boto3, "client", r2_factory)
    assert object_store.list_object_keys_page(BUCKET, PREFIX, backend="azure_blob", physical_account=AZURE_OLD) == ([KEY], None)
    object_store.delete_object(BUCKET, KEY, backend="azure_blob", physical_account=AZURE_OLD)
    azure_blob_client.BlobServiceClient.from_connection_string.assert_any_call(connection)
    azure_service.get_blob_client.assert_called_once_with(container=BUCKET, blob=KEY)
    azure_service.get_blob_client.return_value.delete_blob.assert_called_once()
    assert object_store.list_object_keys_page(BUCKET, PREFIX, backend="r2", physical_account=R2_CURRENT) == ([], None)
    r2_factory.assert_called_once()


def test_rotation_uses_new_secret_immediately_for_old_account(monkeypatch):
    _configure(monkeypatch, old_r2=_r2_credentials(R2_OLD, "first-secret"))
    r2_factory = Mock()
    r2_factory.return_value.list_objects_v2.return_value = {"Contents": [], "IsTruncated": False}
    monkeypatch.setattr(r2_client.boto3, "client", r2_factory)
    object_store.list_object_keys_page(BUCKET, PREFIX, backend="r2", physical_account=R2_OLD)
    _configure(monkeypatch, old_r2=_r2_credentials(R2_OLD, "rotated-secret"))
    object_store.delete_object(BUCKET, KEY, backend="r2", physical_account=R2_OLD)
    assert [call.kwargs["aws_secret_access_key"] for call in r2_factory.call_args_list] == ["first-secret", "rotated-secret"]
    assert "first-secret" not in repr(purge_credentials("r2", R2_OLD))


def test_unknown_or_invalid_historical_credentials_never_use_current_account(monkeypatch):
    factory = Mock()
    monkeypatch.setattr(r2_client.boto3, "client", factory)
    with pytest.raises(UnknownPhysicalAccount):
        object_store.list_object_keys_page(BUCKET, PREFIX, backend="r2", physical_account=R2_OLD)
    _configure(monkeypatch, old_r2={"endpoint_url": _r2_credentials(R2_OLD, "unused")["endpoint_url"], "access_key_id": "key"})
    with pytest.raises(UnknownPhysicalAccount):
        object_store.delete_object(BUCKET, KEY, backend="r2", physical_account=R2_OLD)
    _configure(monkeypatch, old_r2=_r2_credentials(R2_CURRENT, "wrong-account-secret"))
    with pytest.raises(UnknownPhysicalAccount):
        object_store.list_object_keys_page(BUCKET, PREFIX, backend="r2", physical_account=R2_OLD)
    factory.assert_not_called()


def test_invalid_explicit_current_entry_does_not_fallback(monkeypatch):
    monkeypatch.setenv("MANAGED_MAIL_PURGE_STORAGE_CREDENTIALS", json.dumps({"r2": {R2_CURRENT: {"secret_access_key": "only-a-secret"}}}))
    factory = Mock()
    monkeypatch.setattr(r2_client.boto3, "client", factory)
    with pytest.raises(UnknownPhysicalAccount):
        object_store.delete_object(BUCKET, KEY, backend="r2", physical_account=R2_CURRENT)
    factory.assert_not_called()


@pytest.mark.parametrize("raw", ['{"r2":', '{"r2":{},"r2":{}}', '{"azure_blob": 1}', "  "])
def test_malformed_configuration_blocks_even_current_target(monkeypatch, raw):
    monkeypatch.setenv("MANAGED_MAIL_PURGE_STORAGE_CREDENTIALS", raw)
    factory = Mock()
    monkeypatch.setattr(r2_client.boto3, "client", factory)
    with pytest.raises(UnknownPhysicalAccount):
        object_store.list_object_keys_page(BUCKET, PREFIX, backend="r2", physical_account=R2_CURRENT)
    factory.assert_not_called()


def test_invalid_azure_credentials_fail_without_sdk_or_secret_in_error(monkeypatch):
    secret = "never-print-this-secret"
    _configure(monkeypatch, old_azure=_azure_credentials("wrongacct", secret))
    factory = Mock()
    monkeypatch.setattr(azure_blob_client.BlobServiceClient, "from_connection_string", factory)
    with pytest.raises(UnknownPhysicalAccount) as error:
        object_store.delete_object(BUCKET, KEY, backend="azure_blob", physical_account=AZURE_OLD)
    assert secret not in str(error.value)
    factory.assert_not_called()
    _configure(monkeypatch, old_azure={"connection_string": f"AccountName={AZURE_OLD};BlobEndpoint=https://{AZURE_OLD}.blob.core.windows.net/"})
    with pytest.raises(UnknownPhysicalAccount):
        object_store.list_object_keys_page(BUCKET, PREFIX, backend="azure_blob", physical_account=AZURE_OLD)
    factory.assert_not_called()


def test_bad_endpoint_never_leaks_secret_in_exception_context(monkeypatch):
    secret = "do-not-log-secret"
    _configure(monkeypatch, old_r2={**_r2_credentials(R2_OLD, secret), "endpoint_url": f"https://{R2_OLD}.r2.cloudflarestorage.com:bad-{secret}"})
    with pytest.raises(UnknownPhysicalAccount) as error:
        object_store.list_object_keys_page(BUCKET, PREFIX, backend="r2", physical_account=R2_OLD)
    assert secret not in str(error.value)
    assert error.value.__cause__ is None
    assert error.value.__suppress_context__
    assert secret not in str(error.value.__context__)


def test_managed_fetch_and_metadata_stay_on_active_backend_account(monkeypatch):
    _configure(monkeypatch, old_r2=_r2_credentials(R2_OLD, "old-secret"), old_azure=_azure_credentials(AZURE_OLD, "azure-secret"))
    r2_factory = Mock()
    azure_factory = Mock()
    monkeypatch.setattr(r2_client.boto3, "client", r2_factory)
    monkeypatch.setattr(azure_blob_client.BlobServiceClient, "from_connection_string", azure_factory)
    with pytest.raises(UnknownPhysicalAccount):
        object_store.fetch_eml(BUCKET, KEY, backend="r2", physical_account=R2_OLD)
    with pytest.raises(UnknownPhysicalAccount):
        object_store.get_object_metadata(BUCKET, KEY, backend="r2", physical_account=R2_OLD)
    with pytest.raises(UnknownPhysicalAccount):
        object_store.fetch_eml(BUCKET, KEY, backend="azure_blob", physical_account=AZURE_OLD)
    with pytest.raises(UnknownPhysicalAccount):
        object_store.get_object_metadata(BUCKET, KEY, backend="azure_blob", physical_account=AZURE_OLD)
    r2_factory.assert_not_called()
    azure_factory.assert_not_called()
