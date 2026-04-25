"""`user360 lookup <email>` — full per-user view."""
import json as jsonlib
import os

import click

from user360.storage.duckdb_query import lookup_user as _lookup_user


@click.command()
@click.argument("email")
@click.option("--no-refresh", is_flag=True, help="Skip on-demand refresh; use latest snapshot only.")
@click.option("--json", "as_json", is_flag=True, help="Emit machine-readable JSON.")
def lookup(email: str, no_refresh: bool, as_json: bool) -> None:
    bucket = os.environ["USER360_BUCKET"]
    record = _lookup_user(email, refresh=not no_refresh, bucket=bucket)
    if as_json:
        click.echo(jsonlib.dumps(record, default=str, indent=2))
        return

    if record["users"] is None:
        click.echo(f"User '{email}' not found in latest snapshot.")
        return

    u = record["users"]
    click.secho("=== Identity ===", bold=True)
    click.echo(f"  Email:      {u['email']}")
    click.echo(f"  Name:       {u.get('first_name','')} {u.get('last_name','')}")
    click.echo(f"  Status:     {u.get('status','')}")
    click.echo(f"  Department: {u.get('department','') or '-'}")
    click.echo(f"  Title:      {u.get('title','') or '-'}")
    click.echo(f"  Location:   {u.get('location','') or '-'}")
    click.echo(f"  Manager:    {u.get('manager_email','') or '-'}")
    click.echo(f"  Groups:     {', '.join(u.get('okta_groups') or []) or '-'}")

    click.secho(f"\n=== Devices ({len(record['devices'])}) ===", bold=True)
    for d in record["devices"]:
        click.echo(f"  {d.get('serial_number','?'):15s} {d.get('model','?'):20s} {d.get('os_version','?'):10s} compliance={d.get('compliance_status','?')}")

    click.secho("\n=== Tickets (last 10) ===", bold=True)
    for t in record["tickets"][:10]:
        click.echo(f"  #{t.get('ticket_id','?'):>8s}  {t.get('status','?'):10s} {t.get('priority','?'):8s} {t.get('subject','')[:60]}")

    click.secho("\n=== Active Jira Issues (up to 10) ===", bold=True)
    active = [i for i in record["issues"] if not i.get("resolved_at")][:10]
    for i in active:
        click.echo(f"  {i.get('issue_key','?'):10s} {i.get('status','?'):14s} {i.get('priority','?'):8s} {i.get('project_name','')}")

    snap = record.get("snapshot_date") or "?"
    refreshed = record.get("refreshed_at")
    footer = f"\nsnapshot={snap}"
    if refreshed:
        footer += f"  refreshed_at={refreshed}"
    click.echo(footer)
    for w in record.get("warnings", []):
        click.secho(f"  warning: {w}", fg="yellow")
