import logging

import click

from hysp_mail.cli.database import database
from hysp_mail.cli.dev import dev
from hysp_mail.cli.groups import groups
from hysp_mail.cli.managed_mail import managed_mail
from hysp_mail.cli.server import server
from hysp_mail.cli.users import users

logger = logging.getLogger(__name__)


@click.group(invoke_without_command=True)
@click.pass_context
def cli(ctx: click.Context) -> None:
    if ctx.invoked_subcommand is None:
        click.echo(ctx.get_help())


@cli.command("processor")
def processor_cmd() -> None:
    from hysp_mail.processor.main import main as processor_main

    processor_main()


cli.add_command(server)
cli.add_command(dev)
cli.add_command(database)
cli.add_command(users)
cli.add_command(groups)
cli.add_command(managed_mail)


def main() -> None:
    cli()


if __name__ == "__main__":
    main()
