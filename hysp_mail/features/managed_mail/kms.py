"""External Cloud KMS wrapper for managed-mail per-operation data keys.

No default key URI is provided. Configure an approved symmetric Cloud KMS key
with IAM-scoped decrypt and retain its versions until the last epoch is purged.
"""

from __future__ import annotations

import base64
import hmac
import json
import os
import re
from dataclasses import dataclass
from typing import Any

import google.auth
import google.auth.transport.requests
import google_crc32c
import requests

from hysp_mail.features.managed_mail.crypto import KeyWrapper


@dataclass(frozen=True)
class CloudKMSWrapper(KeyWrapper):
    key_name: str

    def __post_init__(self) -> None:
        if not re.fullmatch(r"projects/[A-Za-z0-9_-]+/locations/[A-Za-z0-9_-]+/keyRings/[A-Za-z0-9_-]+/cryptoKeys/[A-Za-z0-9_-]+", self.key_name):
            raise ValueError("An approved Cloud KMS crypto key name is required")

    @classmethod
    def from_environment(cls) -> CloudKMSWrapper:
        value = os.getenv("HYSP_MANAGED_MAIL_KMS_KEY", "").strip()
        if not value:
            raise RuntimeError("Managed content is disabled without an approved KMS key")
        return cls(value)

    def _request(self, method: str, resource: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
        credentials, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"])
        credentials.refresh(google.auth.transport.requests.Request())
        # Resource names come only from the configured key and a validated KMS
        # primary version, never from a customer operation or the stored envelope.
        url = f"https://cloudkms.googleapis.com/v1/{resource}"
        headers = {"Authorization": f"Bearer {credentials.token}"}
        if method == "GET":
            response = requests.get(url, headers=headers, timeout=10)
        else:
            response = requests.post(url, json=body, headers=headers, timeout=10)
        response.raise_for_status()
        payload = response.json()
        if not isinstance(payload, dict):
            raise RuntimeError("Unexpected Cloud KMS response")
        return payload

    def wrap(self, key: bytes, *, context: bytes) -> tuple[str, bytes]:
        if len(key) != 32:
            raise ValueError("Expected AES-256 operation key")
        # Pin the primary version before encrypting. KMS DecryptResponse has no
        # version name (usedPrimary is a boolean), so bind the selected version
        # inside the KMS-encrypted plaintext for verification on decrypt.
        primary = self._request("GET", self.key_name).get("primary")
        version_name = primary.get("name") if isinstance(primary, dict) else None
        prefix = self.key_name + "/cryptoKeyVersions/"
        if not isinstance(version_name, str) or not version_name.startswith(prefix) or not version_name[len(prefix) :].isdecimal():
            raise RuntimeError("Cloud KMS did not return an approved primary key version")
        version = version_name[len(prefix) :]
        plain = json.dumps(
            {"version": 1, "key_version": version, "context": base64.b64encode(context).decode(), "key": base64.b64encode(key).decode()},
            sort_keys=True,
            separators=(",", ":"),
        ).encode()
        result = self._request(
            "POST", version_name + ":encrypt", {"plaintext": base64.b64encode(plain).decode(), "plaintextCrc32c": str(google_crc32c.value(plain))}
        )
        if result.get("name") != version_name or result.get("verifiedPlaintextCrc32c") is not True:
            raise RuntimeError("Cloud KMS did not verify the selected key version and plaintext")
        ciphertext = _decoded_bytes(result, "ciphertext")
        _check_crc32c(result, "ciphertextCrc32c", ciphertext)
        return version, ciphertext

    def unwrap(self, version: str, wrapped_key: bytes, *, context: bytes) -> bytes:
        if not version.isascii() or not version.isdecimal() or not wrapped_key:
            raise ValueError("Invalid wrapped key metadata")
        result = self._request(
            "POST",
            self.key_name + ":decrypt",
            {"ciphertext": base64.b64encode(wrapped_key).decode(), "ciphertextCrc32c": str(google_crc32c.value(wrapped_key))},
        )
        raw = _decoded_bytes(result, "plaintext")
        _check_crc32c(result, "plaintextCrc32c", raw)
        try:
            data = json.loads(raw)
            if (
                not isinstance(data, dict)
                or data.get("version") != 1
                or data.get("key_version") != version
                or not hmac.compare_digest(base64.b64decode(data["context"], validate=True), context)
            ):
                raise ValueError("Managed content key context or version mismatch")
            key = base64.b64decode(data["key"], validate=True)
        except (KeyError, TypeError, UnicodeDecodeError, json.JSONDecodeError, base64.binascii.Error) as exc:
            raise ValueError("Malformed managed content key envelope") from exc
        if len(key) != 32:
            raise ValueError("Managed content key has the wrong length")
        return key


def _decoded_bytes(response: dict[str, Any], field: str) -> bytes:
    value = response.get(field)
    if not isinstance(value, str):
        raise RuntimeError("Cloud KMS returned an invalid encrypted payload")
    try:
        return base64.b64decode(value, validate=True)
    except ValueError as exc:
        raise RuntimeError("Cloud KMS returned an invalid encrypted payload") from exc


def _check_crc32c(response: dict[str, Any], field: str, payload: bytes) -> None:
    value = response.get(field)
    if isinstance(value, bool) or not isinstance(value, str | int) or str(value) != str(google_crc32c.value(payload)):
        raise RuntimeError("Cloud KMS response integrity check failed")
