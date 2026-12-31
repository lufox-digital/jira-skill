# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: Lufox Digital GmbH

"""A person and an agent on one Jira account: whose comment is it?

``jira-comment.py add`` marks what it writes, and ``jira-feedback.py
--shared-account`` lists the comments of the account that have no mark. The first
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
    """Run ``jira-comment add`` with the real client; only the two requests are fake."""
    module = load_script("jira-comment", "workflow")
    real = Jira(url="https://jira.example.com", token="dummy", cloud=False)
    with (
        mock.patch.object(sys.modules["lib.client"], "get_jira_client", return_value=real),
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
    assert "it has no mark" in result.stderr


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


def feedback(*comments, options=("--shared-account",), properties=True):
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
    result, _ = run_cli(load_script("jira-feedback", "utility"), [JQL, "--since", SINCE, "--json", *options], client)
    return result, client


def bodies(result):
    assert result.exit_code == 0, result.output
    return [c["body"] for c in json.loads(result.stdout)["comments"]]


def test_the_comment_of_the_person_is_listed_and_the_one_of_the_agent_is_not():
    result, _ = feedback(comment(1, ME, "12-29", "Finished", MARK), comment(2, ME, "12-30", PERSON))
    assert bodies(result) == [PERSON]
    entry = json.loads(result.stdout)["comments"][0]
    assert entry["own_account"] is True
    assert entry["own_before"]["body"] == "Finished"


def test_a_property_of_another_tool_is_no_mark():
    result, _ = feedback(comment(1, ME, "12-30", PERSON, [{"key": "sd.public.comment", "value": {}}]))
    assert bodies(result) == [PERSON]


def test_a_question_of_the_person_is_open_until_the_agent_answers():
    question = comment(1, ME, "12-29", "Why did you ask at all?")
    result, _ = feedback(question)
    assert len(json.loads(result.stdout)["open_questions"]) == 1
    result, _ = feedback(question, comment(2, ME, "12-30", "Because of the rule.", MARK))
    assert json.loads(result.stdout)["open_questions"] == []


def test_the_person_answers_other_people_but_not_the_own_question():
    comments = [
        comment(1, ANNA, "12-28", "Can you deploy it on Monday?"),
        comment(2, ME, "12-29", "Yes. Agent: why is it not ready?"),
        comment(3, ME, "12-30", "And please hurry."),
    ]
    result, _ = feedback(*comments)
    open_questions = json.loads(result.stdout)["open_questions"]
    assert [(q["own_account"], q["questions"]) for q in open_questions] == [
        (True, ["Yes. Agent: why is it not ready?"])
    ]


def test_the_feedback_file_names_the_shared_account(tmp_path):
    target = tmp_path / "feedback.json"
    options = ("--shared-account", "--write-feedback", str(target))
    result, _ = feedback(comment(1, ME, "12-30", PERSON), comment(2, ANNA, "12-30", "Thanks"), options=options)
    assert result.exit_code == 0, result.output
    authors = [f["author"] for f in json.loads(target.read_text())["artefacts"][0]["findings"]]
    assert authors == ["me (your account, not written by jira-comment.py)", "anna"]


def test_without_the_option_nothing_changes():
    result, client = feedback(comment(1, ME, "12-30", PERSON), comment(2, ANNA, "12-30", "Thanks"), options=())
    assert bodies(result) == ["Thanks"]
    client.get.assert_not_called()


def test_a_ticket_without_a_new_comment_of_the_account_costs_no_request():
    result, client = feedback(comment(1, ME, "11-30", PERSON), comment(2, ANNA, "12-30", "Thanks"))
    assert bodies(result) == ["Thanks"]
    client.get.assert_not_called()


def test_the_text_output_names_the_shared_account():
    module = load_script("jira-feedback", "utility")
    entry = {
        "key": "PROJ-1",
        "summary": "S",
        "status": "Open",
        "created": "2026-12-30T10:00",
        "url": "u",
        "author_label": "Robin Example",
        "body": PERSON,
        "own_before": None,
        "own_account": True,
    }
    with mock.patch("builtins.print") as out:
        module.print_text(
            {"comments": [entry], "open_questions": [], "bots": [], "bot_comments": 0, "issues_read": 1, "since": "x"}
        )
    assert "not written by jira-comment.py" in out.call_args_list[1].args[0]


def test_a_jira_without_comment_properties_ends_the_run():
    result, _ = feedback(comment(1, ME, "12-30", PERSON), properties=False)
    assert result.exit_code == 1
    assert result.stdout == ""
    assert "comment properties" in result.stderr
