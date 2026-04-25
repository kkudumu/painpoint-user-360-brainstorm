import boto3
import pytest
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
            "location": "NYC", "hire_date": None, "okta_groups": ["it-team"],
            "freshservice_requester_id": None, "jira_account_id": None,
            "kandji_user_id": None, "synced_at": None,
        }]
        write_parquet(s3, bucket, s3_layout.snapshot_key("2026-04-25", "users"), users, schemas.USERS_SCHEMA)
        for t, sch in (("tickets", schemas.TICKETS_SCHEMA), ("issues", schemas.ISSUES_SCHEMA), ("devices", schemas.DEVICES_SCHEMA)):
            write_parquet(s3, bucket, s3_layout.snapshot_key("2026-04-25", t), [], sch)
        yield


def test_app_imports():
    import user360.dashboard.app  # noqa: F401


def test_lookup_page_renders(populated):
    from streamlit.testing.v1 import AppTest
    at = AppTest.from_file("src/user360/dashboard/pages/1_Lookup.py", default_timeout=10)
    at.run()
    assert not at.exception
    # The empty state should render before any input.
    assert any("Search" in (md.value or "") for md in at.markdown) or len(at.text_input) >= 1


def test_status_page_renders(populated):
    import json
    import boto3
    s3 = boto3.client("s3", region_name="us-east-1")
    bucket = __import__("os").environ["USER360_BUCKET"]
    s3.put_object(
        Bucket=bucket,
        Key="snapshots/dt=2026-04-25/_status.json",
        Body=json.dumps({"date": "2026-04-25", "completed_at": "2026-04-25T03:14:00+00:00",
                         "sources": {"okta": {"ok": True, "row_count": 200, "error": None}}}).encode(),
    )
    from streamlit.testing.v1 import AppTest
    at = AppTest.from_file("src/user360/dashboard/pages/3_Status.py", default_timeout=10)
    at.run()
    assert not at.exception


def test_trends_page_renders(populated):
    # Add a device to the populated fixture's snapshot so the device-age tab has data
    import boto3
    from datetime import datetime, timedelta, timezone
    from user360.storage import s3_layout, schemas
    from user360.storage.parquet_writer import write_parquet
    s3 = boto3.client("s3", region_name="us-east-1")
    bucket = __import__("os").environ["USER360_BUCKET"]
    now = datetime.now(timezone.utc)
    devices = [{
        "device_id": "d1", "serial_number": "S1", "user_email": "alice@example.com",
        "model": "MBP", "os_version": "14", "blueprint": "Eng", "asset_tag": None,
        "compliance_status": "compliant", "last_check_in": None,
        "enrollment_date": now - timedelta(days=30),
    }]
    write_parquet(s3, bucket, s3_layout.snapshot_key("2026-04-25", "devices"), devices, schemas.DEVICES_SCHEMA)

    from streamlit.testing.v1 import AppTest
    at = AppTest.from_file("src/user360/dashboard/pages/2_Trends.py", default_timeout=15)
    at.run()
    assert not at.exception
