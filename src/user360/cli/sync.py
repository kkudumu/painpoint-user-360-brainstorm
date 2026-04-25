"""`user360 sync` — manually trigger user360-sync Lambda."""
import json
import sys

import boto3
import click


@click.command()
def sync() -> None:
    client = boto3.client("lambda")
    resp = client.invoke(FunctionName="user360-sync", InvocationType="RequestResponse")
    payload = json.loads(resp["Payload"].read() or b"{}")
    if resp.get("FunctionError") or not payload.get("ok"):
        click.secho(f"sync failed: {payload.get('error') or resp.get('FunctionError')}", fg="red")
        sys.exit(1)
    click.secho("OK", fg="green")
    for name, s in payload.get("status", {}).get("sources", {}).items():
        flag = "OK" if s.get("ok") else "FAIL"
        click.echo(f"  {name:14s} {flag} rows={s.get('row_count', 0)}")
