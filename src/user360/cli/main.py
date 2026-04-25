"""user360 CLI entrypoint."""
import click

from user360.cli.status import status as status_cmd


@click.group()
def cli() -> None:
    """user360 — IT source-of-truth for Okta users."""


cli.add_command(status_cmd)
# lookup and sync commands registered in later tasks
try:
    from user360.cli.lookup import lookup as lookup_cmd

    cli.add_command(lookup_cmd)
except ImportError:
    pass
try:
    from user360.cli.sync import sync as sync_cmd

    cli.add_command(sync_cmd)
except ImportError:
    pass
try:
    from user360.cli.trends import trends as trends_cmd

    cli.add_command(trends_cmd)
except ImportError:
    pass
