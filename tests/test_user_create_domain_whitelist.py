"""Tests for domain whitelist on user creation."""

from __future__ import annotations

import pytest
from click.testing import CliRunner
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import hysp_mail.database.models  # noqa: F401
from hysp_mail.auth.passwords import get_password_hash
from hysp_mail.cli.users import users
from hysp_mail.config.settings import get_settings
from hysp_mail.database.connection import Base
from hysp_mail.database.models.user import USER_ROLE_USER, User
from hysp_mail.routers.admin import CreateUserRequest
from hysp_mail.routers.admin import create_user as admin_create_user
from hysp_mail.utils.snowflake import generate_snowflake_id


@pytest.fixture
def db_session():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine)
    sess = Session()
    try:
        yield sess
    finally:
        sess.close()


@pytest.fixture(autouse=True)
def _extra_domains(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MAIL_EXTRA_DOMAINS", "hysp.org")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def test_cli_rejects_unsupported_domain() -> None:
    runner = CliRunner()
    result = runner.invoke(
        users,
        ["create", "--email", "alice@unknown.example", "--password", "secret12"],
        input="secret12\n",
    )
    assert result.exit_code != 0
    assert "MAIL_EXTRA_DOMAINS" in result.output or "unknown.example" in result.output


def test_supported_domains_use_ascii_idna(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MAIL_GROUP_DOMAIN", "BÜCHER.de")
    monkeypatch.setenv("MAIL_EXTRA_DOMAINS", " example.com,ｍｏｅ-team.com ")
    get_settings.cache_clear()

    settings = get_settings()

    assert settings.MAIL_GROUP_DOMAIN == "xn--bcher-kva.de"
    assert settings.MAIL_EXTRA_DOMAINS == "example.com,moe-team.com"
    assert settings.primary_domain() == "xn--bcher-kva.de"
    assert settings.extra_domains_set() == {"example.com", "moe-team.com"}
    assert settings.all_supported_domains() == {
        "example.com",
        "moe-team.com",
        "xn--bcher-kva.de",
    }


def test_invalid_supported_domain_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MAIL_EXTRA_DOMAINS", "invalid_domain")
    get_settings.cache_clear()

    with pytest.raises(ValueError, match="Invalid email address"):
        get_settings()


def test_admin_rejects_unsupported_domain(db_session) -> None:
    admin = User(
        id=generate_snowflake_id(),
        email="admin@bizs.dev",
        name="Admin",
        hashed_password=get_password_hash("x"),
        is_active=True,
        role="admin",
    )
    db_session.add(admin)
    db_session.commit()

    with pytest.raises(HTTPException) as exc:
        admin_create_user(
            body=CreateUserRequest(email="bob@unknown.example", password="secret123", name="Bob", role=USER_ROLE_USER),
            db=db_session,
            current_user=admin,
        )
    assert exc.value.status_code == 400
