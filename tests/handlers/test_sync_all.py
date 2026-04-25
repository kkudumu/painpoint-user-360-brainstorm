import json

import boto3
import pytest
from moto import mock_aws

from user360.storage import s3_layout, schemas
from user360.storage.parquet_writer import write_parquet


@pytest.fixture
def aws(bucket):
    with mock_aws():
        s3 = boto3.client("s3", region_name="us-east-1")
        s3.create_bucket(Bucket=bucket)
        sm = boto3.client("secretsmanager", region_name="us-east-1")
        for n in ("user360/okta", "user360/freshservice", "user360/jira", "user360/kandji"):
            sm.create_secret(Name=n, SecretString=json.dumps({}))
        yield s3


@pytest.fixture
def env(monkeypatch, bucket):
    monkeypatch.setenv("USER360_BUCKET", bucket)
    monkeypatch.setenv("USER360_TODAY", "2026-04-25")  # deterministic for tests


class FakeOkta:
    source_name, table_name = "okta", "users"
    def fetch_all(self):
        yield {"id": "u1", "status": "ACTIVE", "profile": {"email": "alice@example.com", "managerId": "u2"}, "_groups": []}
        yield {"id": "u2", "status": "ACTIVE", "profile": {"email": "mgr@example.com"}, "_groups": []}
    def transform(self, raw):
        from user360.sources.okta import OktaSource
        return OktaSource({"domain": "x", "token": "t"}).transform(raw)


class FakeFs:
    source_name, table_name = "freshservice", "tickets"
    def fetch_all(self):
        yield {"id": 1, "status": 2, "priority": 1, "tags": [], "requester": {"primary_email": "alice@example.com"}}
    def transform(self, raw):
        from user360.sources.freshservice import FreshserviceSource
        return FreshserviceSource({"domain": "x", "api_key": "k"}).transform(raw)


class FakeJira:
    source_name, table_name = "jira", "issues"
    def fetch_all(self):
        return iter([])
    def transform(self, raw):
        return {}


class BrokenKandji:
    source_name, table_name = "kandji", "devices"
    def fetch_all(self):
        raise RuntimeError("kandji is down")
    def transform(self, raw):
        return {}


def test_handler_writes_snapshot_and_status(aws, env, bucket, monkeypatch):
    from user360.handlers import sync_all

    monkeypatch.setattr(sync_all, "_build_sources", lambda: [FakeOkta(), FakeFs(), FakeJira(), BrokenKandji()])
    out = sync_all.handler({}, None)

    assert out["ok"] is True  # succeeds even though one source failed
    s3 = boto3.client("s3", region_name="us-east-1")
    keys = [o["Key"] for o in s3.list_objects_v2(Bucket=bucket).get("Contents", [])]
    # Final canonical files exist
    assert s3_layout.snapshot_key("2026-04-25", "users") in keys
    assert s3_layout.snapshot_key("2026-04-25", "tickets") in keys
    assert s3_layout.snapshot_key("2026-04-25", "issues") in keys
    # Kandji failed → devices snapshot not written
    assert s3_layout.snapshot_key("2026-04-25", "devices") not in keys
    # No staging files left behind
    assert not any(".staging" in k for k in keys)

    status = json.loads(s3.get_object(Bucket=bucket, Key=s3_layout.status_key("2026-04-25"))["Body"].read())
    assert status["sources"]["okta"]["ok"] is True
    assert status["sources"]["okta"]["row_count"] == 2
    assert status["sources"]["kandji"]["ok"] is False
    assert "kandji is down" in status["sources"]["kandji"]["error"]


def test_handler_resolves_manager_email(aws, env, bucket, monkeypatch):
    from user360.handlers import sync_all
    monkeypatch.setattr(sync_all, "_build_sources", lambda: [FakeOkta(), FakeFs(), FakeJira(), BrokenKandji()])
    sync_all.handler({}, None)

    s3 = boto3.client("s3", region_name="us-east-1")
    body = s3.get_object(Bucket=bucket, Key=s3_layout.snapshot_key("2026-04-25", "users"))["Body"].read()
    import io, pyarrow.parquet as pq  # noqa: E401
    table = pq.read_table(io.BytesIO(body))
    rows = table.to_pylist()
    alice = next(r for r in rows if r["email"] == "alice@example.com")
    # u2's email is mgr@example.com — sync_all should resolve managerId u2 to that email.
    assert alice["manager_email"] == "mgr@example.com"


def test_handler_deletes_live_overlays(aws, env, bucket, monkeypatch):
    s3 = boto3.client("s3", region_name="us-east-1")
    write_parquet(s3, bucket, s3_layout.live_key("tickets", "old@example.com"), [], schemas.TICKETS_SCHEMA)

    from user360.handlers import sync_all
    monkeypatch.setattr(sync_all, "_build_sources", lambda: [FakeOkta(), FakeFs(), FakeJira(), BrokenKandji()])
    sync_all.handler({}, None)

    keys = [o["Key"] for o in s3.list_objects_v2(Bucket=bucket).get("Contents", [])]
    assert not any(k.startswith("live/") for k in keys)
