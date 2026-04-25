"""Jira Cloud issue source."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Iterator

import httpx
from tenacity import retry, stop_after_attempt, wait_exponential_jitter

from user360.sources.base import Source


class JiraSource(Source):
    source_name = "jira"
    table_name = "issues"

    def __init__(self, secret: dict) -> None:
        super().__init__(secret)
        self._client = httpx.Client(
            base_url=f"https://{secret['domain']}",
            auth=(secret["email"], secret["api_token"]),
            headers={"Accept": "application/json"},
            timeout=30.0,
        )

    @retry(stop=stop_after_attempt(5), wait=wait_exponential_jitter(initial=1, max=30))
    def _get(self, path: str, **kwargs) -> httpx.Response:
        r = self._client.get(path, **kwargs)
        r.raise_for_status()
        return r

    def fetch_all(self) -> Iterator[dict]:
        yield from self._search("updated >= -365d ORDER BY updated DESC")

    def fetch_one(self, email: str) -> Iterator[dict]:
        r = self._get("/rest/api/3/user/search", params={"query": email})
        accounts = r.json()
        if not accounts:
            return
        account_id = accounts[0]["accountId"]
        jql = f"(assignee = {account_id} OR reporter = {account_id}) AND updated >= -365d"
        yield from self._search(jql)

    def _search(self, jql: str) -> Iterator[dict]:
        start = 0
        while True:
            r = self._get(
                "/rest/api/3/search",
                params={"jql": jql, "startAt": start, "maxResults": 100,
                        "fields": "project,assignee,reporter,status,issuetype,priority,created,updated,resolutiondate,labels"},
            )
            data = r.json()
            issues = data.get("issues", [])
            if not issues:
                return
            yield from issues
            start += len(issues)
            if start >= data.get("total", 0):
                return

    def transform(self, raw: dict) -> dict:
        f = raw.get("fields", {})
        proj = f.get("project") or {}
        assignee = f.get("assignee") or {}
        reporter = f.get("reporter") or {}
        return {
            "issue_key": raw["key"],
            "project_key": proj.get("key"),
            "project_name": proj.get("name"),
            "assignee_email": (assignee.get("emailAddress") or "").lower() or None,
            "reporter_email": (reporter.get("emailAddress") or "").lower() or None,
            "status": (f.get("status") or {}).get("name"),
            "issue_type": (f.get("issuetype") or {}).get("name"),
            "priority": (f.get("priority") or {}).get("name"),
            "created_at": _parse_ts(f.get("created")),
            "updated_at": _parse_ts(f.get("updated")),
            "resolved_at": _parse_ts(f.get("resolutiondate")),
            "labels": list(f.get("labels") or []),
        }


def _parse_ts(value: str | None) -> datetime | None:
    if not value:
        return None
    # Jira format: "2026-02-01T09:00:00.000+0000"
    if value.endswith("+0000"):
        value = value[:-5] + "+00:00"
    elif value.endswith("Z"):
        value = value[:-1] + "+00:00"
    return datetime.fromisoformat(value).astimezone(timezone.utc)
