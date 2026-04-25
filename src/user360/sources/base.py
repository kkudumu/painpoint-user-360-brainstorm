"""Source ABC plus a Secrets Manager loader.

Sources know how to fetch raw records from an upstream API and how to transform
one raw record into one row matching the target table's pyarrow schema. They
must NOT touch S3 and must NOT call Secrets Manager — that is the handlers'
job.
"""
from __future__ import annotations

import json
from abc import ABC, abstractmethod
from typing import Iterator

import boto3


class Source(ABC):
    source_name: str = ""   # subclass must set: e.g. "okta"
    table_name: str = ""    # subclass must set: e.g. "users"

    def __init__(self, secret: dict) -> None:
        if not self.source_name or not self.table_name:
            raise NotImplementedError(
                f"{type(self).__name__} must set source_name and table_name class attrs"
            )
        self.secret = secret

    @abstractmethod
    def fetch_all(self) -> Iterator[dict]:
        """Yield every raw record the source exposes (e.g. all users, all tickets)."""

    @abstractmethod
    def fetch_one(self, email: str) -> Iterator[dict]:
        """Yield raw records for one user, identified by email."""

    @abstractmethod
    def transform(self, raw: dict) -> dict:
        """Convert one raw record to one row matching the table schema."""


def load_secret(name: str) -> dict:
    """Read a JSON secret from Secrets Manager. Only handlers should call this."""
    sm = boto3.client("secretsmanager")
    resp = sm.get_secret_value(SecretId=name)
    return json.loads(resp["SecretString"])
