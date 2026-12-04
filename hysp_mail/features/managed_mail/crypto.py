"""Versioned managed-mail envelope encryption with an external key wrapper.

No local/master-key fallback: a caller must supply a real KMS-backed wrapper.
The envelope's resource, epoch and operation binding is authenticated twice: as
AES-GCM AAD and as the wrapping context used by the external key service.
"""

from __future__ import annotations

import json
import secrets
from dataclasses import dataclass
from typing import Protocol

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

ENCRYPTION_VERSION = "aes-256-gcm-v1"
_MAX_PLAINTEXT = 512 * 1024


class KeyWrapper(Protocol):
    """Production implementations must delegate wrap/unwrap to approved KMS."""

    def wrap(self, key: bytes, *, context: bytes) -> tuple[str, bytes]: ...

    def unwrap(self, version: str, wrapped_key: bytes, *, context: bytes) -> bytes: ...


@dataclass(frozen=True)
class SealedContent:
    encryption_version: str
    key_version: str
    nonce: bytes
    wrapped_dek: bytes
    ciphertext: bytes


def _context(*, resource_id: int, epoch_id: int, operation_id: str, purpose: str) -> bytes:
    if resource_id <= 0 or epoch_id <= 0 or not 1 <= len(operation_id) <= 255 or purpose not in {"outbound", "export"}:
        raise ValueError("Invalid managed-mail encryption context")
    return json.dumps(
        [ENCRYPTION_VERSION, purpose, str(resource_id), str(epoch_id), operation_id],
        separators=(",", ":"),
        ensure_ascii=True,
    ).encode("ascii")


def seal_content(plaintext: bytes, *, wrapper: KeyWrapper, resource_id: int, epoch_id: int, operation_id: str, purpose: str) -> SealedContent:
    if not isinstance(plaintext, bytes) or len(plaintext) > _MAX_PLAINTEXT:
        raise ValueError("Managed content exceeds the encrypted operation limit")
    context = _context(resource_id=resource_id, epoch_id=epoch_id, operation_id=operation_id, purpose=purpose)
    dek = AESGCM.generate_key(bit_length=256)
    nonce = secrets.token_bytes(12)
    key_version, wrapped_dek = wrapper.wrap(dek, context=context)
    if not key_version or len(key_version) > 128 or not isinstance(wrapped_dek, bytes) or not wrapped_dek:
        raise ValueError("Approved key wrapping is required for managed content")
    return SealedContent(ENCRYPTION_VERSION, key_version, nonce, wrapped_dek, AESGCM(dek).encrypt(nonce, plaintext, context))


def open_content(sealed: SealedContent, *, wrapper: KeyWrapper, resource_id: int, epoch_id: int, operation_id: str, purpose: str) -> bytes:
    if sealed.encryption_version != ENCRYPTION_VERSION or len(sealed.nonce) != 12 or not sealed.wrapped_dek:
        raise ValueError("Unsupported managed content envelope")
    context = _context(resource_id=resource_id, epoch_id=epoch_id, operation_id=operation_id, purpose=purpose)
    dek = wrapper.unwrap(sealed.key_version, sealed.wrapped_dek, context=context)
    if not isinstance(dek, bytes) or len(dek) != 32:
        raise ValueError("Managed content key unwrap failed")
    return AESGCM(dek).decrypt(sealed.nonce, sealed.ciphertext, context)
