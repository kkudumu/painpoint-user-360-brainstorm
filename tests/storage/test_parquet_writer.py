import boto3
import pyarrow.parquet as pq
import pytest
from moto import mock_aws

from user360.storage import schemas
from user360.storage.parquet_writer import write_parquet


@pytest.fixture
def s3(bucket):
    with mock_aws():
        s3 = boto3.client("s3", region_name="us-east-1")
        s3.create_bucket(Bucket=bucket)
        yield s3


def test_write_parquet_writes_rows_and_returns_count(s3, bucket, tmp_path):
    rows = [
        {
            "okta_user_id": "u1", "email": "a@x.com", "first_name": "A", "last_name": "B",
            "status": "ACTIVE", "manager_email": None, "department": None, "title": None,
            "location": None, "hire_date": None, "okta_groups": ["it-team"],
            "freshservice_requester_id": None, "jira_account_id": None, "kandji_user_id": None,
            "synced_at": None,
        }
    ]
    n = write_parquet(s3, bucket, "snapshots/dt=2026-04-25/users.parquet", rows, schemas.USERS_SCHEMA)
    assert n == 1
    body = s3.get_object(Bucket=bucket, Key="snapshots/dt=2026-04-25/users.parquet")["Body"].read()
    p = tmp_path / "u.parquet"
    p.write_bytes(body)
    table = pq.read_table(p)
    assert table.num_rows == 1
    assert table.column("email").to_pylist() == ["a@x.com"]


def test_write_parquet_is_atomic_no_tmp_left(s3, bucket, tmp_path):
    n = write_parquet(s3, bucket, "snapshots/dt=2026-04-25/users.parquet", [], schemas.USERS_SCHEMA)
    assert n == 0
    keys = [o["Key"] for o in s3.list_objects_v2(Bucket=bucket).get("Contents", [])]
    assert "snapshots/dt=2026-04-25/users.parquet" in keys
    assert not any(k.endswith(".tmp") for k in keys)
    body = s3.get_object(Bucket=bucket, Key="snapshots/dt=2026-04-25/users.parquet")["Body"].read()
    p = tmp_path / "empty.parquet"
    p.write_bytes(body)
    assert pq.read_table(p).num_rows == 0


def test_write_parquet_rejects_unknown_columns(s3, bucket):
    with pytest.raises(ValueError):
        write_parquet(s3, bucket, "k.parquet", [{"not_a_column": "x"}], schemas.USERS_SCHEMA)


def test_write_parquet_cleans_tmp_when_copy_fails(s3, bucket, mocker):
    """If copy_object raises, the .tmp object must still be deleted."""
    real_copy = s3.copy_object
    mocker.patch.object(s3, "copy_object", side_effect=RuntimeError("simulated copy failure"))
    with pytest.raises(RuntimeError):
        write_parquet(s3, bucket, "snapshots/dt=2026-04-25/users.parquet", [], schemas.USERS_SCHEMA)
    keys = [o["Key"] for o in s3.list_objects_v2(Bucket=bucket).get("Contents", [])]
    assert not any(k.endswith(".tmp") for k in keys)
    # Restore so other tests can use the fixture
    mocker.patch.object(s3, "copy_object", side_effect=None, wraps=real_copy)
