"""`user360 trends ...` — Phase 2 trend reports over snapshot history."""
import json as jsonlib
import os

import click

from user360.storage import trends as t


@click.group()
def trends() -> None:
    """Trend reports over the snapshot history."""


@trends.command("ticket-volume")
@click.option("--period", "period_days", type=int, default=90, help="Lookback window in days.")
@click.option("--json", "as_json", is_flag=True, help="Emit machine-readable JSON.")
def ticket_volume(period_days: int, as_json: bool) -> None:
    bucket = os.environ["USER360_BUCKET"]
    rows = t.ticket_volume_by_department(bucket, period_days=period_days)
    if as_json:
        click.echo(jsonlib.dumps(rows, indent=2))
        return
    if not rows:
        click.echo("No data.")
        return
    click.secho(f"Ticket volume by department, last {period_days}d:", bold=True)
    click.echo(f"  {'department':20s} {'week':10s} count")
    for r in rows:
        click.echo(f"  {r['department']:20s} {r['week']:10s} {r['count']}")


@trends.command("device-age")
@click.option("--bucket-months", type=int, default=6, help="Bucket width in months.")
@click.option("--json", "as_json", is_flag=True, help="Emit machine-readable JSON.")
def device_age(bucket_months: int, as_json: bool) -> None:
    bucket = os.environ["USER360_BUCKET"]
    rows = t.device_age_histogram(bucket, bucket_months=bucket_months)
    if as_json:
        click.echo(jsonlib.dumps(rows, indent=2))
        return
    if not rows:
        click.echo("No devices.")
        return
    click.secho("Device fleet age histogram:", bold=True)
    max_count = max(r["count"] for r in rows)
    for r in rows:
        bar = "█" * int(40 * r["count"] / max_count) if max_count else ""
        click.echo(f"  {r['bucket']:>10s}  {r['count']:>4d}  {bar}")


@trends.command("correlate")
@click.option("--period", "period_days", type=int, default=90, help="Lookback window in days.")
@click.option("--json", "as_json", is_flag=True, help="Emit machine-readable JSON.")
def correlate(period_days: int, as_json: bool) -> None:
    bucket = os.environ["USER360_BUCKET"]
    rows = t.tickets_per_user_vs_device_age(bucket, period_days=period_days)
    if as_json:
        click.echo(jsonlib.dumps(rows, indent=2))
        return
    if not rows:
        click.echo("No data.")
        return
    click.secho("Tickets per user vs device age:", bold=True)
    click.echo(f"  {'email':35s} {'dept':12s} {'tickets':>8s} {'age_mo':>8s}")
    for r in rows:
        age = "?" if r["device_age_months"] is None else str(r["device_age_months"])
        dept = r.get("department") or "-"
        click.echo(f"  {r['email']:35s} {dept:12s} {r['tickets']:>8d} {age:>8s}")
