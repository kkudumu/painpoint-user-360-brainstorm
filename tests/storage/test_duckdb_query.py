from datetime import datetime, timezone

import boto3
import pytest
from moto import mock_aws

from user360.storage import s3_layout, schemas
from user360.storage.duckdb_query import (
    get_con, latest_snapshot_date, lookup_user,
)
from user360.storage.parquet_writer import write_parquet


@pytest.fixture
def populated(bucket):
    with mock_aws():
        s3 = boto3.client("s3", region_name="us-east-1")
        s3.create_bucket(Bucket=bucket)
        users = [{
            "okta_user_id": "u1", "email": "alice@example.com",
            "first_name": "Alice", "last_name": "A", "status": "ACTIVE",
            "manager_email": None, "department": "IT", "title": "Eng",
            "location": "NYC", "hire_date": None, "okta_groups": ["it-team"],
            "freshservice_requester_id": None, "jira_account_id": None,
            "kandji_user_id": None,
            "synced_at": datetime(2026, 4, 25, 3, 0, tzinfo=timezone.utc),
        }, {
            "okta_user_id": "u2", "email": "bob@example.com",
            "first_name": "Bob", "last_name": "B", "status": "ACTIVE",
            "manager_email": None, "department": "IT", "title": "Eng",
            "location": "NYC", "hire_date": None, "okta_groups": [],
            "freshservice_requester_id": None, "jira_account_id": None,
            "kandji_user_id": None,
            "synced_at": datetime(2026, 4, 25, 3, 0, tzinfo=timezone.utc),
        }]
        write_parquet(s3, bucket, s3_layout.snapshot_key("2026-04-25", "users"), users, schemas.USERS_SCHEMA)
        # Empty siblings so merged-record code paths exist:
        for table, schema in (("tickets", schemas.TICKETS_SCHEMA), ("issues", schemas.ISSUES_SCHEMA), ("devices", schemas.DEVICES_SCHEMA)):
            write_parquet(s3, bucket, s3_layout.snapshot_key("2026-04-25", table), [], schema)
        yield s3


def test_latest_snapshot_date(populated, bucket):
    con = get_con(bucket)
    assert latest_snapshot_date(con, bucket) == "2026-04-25"


def test_lookup_user_from_snapshot(populated, bucket):
    out = lookup_user("alice@example.com", refresh=False, bucket=bucket)
    assert out["users"]["email"] == "alice@example.com"
    assert out["tickets"] == []
    assert out["issues"] == []
    assert out["devices"] == []
    assert out["snapshot_date"] == "2026-04-25"
    assert out["refreshed_at"] is None


def test_lookup_user_unknown_email_returns_none_user(populated, bucket):
    out = lookup_user("nobody@example.com", refresh=False, bucket=bucket)
    assert out["users"] is None


def test_lookup_user_with_live_overlay(populated, bucket):
    # Write a live overlay with one ticket for alice
    s3 = boto3.client("s3", region_name="us-east-1")
    ticket = {
        "ticket_id": "T1", "requester_email": "alice@example.com",
        "subject": "from live", "status": "Open", "priority": "High",
        "category": None, "group_name": None, "agent_email": None,
        "created_at": datetime(2026, 4, 25, 12, 0, tzinfo=timezone.utc),
        "resolved_at": None, "sla_breached": False, "tags": [],
    }
    write_parquet(s3, bucket, s3_layout.live_key("tickets", "alice@example.com"), [ticket], schemas.TICKETS_SCHEMA)
    out = lookup_user("alice@example.com", refresh=False, bucket=bucket)
    assert len(out["tickets"]) == 1
    assert out["tickets"][0]["subject"] == "from live"


def test_lookup_user_with_refresh_calls_lambda(populated, bucket, mocker):
    fake_lambda = mocker.MagicMock()
    fake_lambda.invoke.return_value = {
        "Payload": mocker.MagicMock(read=lambda: b'{"sources": {}, "ok": true}'),
        "StatusCode": 200,
    }
    out = lookup_user("alice@example.com", refresh=True, bucket=bucket, lambda_client=fake_lambda)
    fake_lambda.invoke.assert_called_once()
    assert out["refreshed_at"] is not None


@mock_aws
def test_issues_matched_by_reporter_email(bucket):
    """An issue where assignee_email is None but reporter_email matches must be returned."""
    s3 = boto3.client("s3", region_name="us-east-1")
    s3.create_bucket(Bucket=bucket)

    users = [{
        "okta_user_id": "u1", "email": "alice@example.com",
        "first_name": "Alice", "last_name": "A", "status": "ACTIVE",
        "manager_email": None, "department": "IT", "title": "Eng",
        "location": "NYC", "hire_date": None, "okta_groups": [],
        "freshservice_requester_id": None, "jira_account_id": None,
        "kandji_user_id": None,
        "synced_at": datetime(2026, 4, 25, 3, 0, tzinfo=timezone.utc),
    }]
    write_parquet(s3, bucket, s3_layout.snapshot_key("2026-04-25", "users"), users, schemas.USERS_SCHEMA)
    write_parquet(s3, bucket, s3_layout.snapshot_key("2026-04-25", "tickets"), [], schemas.TICKETS_SCHEMA)
    write_parquet(s3, bucket, s3_layout.snapshot_key("2026-04-25", "devices"), [], schemas.DEVICES_SCHEMA)

    issue = {
        "issue_key": "X-1", "project_key": "X", "project_name": "X",
        "assignee_email": None, "reporter_email": "alice@example.com",
        "status": "Open", "issue_type": "Bug", "priority": "Low",
        "created_at": datetime(2026, 4, 25, 9, 0, tzinfo=timezone.utc),
        "updated_at": datetime(2026, 4, 25, 9, 0, tzinfo=timezone.utc),
        "resolved_at": None, "labels": [],
    }
    write_parquet(s3, bucket, s3_layout.snapshot_key("2026-04-25", "issues"), [issue], schemas.ISSUES_SCHEMA)

    out = lookup_user("alice@example.com", refresh=False, bucket=bucket)
    assert len(out["issues"]) == 1
    assert out["issues"][0]["issue_key"] == "X-1"


@mock_aws
def test_manager_email_falls_back_to_snapshot(bucket):
    """Live overlay with manager_email=None should inherit the snapshot's value."""
    s3 = boto3.client("s3", region_name="us-east-1")
    s3.create_bucket(Bucket=bucket)

    # Seed a snapshot user with a known manager_email.
    snap_user = {
        "okta_user_id": "u1", "email": "alice@example.com",
        "first_name": "Alice", "last_name": "A", "status": "ACTIVE",
        "manager_email": "boss@example.com", "department": "IT", "title": "Eng",
        "location": "NYC", "hire_date": None, "okta_groups": [],
        "freshservice_requester_id": None, "jira_account_id": None,
        "kandji_user_id": None,
        "synced_at": datetime(2026, 4, 25, 3, 0, tzinfo=timezone.utc),
    }
    write_parquet(s3, bucket, s3_layout.snapshot_key("2026-04-25", "users"), [snap_user], schemas.USERS_SCHEMA)
    for table, schema in (("tickets", schemas.TICKETS_SCHEMA), ("issues", schemas.ISSUES_SCHEMA), ("devices", schemas.DEVICES_SCHEMA)):
        write_parquet(s3, bucket, s3_layout.snapshot_key("2026-04-25", table), [], schema)

    # Write a live overlay for the same user but with manager_email=None
    # (as refresh_user produces — it can't resolve the manager without a 2nd Okta call).
    live_user = {**snap_user, "manager_email": None}
    write_parquet(s3, bucket, s3_layout.live_key("users", "alice@example.com"), [live_user], schemas.USERS_SCHEMA)

    out = lookup_user("alice@example.com", refresh=False, bucket=bucket)
    assert out["users"]["manager_email"] == "boss@example.com"
