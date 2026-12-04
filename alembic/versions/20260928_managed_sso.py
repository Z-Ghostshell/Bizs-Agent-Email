"""Add independent epoch-bound managed SSO exchanges and webmail sessions.

Revision ID: hysp028
Revises: hysp027
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision: str = "hysp028"
down_revision: str | None = "hysp027"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.add_column(
        "managed_mail_resources",
        sa.Column("sso_revocation_version", sa.Integer(), server_default="1", nullable=False),
    )
    op.create_check_constraint(
        "ck_managed_mail_sso_revocation_version",
        "managed_mail_resources",
        "sso_revocation_version >= 1",
    )

    op.create_table(
        "managed_mail_sso_exchanges",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column("token_hash", sa.String(length=64), nullable=False, unique=True),
        sa.Column("service_identity_id", sa.BigInteger(), nullable=False),
        sa.Column("issuer", sa.String(length=120), nullable=False),
        sa.Column("subject", sa.String(length=255), nullable=False),
        sa.Column("resource_id", sa.BigInteger(), nullable=False),
        sa.Column("epoch_id", sa.BigInteger(), nullable=False),
        sa.Column("audience", sa.String(length=255), nullable=False),
        sa.Column("return_path", sa.String(length=255), nullable=False),
        sa.Column("revocation_version", sa.Integer(), nullable=False),
        sa.Column("identity_revision", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("consumed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("redemption_proof_hash", sa.String(length=64), nullable=True),
        sa.CheckConstraint("revocation_version >= 1 AND identity_revision >= 1", name="ck_managed_sso_exchange_versions"),
        sa.ForeignKeyConstraint(["service_identity_id"], ["platform_service_identities.id"]),
        sa.ForeignKeyConstraint(["resource_id", "epoch_id"], ["managed_mail_epochs.resource_id", "managed_mail_epochs.id"]),
    )
    op.create_index("ix_managed_sso_exchange_epoch", "managed_mail_sso_exchanges", ["resource_id", "epoch_id"])
    op.create_index("ix_managed_sso_exchange_expiry", "managed_mail_sso_exchanges", ["expires_at"])

    op.create_table(
        "managed_mail_web_sessions",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column("token_hash", sa.String(length=64), nullable=False, unique=True),
        sa.Column("service_identity_id", sa.BigInteger(), nullable=False),
        sa.Column("issuer", sa.String(length=120), nullable=False),
        sa.Column("subject", sa.String(length=255), nullable=False),
        sa.Column("resource_id", sa.BigInteger(), nullable=False),
        sa.Column("epoch_id", sa.BigInteger(), nullable=False),
        sa.Column("audience", sa.String(length=255), nullable=False),
        sa.Column("surface", sa.String(length=32), nullable=False),
        sa.Column("revocation_version", sa.Integer(), nullable=False),
        sa.Column("identity_revision", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("surface = 'managed_webmail'", name="ck_managed_web_session_surface"),
        sa.CheckConstraint("revocation_version >= 1 AND identity_revision >= 1", name="ck_managed_web_session_versions"),
        sa.ForeignKeyConstraint(["service_identity_id"], ["platform_service_identities.id"]),
        sa.ForeignKeyConstraint(["resource_id", "epoch_id"], ["managed_mail_epochs.resource_id", "managed_mail_epochs.id"]),
    )
    op.create_index("ix_managed_web_session_epoch", "managed_mail_web_sessions", ["resource_id", "epoch_id"])
    op.create_index("ix_managed_web_session_expiry", "managed_mail_web_sessions", ["expires_at"])


def downgrade() -> None:
    # Never discard live exchange/session credentials or their revocation fence.
    bind = op.get_bind()
    bind.execute(sa.text("LOCK TABLE managed_mail_resources, managed_mail_sso_exchanges, managed_mail_web_sessions IN ACCESS EXCLUSIVE MODE"))
    counts = bind.execute(
        sa.text(
            "SELECT (SELECT count(*) FROM managed_mail_sso_exchanges), (SELECT count(*) FROM managed_mail_web_sessions), "
            "(SELECT count(*) FROM managed_mail_resources WHERE sso_revocation_version != 1)"
        )
    ).one()
    if any(counts):
        raise RuntimeError("Refusing to discard managed SSO credentials or revocation history")
    op.drop_index("ix_managed_web_session_expiry", table_name="managed_mail_web_sessions")
    op.drop_index("ix_managed_web_session_epoch", table_name="managed_mail_web_sessions")
    op.drop_table("managed_mail_web_sessions")
    op.drop_index("ix_managed_sso_exchange_expiry", table_name="managed_mail_sso_exchanges")
    op.drop_index("ix_managed_sso_exchange_epoch", table_name="managed_mail_sso_exchanges")
    op.drop_table("managed_mail_sso_exchanges")
    op.drop_constraint("ck_managed_mail_sso_revocation_version", "managed_mail_resources", type_="check")
    op.drop_column("managed_mail_resources", "sso_revocation_version")
