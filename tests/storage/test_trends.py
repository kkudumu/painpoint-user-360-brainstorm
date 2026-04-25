from datetime import datetime, timedelta, timezone

import boto3
import pytest
from moto import mock_aws

from user360.storage import s3_layout, schemas
from user360.storage.parquet_writer import write_parquet
from user360.storage.trends import (
    device_age_histogram,
    ticket_volume_by_department,
    tickets_per_user_vs_device_age,
)


@pytest.fixture
def populated(bucket):
    with mock_aws():
        s3 = boto3.client("s3", region_name="us-east-1")
        s3.create_bucket(Bucket=bucket)

        users = [
            {
                "okta_user_id": "u1", "email": "alice@example.com",
                "first_name": "Alice", "last_name": "A", "status": "ACTIVE",
                "manager_email": None, "department": "IT", "title": "Eng",
                "location": "NYC", "hire_date": None, "okta_groups": [],
                "freshservice_requester_id": None, "jira_account_id": None,
                "kandji_user_id": None, "synced_at": None,
            },
            {
                "okta_user_id": "u2", "email": "bob@example.com",
                "first_name": "Bob", "last_name": "B", "status": "ACTIVE",
                "manager_email": None, "department": "Sales", "title": "AE",
                "location": "NYC", "hire_date": None, "okta_groups": [],
                "freshservice_requester_id": None, "jira_account_id": None,
                "kandji_user_id": None, "synced_at": None,
            },
        ]
        write_parquet(s3, bucket, s3_layout.snapshot_key("2026-04-25", "users"), users, schemas.USERS_SCHEMA)

        now = datetime.now(timezone.utc)
        recent = now - timedelta(days=10)
        old = now - timedelta(days=400)
        tickets = [
            {
                "ticket_id": "t1", "requester_email": "alice@example.com", "subject": "x",
                "status": "Open", "priority": "Low", "category": None, "group_name": None,
                "agent_email": None, "created_at": recent, "resolved_at": None,
                "sla_breached": False, "tags": [],
            },
            {
                "ticket_id": "t2", "requester_email": "alice@example.com", "subject": "y",
                "status": "Open", "priority": "Low", "category": None, "group_name": None,
                "agent_email": None, "created_at": recent, "resolved_at": None,
                "sla_breached": False, "tags": [],
            },
            {
                "ticket_id": "t3", "requester_email": "bob@example.com", "subject": "z",
                "status": "Open", "priority": "Low", "category": None, "group_name": None,
                "agent_email": None, "created_at": recent, "resolved_at": None,
                "sla_breached": False, "tags": [],
            },
            # Outside the 90d window — must be excluded
            {
                "ticket_id": "t4", "requester_email": "alice@example.com", "subject": "old",
                "status": "Closed", "priority": "Low", "category": None, "group_name": None,
                "agent_email": None, "created_at": old, "resolved_at": None,
                "sla_breached": False, "tags": [],
            },
        ]
        write_parquet(s3, bucket, s3_layout.snapshot_key("2026-04-25", "tickets"), tickets, schemas.TICKETS_SCHEMA)

        write_parquet(s3, bucket, s3_layout.snapshot_key("2026-04-25", "issues"), [], schemas.ISSUES_SCHEMA)

        devices = [
            {
                "device_id": "d1", "serial_number": "SA", "user_email": "alice@example.com",
                "model": "MBP", "os_version": "14", "blueprint": "Eng", "asset_tag": None,
                "compliance_status": "compliant", "last_check_in": None,
                "enrollment_date": now - timedelta(days=60),  # ~2 months
            },
            {
                "device_id": "d2", "serial_number": "SB", "user_email": "bob@example.com",
                "model": "MBA", "os_version": "14", "blueprint": "Sales", "asset_tag": None,
                "compliance_status": "compliant", "last_check_in": None,
                "enrollment_date": now - timedelta(days=400),  # ~13 months
            },
        ]
        write_parquet(s3, bucket, s3_layout.snapshot_key("2026-04-25", "devices"), devices, schemas.DEVICES_SCHEMA)
        yield s3


def test_ticket_volume_by_department_groups_and_excludes_old(populated, bucket):
    rows = ticket_volume_by_department(bucket, period_days=90)
    by_dept = {r["department"]: sum(x["count"] for x in rows if x["department"] == r["department"]) for r in rows}
    # alice (IT) has 2 recent tickets, bob (Sales) has 1, the 400d-old ticket is excluded.
    assert by_dept.get("IT") == 2
    assert by_dept.get("Sales") == 1


def test_ticket_volume_no_snapshots_returns_empty(bucket):
    with mock_aws():
        boto3.client("s3", region_name="us-east-1").create_bucket(Bucket=bucket)
        assert ticket_volume_by_department(bucket) == []


def test_device_age_histogram_buckets(populated, bucket):
    rows = device_age_histogram(bucket, bucket_months=6)
    # alice's device is ~2 months → bucket 0-6mo
    # bob's device is ~13 months → bucket 12-18mo
    counts_by_bucket = {r["bucket"]: r["count"] for r in rows}
    assert counts_by_bucket.get("0-6mo") == 1
    assert counts_by_bucket.get("12-18mo") == 1


def test_tickets_per_user_vs_device_age_pairs(populated, bucket):
    rows = tickets_per_user_vs_device_age(bucket, period_days=90)
    by_email = {r["email"]: r for r in rows}
    assert by_email["alice@example.com"]["tickets"] == 2
    assert by_email["alice@example.com"]["department"] == "IT"
    assert by_email["alice@example.com"]["device_age_months"] is not None
    assert by_email["alice@example.com"]["device_age_months"] < 6  # ~2 months
    assert by_email["bob@example.com"]["tickets"] == 1
    assert by_email["bob@example.com"]["device_age_months"] >= 12
