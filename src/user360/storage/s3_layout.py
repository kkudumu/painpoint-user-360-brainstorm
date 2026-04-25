"""Single source of truth for S3 paths in the user360 bucket."""
from __future__ import annotations

from datetime import date


def bucket_name(account_id: str) -> str:
    return f"user360-{account_id}"


def snapshot_key(date: str, table: str) -> str:
    return f"snapshots/dt={date}/{table}.parquet"


def snapshot_staging_key(date: str, table: str) -> str:
    return f"snapshots/dt={date}.staging/{table}.parquet"


def status_key(date: str) -> str:
    return f"snapshots/dt={date}/_status.json"


def live_key(table: str, email: str) -> str:
    return f"live/{table}/{email.lower()}.parquet"


def raw_key(source: str, date: str, name: str) -> str:
    return f"raw/{source}/dt={date}/{name}.json.gz"


def _is_valid_date(s: str) -> bool:
    """Return True iff s is a valid ISO-8601 date string (YYYY-MM-DD)."""
    try:
        date.fromisoformat(s)
        return True
    except ValueError:
        return False


def latest_snapshot_date(s3, bucket: str) -> str | None:
    """Return the most recent dt=YYYY-MM-DD partition that is NOT a `.staging` prefix.

    Only partitions whose date portion is a valid calendar date are considered;
    manually created or malformed partitions (e.g. dt=9999-99-99, dt=2026-13-01)
    are silently skipped so they cannot hijack lexicographic max().
    """
    paginator = s3.get_paginator("list_objects_v2")
    dates: set[str] = set()
    for page in paginator.paginate(Bucket=bucket, Prefix="snapshots/dt="):
        for obj in page.get("Contents", []):
            key = obj["Key"]
            # key looks like "snapshots/dt=2026-04-25/users.parquet"
            parts = key.split("/", 2)
            if len(parts) < 2 or not parts[1].startswith("dt="):
                continue
            date_part = parts[1][len("dt="):]
            if date_part.endswith(".staging"):
                continue
            if not _is_valid_date(date_part):
                continue
            dates.add(date_part)
    return max(dates) if dates else None
