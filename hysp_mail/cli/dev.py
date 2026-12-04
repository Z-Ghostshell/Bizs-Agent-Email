"""Local development helpers (not for production automation)."""

from __future__ import annotations

import uuid

import click

from hysp_mail.database.connection import get_db_session
from hysp_mail.processor.ingestion import _process_inbound_message
from hysp_mail.processor.rule_eval_publish import publish_rule_eval


@click.group("dev")
def dev() -> None:
    """Development-only commands."""


@dev.command("simulate-inbound")
@click.argument("envelope_to", metavar="EMAIL")
@click.option(
    "--from",
    "envelope_from",
    default="dev-sender@local.test",
    show_default=True,
    help="Envelope From address",
)
@click.option("--subject", default="Dev simulate inbound", show_default=True, help="Subject line")
@click.option("--message-id", "message_id_opt", help="RFC Message-ID; generated if omitted")
def simulate_inbound(
    envelope_to: str,
    envelope_from: str,
    subject: str,
    message_id_opt: str | None,
) -> None:
    """Inject one inbound notification using the same code path as the processor (no R2 / no Pub/Sub).

    EMAIL is the envelope recipient (primary, alias, or group address). It is required and has no default.

    Does not set objectKey or bucket, so no .eml is fetched; mail_messages.text_body will be empty.
    """
    to_addr = envelope_to.strip()
    if not to_addr:
        raise click.ClickException("EMAIL must not be empty.")

    mid = message_id_opt or f"<dev-{uuid.uuid4()}@local>"
    data = {
        "envelopeTo": to_addr,
        "envelopeFrom": envelope_from.strip(),
        "subject": subject.strip(),
        "messageId": mid,
    }
    with get_db_session() as db:
        mail_row_id = _process_inbound_message(data, db, skip_forward=True).mail_message_id
    if not mail_row_id:
        raise click.ClickException("Ingest failed or skipped: no matching active user/alias/group, or duplicate messageId.")
    click.echo(f"OK message_id={mid} mail_message_id={mail_row_id}")


@dev.command("publish-rule-eval")
@click.argument("mail_message_id", type=int)
def publish_rule_eval_cmd(mail_message_id: int) -> None:
    """Publish a rule-eval Pub/Sub job for an existing inbound mail_messages row (no LLM in this command)."""
    from hysp_mail.database.models.mail_message import MailMessage

    with get_db_session() as db:
        msg = db.query(MailMessage).filter(MailMessage.id == mail_message_id).first()
    if not msg:
        raise click.ClickException(f"mail_message id {mail_message_id} not found")
    if msg.user_id is not None:
        publish_rule_eval(
            mail_message_id=mail_message_id,
            kind="personal",
            user_id=msg.user_id,
            group_id=None,
        )
    elif msg.group_id is not None:
        publish_rule_eval(
            mail_message_id=mail_message_id,
            kind="group",
            user_id=None,
            group_id=msg.group_id,
        )
    else:
        raise click.ClickException("Message has no user_id or group_id")
    click.echo(f"Published rule-eval for mail_message_id={mail_message_id}")
