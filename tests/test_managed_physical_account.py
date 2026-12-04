"""Physical account is an explicit, nonsecret managed storage boundary."""

from __future__ import annotations

from unittest.mock import patch

import pytest

from hysp_mail.config.settings import get_settings
from hysp_mail.storage import azure_blob_client, object_store, r2_client
from hysp_mail.storage.physical_account import (
    UnknownPhysicalAccount,
    azure_account_from_connection_string,
    configured_physical_account,
    r2_account_from_endpoint,
)

ACCOUNT = "a" * 32


@pytest.mark.parametrize(
    "url",
    [
        "https://bucket.r2.cloudflarestorage.com",
        "https://r2.example.org",
        f"http://{ACCOUNT}.r2.cloudflarestorage.com",
        f"https://user:secret@{ACCOUNT}.r2.cloudflarestorage.com",
        f"https://{ACCOUNT}.r2.cloudflarestorage.com/bucket",
        f"https://{ACCOUNT}.r2.cloudflarestorage.com?token=secret",
    ],
)
def test_r2_requires_account_origin_and_never_infers_from_bucket(url):
    with pytest.raises(UnknownPhysicalAccount):
        r2_account_from_endpoint(url)


def test_r2_endpoint_extracts_nonsecret_account():
    assert r2_account_from_endpoint(f"https://{ACCOUNT}.r2.cloudflarestorage.com/") == ACCOUNT


@pytest.mark.parametrize(
    "connection",
    [
        "AccountName=first;BlobEndpoint=https://second.blob.core.windows.net/;AccountKey=secret",
        "AccountName=first;BlobEndpoint=https://first.blob.core.windows.net/container;AccountKey=secret",
        "AccountName=first;DefaultEndpointsProtocol=https;AccountKey=secret",
        "BlobEndpoint=https://blob.example.org;AccountKey=secret",
        "AccountName=first;AccountName=second;BlobEndpoint=https://first.blob.core.windows.net/",
    ],
)
def test_azure_rejects_ambiguous_or_unsupported_accounts(connection):
    with pytest.raises(UnknownPhysicalAccount):
        azure_account_from_connection_string(connection)


def test_azure_connection_string_extracts_endpoint_and_account_name():
    assert (
        azure_account_from_connection_string("AccountName=mailstore;BlobEndpoint=https://mailstore.blob.core.windows.net/;AccountKey=secret")
        == "mailstore"
    )
    assert (
        azure_account_from_connection_string("DefaultEndpointsProtocol=https;AccountName=mailstore;EndpointSuffix=core.windows.net;AccountKey=secret")
        == "mailstore"
    )


def test_dispatch_rejects_unknown_and_rotated_account_before_storage(monkeypatch):
    monkeypatch.setenv("MAIL_STORAGE_BACKEND", "r2")
    monkeypatch.setenv("R2_ENDPOINT_URL", f"https://{ACCOUNT}.r2.cloudflarestorage.com")
    get_settings.cache_clear()
    with patch("hysp_mail.storage.r2_client.boto3.client") as factory:
        with pytest.raises(UnknownPhysicalAccount):
            object_store.list_object_keys_page("inbound", "managed/1/2/", backend="r2")
        with pytest.raises(UnknownPhysicalAccount):
            object_store.delete_object("inbound", "managed/1/2/inbound/3.eml", backend="r2", physical_account="b" * 32)
        factory.assert_not_called()


def test_dispatch_rejects_backend_rotation_even_for_same_bucket(monkeypatch):
    monkeypatch.setenv("MAIL_STORAGE_BACKEND", "azure_blob")
    monkeypatch.setenv("AZURE_STORAGE_CONNECTION_STRING", "AccountName=mailstore;BlobEndpoint=https://mailstore.blob.core.windows.net/")
    get_settings.cache_clear()
    assert configured_physical_account("azure_blob") == "mailstore"
    with patch("hysp_mail.storage.r2_client.fetch_eml") as fetch:
        with pytest.raises(UnknownPhysicalAccount):
            object_store.fetch_eml("same-bucket", "managed/1/2/inbound/3.eml", backend="r2", physical_account=ACCOUNT)
        fetch.assert_not_called()


def test_r2_cached_client_rebuilds_from_same_account_checked_snapshot(monkeypatch):
    key = "managed/1/2/inbound/3.eml"
    monkeypatch.setenv("MAIL_STORAGE_BACKEND", "r2")
    monkeypatch.setenv("R2_ENDPOINT_URL", f"https://{ACCOUNT}.r2.cloudflarestorage.com")
    monkeypatch.setenv("R2_ACCESS_KEY_ID", "key-one")
    monkeypatch.setenv("R2_SECRET_ACCESS_KEY", "secret-one")
    get_settings.cache_clear()
    monkeypatch.setattr(r2_client, "_client", None)
    monkeypatch.setattr(r2_client, "_client_config_digest", None)
    with patch("hysp_mail.storage.r2_client.boto3.client") as factory:
        first = object_store.get_object_metadata("same-bucket", key, backend="r2", physical_account=ACCOUNT)
        assert first is factory.return_value.head_object.return_value
        assert factory.call_count == 1
        object_store.get_object_metadata("same-bucket", key, backend="r2", physical_account=ACCOUNT)
        assert factory.call_count == 1

        rotated = "b" * 32
        monkeypatch.setenv("R2_ENDPOINT_URL", f"https://{rotated}.r2.cloudflarestorage.com")
        get_settings.cache_clear()
        with pytest.raises(UnknownPhysicalAccount):
            object_store.get_object_metadata("same-bucket", key, backend="r2", physical_account=ACCOUNT)
        assert factory.call_count == 1
        assert factory.return_value.head_object.call_count == 2

        object_store.get_object_metadata("same-bucket", key, backend="r2", physical_account=rotated)
        assert factory.call_count == 2
        assert factory.call_args.kwargs["endpoint_url"] == f"https://{rotated}.r2.cloudflarestorage.com"
        assert factory.return_value.head_object.call_count == 3


def test_azure_cached_client_rebuilds_from_same_account_checked_snapshot(monkeypatch):
    key = "managed/1/2/inbound/3.eml"
    monkeypatch.setenv("MAIL_STORAGE_BACKEND", "azure_blob")
    monkeypatch.setenv("AZURE_STORAGE_CONNECTION_STRING", "AccountName=first;BlobEndpoint=https://first.blob.core.windows.net/;AccountKey=secret-one")
    get_settings.cache_clear()
    monkeypatch.setattr(azure_blob_client, "_client", None)
    monkeypatch.setattr(azure_blob_client, "_client_config_digest", None)
    with patch("hysp_mail.storage.azure_blob_client.BlobServiceClient.from_connection_string") as factory:
        object_store.get_object_metadata("same-bucket", key, backend="azure_blob", physical_account="first")
        assert factory.call_count == 1
        assert factory.return_value.get_blob_client.call_count == 1
        monkeypatch.setenv(
            "AZURE_STORAGE_CONNECTION_STRING", "AccountName=second;BlobEndpoint=https://second.blob.core.windows.net/;AccountKey=secret-two"
        )
        get_settings.cache_clear()
        with pytest.raises(UnknownPhysicalAccount):
            object_store.get_object_metadata("same-bucket", key, backend="azure_blob", physical_account="first")
        assert factory.call_count == 1
        assert factory.return_value.get_blob_client.call_count == 1

        object_store.get_object_metadata("same-bucket", key, backend="azure_blob", physical_account="second")
        assert factory.call_count == 2
        assert factory.call_args.args[0].startswith("AccountName=second;")
        assert factory.return_value.get_blob_client.call_count == 2


def test_dispatch_does_not_hold_secret_client_cache(monkeypatch):
    monkeypatch.setenv("MAIL_STORAGE_BACKEND", "r2")
    monkeypatch.setenv("R2_ENDPOINT_URL", f"https://{ACCOUNT}.r2.cloudflarestorage.com")
    monkeypatch.setenv("R2_ACCESS_KEY_ID", "key-one")
    monkeypatch.setenv("R2_SECRET_ACCESS_KEY", "secret-one")
    get_settings.cache_clear()
    monkeypatch.setattr(r2_client, "_client", None)
    monkeypatch.setattr(r2_client, "_client_config_digest", None)
    with patch("hysp_mail.storage.r2_client.boto3.client"):
        r2_client._get_s3_client(expected_physical_account=ACCOUNT)
    assert isinstance(r2_client._client_config_digest, bytes)
    assert b"secret-one" not in r2_client._client_config_digest
    assert "secret-one" not in repr(r2_client._client_config_digest)


def test_r2_config_rotation_between_dispatch_and_client_never_touches_wrong_account(monkeypatch):
    monkeypatch.setenv("MAIL_STORAGE_BACKEND", "r2")
    monkeypatch.setenv("R2_ENDPOINT_URL", f"https://{ACCOUNT}.r2.cloudflarestorage.com")
    monkeypatch.setenv("R2_ACCESS_KEY_ID", "key-one")
    monkeypatch.setenv("R2_SECRET_ACCESS_KEY", "secret-one")
    get_settings.cache_clear()
    original = r2_client._get_s3_client

    def rotate_before_client(*, expected_physical_account):
        monkeypatch.setenv("R2_ENDPOINT_URL", f"https://{'b' * 32}.r2.cloudflarestorage.com")
        get_settings.cache_clear()
        return original(expected_physical_account=expected_physical_account)

    with patch.object(r2_client, "_get_s3_client", side_effect=rotate_before_client), patch("hysp_mail.storage.r2_client.boto3.client") as factory:
        with pytest.raises(UnknownPhysicalAccount):
            object_store.get_object_metadata("same-bucket", "managed/1/2/inbound/3.eml", backend="r2", physical_account=ACCOUNT)
        factory.assert_not_called()


def test_azure_config_rotation_between_dispatch_and_client_never_touches_wrong_account(monkeypatch):
    monkeypatch.setenv("MAIL_STORAGE_BACKEND", "azure_blob")
    monkeypatch.setenv("AZURE_STORAGE_CONNECTION_STRING", "AccountName=first;BlobEndpoint=https://first.blob.core.windows.net/;AccountKey=secret-one")
    get_settings.cache_clear()
    original = azure_blob_client._get_client

    def rotate_before_client(*, expected_physical_account):
        monkeypatch.setenv(
            "AZURE_STORAGE_CONNECTION_STRING", "AccountName=second;BlobEndpoint=https://second.blob.core.windows.net/;AccountKey=secret-two"
        )
        get_settings.cache_clear()
        return original(expected_physical_account=expected_physical_account)

    with (
        patch.object(azure_blob_client, "_get_client", side_effect=rotate_before_client),
        patch("hysp_mail.storage.azure_blob_client.BlobServiceClient.from_connection_string") as factory,
    ):
        with pytest.raises(UnknownPhysicalAccount):
            object_store.get_object_metadata("same-bucket", "managed/1/2/inbound/3.eml", backend="azure_blob", physical_account="first")
        factory.assert_not_called()
