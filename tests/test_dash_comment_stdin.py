# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: Lufox Digital GmbH

"""``--comment -`` reads the comment from stdin on every command that offers it.

``jira-comment add/edit``, ``jira-create -d`` and ``jira-issue update -d``
read ``-`` from stdin. ``jira-transition do/path --comment`` and
``jira-worklog add --comment`` did not: ``--comment -`` posted a comment that
held a single hyphen and the command reported success.
"""

import contextlib
import sys
from io import BytesIO
from unittest import mock

import click.testing
import pytest
from conftest import load_script, make_mock_client
from lib import input as lib_input

BODY = "Ready for QA: serverInfo reports 9.12.3"

# (id, script, folder, argv, the mock attribute that receives the write)
SURFACES = [
    ("transition-do", "jira-transition", "workflow", ["do", "PROJ-1", "Done", "--comment", "-"], "post"),
    ("transition-path", "jira-transition", "workflow", ["path", "PROJ-1", "Done", "--comment", "-"], "post"),
    ("worklog-add", "jira-worklog", "core", ["add", "PROJ-1", "2h", "--comment", "-"], "issue_add_json_worklog"),
]


def _client():
    client = make_mock_client()
    client.get_issue_transitions.return_value = [{"id": "31", "name": "Done", "to": {"name": "Done"}}]
    client.issue.return_value = {"fields": {"status": {"name": "Open"}}}
    return client


def _run(script, folder, argv, stdin):
    module = load_script(script, folder)
    client = _client()
    runner = click.testing.CliRunner()
    with contextlib.ExitStack() as stack:
        stack.enter_context(mock.patch.object(module, "LazyJiraClient", return_value=client))
        stack.enter_context(mock.patch.object(module, "check_mentions_cli", return_value=None))
        result = runner.invoke(module.cli, argv, input=stdin)
    return result, client


def _strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for inner in value.values():
            yield from _strings(inner)
    elif isinstance(value, (list, tuple)):
        for inner in value:
            yield from _strings(inner)


def _written(client, attr):
    call = getattr(client, attr).call_args
    assert call is not None, f"{attr} was not called"
    return list(_strings(list(call.args) + list(call.kwargs.values())))


@pytest.mark.parametrize(("case", "script", "folder", "argv", "attr"), SURFACES, ids=[s[0] for s in SURFACES])
def test_dash_comment_is_read_from_stdin(case, script, folder, argv, attr):
    result, client = _run(script, folder, argv, BODY + "\n")

    assert result.exit_code == 0, result.output
    written = _written(client, attr)
    assert BODY in written, written
    assert "-" not in written, "the literal '-' was posted as the comment"


@pytest.mark.parametrize(("case", "script", "folder", "argv", "attr"), SURFACES, ids=[s[0] for s in SURFACES])
def test_empty_stdin_is_refused_before_any_write(case, script, folder, argv, attr):
    result, client = _run(script, folder, argv, "  \n")

    assert result.exit_code == 1, result.output
    assert "No input received from stdin" in result.output
    assert getattr(client, attr).call_count == 0


class _Stdin:
    def __init__(self, data: bytes, tty: bool = False):
        self.buffer = BytesIO(data)
        self._tty = tty

    def isatty(self):
        return self._tty


@pytest.mark.parametrize(
    ("stdin", "kwargs", "message"),
    [
        (_Stdin(b"body", tty=True), {}, "stdin is a terminal"),
        (_Stdin(b"\xff\xfe not utf-8"), {}, "invalid text encoding"),
        (_Stdin(b"x" * 11), {"max_size": 10}, "exceeds maximum size"),
    ],
    ids=["terminal", "not-utf8", "oversized"],
)
def test_dash_argument_refuses_unusable_stdin(stdin, kwargs, message, capsys):
    with mock.patch.object(sys, "stdin", stdin), pytest.raises(SystemExit) as exc:
        lib_input.read_dash_argument("-", usage="usage", **kwargs)

    assert exc.value.code == 1
    captured = capsys.readouterr()
    assert message in captured.out + captured.err


def test_dash_argument_passes_other_values_through():
    assert lib_input.read_dash_argument("plain text", usage="usage") == "plain text"
    assert lib_input.read_dash_argument(None, usage="usage") is None
