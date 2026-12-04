import os
from logging.config import fileConfig

from sqlalchemy import engine_from_config, pool

from alembic import context
from hysp_mail.config.settings import database_url_with_driver
from hysp_mail.database.connection import Base
from hysp_mail.database.models import (  # noqa: F401
    EmailThread,
    Mailbox,
    MailGroup,
    MailGroupMember,
    MailMessage,
    User,
    UserApiKey,  # noqa: F401
    UserEmailAlias,
    UserForwardSettings,
)

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def _database_url() -> str:
    url = config.get_main_option("sqlalchemy.url")
    if not url:
        url = os.environ.get("DATABASE_URL")
    if not url:
        raise ValueError("Database URL not found. Set DATABASE_URL env var or sqlalchemy.url in alembic.ini")
    return database_url_with_driver(url.strip())


def run_migrations_offline() -> None:
    url = _database_url()
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    url = _database_url()
    config.set_main_option("sqlalchemy.url", url.replace("%", "%%"))

    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with connectable.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
