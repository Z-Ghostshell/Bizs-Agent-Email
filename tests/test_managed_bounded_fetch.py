"""Managed HEAD-to-GET byte limits for both inbound storage providers."""

from __future__ import annotations

from io import BytesIO
from unittest.mock import Mock, patch

import pytest
from azure.core.exceptions import HttpResponseError

from hysp_mail.config.settings import get_settings
from hysp_mail.storage import azure_blob_client, object_store, r2_client
from hysp_mail.storage.object_store import ObjectSizeExceeded

R2_ACCOUNT = "a" * 32
AZURE_ACCOUNT = "mailstore"
BUCKET = "inbound"
KEY = "managed/1/2/inbound/3.eml"


class BoundedBody(BytesIO):
    def read(self, size: int = -1) -> bytes:
        assert 0 <= size <= 11
        return super().read(size)


@pytest.mark.parametrize("content_length", [11, None, True])
def test_r2_refuses_unbounded_get_length_without_reading(monkeypatch, content_length):
    monkeypatch.setenv("MAIL_STORAGE_BACKEND", "r2")
    monkeypatch.setenv("R2_ENDPOINT_URL", f"https://{R2_ACCOUNT}.r2.cloudflarestorage.com")
    monkeypatch.setenv("R2_ACCESS_KEY_ID", "test-key")
    monkeypatch.setenv("R2_SECRET_ACCESS_KEY", "test-secret")
    get_settings.cache_clear()
    body = BoundedBody(b"a" * 20)
    with patch.object(r2_client, "_get_s3_client") as factory:
        factory.return_value.get_object.return_value = {"ContentLength": content_length, "Body": body}
        with pytest.raises(ObjectSizeExceeded):
            object_store.fetch_eml(BUCKET, KEY, backend="r2", physical_account=R2_ACCOUNT, max_bytes=10)
        factory.assert_called_once_with(expected_physical_account=R2_ACCOUNT)
    assert body.closed


@pytest.mark.parametrize("raw", [b"a" * 10, b"a" * 11, b"a" * 8])
def test_r2_reads_at_most_verified_size_plus_one_and_closes(monkeypatch, raw):
    monkeypatch.setenv("MAIL_STORAGE_BACKEND", "r2")
    get_settings.cache_clear()
    body = BoundedBody(raw)
    with patch.object(r2_client, "_get_s3_client") as factory:
        factory.return_value.get_object.return_value = {"ContentLength": 10, "Body": body}
        if len(raw) > 10:
            with pytest.raises(ObjectSizeExceeded):
                object_store.fetch_eml(BUCKET, KEY, backend="r2", physical_account=R2_ACCOUNT, max_bytes=10)
        else:
            assert object_store.fetch_eml(BUCKET, KEY, backend="r2", physical_account=R2_ACCOUNT, max_bytes=10) == raw
    assert body.closed


@pytest.mark.parametrize("size,raw", [(11, b"a" * 11), (10, b"a" * 11), (10, b"a" * 10)])
def test_azure_ranges_get_before_downloading_and_bounds_read(monkeypatch, size, raw):
    monkeypatch.setenv("MAIL_STORAGE_BACKEND", "azure_blob")
    get_settings.cache_clear()
    downloader = Mock(size=size)
    downloader.read.side_effect = lambda n: raw[:n]
    with patch.object(azure_blob_client, "_get_client") as factory:
        blob = factory.return_value.get_blob_client.return_value
        blob.download_blob.return_value = downloader
        if size > 10 or len(raw) > 10:
            with pytest.raises(ObjectSizeExceeded):
                object_store.fetch_eml(BUCKET, KEY, backend="azure_blob", physical_account=AZURE_ACCOUNT, max_bytes=10)
        else:
            assert object_store.fetch_eml(BUCKET, KEY, backend="azure_blob", physical_account=AZURE_ACCOUNT, max_bytes=10) == raw
        factory.assert_called_once_with(expected_physical_account=AZURE_ACCOUNT)
        blob.download_blob.assert_called_once_with(offset=0, length=11)
        if size > 10:
            downloader.read.assert_not_called()
        else:
            downloader.read.assert_called_once_with(11)


def test_azure_accepts_empty_object_only_after_range_416_and_verified_zero_length(monkeypatch):
    monkeypatch.setenv("MAIL_STORAGE_BACKEND", "azure_blob")
    get_settings.cache_clear()
    with patch.object(azure_blob_client, "_get_client") as factory:
        blob = factory.return_value.get_blob_client.return_value
        blob.download_blob.side_effect = HttpResponseError(response=Mock(status_code=416))
        blob.get_blob_properties.return_value.size = 0
        assert object_store.fetch_eml(BUCKET, KEY, backend="azure_blob", physical_account=AZURE_ACCOUNT, max_bytes=0) == b""
        blob.download_blob.assert_called_once_with(offset=0, length=1)
        blob.get_blob_properties.assert_called_once_with()
        blob.get_blob_properties.return_value.size = 1
        with pytest.raises(ObjectSizeExceeded):
            object_store.fetch_eml(BUCKET, KEY, backend="azure_blob", physical_account=AZURE_ACCOUNT, max_bytes=0)
        blob.download_blob.side_effect = HttpResponseError(response=Mock(status_code=503))
        with pytest.raises(HttpResponseError):
            object_store.fetch_eml(BUCKET, KEY, backend="azure_blob", physical_account=AZURE_ACCOUNT, max_bytes=0)


@pytest.mark.parametrize("backend", ["r2", "azure_blob"])
def test_legacy_fetch_remains_unbounded(monkeypatch, backend):
    monkeypatch.setenv("MAIL_STORAGE_BACKEND", backend)
    get_settings.cache_clear()
    if backend == "r2":
        body = BytesIO(b"legacy")
        with patch.object(r2_client, "_get_s3_client") as factory:
            factory.return_value.get_object.return_value = {"Body": body}
            assert object_store.fetch_eml(BUCKET, KEY) == b"legacy"
            assert body.closed
    else:
        with patch.object(azure_blob_client, "_get_client") as factory:
            blob = factory.return_value.get_blob_client.return_value
            blob.download_blob.return_value.readall.return_value = b"legacy"
            assert object_store.fetch_eml(BUCKET, KEY) == b"legacy"
            blob.download_blob.assert_called_once_with()


def test_bounded_fetch_requires_explicit_managed_account(monkeypatch):
    monkeypatch.setenv("MAIL_STORAGE_BACKEND", "r2")
    get_settings.cache_clear()
    with patch.object(r2_client, "_get_s3_client") as factory:
        with pytest.raises(ValueError):
            object_store.fetch_eml(BUCKET, KEY, max_bytes=10)
        with pytest.raises(ValueError):
            object_store.fetch_eml(BUCKET, KEY, backend="r2", physical_account=R2_ACCOUNT, max_bytes=10 * 1024 * 1024 + 1)
        factory.assert_not_called()
