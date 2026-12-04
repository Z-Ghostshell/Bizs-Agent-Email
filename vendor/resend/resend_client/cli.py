"""CLI for sending email via Resend."""

from __future__ import annotations

import click


@click.group()
def cli():
    """Resend email CLI."""


@cli.command()
@click.option("--from", "from_addr", required=True, help="Sender address (e.g. support@bizs.app)")
@click.option("--to", required=True, help="Recipient address")
@click.option("--subject", required=True, help="Email subject")
@click.option("--text", default=None, help="Plain text body")
@click.option("--html", default=None, help="HTML body")
@click.option("--reply-to", default=None, help="Reply-To address")
@click.option("--in-reply-to", default=None, help="In-Reply-To header (for threading)")
@click.option("--references", default=None, help="References header (for threading)")
def send(
    from_addr: str,
    to: str,
    subject: str,
    text: str | None,
    html: str | None,
    reply_to: str | None,
    in_reply_to: str | None,
    references: str | None,
):
    """Send an email via Resend API."""
    from resend_client.client import ResendClient

    headers: dict[str, str] = {}
    if in_reply_to:
        headers["In-Reply-To"] = in_reply_to
    if references:
        headers["References"] = references

    client = ResendClient()
    result = client.send_email(
        from_addr=from_addr,
        to=to,
        subject=subject,
        text=text,
        html=html,
        reply_to=reply_to,
        headers=headers or None,
    )
    click.echo(f"Sent! resend_id={result.resend_id}")
    if result.message_id:
        click.echo(f"message_id={result.message_id}")
