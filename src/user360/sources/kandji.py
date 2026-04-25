"""Kandji device source."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Iterator

import httpx
from tenacity import retry, stop_after_attempt, wait_exponential_jitter

from user360.sources.base import Source


class KandjiSource(Source):
    source_name = "kandji"
    table_name = "devices"

    def __init__(self, secret: dict) -> None:
        super().__init__(secret)
        self._client = httpx.Client(
            base_url=f"https://{secret['subdomain']}.api.kandji.io",
            headers={"Authorization": f"Bearer {secret['token']}", "Accept": "application/json"},
            timeout=30.0,
        )

    @retry(stop=stop_after_attempt(5), wait=wait_exponential_jitter(initial=1, max=30))
    def _get(self, path: str, **kwargs) -> httpx.Response:
        r = self._client.get(path, **kwargs)
        r.raise_for_status()
        return r

    def fetch_all(self) -> Iterator[dict]:
        offset = 0
        while True:
            r = self._get("/api/v1/devices", params={"limit": 300, "offset": offset})
            page = r.json()
            if not page:
                return
            yield from page
            if len(page) < 300:
                return
            offset += 300

    def fetch_one(self, email: str) -> Iterator[dict]:
        r = self._get("/api/v1/devices", params={"user_email": email})
        yield from r.json()

    def transform(self, raw: dict) -> dict:
        user = raw.get("user") or {}
        email = user.get("email")
        return {
            "device_id": str(raw["device_id"]),
            "serial_number": raw.get("serial_number"),
            "user_email": email.lower() if email else None,
            "model": raw.get("model"),
            "os_version": raw.get("os_version"),
            "blueprint": raw.get("blueprint_name"),
            "asset_tag": raw.get("asset_tag"),
            "compliance_status": raw.get("compliance_status"),
            "last_check_in": _parse_ts(raw.get("last_check_in")),
            "enrollment_date": _parse_ts(raw.get("first_enrollment")),
        }


def _parse_ts(value: str | None) -> datetime | None:
    if not value:
        return None
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc)
