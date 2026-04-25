"""Phase 2 trends — pyarrow-based aggregations over the snapshot history.

We use pyarrow (not duckdb-httpfs) so the same code path works under moto in
tests and against real S3 in production. The query targets are small enough
(~365 daily partitions × 2k users) that an in-memory scan is acceptable.
"""
from __future__ import annotations

import io
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone

import boto3
import pyarrow.parquet as pq

from user360.storage import s3_layout


def _list_snapshot_dates(s3, bucket: str, since: date | None = None) -> list[str]:
    """Return all dt=YYYY-MM-DD partition dates (real, not .staging) sorted asc.
    If `since` is given, only dates >= since are returned.

    Malformed partitions (invalid calendar dates) are skipped so they cannot
    corrupt the sorted order or be passed to downstream readers.
    """
    paginator = s3.get_paginator("list_objects_v2")
    dates: set[str] = set()
    for page in paginator.paginate(Bucket=bucket, Prefix="snapshots/dt="):
        for obj in page.get("Contents", []):
            parts = obj["Key"].split("/", 2)
            if len(parts) < 2 or not parts[1].startswith("dt="):
                continue
            dpart = parts[1][len("dt="):]
            if dpart.endswith(".staging"):
                continue
            if not s3_layout._is_valid_date(dpart):
                continue
            dates.add(dpart)
    out = sorted(dates)
    if since:
        out = [d for d in out if d >= since.isoformat()]
    return out


def _read_snapshot_table(s3, bucket: str, dt: str, table: str) -> list[dict]:
    body = s3.get_object(Bucket=bucket, Key=s3_layout.snapshot_key(dt, table))["Body"].read()
    return pq.read_table(io.BytesIO(body)).to_pylist()


def _load_users_index(s3, bucket: str, dt: str) -> dict[str, dict]:
    """email.lower() -> users row from snapshot dt."""
    rows = _read_snapshot_table(s3, bucket, dt, "users")
    return {(r.get("email") or "").lower(): r for r in rows if r.get("email")}


def ticket_volume_by_department(bucket: str, period_days: int = 90) -> list[dict]:
    """Count tickets created per (department, week) over the last `period_days`.

    Uses the most recent snapshot's `users` table to map requester_email →
    department, then iterates daily snapshots and counts tickets whose
    `created_at` falls inside the period.
    Returns rows of {"department": str, "week": "YYYY-WW", "count": int}.
    """
    s3 = boto3.client("s3")
    snapshot_dates = _list_snapshot_dates(s3, bucket)
    if not snapshot_dates:
        return []
    latest = snapshot_dates[-1]
    user_index = _load_users_index(s3, bucket, latest)

    # Use the latest snapshot's tickets table — it contains the last 12mo, so
    # one read covers the whole period without scanning every daily partition.
    tickets = _read_snapshot_table(s3, bucket, latest, "tickets")
    cutoff = datetime.now(timezone.utc) - timedelta(days=period_days)

    counts: dict[tuple[str, str], int] = defaultdict(int)
    for t in tickets:
        created = t.get("created_at")
        if not isinstance(created, datetime):
            continue
        if created.tzinfo is None:
            created = created.replace(tzinfo=timezone.utc)
        if created < cutoff:
            continue
        email = (t.get("requester_email") or "").lower()
        dept = (user_index.get(email) or {}).get("department") or "unknown"
        week = created.strftime("%G-W%V")  # ISO year-week
        counts[(dept, week)] += 1

    return sorted(
        [{"department": d, "week": w, "count": c} for (d, w), c in counts.items()],
        key=lambda r: (r["department"], r["week"]),
    )


def device_age_histogram(bucket: str, bucket_months: int = 6) -> list[dict]:
    """Histogram of device fleet by enrollment age, bucketed in `bucket_months`.

    Returns rows of {"bucket": "0-6mo" | "6-12mo" | ..., "count": int}, ordered.
    """
    s3 = boto3.client("s3")
    snapshot_dates = _list_snapshot_dates(s3, bucket)
    if not snapshot_dates:
        return []
    latest = snapshot_dates[-1]
    devices = _read_snapshot_table(s3, bucket, latest, "devices")
    now = datetime.now(timezone.utc)
    buckets: dict[int, int] = defaultdict(int)
    for d in devices:
        enrolled = d.get("enrollment_date")
        if not isinstance(enrolled, datetime):
            continue
        if enrolled.tzinfo is None:
            enrolled = enrolled.replace(tzinfo=timezone.utc)
        months = (now - enrolled).days // 30
        bucket_index = months // bucket_months
        buckets[bucket_index] += 1
    rows = []
    for idx in sorted(buckets):
        lo = idx * bucket_months
        hi = lo + bucket_months
        rows.append({"bucket": f"{lo}-{hi}mo", "count": buckets[idx]})
    return rows


def tickets_per_user_vs_device_age(bucket: str, period_days: int = 90) -> list[dict]:
    """Pairs (email, tickets_in_period, device_age_months) for correlation analysis.

    Returns rows of {"email": str, "tickets": int, "device_age_months": int|None,
                     "department": str|None}, one per user who has a device.
    """
    s3 = boto3.client("s3")
    snapshot_dates = _list_snapshot_dates(s3, bucket)
    if not snapshot_dates:
        return []
    latest = snapshot_dates[-1]
    user_index = _load_users_index(s3, bucket, latest)
    tickets = _read_snapshot_table(s3, bucket, latest, "tickets")
    devices = _read_snapshot_table(s3, bucket, latest, "devices")

    cutoff = datetime.now(timezone.utc) - timedelta(days=period_days)
    now = datetime.now(timezone.utc)

    ticket_counts: dict[str, int] = defaultdict(int)
    for t in tickets:
        created = t.get("created_at")
        if not isinstance(created, datetime):
            continue
        if created.tzinfo is None:
            created = created.replace(tzinfo=timezone.utc)
        if created < cutoff:
            continue
        em = (t.get("requester_email") or "").lower()
        if em:
            ticket_counts[em] += 1

    rows = []
    for d in devices:
        em = (d.get("user_email") or "").lower()
        if not em or em not in user_index:
            continue
        enrolled = d.get("enrollment_date")
        age_months: int | None = None
        if isinstance(enrolled, datetime):
            if enrolled.tzinfo is None:
                enrolled = enrolled.replace(tzinfo=timezone.utc)
            age_months = (now - enrolled).days // 30
        rows.append({
            "email": em,
            "tickets": ticket_counts.get(em, 0),
            "device_age_months": age_months,
            "department": user_index[em].get("department"),
        })
    return sorted(rows, key=lambda r: r["email"])
