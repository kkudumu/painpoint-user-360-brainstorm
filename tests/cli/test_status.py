import json

import boto3
import pytest
from click.testing import CliRunner
from moto import mock_aws


@pytest.fixture
def aws(bucket):
    with mock_aws():
        s3 = boto3.client("s3", region_name="us-east-1")
        s3.create_bucket(Bucket=bucket)
        s3.put_object(
            Bucket=bucket,
            Key="snapshots/dt=2026-04-25/_status.json",
            Body=json.dumps({
                "date": "2026-04-25",
                "sources": {
                    "okta": {"ok": True, "row_count": 200, "error": None},
                    "freshservice": {"ok": True, "row_count": 1500, "error": None},
                    "jira": {"ok": False, "row_count": 0, "error": "401 unauthorized"},
                    "kandji": {"ok": True, "row_count": 180, "error": None},
                },
            }).encode(),
        )
        yield s3


def test_status_prints_per_source_health(aws, bucket, monkeypatch):
    monkeypatch.setenv("USER360_BUCKET", bucket)
    from user360.cli.main import cli
    result = CliRunner().invoke(cli, ["status"])
    assert result.exit_code == 0
    assert "2026-04-25" in result.output
    assert "okta" in result.output and "OK" in result.output
    assert "jira" in result.output and "FAIL" in result.output
    assert "401 unauthorized" in result.output


def test_status_no_snapshots(monkeypatch, bucket):
    with mock_aws():
        boto3.client("s3", region_name="us-east-1").create_bucket(Bucket=bucket)
        monkeypatch.setenv("USER360_BUCKET", bucket)
        from user360.cli.main import cli
        result = CliRunner().invoke(cli, ["status"])
        assert result.exit_code == 0
        assert "no snapshots" in result.output.lower()
