"""Nonsecret, canonical identity of the account actually addressed by storage clients.

Never substitute bucket, credential names, or today's configured account for a
missing historical account. A missing or noncanonical identity blocks managed I/O.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from urllib.parse import urlsplit

from hysp_mail.config.settings import Settings, get_settings

_R2_ACCOUNT = re.compile(r"^[a-f0-9]{32}$")
_AZURE_ACCOUNT = re.compile(r"^[a-z0-9]{3,24}$")


class UnknownPhysicalAccount(ValueError):
    """Storage endpoint does not identify a supported physical account."""


def _unique_json_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for name, value in pairs:
        if name in result:
            raise ValueError("Duplicate purge credential setting")
        result[name] = value
    return result


def _azure_has_credential(connection_string: str) -> bool:
    # The account name/endpoint identifies the target, but does not authenticate.
    # Do not accept SAS credentials here: the SDK may place SAS secrets in URLs.
    fields: dict[str, str] = {}
    for part in connection_string.split(";"):
        if not part.strip():
            continue
        name, separator, value = part.partition("=")
        name = name.strip().lower()
        if not separator or not name or name in fields:
            return False
        fields[name] = value.strip()
    return bool(fields.get("accountkey")) and "sharedaccesssignature" not in fields


def _hostname(url: str) -> str:
    try:
        parsed = urlsplit(url)
        if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
            raise UnknownPhysicalAccount("Storage endpoint must be an HTTPS account origin")
        if parsed.port not in (None, 443) or parsed.path not in ("", "/"):
            raise UnknownPhysicalAccount("Storage endpoint must be an HTTPS account origin")
        return parsed.hostname.lower()
    except ValueError:
        # urlsplit/parsed.port errors can echo a credential embedded in a URL.
        raise UnknownPhysicalAccount("Storage endpoint is invalid") from None


def r2_account_from_endpoint(endpoint_url: str) -> str:
    """Read Cloudflare's 32-hex account ID from the R2 S3 API origin."""
    host = _hostname(endpoint_url.strip())
    suffix = ".r2.cloudflarestorage.com"
    account = host[: -len(suffix)] if host.endswith(suffix) else ""
    if not _R2_ACCOUNT.fullmatch(account):
        raise UnknownPhysicalAccount("R2 endpoint does not identify an account")
    return account


def azure_account_from_connection_string(connection_string: str) -> str:
    """Read Azure AccountName and/or BlobEndpoint, requiring them to agree.

    Reject protocol-derived endpoint settings: without an explicit BlobEndpoint
    the connection must say EndpointSuffix=core.windows.net, the public-cloud
    endpoint used by our Worker. No SAS/account key is included in the result.
    """
    fields: dict[str, str] = {}
    for item in connection_string.strip().split(";"):
        if not item:
            continue
        name, separator, value = item.partition("=")
        name = name.strip().lower()
        if not separator or not name or name in fields:
            raise UnknownPhysicalAccount("Azure connection string is ambiguous")
        fields[name] = value.strip()
    account = fields.get("accountname", "").lower()
    endpoint = fields.get("blobendpoint", "")
    if not account and not endpoint:
        raise UnknownPhysicalAccount("Azure account is missing")
    endpoint_account = ""
    if endpoint:
        host = _hostname(endpoint)
        suffix = ".blob.core.windows.net"
        endpoint_account = host[: -len(suffix)] if host.endswith(suffix) else ""
        if not _AZURE_ACCOUNT.fullmatch(endpoint_account):
            raise UnknownPhysicalAccount("Azure Blob endpoint does not identify an account")
    else:
        if fields.get("defaultendpointsprotocol", "").lower() != "https" or fields.get("endpointsuffix", "").lower() != "core.windows.net":
            raise UnknownPhysicalAccount("Azure Blob endpoint is not explicit or supported")
    if account and (not _AZURE_ACCOUNT.fullmatch(account) or (endpoint_account and endpoint_account != account)):
        raise UnknownPhysicalAccount("Azure AccountName differs from BlobEndpoint")
    return endpoint_account or account


def configured_physical_account(backend: str, *, settings: Settings | None = None) -> str:
    """Return the account for the actual configured client, never an inferred bucket owner."""
    configured = settings or get_settings()
    if backend == "r2":
        return r2_account_from_endpoint(configured.R2_ENDPOINT_URL)
    if backend == "azure_blob":
        return azure_account_from_connection_string(configured.AZURE_STORAGE_CONNECTION_STRING)
    raise UnknownPhysicalAccount("Unsupported storage backend")


@dataclass(frozen=True, repr=False)
class PurgeCredentials:
    """One account-bound, purge-only client configuration; never include secrets in repr."""

    backend: str
    physical_account: str
    endpoint_url: str = ""
    access_key_id: str = ""
    secret_access_key: str = ""
    connection_string: str = ""


def purge_credentials(backend: str, physical_account: str) -> PurgeCredentials:
    """Resolve a recorded purge target to explicit credentials, never a bucket owner.

    The optional MANAGED_MAIL_PURGE_STORAGE_CREDENTIALS JSON environment variable
    maps backend -> physical account -> credentials. Example (provide via a secret,
    not a checked-in file):

      {"r2":{"<32-hex-account>":{"endpoint_url":"https://<account>.r2.cloudflarestorage.com",
      "access_key_id":"...","secret_access_key":"..."}},
      "azure_blob":{"mailstore":{"connection_string":"AccountName=mailstore;..."}}}

    Only purge LIST/DELETE call this resolver. Current-account fallback is allowed
    only after verifying both backend and physical account match the active client.
    An explicit entry is authoritative: malformed/missing credentials never fall
    back to the active client even when both addresses happen to match.
    """
    if backend == "r2":
        if not _R2_ACCOUNT.fullmatch(physical_account):
            raise UnknownPhysicalAccount("Invalid R2 purge account")
    elif backend == "azure_blob":
        if not _AZURE_ACCOUNT.fullmatch(physical_account):
            raise UnknownPhysicalAccount("Invalid Azure purge account")
    else:
        raise UnknownPhysicalAccount("Unsupported purge storage backend")

    # Read on every call for live rotation. Never cache or log a parsed secret map.
    raw = os.environ.get("MANAGED_MAIL_PURGE_STORAGE_CREDENTIALS", "")
    if raw:
        try:
            accounts = json.loads(raw, object_pairs_hook=_unique_json_object)
            if not isinstance(accounts, dict) or not all(key in {"r2", "azure_blob"} for key in accounts):
                raise ValueError
            if not all(isinstance(value, dict) and all(isinstance(account, str) for account in value) for value in accounts.values()):
                raise ValueError
            entries = accounts.get(backend, {})
            if physical_account in entries:
                entry = entries[physical_account]
                if not isinstance(entry, dict):
                    raise ValueError
                if backend == "r2":
                    if set(entry) != {"endpoint_url", "access_key_id", "secret_access_key"}:
                        raise ValueError
                    endpoint, access_key, secret_key = (entry[field] for field in ("endpoint_url", "access_key_id", "secret_access_key"))
                    if not all(isinstance(value, str) and value and value.strip() for value in (endpoint, access_key, secret_key)):
                        raise ValueError
                    if r2_account_from_endpoint(endpoint) != physical_account:
                        raise ValueError
                    return PurgeCredentials(
                        backend,
                        physical_account,
                        endpoint_url=endpoint,
                        access_key_id=access_key,
                        secret_access_key=secret_key,
                    )
                if set(entry) != {"connection_string"} or not isinstance(entry["connection_string"], str):
                    raise ValueError
                connection = entry["connection_string"]
                if not _azure_has_credential(connection) or azure_account_from_connection_string(connection) != physical_account:
                    raise ValueError
                return PurgeCredentials(backend, physical_account, connection_string=connection)
        except (ValueError, TypeError):
            # Never chain a parser error: malformed URLs/JSON can contain secrets.
            raise UnknownPhysicalAccount("Purge credential map is invalid") from None
    elif raw != "":
        raise UnknownPhysicalAccount("Purge credential map is invalid")

    # A target absent from the explicit map may use only today's exact account;
    # even a matching bucket in another account/backend must remain inaccessible.
    settings = get_settings()
    if settings.MAIL_STORAGE_BACKEND.strip().lower() != backend:
        raise UnknownPhysicalAccount("No purge credentials for recorded storage account")
    if configured_physical_account(backend, settings=settings) != physical_account:
        raise UnknownPhysicalAccount("No purge credentials for recorded storage account")
    if backend == "r2":
        if not all((settings.R2_ENDPOINT_URL, settings.R2_ACCESS_KEY_ID, settings.R2_SECRET_ACCESS_KEY)):
            raise UnknownPhysicalAccount("Current R2 purge credentials are incomplete")
        return PurgeCredentials(
            backend,
            physical_account,
            endpoint_url=settings.R2_ENDPOINT_URL,
            access_key_id=settings.R2_ACCESS_KEY_ID,
            secret_access_key=settings.R2_SECRET_ACCESS_KEY,
        )
    if not _azure_has_credential(settings.AZURE_STORAGE_CONNECTION_STRING):
        raise UnknownPhysicalAccount("Current Azure purge credentials are incomplete")
    return PurgeCredentials(backend, physical_account, connection_string=settings.AZURE_STORAGE_CONNECTION_STRING)
