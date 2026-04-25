import json
from pathlib import Path

import httpx
import pytest
import respx

from user360.sources.okta import OktaSource

FIX = Path(__file__).parent.parent / "fixtures" / "okta"


@pytest.fixture
def okta():
    return OktaSource({"domain": "example.okta.com", "token": "t"})


def test_class_attrs(okta):
    assert okta.source_name == "okta"
    assert okta.table_name == "users"


def test_transform_lowercases_email_and_maps_fields(okta):
    raw = json.loads((FIX / "user.json").read_text())
    raw["_groups"] = ["it-team", "everyone"]
    row = okta.transform(raw)
    assert row["email"] == "alice@example.com"
    assert row["okta_user_id"] == "00u1abc"
    assert row["first_name"] == "Alice"
    assert row["last_name"] == "Adams"
    assert row["status"] == "ACTIVE"
    assert row["department"] == "IT"
    assert row["title"] == "Engineer"
    assert row["location"] == "NYC"
    assert row["okta_groups"] == ["it-team", "everyone"]
    # manager_email is resolved by the handler, not the source.
    assert row["manager_email"] is None
    # synced_at is stamped at row write — handler responsibility.
    assert row["synced_at"] is None


def test_transform_handles_missing_optional_fields(okta):
    row = okta.transform({"id": "x", "status": "ACTIVE", "profile": {"email": "x@y.com"}, "_groups": []})
    assert row["email"] == "x@y.com"
    assert row["department"] is None
    assert row["hire_date"] is None
    assert row["okta_groups"] == []


@respx.mock
def test_fetch_all_paginates_via_link_header(okta):
    page1 = json.loads((FIX / "users_page1.json").read_text())
    page2 = json.loads((FIX / "users_page2.json").read_text())
    # Register the more specific route (with params) first so it takes priority
    # over the no-params route in respx's first-match routing.
    respx.get("https://example.okta.com/api/v1/users", params={"after": "cursor1"}).mock(
        return_value=httpx.Response(200, json=page2)
    )
    respx.get("https://example.okta.com/api/v1/users").mock(
        return_value=httpx.Response(
            200, json=page1,
            headers={"Link": '<https://example.okta.com/api/v1/users?after=cursor1>; rel="next"'},
        )
    )
    # groups call for each user
    respx.get("https://example.okta.com/api/v1/users/00u1abc/groups").mock(
        return_value=httpx.Response(200, json=json.loads((FIX / "groups.json").read_text()))
    )
    respx.get("https://example.okta.com/api/v1/users/00uMGR/groups").mock(
        return_value=httpx.Response(200, json=[])
    )

    rows = list(okta.fetch_all())
    assert len(rows) == 2
    assert rows[0]["_groups"] == ["it-team", "everyone"]
    assert rows[1]["_groups"] == []


@respx.mock
def test_fetch_one_by_email(okta):
    respx.get("https://example.okta.com/api/v1/users/alice@example.com").mock(
        return_value=httpx.Response(200, json=json.loads((FIX / "user.json").read_text()))
    )
    respx.get("https://example.okta.com/api/v1/users/00u1abc/groups").mock(
        return_value=httpx.Response(200, json=json.loads((FIX / "groups.json").read_text()))
    )
    rows = list(okta.fetch_one("alice@example.com"))
    assert len(rows) == 1
    assert rows[0]["profile"]["email"] == "Alice@Example.COM"
    assert rows[0]["_groups"] == ["it-team", "everyone"]


@respx.mock
def test_get_retries_on_429(okta, mocker):
    """429 responses must raise HTTPStatusError so tenacity retries them.

    We patch tenacity's sleep so the test doesn't actually wait.
    """
    mocker.patch("tenacity.nap.time.sleep")  # suppress real waits
    route = respx.get("https://example.okta.com/api/v1/users/00u1abc/groups").mock(
        side_effect=[
            httpx.Response(429, headers={"Retry-After": "1"}),
            httpx.Response(200, json=[{"profile": {"name": "it-team"}}]),
        ]
    )
    # _get has stop_after_attempt(5) — two attempts succeeds here.
    groups = okta._fetch_groups("00u1abc")
    assert groups == ["it-team"]
    assert route.call_count == 2


@respx.mock
def test_fetch_groups_paginates(okta):
    """_fetch_groups must follow Link-header pagination, not truncate at one page."""
    page1_groups = [{"profile": {"name": f"group-{i}"}} for i in range(5)]
    page2_groups = [{"profile": {"name": "group-last"}}]

    # Register the more-specific (with-params) route FIRST so respx first-match
    # routing doesn't let the no-params route swallow the page-2 request.
    respx.get(
        "https://example.okta.com/api/v1/users/u99/groups",
        params={"after": "c2"},
    ).mock(return_value=httpx.Response(200, json=page2_groups))
    respx.get("https://example.okta.com/api/v1/users/u99/groups").mock(
        return_value=httpx.Response(
            200,
            json=page1_groups,
            headers={"Link": '<https://example.okta.com/api/v1/users/u99/groups?after=c2>; rel="next"'},
        )
    )

    groups = okta._fetch_groups("u99")
    assert len(groups) == 6
    assert "group-last" in groups
