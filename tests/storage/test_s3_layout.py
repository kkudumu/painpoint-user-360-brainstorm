import boto3
from moto import mock_aws

from user360.storage import s3_layout


def test_bucket_name():
    assert s3_layout.bucket_name("123456789012") == "user360-123456789012"


def test_snapshot_key():
    assert s3_layout.snapshot_key("2026-04-25", "users") == "snapshots/dt=2026-04-25/users.parquet"


def test_snapshot_staging_key():
    assert s3_layout.snapshot_staging_key("2026-04-25", "users") == "snapshots/dt=2026-04-25.staging/users.parquet"


def test_status_key():
    assert s3_layout.status_key("2026-04-25") == "snapshots/dt=2026-04-25/_status.json"


def test_live_key_lowercases_email():
    assert s3_layout.live_key("tickets", "Person@Company.com") == "live/tickets/person@company.com.parquet"


def test_raw_key():
    assert s3_layout.raw_key("okta", "2026-04-25", "users-page-1") == "raw/okta/dt=2026-04-25/users-page-1.json.gz"


@mock_aws
def test_latest_snapshot_date_returns_none_when_empty(bucket):
    s3 = boto3.client("s3", region_name="us-east-1")
    s3.create_bucket(Bucket=bucket)
    assert s3_layout.latest_snapshot_date(s3, bucket) is None


@mock_aws
def test_latest_snapshot_date_returns_max(bucket):
    s3 = boto3.client("s3", region_name="us-east-1")
    s3.create_bucket(Bucket=bucket)
    for d in ("2026-04-23", "2026-04-25", "2026-04-24"):
        s3.put_object(Bucket=bucket, Key=f"snapshots/dt={d}/users.parquet", Body=b"x")
    assert s3_layout.latest_snapshot_date(s3, bucket) == "2026-04-25"


@mock_aws
def test_latest_snapshot_date_ignores_staging(bucket):
    s3 = boto3.client("s3", region_name="us-east-1")
    s3.create_bucket(Bucket=bucket)
    s3.put_object(Bucket=bucket, Key="snapshots/dt=2026-04-25.staging/users.parquet", Body=b"x")
    s3.put_object(Bucket=bucket, Key="snapshots/dt=2026-04-24/users.parquet", Body=b"x")
    assert s3_layout.latest_snapshot_date(s3, bucket) == "2026-04-24"


@mock_aws
def test_latest_snapshot_date_none_when_only_staging(bucket):
    s3 = boto3.client("s3", region_name="us-east-1")
    s3.create_bucket(Bucket=bucket)
    s3.put_object(Bucket=bucket, Key="snapshots/dt=2026-04-26.staging/users.parquet", Body=b"x")
    assert s3_layout.latest_snapshot_date(s3, bucket) is None


@mock_aws
def test_latest_snapshot_date_dedupes_multi_table_partition(bucket):
    s3 = boto3.client("s3", region_name="us-east-1")
    s3.create_bucket(Bucket=bucket)
    for table in ("users", "tickets", "issues", "devices"):
        s3.put_object(Bucket=bucket, Key=f"snapshots/dt=2026-04-25/{table}.parquet", Body=b"x")
    assert s3_layout.latest_snapshot_date(s3, bucket) == "2026-04-25"


@mock_aws
def test_latest_snapshot_date_malformed_partition_does_not_win(bucket):
    """A manually created dt=9999-99-99 or dt=2026-13-01 partition must not
    cause the function to return an invalid date that silently breaks callers.

    Malformed partitions are excluded via the YYYY-MM-DD format check so that
    lexicographic max() always operates on valid ISO-8601 dates only.
    """
    s3 = boto3.client("s3", region_name="us-east-1")
    s3.create_bucket(Bucket=bucket)
    s3.put_object(Bucket=bucket, Key="snapshots/dt=2026-04-25/users.parquet", Body=b"x")
    s3.put_object(Bucket=bucket, Key="snapshots/dt=2026-13-01/users.parquet", Body=b"x")  # invalid month
    s3.put_object(Bucket=bucket, Key="snapshots/dt=9999-99-99/users.parquet", Body=b"x")  # always largest
    # Should still return the latest *valid* date, not a garbage string.
    result = s3_layout.latest_snapshot_date(s3, bucket)
    assert result == "2026-04-25"
