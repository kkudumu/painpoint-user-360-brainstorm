"""Pytest config: mocks AWS regions and isolates env from the host."""
import os
import pytest


@pytest.fixture(autouse=True)
def _aws_env(monkeypatch):
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    monkeypatch.setenv("AWS_SESSION_TOKEN", "testing")
    monkeypatch.delenv("AWS_PROFILE", raising=False)


@pytest.fixture
def account_id() -> str:
    return "123456789012"


@pytest.fixture
def bucket(account_id: str) -> str:
    return f"user360-{account_id}"
