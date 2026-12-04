import logging

import click
import uvicorn


@click.group(invoke_without_command=True)
@click.pass_context
def server(ctx: click.Context) -> None:
    if ctx.invoked_subcommand is None:
        click.echo(ctx.get_help())


@server.command("start")
@click.option("--host", default="0.0.0.0", help="Host to bind to")
@click.option("--port", default=8000, type=int, help="Port to bind to")
@click.option("--reload", is_flag=True, default=False, help="Enable auto-reload")
@click.option("--verbose", is_flag=True, default=False, help="Verbose logging")
def start_server(host: str, port: int, reload: bool, verbose: bool) -> None:
    log_level = "debug" if verbose else "info"
    level = logging.DEBUG if verbose else logging.INFO
    logging.basicConfig(level=level, format="%(levelname)s %(name)s %(message)s")
    click.echo(f"Starting hysp-mail on {host}:{port}")
    try:
        uvicorn.run(
            "hysp_mail.app:create_app",
            host=host,
            port=port,
            reload=reload,
            log_level=log_level,
            factory=True,
            timeout_graceful_shutdown=3,
        )
    except KeyboardInterrupt:
        click.echo("\nServer stopped")
    except Exception as e:
        click.echo(f"Server failed: {e}", err=True)
        raise click.Abort() from e
