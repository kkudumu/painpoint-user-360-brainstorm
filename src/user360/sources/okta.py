"""Okta user source. Returns Okta users with their group memberships attached."""
from __future__ import annotations

from datetime import date
from typing import Iterator

import httpx
from tenacity import retry, stop_after_attempt, wait_exponential_jitter

from user360.sources.base import Source


class OktaSource(Source):
    source_name = "okta"
    table_name = "users"

    def __init__(self, secret: dict) -> None:
        super().__init__(secret)
        self._client = httpx.Client(
            base_url=f"https://{secret['domain']}",
            headers={"Authorization": f"SSWS {secret['token']}", "Accept": "application/json"},
            timeout=30.0,
        )

    @retry(stop=stop_after_attempt(5), wait=wait_exponential_jitter(initial=1, max=30))
    def _get(self, url: str, **kwargs) -> httpx.Response:
        r = self._client.get(url, **kwargs)
        r.raise_for_status()
        return r

    def _fetch_groups(self, user_id: str) -> list[str]:
        """Fetch all groups for a user, following Link-header pagination."""
        groups: list[str] = []
        url: str | None = f"/api/v1/users/{user_id}/groups"
        params: dict | None = None
        while url:
            r = self._get(url, params=params)
            groups.extend(g["profile"]["name"] for g in r.json())
            url = self._parse_next_link(r.headers.get("Link", ""))
            params = None  # next URL already contains query params
        return groups

    def fetch_all(self) -> Iterator[dict]:
        url = "/api/v1/users"
        params: dict | None = None
        while True:
            r = self._get(url, params=params)
            for user in r.json():
                user["_groups"] = self._fetch_groups(user["id"])
                yield user
            link = r.headers.get("Link", "")
            next_url = self._parse_next_link(link)
            if not next_url:
                break
            url = next_url
            params = None  # next URL already has params

    def fetch_one(self, email: str) -> Iterator[dict]:
        r = self._get(f"/api/v1/users/{email}")
        user = r.json()
        user["_groups"] = self._fetch_groups(user["id"])
        yield user

    def transform(self, raw: dict) -> dict:
        prof = raw.get("profile", {})
        hire = prof.get("hireDate")
        return {
            "okta_user_id": raw["id"],
            "email": prof["email"].lower(),
            "first_name": prof.get("firstName"),
            "last_name": prof.get("lastName"),
            "status": raw.get("status"),
            "manager_email": None,  # resolved post-hoc by handler
            "department": prof.get("department"),
            "title": prof.get("title"),
            "location": prof.get("location"),
            "hire_date": date.fromisoformat(hire) if hire else None,
            "okta_groups": list(raw.get("_groups", [])),
            "freshservice_requester_id": None,
            "jira_account_id": None,
            "kandji_user_id": None,
            "synced_at": None,  # stamped by handler
        }

    @staticmethod
    def _parse_next_link(link_header: str) -> str | None:
        """Parse RFC 5988 Link header for rel='next'."""
        for part in link_header.split(","):
            part = part.strip()
            if not part:
                continue
            url_part, _, rel_part = part.partition(";")
            if 'rel="next"' in rel_part:
                return url_part.strip().lstrip("<").rstrip(">")
        return None
