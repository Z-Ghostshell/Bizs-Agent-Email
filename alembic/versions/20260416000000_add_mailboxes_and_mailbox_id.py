"""add mailboxes table and mailbox_id on threads/messages

Revision ID: hysp006
Revises: hysp005
Create Date: 2026-04-16

"""

from collections.abc import Sequence
from datetime import UTC

import sqlalchemy as sa

from alembic import op

revision: str = "hysp006"
down_revision: str | None = "hysp005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "mailboxes",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("normalized_address", sa.String(), nullable=False),
        sa.Column("current_user_id", sa.BigInteger(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["current_user_id"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_mailboxes_normalized_address", "mailboxes", ["normalized_address"], unique=True)
    op.create_index("ix_mailboxes_current_user_id", "mailboxes", ["current_user_id"])

    op.add_column("email_threads", sa.Column("mailbox_id", sa.BigInteger(), nullable=True))
    op.add_column("mail_messages", sa.Column("mailbox_id", sa.BigInteger(), nullable=True))
    op.create_foreign_key("fk_email_threads_mailbox_id", "email_threads", "mailboxes", ["mailbox_id"], ["id"])
    op.create_foreign_key("fk_mail_messages_mailbox_id", "mail_messages", "mailboxes", ["mailbox_id"], ["id"])
    op.create_index(op.f("ix_email_threads_mailbox_id"), "email_threads", ["mailbox_id"])
    op.create_index(op.f("ix_mail_messages_mailbox_id"), "mail_messages", ["mailbox_id"])

    _backfill_mailboxes_and_ids()


def _backfill_mailboxes_and_ids() -> None:
    from datetime import datetime

    from sqlalchemy import text
    from sqlalchemy.orm import Session

    from hysp_mail.protocol.addressing import normalize_mail_address as _normalize_addr
    from hysp_mail.utils.snowflake import generate_snowflake_id

    bind = op.get_bind()
    session = Session(bind=bind)
    now = datetime.now(UTC)

    def upsert_mailbox(norm: str, user_id: int) -> int:
        row = session.execute(text("SELECT id FROM mailboxes WHERE normalized_address = :n"), {"n": norm}).fetchone()
        if row:
            session.execute(
                text("UPDATE mailboxes SET current_user_id = :u, updated_at = :now WHERE id = :id"),
                {"u": user_id, "id": row[0], "now": now},
            )
            return int(row[0])
        mid = generate_snowflake_id()
        session.execute(
            text("INSERT INTO mailboxes (id, normalized_address, current_user_id) VALUES (:id, :n, :u)"),
            {"id": mid, "n": norm, "u": user_id},
        )
        return mid

    for uid, email in session.execute(text("SELECT id, email FROM users")).fetchall():
        upsert_mailbox(_normalize_addr(email), int(uid))

    for uid, email in session.execute(text("SELECT user_id, email FROM user_email_aliases")).fetchall():
        upsert_mailbox(_normalize_addr(email), int(uid))

    for tid, uid in session.execute(
        text("SELECT id, user_id FROM email_threads WHERE user_id IS NOT NULL AND group_id IS NULL"),
    ).fetchall():
        row = session.execute(
            text(
                """
                SELECT to_address FROM mail_messages
                WHERE thread_id = :tid AND user_id = :uid AND direction = 'inbound'
                ORDER BY occurred_at ASC LIMIT 1
                """,
            ),
            {"tid": tid, "uid": uid},
        ).fetchone()
        if not row:
            continue
        norm = _normalize_addr(row[0])
        mid = upsert_mailbox(norm, int(uid))
        session.execute(text("UPDATE email_threads SET mailbox_id = :m WHERE id = :tid"), {"m": mid, "tid": tid})

    session.execute(
        text(
            """
            UPDATE mail_messages mm
            SET mailbox_id = et.mailbox_id
            FROM email_threads et
            WHERE mm.thread_id = et.id AND et.mailbox_id IS NOT NULL
              AND mm.user_id IS NOT NULL AND mm.group_id IS NULL
            """,
        ),
    )

    session.commit()
    session.close()


def downgrade() -> None:
    op.drop_index(op.f("ix_mail_messages_mailbox_id"), table_name="mail_messages")
    op.drop_index(op.f("ix_email_threads_mailbox_id"), table_name="email_threads")
    op.drop_constraint("fk_mail_messages_mailbox_id", "mail_messages", type_="foreignkey")
    op.drop_constraint("fk_email_threads_mailbox_id", "email_threads", type_="foreignkey")
    op.drop_column("mail_messages", "mailbox_id")
    op.drop_column("email_threads", "mailbox_id")
    op.drop_index("ix_mailboxes_current_user_id", table_name="mailboxes")
    op.drop_index("ix_mailboxes_normalized_address", table_name="mailboxes")
    op.drop_table("mailboxes")
