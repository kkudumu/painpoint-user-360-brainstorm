import json

from click.testing import CliRunner


def test_sync_invokes_lambda(mocker):
    fake = mocker.MagicMock()
    fake.invoke.return_value = {
        "Payload": mocker.MagicMock(read=lambda: json.dumps({"ok": True, "status": {"date": "2026-04-25", "sources": {"okta": {"ok": True, "row_count": 1}}}}).encode()),
        "StatusCode": 200,
    }
    mocker.patch("boto3.client", return_value=fake)

    from user360.cli.main import cli
    result = CliRunner().invoke(cli, ["sync"])
    assert result.exit_code == 0
    fake.invoke.assert_called_once()
    args, kwargs = fake.invoke.call_args
    assert kwargs["FunctionName"] == "user360-sync"
    assert kwargs["InvocationType"] == "RequestResponse"
    assert "OK" in result.output


def test_sync_reports_lambda_failure(mocker):
    fake = mocker.MagicMock()
    fake.invoke.return_value = {
        "Payload": mocker.MagicMock(read=lambda: json.dumps({"ok": False, "error": "boom"}).encode()),
        "StatusCode": 200,
        "FunctionError": "Unhandled",
    }
    mocker.patch("boto3.client", return_value=fake)

    from user360.cli.main import cli
    result = CliRunner().invoke(cli, ["sync"])
    assert result.exit_code != 0
    assert "boom" in result.output or "Unhandled" in result.output
