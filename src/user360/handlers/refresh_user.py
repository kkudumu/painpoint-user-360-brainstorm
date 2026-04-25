"""On-demand single-user refresh Lambda."""
from __future__ import annotations

import logging
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

import boto3

from user360.sources.base import load_secret
from user360.sources.okta import OktaSource
from user360.sources.freshservice import FreshserviceSource
from user360.sources.jira import JiraSource
from user360.sources.kandji import KandjiSource
from user360.storage import s3_layout, schemas
from user360.storage.parquet_writer import write_parquet

log = logging.getLogger(__name__)


def _build_sources():
    return [
        OktaSource(load_secret("user360/okta")),
        FreshserviceSource(load_secret("user360/freshservice")),
        JiraSource(load_secret("user360/jira")),
        KandjiSource(load_secret("user360/kandji")),
    ]


def _refresh_one_source(src, email: str, bucket: str, now: datetime) -> tuple[str, dict, list[dict]]:
    # boto3 clients are not documented as thread-safe; create one per thread.
    s3 = boto3.client("s3")
    try:
        raw = list(src.fetch_one(email))
        rows = [src.transform(r) for r in raw]
        for row in rows:
            if "synced_at" in row:
                row["synced_at"] = now
        write_parquet(s3, bucket, s3_layout.live_key(src.table_name, email), rows, schemas.SCHEMA_BY_TABLE[src.table_name])
        return src.source_name, {"ok": True, "row_count": len(rows), "error": None}, rows
    except Exception as e:
        log.exception("refresh failed for %s/%s", src.source_name, email)
        return src.source_name, {"ok": False, "row_count": 0, "error": str(e)}, []


def handler(event: dict, context) -> dict:
    email = (event or {}).get("email")
    if not email:
        raise ValueError("event must include 'email'")
    email = email.lower()

    bucket = os.environ["USER360_BUCKET"]
    now = datetime.now(timezone.utc)
    sources = _build_sources()
    table_to_rows: dict[str, list[dict]] = {"users": [], "tickets": [], "issues": [], "devices": []}
    statuses: dict[str, dict] = {}

    with ThreadPoolExecutor(max_workers=4) as pool:
        futs = [pool.submit(_refresh_one_source, s, email, bucket, now) for s in sources]
        for f in futs:
            name, status, rows = f.result()
            statuses[name] = status
            table_to_rows[next(s for s in sources if s.source_name == name).table_name] = rows

    return {
        "ok": True,
        "email": email,
        "refreshed_at": now.isoformat(),
        "sources": statuses,
        "record": {
            "users": table_to_rows["users"][0] if table_to_rows["users"] else None,
            "tickets": table_to_rows["tickets"],
            "issues": table_to_rows["issues"],
            "devices": table_to_rows["devices"],
        },
    }
