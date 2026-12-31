# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: Lufox Digital GmbH

"""A person and an agent on one Jira account: whose comment is it?

``jira-comment.py add`` marks what it writes, and ``jira-feedback.py
--own-comments`` lists the comments of the account that have no mark. The first
reading case is the one that caused this: the person of the account corrected the
agent in a comment, and the feedback list did not hold it.
"""

import json
import sys
from unittest import mock

import click.testing
from atlassian import Jira
from conftest import load_script, make_mock_client, run_cli

JQL = "key = PROJ-1"
SINCE = "2026-12-01"
ME = {"name": "me", "displayName": "Robin Example"}
ANNA = {"name": "anna", "displayName": "Anna Other"}
MARK = [{"key": "jira-skill", "value": {"tool": "jira-comment.py"}}]
PERSON = "That is not what the ticket asks for: the last point is still open"

# ── Writing the mark ─────────────────────────────────────────────────────────


def add(*options, put=None):
    """Run ``jira-comment add`` with the real client; only its requests are fake."""
    module = load_script("jira-comment", "workflow")
    real = Jira(url="https://jira.example.com", token="dummy", cloud=False)
    with (
        mock.patch.object(sys.modules["lib.client"], "get_jira_client", return_value=real),
        mock.patch.object(Jira, "get", return_value={"key": "PROJ-1", "fields": {}}),
        mock.patch.object(Jira, "post", return_value={"id": "10001"}),
        mock.patch.object(Jira, "put", side_effect=put) as put_mock,
        mock.patch.object(module, "check_mentions_cli", return_value=None),
    ):
        argv = [*options, "add", "PROJ-1", "Note", "--no-preflight"]
        return click.testing.CliRunner().invoke(module.cli, argv), put_mock


def test_a_new_comment_gets_the_mark():
    result, put = add()
    assert result.exit_code == 0, result.output
    put.assert_called_once_with("rest/api/2/comment/10001/properties/jira-skill", data={"tool": "jira-comment.py"})


def test_a_failed_mark_is_a_warning_because_the_comment_is_posted():
    result, _ = add("--quiet", put=RuntimeError("no permission"))
    assert result.exit_code == 0
    assert result.stdout.strip() == "10001"
    assert "do not post it again" in result.stderr


def test_a_dry_run_marks_nothing():
    module = load_script("jira-comment", "workflow")
    result, client = run_cli(module, ["add", "PROJ-1", "Note", "--dry-run"])
    assert result.exit_code == 0, result.output
    client.put.assert_not_called()


# ── Reading it ───────────────────────────────────────────────────────────────


def comment(cid, author, day, body, properties=()):
    return {
        "id": str(cid),
        "author": author,
        "created": f"2026-{day}T10:00:00.000+0100",
        "body": body,
        "properties": list(properties),
    }


def feedback(*comments, options=("--own-comments", "--json"), properties=True):
    """Run ``jira-feedback`` on one ticket; the search leaves the properties out, as Jira does."""
    plain = [{k: v for k, v in c.items() if k != "properties"} for c in comments]
    client = make_mock_client()
    client.myself = lambda: ME
    client.jql = lambda *a, **k: {
        "total": 1,
        "issues": [{"key": "PROJ-1", "fields": {"summary": "S", "comment": {"comments": plain, "total": len(plain)}}}],
    }
    client.get = mock.Mock(
        side_effect=lambda path, params: {
            "comments": list(comments) if properties and params.get("expand") == "properties" else plain,
            "total": len(plain),
        }
    )
    result, _ = run_cli(load_script("jira-feedback", "utility"), [JQL, "--since", SINCE, *options], client)
    return result, client


def as_json(result):
    assert result.exit_code == 0, result.output
    return json.loads(result.stdout)


def test_the_comment_of_the_person_is_listed_and_the_one_of_the_agent_is_not():
    result = as_json(feedback(comment(1, ME, "12-29", "Finished", MARK), comment(2, ME, "12-30", PERSON))[0])
    assert [c["body"] for c in result["own_comments"]] == [PERSON]
    assert "marked" not in result["own_comments"][0]
    assert (result["own_comment_count"], result["marked_comment_count"]) == (2, 1)
    assert result["comments"] == []


def test_the_text_says_how_many_marked_comments_it_left_out():
    comments = (comment(1, ME, "12-29", "Finished", MARK), comment(2, ME, "12-30", PERSON))
    out = feedback(*comments, options=("--own-comments",))[0].stdout
    assert "without the mark of jira-comment.py: 1\n" in out
    assert PERSON in out
    assert "Finished" not in out
    assert out.endswith("\n1 comment with the mark of jira-comment.py not listed\n")


def test_nothing_is_said_about_marked_comments_when_there_are_none():
    out = feedback(comment(1, ME, "12-30", PERSON), options=("--own-comments",))[0].stdout
    assert "not listed" not in out


def test_a_property_of_another_tool_is_no_mark():
    result = as_json(feedback(comment(1, ME, "12-30", PERSON, [{"key": "sd.public.comment", "value": {}}]))[0])
    assert [c["body"] for c in result["own_comments"]] == [PERSON]


def test_an_answer_of_the_person_counts_for_the_question_of_another():
    question, answer = comment(1, ANNA, "12-28", "Can you deploy it?"), comment(2, ME, "12-29", "Yes, on Monday.")
    assert len(as_json(feedback(question)[0])["open_questions"]) == 1
    assert as_json(feedback(question, answer)[0])["open_questions"] == []


def test_the_feedback_file_only_counts_the_comments_of_the_account(tmp_path):
    target = tmp_path / "feedback.json"
    comments = (comment(1, ME, "12-29", "Finished", MARK), comment(2, ME, "12-30", PERSON))
    result, _ = feedback(*comments, options=("--own-comments", "--write-feedback", str(target)))
    assert result.exit_code == 0, result.output
    artefact = json.loads(target.read_text())["artefacts"][0]
    assert (artefact["self_comments"], artefact["findings"]) == (2, [])


def test_without_the_option_the_marks_are_not_read():
    result, client = feedback(comment(1, ME, "12-30", PERSON), comment(2, ANNA, "12-30", "Thanks"), options=("--json",))
    assert as_json(result)["marked_comment_count"] is None
    client.get.assert_not_called()


def test_a_ticket_without_a_new_comment_of_the_account_costs_no_request():
    result, client = feedback(comment(1, ME, "11-30", PERSON), comment(2, ANNA, "12-30", "Thanks"))
    assert as_json(result)["own_comments"] == []
    client.get.assert_not_called()


def test_one_comment_without_properties_ends_the_run():
    comments = [comment(1, ME, "12-29", "Finished", MARK), comment(2, ME, "12-30", PERSON)]
    del comments[0]["properties"]
    result, _ = feedback(*comments)
    assert result.exit_code == 1
    assert result.stdout == ""


def test_a_jira_without_comment_properties_ends_the_run():
    result, _ = feedback(comment(1, ME, "12-30", PERSON), properties=False)
    assert result.exit_code == 1
    assert result.stdout == ""
    assert "comment properties" in result.stderr
