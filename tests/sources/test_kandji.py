import json
from datetime import datetime, timezone
from pathlib import Path

import httpx
import pytest
import respx

from user360.sources.kandji import KandjiSource

FIX = Path(__file__).parent.parent / "fixtures" / "kandji"


@pytest.fixture
def k():
    return KandjiSource({"subdomain": "acme", "token": "t"})


def test_class_attrs(k):
    assert k.source_name == "kandji"
    assert k.table_name == "devices"


def test_transform_maps_fields(k):
    raw = json.loads((FIX / "device.json").read_text())
    row = k.transform(raw)
    assert row["device_id"] == "d1"
    assert row["serial_number"] == "C02ABC"
    assert row["user_email"] == "alice@example.com"
    assert row["model"] == "MacBook Pro 14"
    assert row["os_version"] == "14.4.1"
    assert row["blueprint"] == "Engineering"
    assert row["asset_tag"] == "AT-001"
    assert row["compliance_status"] == "compliant"
    assert row["last_check_in"] == datetime(2026, 4, 20, 8, 30, tzinfo=timezone.utc)


def test_transform_handles_unassigned_device(k):
    row = k.transform({"device_id": "d2", "serial_number": "S2", "user": None, "model": "MBP", "os_version": "14", "blueprint_name": "B", "asset_tag": None, "last_check_in": None, "first_enrollment": None, "compliance_status": "unknown"})
    assert row["user_email"] is None
    assert row["last_check_in"] is None


@respx.mock
def test_fetch_all_paginates(k):
    respx.get("https://acme.api.kandji.io/api/v1/devices").mock(
        side_effect=[
            httpx.Response(200, json=json.loads((FIX / "devices_page1.json").read_text())),
            httpx.Response(200, json=[]),
        ]
    )
    rows = list(k.fetch_all())
    assert len(rows) == 1
    assert rows[0]["device_id"] == "d1"


@respx.mock
def test_fetch_one_filters_by_email(k):
    respx.get("https://acme.api.kandji.io/api/v1/devices", params={"user_email": "alice@example.com"}).mock(
        return_value=httpx.Response(200, json=json.loads((FIX / "devices_page1.json").read_text()))
    )
    rows = list(k.fetch_one("alice@example.com"))
    assert len(rows) == 1
