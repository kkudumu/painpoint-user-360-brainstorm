"""Nightly bulk sync Lambda. Writes raw + parquet snapshots, atomic promotion."""
from __future__ import annotations

import gzip
import io
import json
import logging
import os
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


def _today() -> str:
    return os.environ.get("USER360_TODAY") or datetime.now(timezone.utc).date().isoformat()


def _build_sources():
    return [
        OktaSource(load_secret("user360/okta")),
        FreshserviceSource(load_secret("user360/freshservice")),
        JiraSource(load_secret("user360/jira")),
        KandjiSource(load_secret("user360/kandji")),
    ]


def _resolve_manager_emails(user_rows: list[dict], raw_users: list[dict]) -> None:
    """Patch user_rows[*]['manager_email'] using raw Okta managerId references."""
    by_id = {r["id"]: (r.get("profile") or {}).get("email", "").lower() for r in raw_users}
    for raw, row in zip(raw_users, user_rows):
        mgr_id = (raw.get("profile") or {}).get("managerId")
        if mgr_id and mgr_id in by_id:
            row["manager_email"] = by_id[mgr_id]


def _delete_prefix(s3, bucket: str, prefix: str) -> None:
    paginator = s3.get_paginator("list_objects_v2")
    for page in paginator.paginate(Bucket=bucket, Prefix=prefix):
        objs = [{"Key": o["Key"]} for o in page.get("Contents", [])]
        if objs:
            s3.delete_objects(Bucket=bucket, Delete={"Objects": objs})


def handler(event: dict, context) -> dict:
    bucket = os.environ["USER360_BUCKET"]
    today = _today()
    s3 = boto3.client("s3")
    now = datetime.now(timezone.utc)

    sources = _build_sources()
    status = {"date": today, "sources": {}}

    raw_users: list[dict] = []
    user_rows: list[dict] = []

    for src in sources:
        info: dict = {"ok": False, "row_count": 0, "error": None}
        try:
            raw = list(src.fetch_all())

            # Persist raw (gzipped JSON). One file per source per day is fine.
            buf = io.BytesIO()
            with gzip.GzipFile(fileobj=buf, mode="wb") as gz:
                gz.write(json.dumps(raw).encode())
            s3.put_object(Bucket=bucket, Key=s3_layout.raw_key(src.source_name, today, "all"), Body=buf.getvalue())

            rows = [src.transform(r) for r in raw]
            # Only sources whose transform() includes a synced_at field get the
            # nightly run timestamp. Tickets/issues/devices schemas don't have
            # synced_at, so write_parquet would reject the column.
            for row in rows:
                if "synced_at" in row:
                    row["synced_at"] = now

            if src.table_name == "users":
                raw_users = raw
                user_rows = rows  # same list — _resolve_manager_emails mutates in place
                _resolve_manager_emails(user_rows, raw_users)

            schema = schemas.SCHEMA_BY_TABLE[src.table_name]
            staging_key = s3_layout.snapshot_staging_key(today, src.table_name)
            write_parquet(s3, bucket, staging_key, rows, schema)
            final_key = s3_layout.snapshot_key(today, src.table_name)
            try:
                s3.copy_object(Bucket=bucket, Key=final_key, CopySource={"Bucket": bucket, "Key": staging_key})
            finally:
                # Always remove staging — symmetric with parquet_writer's tmp cleanup.
                # A failed copy still gets cleaned up so .staging keys don't accumulate.
                s3.delete_object(Bucket=bucket, Key=staging_key)

            info["ok"] = True
            info["row_count"] = len(rows)
        except Exception as e:
            log.exception("source %s failed", src.source_name)
            info["error"] = str(e)
        status["sources"][src.source_name] = info

    status["completed_at"] = datetime.now(timezone.utc).isoformat()
    s3.put_object(Bucket=bucket, Key=s3_layout.status_key(today), Body=json.dumps(status, default=str).encode())
    _delete_prefix(s3, bucket, "live/")

    return {"ok": True, "status": status}
