# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: Lufox Digital GmbH

"""jira-search quotes a value that Jira rejects as a reserved JQL word."""

from unittest import mock

import click.testing
import pytest
from conftest import load_script

_search = load_script("jira-search", "core")


def _reserved(word):
    return Exception(
        f"Error in the JQL Query: '{word}' is a reserved JQL word. You must surround it in "
        "quotation marks to use it in a query. (line 1, character 11)"
    )


def _run(jql, side_effect):
    client = mock.Mock()
    client.jql.side_effect = side_effect
    with mock.patch.object(_search, "LazyJiraClient", return_value=client):
        result = click.testing.CliRunner().invoke(_search.cli, ["--quiet", "query", jql])
    return result, [call.args[0] for call in client.jql.call_args_list]


_FOUND = {"issues": [{"key": "NEXT-1", "fields": {}}], "total": 1}


@pytest.mark.parametrize(
    ("jql", "quoted"),
    [
        ("project = NEXT ORDER BY created DESC", 'project = "NEXT" ORDER BY created DESC'),
        ("project=NEXT", 'project="NEXT"'),
        ("project in (ABC, NEXT) AND status = Open", 'project in (ABC, "NEXT") AND status = Open'),
        # A quoted literal and an issue key hold the word, but are not the rejected value.
        (
            "project = NEXT AND summary ~ 'project = NEXT' AND key != NEXT-7",
            "project = \"NEXT\" AND summary ~ 'project = NEXT' AND key != NEXT-7",
        ),
        # Jira accepts a label such as NEXT:foo without quotes.
        ("labels = NEXT:foo AND project = NEXT", 'labels = NEXT:foo AND project = "NEXT"'),
        ("project=NEXT&&status=Open", 'project="NEXT"&&status=Open'),
        ("status was NEXT", 'status was "NEXT"'),
        ("status changed from Open to NEXT AND x = 1", 'status changed from Open to "NEXT" AND x = 1'),
    ],
)
def test_rejected_value_is_quoted_and_the_query_repeated(jql, quoted):
    result, queries = _run(jql, [_reserved("NEXT"), _FOUND])
    assert result.exit_code == 0, result.output
    assert queries == [jql, quoted]
    assert "NEXT-1" in result.output


def test_each_reserved_word_is_quoted():
    result, queries = _run("project in (NEXT, LAST)", [_reserved("NEXT"), _reserved("LAST"), _FOUND])
    assert result.exit_code == 0, result.output
    assert queries[-1] == 'project in ("NEXT", "LAST")'


def test_word_that_is_no_value_is_reported_without_a_second_query():
    result, queries = _run('project = "NEXT"', [_reserved("NEXT")])
    assert result.exit_code == 1
    assert "reserved JQL word" in result.output
    assert queries == ['project = "NEXT"']


def test_other_errors_are_reported_without_a_second_query():
    result, queries = _run("project = NOPE", [Exception("The value 'NOPE' does not exist for the field 'project'.")])
    assert result.exit_code == 1
    assert "does not exist" in result.output
    assert queries == ["project = NOPE"]
