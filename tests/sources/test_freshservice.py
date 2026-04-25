import json
from datetime import datetime, timezone
from pathlib import Path

import httpx
import pytest
import respx

from user360.sources.freshservice import FreshserviceSource

FIX = Path(__file__).parent.parent / "fixtures" / "fs"


@pytest.fixture
def fs():
    return FreshserviceSource({"domain": "acme.freshservice.com", "api_key": "k"})


def test_class_attrs(fs):
    assert fs.source_name == "freshservice"
    assert fs.table_name == "tickets"


def test_transform_maps_fields_and_lowercases(fs):
    raw = json.loads((FIX / "ticket.json").read_text())
    row = fs.transform(raw)
    assert row["ticket_id"] == "4321"
    assert row["requester_email"] == "alice@example.com"
    assert row["subject"] == "Laptop is slow"
    assert row["status"] == "Open"  # FS code 2 maps to Open
    assert row["priority"] == "Low"   # FS code 1 maps to Low
    assert row["sla_breached"] is False
    assert row["created_at"] == datetime(2026, 1, 10, 10, 0, tzinfo=timezone.utc)
    assert row["resolved_at"] == datetime(2026, 1, 12, 15, 0, tzinfo=timezone.utc)
    assert row["tags"] == ["mac", "performance"]


def test_transform_handles_missing_requester(fs):
    row = fs.transform({"id": 1, "status": 2, "priority": 1, "tags": []})
    assert row["ticket_id"] == "1"
    assert row["requester_email"] is None


@respx.mock
def test_fetch_all_paginates(fs):
    respx.get("https://acme.freshservice.com/api/v2/tickets").mock(
        side_effect=[
            httpx.Response(200, json=json.loads((FIX / "tickets_page1.json").read_text())),
            httpx.Response(200, json={"tickets": []}),
        ]
    )
    rows = list(fs.fetch_all())
    assert len(rows) == 1
    assert rows[0]["id"] == 4321


@respx.mock
def test_fetch_one_filters_by_requester_email(fs):
    respx.get("https://acme.freshservice.com/api/v2/tickets/filter").mock(
        return_value=httpx.Response(200, json={"tickets": [{"id": 4321, "requester": {"primary_email": "alice@example.com"}, "status": 2, "priority": 1, "tags": []}]})
    )
    rows = list(fs.fetch_one("alice@example.com"))
    assert len(rows) == 1
    assert rows[0]["requester"]["primary_email"] == "alice@example.com"


@respx.mock
def test_fetch_one_escapes_single_quote_in_email(fs):
    """An email with a single quote (e.g. o'malley@corp.com) must not break the
    Freshservice query string.  The outgoing query param must contain the escaped
    form so the request is well-formed."""
    captured: list[httpx.Request] = []

    def _capture(request: httpx.Request, route) -> httpx.Response:
        captured.append(request)
        return httpx.Response(200, json={"tickets": []})

    respx.get("https://acme.freshservice.com/api/v2/tickets/filter").mock(side_effect=_capture)
    list(fs.fetch_one("o'malley@corp.com"))

    assert len(captured) == 1
    query_param = captured[0].url.params["query"]
    # The single quote in the email address must be escaped — the raw ' char
    # must not appear unescaped inside the inner quoted string.
    assert "o\\'malley" in query_param, f"Expected escaped quote, got: {query_param!r}"


def test_transform_unknown_status_code_emits_string(fs):
    """Status code 6 (or any custom code) falls back to str(code), not None."""
    row = fs.transform({"id": 99, "status": 6, "priority": 1, "tags": []})
    assert row["status"] == "6"
