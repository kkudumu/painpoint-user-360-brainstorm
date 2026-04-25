import json
from datetime import datetime, timedelta, timezone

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
            "first_name": "A", "last_name": "B", "status": "ACTIVE",
            "manager_email": None, "department": "IT", "title": None,
            "location": None, "hire_date": None, "okta_groups": [],
            "freshservice_requester_id": None, "jira_account_id": None,
            "kandji_user_id": None, "synced_at": None,
        }]
        write_parquet(s3, bucket, s3_layout.snapshot_key("2026-04-25", "users"), users, schemas.USERS_SCHEMA)

        now = datetime.now(timezone.utc)
        recent = now - timedelta(days=10)
        tickets = [{
            "ticket_id": "t1", "requester_email": "alice@example.com", "subject": "x",
            "status": "Open", "priority": "Low", "category": None, "group_name": None,
            "agent_email": None, "created_at": recent, "resolved_at": None,
            "sla_breached": False, "tags": [],
        }]
        write_parquet(s3, bucket, s3_layout.snapshot_key("2026-04-25", "tickets"), tickets, schemas.TICKETS_SCHEMA)
        write_parquet(s3, bucket, s3_layout.snapshot_key("2026-04-25", "issues"), [], schemas.ISSUES_SCHEMA)

        devices = [{
            "device_id": "d1", "serial_number": "S1", "user_email": "alice@example.com",
            "model": "MBP", "os_version": "14", "blueprint": "Eng", "asset_tag": None,
            "compliance_status": "compliant", "last_check_in": None,
            "enrollment_date": now - timedelta(days=60),
        }]
        write_parquet(s3, bucket, s3_layout.snapshot_key("2026-04-25", "devices"), devices, schemas.DEVICES_SCHEMA)
        yield


def test_trends_ticket_volume(populated):
    from user360.cli.main import cli
    result = CliRunner().invoke(cli, ["trends", "ticket-volume", "--period", "90"])
    assert result.exit_code == 0
    assert "IT" in result.output
    assert "department" in result.output


def test_trends_device_age_json(populated):
    from user360.cli.main import cli
    result = CliRunner().invoke(cli, ["trends", "device-age", "--json"])
    assert result.exit_code == 0
    rows = json.loads(result.output)
    assert any(r["bucket"] == "0-6mo" for r in rows)


def test_trends_correlate(populated):
    from user360.cli.main import cli
    result = CliRunner().invoke(cli, ["trends", "correlate", "--period", "90"])
    assert result.exit_code == 0
    assert "alice@example.com" in result.output
    assert "IT" in result.output


def test_trends_no_data_message(monkeypatch, bucket):
    monkeypatch.setenv("USER360_BUCKET", bucket)
    with mock_aws():
        boto3.client("s3", region_name="us-east-1").create_bucket(Bucket=bucket)
        from user360.cli.main import cli
        result = CliRunner().invoke(cli, ["trends", "device-age"])
        assert result.exit_code == 0
        assert "no devices" in result.output.lower()
