import json
from datetime import datetime, timezone
from pathlib import Path

import httpx
import pytest
import respx

from user360.sources.jira import JiraSource

FIX = Path(__file__).parent.parent / "fixtures" / "jira"


@pytest.fixture
def jira():
    return JiraSource({"domain": "acme.atlassian.net", "email": "bot@example.com", "api_token": "t"})


def test_class_attrs(jira):
    assert jira.source_name == "jira"
    assert jira.table_name == "issues"


def test_transform_maps_fields(jira):
    raw = json.loads((FIX / "issue.json").read_text())
    row = jira.transform(raw)
    assert row["issue_key"] == "IT-42"
    assert row["project_key"] == "IT"
    assert row["project_name"] == "IT Operations"
    assert row["assignee_email"] == "alice@example.com"
    assert row["reporter_email"] == "bob@example.com"
    assert row["status"] == "In Progress"
    assert row["issue_type"] == "Task"
    assert row["priority"] == "Medium"
    assert row["created_at"] == datetime(2026, 2, 1, 9, 0, tzinfo=timezone.utc)
    assert row["resolved_at"] is None
    assert row["labels"] == ["mac", "tooling"]


def test_transform_handles_unassigned(jira):
    row = jira.transform({"key": "X-1", "fields": {"project": {"key": "X", "name": "X"}, "assignee": None, "reporter": None, "status": {"name": "Open"}, "issuetype": {"name": "Bug"}, "priority": {"name": "Low"}, "created": "2026-01-01T00:00:00.000+0000", "updated": "2026-01-01T00:00:00.000+0000", "resolutiondate": None, "labels": []}})
    assert row["assignee_email"] is None
    assert row["reporter_email"] is None


@respx.mock
def test_fetch_all_paginates_via_jql_search(jira):
    respx.get("https://acme.atlassian.net/rest/api/3/search").mock(
        side_effect=[
            httpx.Response(200, json=json.loads((FIX / "search_page.json").read_text())),
            httpx.Response(200, json={"issues": [], "total": 1, "startAt": 1, "maxResults": 100}),
        ]
    )
    rows = list(jira.fetch_all())
    assert len(rows) == 1
    assert rows[0]["key"] == "IT-42"


@respx.mock
def test_fetch_one_searches_by_assignee_or_reporter(jira):
    respx.get("https://acme.atlassian.net/rest/api/3/user/search").mock(
        return_value=httpx.Response(200, json=[{"accountId": "5b10a"}])
    )
    respx.get("https://acme.atlassian.net/rest/api/3/search").mock(
        return_value=httpx.Response(200, json=json.loads((FIX / "search_page.json").read_text()))
    )
    rows = list(jira.fetch_one("alice@example.com"))
    assert len(rows) == 1


@respx.mock
def test_fetch_one_no_account_yields_nothing(jira):
    respx.get("https://acme.atlassian.net/rest/api/3/user/search").mock(
        return_value=httpx.Response(200, json=[])
    )
    rows = list(jira.fetch_one("nobody@example.com"))
    assert rows == []
