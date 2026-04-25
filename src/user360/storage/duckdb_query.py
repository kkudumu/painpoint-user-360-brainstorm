"""DuckDB read helper. Single source of truth for the live+snapshot merge rule.

Read rule for one user's row of one table:
  if live/{table}/{email}.parquet exists AND its LastModified >= latest snapshot's
  write time -> use the live overlay
  else -> filter the latest snapshots/dt=YYYY-MM-DD/{table}.parquet by email

NOTE: The actual parquet reads use pyarrow (via boto3 get_object) rather than
DuckDB httpfs.  DuckDB's httpfs extension issues raw HTTP requests directly to
the AWS S3 endpoint, which means it bypasses moto's boto-layer interception and
hits real AWS in tests.  Using pyarrow + boto3 keeps everything routed through
the mock.  In production both paths produce identical results; pyarrow is used
uniformly so behaviour cannot drift between environments.
"""
from __future__ import annotations

import io
import json
from datetime import datetime, timezone

import boto3
import duckdb
import pyarrow.parquet as pq
from botocore.exceptions import ClientError

from user360.storage import s3_layout


def get_con(bucket: str) -> duckdb.DuckDBPyConnection:  # noqa: ARG001
    """Return a DuckDB connection.

    The connection is returned for API compatibility.  Actual parquet reads in
    this module use pyarrow + boto3 (see module docstring), so the httpfs
    extension is not loaded here.
    """
    return duckdb.connect()


def latest_snapshot_date(con: duckdb.DuckDBPyConnection, bucket: str) -> str | None:  # noqa: ARG001
    """Return the most recent snapshot date string (YYYY-MM-DD), or None."""
    s3 = boto3.client("s3")
    return s3_layout.latest_snapshot_date(s3, bucket)


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _read_parquet_from_s3(s3, bucket: str, key: str) -> list[dict]:
    """Download key from S3 and return all rows as a list of dicts."""
    body = s3.get_object(Bucket=bucket, Key=key)["Body"].read()
    table = pq.read_table(io.BytesIO(body))
    cols = table.schema.names
    return [
        dict(zip(cols, (table.column(c)[i].as_py() for c in cols)))
        for i in range(table.num_rows)
    ]


def _live_is_fresher_than_snapshot(
    s3, bucket: str, table: str, email: str, snapshot_date: str | None
) -> bool:
    """Return True if a live overlay exists and is >= the snapshot write time."""
    try:
        head = s3.head_object(Bucket=bucket, Key=s3_layout.live_key(table, email))
    except ClientError:
        return False
    if not snapshot_date:
        return True
    try:
        snap = s3.head_object(
            Bucket=bucket, Key=s3_layout.snapshot_key(snapshot_date, table)
        )
    except ClientError:
        return True
    return head["LastModified"] >= snap["LastModified"]


# Email column names differ by table.  Issues are matched by either assignee OR reporter.
_EMAIL_COLS: dict[str, tuple[str, ...]] = {
    "users": ("email",),
    "tickets": ("requester_email",),
    "issues": ("assignee_email", "reporter_email"),
    "devices": ("user_email",),
}


def _read_table_for_email(
    con: duckdb.DuckDBPyConnection,  # noqa: ARG001  (kept for API compat)
    s3,
    bucket: str,
    table: str,
    email: str,
    snapshot_date: str | None,
) -> list[dict]:
    """Return rows for *email* from the live overlay or the latest snapshot."""
    if _live_is_fresher_than_snapshot(s3, bucket, table, email, snapshot_date):
        rows = _read_parquet_from_s3(s3, bucket, s3_layout.live_key(table, email))
    elif not snapshot_date:
        return []
    else:
        rows = _read_parquet_from_s3(
            s3, bucket, s3_layout.snapshot_key(snapshot_date, table)
        )
        cols = _EMAIL_COLS.get(table, ("email",))
        em = email.lower()
        rows = [r for r in rows if any((r.get(c) or "").lower() == em for c in cols)]

    # For the users table: if the live overlay left manager_email unresolved
    # (refresh_user doesn't do a second Okta call), fall back to the most recent
    # snapshot's value so the field isn't permanently wiped.
    if table == "users" and rows and rows[0].get("manager_email") is None and snapshot_date:
        snap_rows = _read_parquet_from_s3(
            s3, bucket, s3_layout.snapshot_key(snapshot_date, "users")
        )
        em = email.lower()
        snap_match = next(
            (r for r in snap_rows if (r.get("email") or "").lower() == em), None
        )
        if snap_match and snap_match.get("manager_email"):
            rows[0]["manager_email"] = snap_match["manager_email"]

    return rows


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def lookup_user(
    email: str,
    *,
    refresh: bool,
    bucket: str,
    lambda_client=None,
) -> dict:
    """Return the merged record for one user.

    Returns:
        {
            "users": dict | None,
            "tickets": list[dict],
            "issues": list[dict],
            "devices": list[dict],
            "snapshot_date": str | None,
            "refreshed_at": str | None,
            "warnings": list[str],
        }
    """
    email = email.lower()
    warnings: list[str] = []
    refreshed_at: str | None = None

    if refresh:
        client = lambda_client or boto3.client("lambda")
        resp = client.invoke(
            FunctionName="user360-refresh-user",
            Payload=json.dumps({"email": email}).encode(),
        )
        payload = json.loads(resp["Payload"].read() or b"{}")
        for src, info in (payload.get("sources") or {}).items():
            if isinstance(info, dict) and not info.get("ok", True):
                warnings.append(
                    f"{src} refresh failed: {info.get('error', 'unknown')}"
                )
        refreshed_at = datetime.now(timezone.utc).isoformat()

    s3 = boto3.client("s3")
    con = get_con(bucket)
    snap = s3_layout.latest_snapshot_date(s3, bucket)

    user_rows = _read_table_for_email(con, s3, bucket, "users", email, snap)
    tickets = _read_table_for_email(con, s3, bucket, "tickets", email, snap)
    issues = _read_table_for_email(con, s3, bucket, "issues", email, snap)
    devices = _read_table_for_email(con, s3, bucket, "devices", email, snap)

    return {
        "users": user_rows[0] if user_rows else None,
        "tickets": tickets,
        "issues": issues,
        "devices": devices,
        "snapshot_date": snap,
        "refreshed_at": refreshed_at,
        "warnings": warnings,
    }
