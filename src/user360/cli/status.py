"""`user360 status` — latest snapshot age and per-source health."""
import json
import os
from datetime import datetime, timezone

import boto3
import click

from user360.storage import s3_layout


@click.command()
def status() -> None:
    bucket = os.environ["USER360_BUCKET"]
    s3 = boto3.client("s3")
    date = s3_layout.latest_snapshot_date(s3, bucket)
    if not date:
        click.echo("no snapshots found")
        return
    body = s3.get_object(Bucket=bucket, Key=s3_layout.status_key(date))["Body"].read()
    info = json.loads(body)

    age_hours = (
        (
            datetime.now(timezone.utc)
            - datetime.fromisoformat(info["completed_at"])
        ).total_seconds()
        / 3600
        if info.get("completed_at")
        else None
    )
    click.echo(
        f"latest snapshot: {date}"
        + (f" ({age_hours:.1f}h ago)" if age_hours is not None else "")
    )
    if age_hours is not None and age_hours > 36:
        click.secho("WARNING: snapshot is older than 36 hours", fg="yellow")
    click.echo("")
    for name, s in info.get("sources", {}).items():
        if s.get("ok"):
            click.echo(f"  {name:14s} OK    rows={s.get('row_count', 0)}")
        else:
            click.secho(f"  {name:14s} FAIL  {s.get('error', '')}", fg="red")
