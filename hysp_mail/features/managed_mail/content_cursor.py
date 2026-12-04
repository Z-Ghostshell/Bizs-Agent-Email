"""Signed, epoch-bound keyset pagination tokens for managed content."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from hysp_mail.auth.managed_content import MarketplaceAssertion, filter_hash, sign_payload, signing_keys, verify_payload

_CURSOR_TTL = timedelta(minutes=15)


class InvalidContentCursor(ValueError):
    pass


def _utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def _binding(assertion: MarketplaceAssertion, *, endpoint: str, filters: dict) -> dict:
    return {
        "resource_id": str(assertion.resource_id),
        "epoch_id": str(assertion.epoch_id),
        "identity_id": str(assertion.service_identity_id),
        "subject": assertion.subject,
        "subject_kind": assertion.subject_kind,
        "grant_revision": assertion.grant_revision,
        "endpoint": endpoint,
        "direction": "desc",
        "filter_hash": filter_hash(filters),
    }


def issue_cursor(assertion: MarketplaceAssertion, *, endpoint: str, filters: dict, occurred_at: datetime, row_id: int) -> str:
    _, key = signing_keys()
    now = datetime.now(UTC)
    return sign_payload(
        {
            **_binding(assertion, endpoint=endpoint, filters=filters),
            "occurred_at": _utc(occurred_at).isoformat(),
            "id": str(row_id),
            "exp": int((now + _CURSOR_TTL).timestamp()),
        },
        key,
    )


def cursor_before(token: str | None, assertion: MarketplaceAssertion, *, endpoint: str, filters: dict) -> tuple[datetime, int] | None:
    if token is None:
        return None
    _, key = signing_keys()
    try:
        data = verify_payload(token, key)
        binding = _binding(assertion, endpoint=endpoint, filters=filters)
        if (
            data.keys() != binding.keys() | {"occurred_at", "id", "exp"}
            or any(data[name] != value for name, value in binding.items())
            or type(data["exp"]) is not int
            or data["exp"] <= int(datetime.now(UTC).timestamp())
            or not isinstance(data["id"], str)
            or not data["id"].isascii()
            or not data["id"].isdecimal()
            or str(int(data["id"])) != data["id"]
            or not 0 < int(data["id"]) <= 2**63 - 1
            or not isinstance(data["occurred_at"], str)
        ):
            raise InvalidContentCursor("Invalid cursor binding")
        occurred_at = datetime.fromisoformat(data["occurred_at"])
        if occurred_at.tzinfo is None:
            raise InvalidContentCursor("Unzoned cursor timestamp")
        return _utc(occurred_at), int(data["id"])
    except (ValueError, TypeError, KeyError, OverflowError) as exc:
        raise InvalidContentCursor("Invalid or expired cursor") from exc
