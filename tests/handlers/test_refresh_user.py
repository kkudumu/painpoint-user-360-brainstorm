import json

import boto3
import pytest
from moto import mock_aws


class FakeOktaOne:
    source_name, table_name = "okta", "users"
    def fetch_one(self, email):
        yield {"id": "u1", "status": "ACTIVE", "profile": {"email": email}, "_groups": ["it-team"]}
    def transform(self, raw):
        from user360.sources.okta import OktaSource
        return OktaSource({"domain": "x", "token": "t"}).transform(raw)


class FakeFsOne:
    source_name, table_name = "freshservice", "tickets"
    def fetch_one(self, email):
        yield {"id": 1, "status": 2, "priority": 1, "tags": [], "requester": {"primary_email": email}}
    def transform(self, raw):
        from user360.sources.freshservice import FreshserviceSource
        return FreshserviceSource({"domain": "x", "api_key": "k"}).transform(raw)


class FakeJiraEmpty:
    source_name, table_name = "jira", "issues"
    def fetch_one(self, email): return iter([])
    def transform(self, raw): return {}


class BrokenKandjiOne:
    source_name, table_name = "kandji", "devices"
    def fetch_one(self, email): raise RuntimeError("kandji 500")
    def transform(self, raw): return {}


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


def test_refresh_writes_live_overlays_and_returns_merged(aws, env, bucket, monkeypatch):
    from user360.handlers import refresh_user
    monkeypatch.setattr(refresh_user, "_build_sources", lambda: [FakeOktaOne(), FakeFsOne(), FakeJiraEmpty(), BrokenKandjiOne()])

    out = refresh_user.handler({"email": "Alice@Example.COM"}, None)

    assert out["sources"]["okta"]["ok"] is True
    assert out["sources"]["freshservice"]["ok"] is True
    assert out["sources"]["kandji"]["ok"] is False
    assert "kandji 500" in out["sources"]["kandji"]["error"]
    assert out["record"]["users"]["email"] == "alice@example.com"
    assert len(out["record"]["tickets"]) == 1

    s3 = boto3.client("s3", region_name="us-east-1")
    keys = [o["Key"] for o in s3.list_objects_v2(Bucket=bucket).get("Contents", [])]
    assert "live/users/alice@example.com.parquet" in keys
    assert "live/tickets/alice@example.com.parquet" in keys
    # Failed source = no overlay file written.
    assert "live/devices/alice@example.com.parquet" not in keys


def test_refresh_rejects_missing_email(aws, env):
    from user360.handlers import refresh_user
    with pytest.raises(ValueError):
        refresh_user.handler({}, None)
