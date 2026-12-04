"""Bind new managed mark idempotency records to an immutable ownership epoch.

Revision ID: hysp032
Revises: hysp031
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision: str = "hysp032"
down_revision: str | None = "hysp031"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    # Never guess an existing command's epoch from its message ID, request hash
    # or today's current holder. NULL is deliberately retained on historical rows.
    op.add_column("managed_mail_commands", sa.Column("epoch_id", sa.BigInteger(), nullable=True))
    op.create_foreign_key(
        "fk_managed_mark_resource_epoch",
        "managed_mail_commands",
        "managed_mail_epochs",
        ["resource_id", "epoch_id"],
        ["resource_id", "id"],
    )
    op.create_check_constraint(
        "ck_managed_command_epoch_kind",
        "managed_mail_commands",
        "epoch_id IS NULL OR command_kind = 'message.mark'",
    )
    # Keep existing unbound rows intact. NOT VALID exempts them from a scan,
    # but PostgreSQL enforces this on every new insert/update (including stale
    # app versions during rolling deployment); no new unbound mark can race a
    # purge finalization. Old rows still block purge until reconciled.
    op.execute(
        "ALTER TABLE managed_mail_commands ADD CONSTRAINT ck_managed_mark_epoch_binding "
        "CHECK (command_kind != 'message.mark' OR (resource_id IS NOT NULL AND epoch_id IS NOT NULL)) NOT VALID"
    )
    op.create_index(
        "ix_managed_mark_epoch",
        "managed_mail_commands",
        ["command_kind", "resource_id", "epoch_id"],
    )


def downgrade() -> None:
    bind = op.get_bind()
    # This would erase the binding required for safe epoch-scoped retention.
    bind.execute(sa.text("LOCK TABLE managed_mail_commands IN ACCESS EXCLUSIVE MODE"))
    if bind.execute(sa.text("SELECT 1 FROM managed_mail_commands WHERE command_kind = 'message.mark' LIMIT 1")).first():
        raise RuntimeError("Refusing to discard managed mark epoch binding while mark commands remain")
    op.drop_index("ix_managed_mark_epoch", table_name="managed_mail_commands")
    op.drop_constraint("ck_managed_mark_epoch_binding", "managed_mail_commands", type_="check")
    op.drop_constraint("ck_managed_command_epoch_kind", "managed_mail_commands", type_="check")
    op.drop_constraint("fk_managed_mark_resource_epoch", "managed_mail_commands", type_="foreignkey")
    op.drop_column("managed_mail_commands", "epoch_id")
