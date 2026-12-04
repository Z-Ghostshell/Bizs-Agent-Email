"""Bare Postgres URLs use the installed psycopg2 driver."""

from __future__ import annotations

from hysp_mail.config.settings import Settings, database_url_with_driver, get_settings


def test_bare_postgresql_url_selects_psycopg2() -> None:
    raw = "postgresql://postgres:postgres@db:5432/hysp_mail"
    assert database_url_with_driver(raw) == "postgresql+psycopg2://postgres:postgres@db:5432/hysp_mail"
    settings = Settings(DATABASE_URL=raw)
    assert settings.DATABASE_URL == "postgresql+psycopg2://postgres:postgres@db:5432/hysp_mail"


def test_legacy_postgres_scheme_selects_psycopg2() -> None:
    assert database_url_with_driver("postgres://postgres@db/hysp_mail") == "postgresql+psycopg2://postgres@db/hysp_mail"


def test_explicit_driver_is_unchanged(monkeypatch) -> None:
    explicit = "postgresql+psycopg2://postgres:postgres@db:5432/hysp_mail"
    assert database_url_with_driver(explicit) == explicit
    monkeypatch.setenv("DATABASE_URL", explicit)
    get_settings.cache_clear()
    try:
        assert get_settings().DATABASE_URL == explicit
    finally:
        get_settings.cache_clear()
