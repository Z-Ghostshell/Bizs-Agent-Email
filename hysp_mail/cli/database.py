import subprocess
import sys
from pathlib import Path

import click


def find_alembic_directory() -> Path:
    project_dir = Path(__file__).resolve().parent.parent
    if (project_dir / "alembic.ini").exists():
        return project_dir

    cwd = Path.cwd()
    if (cwd / "alembic.ini").exists():
        return cwd

    for location in (Path("/app/projects/hysp-mail"), Path("/app")):
        if (location / "alembic.ini").exists():
            return location

    return project_dir


@click.group(invoke_without_command=True)
@click.pass_context
def database(ctx: click.Context) -> None:
    if ctx.invoked_subcommand is None:
        click.echo(ctx.get_help())


@database.command("migrate")
@click.option("--message", "-m", help="Migration message")
def migrate(message: str) -> None:
    cmd = ["alembic", "revision", "--autogenerate"]
    if message:
        cmd.extend(["-m", message])

    click.echo("Creating migration...")
    alembic_dir = find_alembic_directory()
    result = subprocess.run(cmd, cwd=alembic_dir, capture_output=True, text=True)

    if result.returncode == 0:
        click.echo("Migration created successfully")
        if result.stdout:
            click.echo(result.stdout)
    else:
        click.echo(f"Migration failed: {result.stderr}", err=True)
        sys.exit(1)


@database.command("upgrade")
@click.option("--revision", "-r", default="head", help="Target revision (default: head)")
def upgrade(revision: str) -> None:
    click.echo(f"Applying migrations to {revision}...")
    alembic_dir = find_alembic_directory()
    result = subprocess.run(["alembic", "upgrade", revision], cwd=alembic_dir, capture_output=True, text=True)

    if result.returncode == 0:
        click.echo("Database upgraded successfully")
        if result.stdout:
            click.echo(result.stdout)
    else:
        click.echo(f"Upgrade failed: {result.stderr}", err=True)
        sys.exit(1)


@database.command("downgrade")
@click.option("--revision", "-r", required=True, help="Target revision")
@click.option("--force", "-f", is_flag=True, help="Skip confirmation")
def downgrade(revision: str, force: bool) -> None:
    if not force:
        if not click.confirm("This will DOWNGRADE your database. Continue?"):
            click.echo("Cancelled.")
            return

    click.echo(f"Downgrading to {revision}...")
    alembic_dir = find_alembic_directory()
    result = subprocess.run(["alembic", "downgrade", revision], cwd=alembic_dir, capture_output=True, text=True)

    if result.returncode == 0:
        click.echo("Downgrade successful")
    else:
        click.echo(f"Downgrade failed: {result.stderr}", err=True)
        sys.exit(1)


@database.command("history")
def history() -> None:
    alembic_dir = find_alembic_directory()
    result = subprocess.run(["alembic", "history"], cwd=alembic_dir, capture_output=True, text=True)
    if result.returncode == 0:
        click.echo(result.stdout)
    else:
        click.echo(f"Failed: {result.stderr}", err=True)
        sys.exit(1)


@database.command("current")
def current() -> None:
    alembic_dir = find_alembic_directory()
    result = subprocess.run(["alembic", "current"], cwd=alembic_dir, capture_output=True, text=True)
    if result.returncode == 0:
        click.echo(result.stdout)
    else:
        click.echo(f"Failed: {result.stderr}", err=True)
        sys.exit(1)
