"""Freshservice ticket source."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Iterator

import httpx
from tenacity import retry, stop_after_attempt, wait_exponential_jitter

from user360.sources.base import Source

# Freshservice ticket status codes — maps to schema's free-form `status` string.
# If your FS instance uses different codes, update here. The schema field is a
# free-form string, so the value just has to be human-readable.
_STATUS = {2: "Open", 3: "Pending", 4: "Resolved", 5: "Closed"}
_PRIORITY = {1: "Low", 2: "Medium", 3: "High", 4: "Urgent"}


class FreshserviceSource(Source):
    source_name = "freshservice"
    table_name = "tickets"

    def __init__(self, secret: dict) -> None:
        super().__init__(secret)
        self._client = httpx.Client(
            base_url=f"https://{secret['domain']}",
            auth=(secret["api_key"], "X"),
            timeout=30.0,
        )

    @retry(stop=stop_after_attempt(5), wait=wait_exponential_jitter(initial=1, max=30))
    def _get(self, path: str, **kwargs) -> httpx.Response:
        r = self._client.get(path, **kwargs)
        r.raise_for_status()
        return r

    def fetch_all(self) -> Iterator[dict]:
        cutoff = (datetime.now(timezone.utc) - timedelta(days=365)).date().isoformat()
        page = 1
        while True:
            r = self._get(
                "/api/v2/tickets",
                params={"include": "requester", "updated_since": cutoff, "page": page, "per_page": 100},
            )
            tickets = r.json().get("tickets", [])
            if not tickets:
                return
            yield from tickets
            page += 1

    def fetch_one(self, email: str) -> Iterator[dict]:
        cutoff = (datetime.now(timezone.utc) - timedelta(days=365)).date().isoformat()
        # Escape single quotes in the email address so the Freshservice query
        # string stays well-formed for addresses like o'malley@corp.com.
        safe_email = email.replace("'", "\\'")
        r = self._get(
            "/api/v2/tickets/filter",
            params={"query": f'"requester_email:\'{safe_email}\' AND created_at:>\'{cutoff}\'"', "include": "requester"},
        )
        yield from r.json().get("tickets", [])

    def transform(self, raw: dict) -> dict:
        requester = (raw.get("requester") or {}).get("primary_email")
        return {
            "ticket_id": str(raw["id"]),
            "requester_email": requester.lower() if requester else None,
            "subject": raw.get("subject"),
            "status": _STATUS.get(raw.get("status"), str(raw.get("status"))),
            "priority": _PRIORITY.get(raw.get("priority"), str(raw.get("priority"))),
            "category": raw.get("category"),
            "group_name": raw.get("group_name"),
            "agent_email": (raw.get("agent_email") or "").lower() or None,
            "created_at": _parse_ts(raw.get("created_at")),
            "resolved_at": _parse_ts(raw.get("resolved_at")),
            "sla_breached": bool(raw.get("is_escalated")),
            "tags": list(raw.get("tags") or []),
        }


def _parse_ts(value: str | None) -> datetime | None:
    if not value:
        return None
    return datetime.fromisoformat(value.replace("Z", "+00:00"))
