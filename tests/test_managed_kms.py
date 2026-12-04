"""Cloud KMS responses must prove key version, integrity and envelope binding."""

from __future__ import annotations

import base64
import json

import google_crc32c
import pytest

from hysp_mail.features.managed_mail.kms import CloudKMSWrapper

KEY_NAME = "projects/example/locations/us/keyRings/mail/cryptoKeys/managed"
VERSION_NAME = KEY_NAME + "/cryptoKeyVersions/4"


def _b64(value: bytes) -> str:
    return base64.b64encode(value).decode()


def test_kms_wrap_unwrap_checks_version_context_and_crc(monkeypatch):
    wrapper = CloudKMSWrapper(KEY_NAME)
    key, context = b"k" * 32, b"resource:1:epoch:2"
    seen = []
    encrypted_plaintext = b""

    def request(self, method, resource, body=None):
        nonlocal encrypted_plaintext
        seen.append((method, resource, body))
        if method == "GET":
            return {"primary": {"name": VERSION_NAME}}
        if resource.endswith(":encrypt"):
            encrypted_plaintext = base64.b64decode(body["plaintext"], validate=True)
            assert body["plaintextCrc32c"] == str(google_crc32c.value(encrypted_plaintext))
            return {
                "name": VERSION_NAME,
                "verifiedPlaintextCrc32c": True,
                "ciphertext": _b64(b"kms-ciphertext"),
                "ciphertextCrc32c": str(google_crc32c.value(b"kms-ciphertext")),
            }
        assert resource == KEY_NAME + ":decrypt"
        assert body == {"ciphertext": _b64(b"kms-ciphertext"), "ciphertextCrc32c": str(google_crc32c.value(b"kms-ciphertext"))}
        return {"plaintext": _b64(encrypted_plaintext), "plaintextCrc32c": str(google_crc32c.value(encrypted_plaintext)), "usedPrimary": False}

    monkeypatch.setattr(CloudKMSWrapper, "_request", request)
    version, ciphertext = wrapper.wrap(key, context=context)
    assert (version, ciphertext) == ("4", b"kms-ciphertext")
    assert seen[1][1] == VERSION_NAME + ":encrypt"
    assert wrapper.unwrap(version, ciphertext, context=context) == key
    with pytest.raises(ValueError, match="context or version mismatch"):
        wrapper.unwrap("5", ciphertext, context=context)
    with pytest.raises(ValueError, match="context or version mismatch"):
        wrapper.unwrap(version, ciphertext, context=b"other-epoch")


@pytest.mark.parametrize(
    "response",
    [
        {"name": VERSION_NAME, "verifiedPlaintextCrc32c": False, "ciphertext": _b64(b"cipher"), "ciphertextCrc32c": 1},
        {"name": KEY_NAME + "/cryptoKeyVersions/5", "verifiedPlaintextCrc32c": True, "ciphertext": _b64(b"cipher"), "ciphertextCrc32c": 1},
        {"name": VERSION_NAME, "verifiedPlaintextCrc32c": True, "ciphertext": _b64(b"cipher"), "ciphertextCrc32c": 1},
        {"name": VERSION_NAME, "verifiedPlaintextCrc32c": True, "ciphertext": "not-base64", "ciphertextCrc32c": 1},
    ],
)
def test_kms_wrap_fails_closed_on_wrong_version_or_corruption(monkeypatch, response):
    wrapper = CloudKMSWrapper(KEY_NAME)
    monkeypatch.setattr(
        CloudKMSWrapper, "_request", lambda self, method, resource, body=None: {"primary": {"name": VERSION_NAME}} if method == "GET" else response
    )
    with pytest.raises((ValueError, RuntimeError)):
        wrapper.wrap(b"k" * 32, context=b"epoch")


def test_kms_unwrap_fails_closed_on_bad_crc_or_envelope(monkeypatch):
    wrapper = CloudKMSWrapper(KEY_NAME)
    encoded = _b64(json.dumps({"version": 1, "key_version": "4", "context": "?", "key": _b64(b"k" * 32)}).encode())
    monkeypatch.setattr(CloudKMSWrapper, "_request", lambda self, method, resource, body=None: {"plaintext": encoded, "plaintextCrc32c": 0})
    with pytest.raises(RuntimeError, match="integrity"):
        wrapper.unwrap("4", b"cipher", context=b"epoch")
    plain = base64.b64decode(encoded)
    monkeypatch.setattr(
        CloudKMSWrapper,
        "_request",
        lambda self, method, resource, body=None: {"plaintext": encoded, "plaintextCrc32c": str(google_crc32c.value(plain))},
    )
    with pytest.raises(ValueError, match="envelope"):
        wrapper.unwrap("4", b"cipher", context=b"epoch")


def test_kms_configuration_has_no_default_or_unapproved_uri(monkeypatch):
    monkeypatch.delenv("HYSP_MANAGED_MAIL_KMS_KEY", raising=False)
    with pytest.raises(RuntimeError, match="disabled"):
        CloudKMSWrapper.from_environment()
    with pytest.raises(ValueError, match="approved"):
        CloudKMSWrapper(KEY_NAME + ":decrypt")
