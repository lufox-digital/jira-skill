"""`jira-worklog.py add` puts a space between the units of a duration."""

import importlib.util
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from click.testing import CliRunner

_SCRIPT = Path(__file__).resolve().parent.parent / "skills/jira-communication/scripts/core/jira-worklog.py"
_spec = importlib.util.spec_from_file_location("jira_worklog_duration", _SCRIPT)
assert _spec is not None
assert _spec.loader is not None
worklog = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(worklog)


@pytest.mark.parametrize(
    ("typed", "sent"),
    [
        ("2h45m", "2h 45m"),
        ("1w2d3h4m", "1w 2d 3h 4m"),
        ("1.5h30m", "1.5h 30m"),
        ("1d 2h30m", "1d 2h 30m"),
        ("2H45M", "2H 45M"),
    ],
)
def test_adjacent_units_are_separated(typed, sent):
    assert worklog._build_worklog_data(typed, None, None)["timeSpent"] == sent


@pytest.mark.parametrize("typed", ["2h", "2h 45m", "90", "", "2h45", "h2m", "2x45y", "two hours", "1h-30m"])
def test_other_input_reaches_jira_as_typed(typed):
    assert worklog._build_worklog_data(typed, None, None)["timeSpent"] == typed


def _run(monkeypatch, *args):
    client = MagicMock()
    client.issue_add_json_worklog.return_value = {"id": "7"}
    monkeypatch.setattr(worklog, "LazyJiraClient", lambda **_: client)
    monkeypatch.setattr(worklog, "print_ticket_state", lambda *_, **__: None)
    result = CliRunner().invoke(worklog.cli, ["add", "PROJ-1", *args])
    assert result.exit_code == 0, result.output
    return client, result.output


def test_add_sends_and_reports_the_separated_form(monkeypatch):
    client, output = _run(monkeypatch, "2h45m")
    assert client.issue_add_json_worklog.call_args.args[1]["timeSpent"] == "2h 45m"
    assert "PROJ-1: 2h 45m" in output


def test_dry_run_previews_the_separated_form(monkeypatch):
    client, output = _run(monkeypatch, "2h45m", "--dry-run")
    client.issue_add_json_worklog.assert_not_called()
    assert "PROJ-1: 2h 45m" in output
