import json

import boto3
import pytest
from click.testing import CliRunner
from moto import mock_aws

from user360.storage import s3_layout, schemas
from user360.storage.parquet_writer import write_parquet


@pytest.fixture
def populated(bucket, monkeypatch):
    monkeypatch.setenv("USER360_BUCKET", bucket)
    with mock_aws():
        s3 = boto3.client("s3", region_name="us-east-1")
        s3.create_bucket(Bucket=bucket)
        users = [{
            "okta_user_id": "u1", "email": "alice@example.com",
            "first_name": "Alice", "last_name": "A", "status": "ACTIVE",
            "manager_email": None, "department": "IT", "title": "Eng",
            "location": "NYC", "hire_date": None, "okta_groups": [],
            "freshservice_requester_id": None, "jira_account_id": None,
            "kandji_user_id": None, "synced_at": None,
        }]
        write_parquet(s3, bucket, s3_layout.snapshot_key("2026-04-25", "users"), users, schemas.USERS_SCHEMA)
        for t, sch in (("tickets", schemas.TICKETS_SCHEMA), ("issues", schemas.ISSUES_SCHEMA), ("devices", schemas.DEVICES_SCHEMA)):
            write_parquet(s3, bucket, s3_layout.snapshot_key("2026-04-25", t), [], sch)
        yield s3


def test_lookup_no_refresh_prints_profile(populated):
    from user360.cli.main import cli
    result = CliRunner().invoke(cli, ["lookup", "alice@example.com", "--no-refresh"])
    assert result.exit_code == 0
    assert "alice@example.com" in result.output
    assert "Alice" in result.output
    assert "Identity" in result.output or "Profile" in result.output


def test_lookup_json_emits_parseable(populated):
    from user360.cli.main import cli
    result = CliRunner().invoke(cli, ["lookup", "alice@example.com", "--no-refresh", "--json"])
    assert result.exit_code == 0
    out = json.loads(result.output)
    assert out["users"]["email"] == "alice@example.com"


def test_lookup_unknown_user_prints_message(populated):
    from user360.cli.main import cli
    result = CliRunner().invoke(cli, ["lookup", "ghost@example.com", "--no-refresh"])
    assert result.exit_code == 0
    assert "not found" in result.output.lower()


def test_lookup_default_invokes_refresh(populated, mocker):
    from user360.cli import lookup as lookup_mod
    spy = mocker.patch.object(lookup_mod, "_lookup_user")
    spy.return_value = {"users": None, "tickets": [], "issues": [], "devices": [], "snapshot_date": "2026-04-25", "refreshed_at": "now", "warnings": []}
    from user360.cli.main import cli
    CliRunner().invoke(cli, ["lookup", "x@example.com"])
    assert spy.call_args.kwargs["refresh"] is True
