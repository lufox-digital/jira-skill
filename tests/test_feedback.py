# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: Lufox Digital GmbH

"""jira-feedback.py: what other people wrote, and which question has no answer.

The first version of this script was a one-off that stopped at the page limit of
the search and reported the short list as the whole. So most tests here are about
a cut result: it must end the run, never shorten the list.
"""

import json
from datetime import datetime

import pytest
from conftest import load_script, make_mock_client, run_cli

_mod = load_script("jira-feedback", "utility")

ME = {"name": "me", "key": "JIRAUSER1", "displayName": "Robin Example"}
ANNA = {"name": "anna", "displayName": "Anna Other"}
BOB = {"name": "bob", "displayName": "Bob Third"}
BUILD = {"name": "build-bot", "displayName": "Build"}
JQL = "reporter = currentUser()"
SINCE = "2026-12-01"


def comment(cid, author, day, body, hour="10:00"):
    return {
        "id": str(cid),
        "author": author,
        "created": f"2026-{day}T{hour}:00.000+0100",
        "body": body,
    }


def issue(number, *comments, total=None, **fields):
    return {
        "key": f"PROJ-{number}",
        "fields": {
            "summary": f"Summary {number}",
            "status": {"name": "Open"},
            "comment": {
                "comments": list(comments),
                "total": len(comments) if total is None else total,
            },
            **fields,
        },
    }


class Server:
    """A Jira that returns at most 50 issues per page, whatever the client asks."""

    PAGE = 50

    def __init__(self, *issues, total=None, stop_at=None, comments=None):
        self.issues = list(issues)
        self.total = len(self.issues) if total is None else total
        self.stop_at = stop_at
        self.comments = comments or {}
        self.queries = []

    def client(self, **attrs):
        client = make_mock_client(**attrs)
        client.jql = self.jql
        client.get = self.get
        client.myself = lambda: ME
        return client

    def jql(self, jql, limit=50, start=0, fields=None):
        self.queries.append(jql)
        end = min(start + min(limit, self.PAGE), self.stop_at or len(self.issues))
        return {"issues": self.issues[start:end], "total": self.total}

    def get(self, path, params):
        key = path.removeprefix("rest/api/2/issue/").removesuffix("/comment")
        expanded = params.get("expand") == "properties"
        if expanded and key not in self.comments:
            block = next(i for i in self.issues if i["key"] == key)["fields"]["comment"]
            found, total = block["comments"], block["total"]
        else:
            found, total = self.comments[key], self.comments[key].total
        page = found[params["startAt"] :]
        return {"comments": [{"properties": []} | c for c in page] if expanded else page, "total": total}


class Comments(list):
    total = 0


def run(server, *options, client=None):
    result, _ = run_cli(_mod, [JQL, "--since", SINCE, *options], client or server.client())
    return result


def as_json(server, *options):
    result = run(server, "--json", *options)
    assert result.exit_code == 0, result.output
    return json.loads(result.stdout)


# ── A cut result ends the run ────────────────────────────────────────────────


def test_every_page_of_the_search_is_read():
    found = as_json(Server(*(issue(n, comment(n, ANNA, "12-20", "Done.")) for n in range(241))))
    assert found["issues_read"] == 241
    assert len(found["comments"]) == 241


@pytest.mark.parametrize("option", [(), ("--json",), ("--quiet",)])
def test_a_search_that_stops_early_is_an_error(option):
    issues = [issue(n, comment(n, ANNA, "12-20", "Done.")) for n in range(241)]
    result = run(Server(*issues, stop_at=150), *option)
    assert result.exit_code == 1
    assert result.stdout == ""
    assert "150 of 241" in result.stderr


def test_a_search_without_a_total_is_an_error():
    server = Server(issue(1))
    server.total = None
    result = run(server)
    assert result.exit_code == 1
    assert result.stdout == ""


def test_an_issue_that_moves_to_the_next_page_does_not_hide_another():
    issues = [issue(n) for n in range(60)]
    issues[50] = issues[49]
    result = run(Server(*issues))
    assert result.exit_code == 1
    assert "changed while" in result.stderr


@pytest.mark.parametrize("gone", [3, 49, 50, 120])
def test_an_issue_that_leaves_the_search_while_it_runs_hides_no_other(gone):
    class Moving(Server):
        def jql(self, *args, **kwargs):
            page = super().jql(*args, **kwargs)
            if len(self.queries) == 1:
                del self.issues[gone]
                self.total -= 1
            return page

    server = Moving(*(issue(n, comment(n, ANNA, "12-20", "Done.")) for n in range(241)))
    left = {i["key"] for i in server.issues} - {f"PROJ-{gone}"}
    result = run(server, "--json")
    if result.exit_code == 0:
        assert left <= {c["key"] for c in json.loads(result.stdout)["comments"]}
    else:
        assert result.stdout == ""
        assert "changed while" in result.stderr


def test_the_number_of_issues_can_be_a_multiple_of_the_page():
    assert as_json(Server(*(issue(n) for n in range(100))))["issues_read"] == 100


def test_comments_that_the_search_cut_are_fetched():
    every = Comments(comment(n, ANNA, "12-20", f"Comment {n}") for n in range(1, 64))
    every.total = 63
    found = as_json(Server(issue(1, *every[:50], total=63), comments={"PROJ-1": every}))
    assert len(found["comments"]) == 63


def test_comments_that_stay_cut_are_an_error():
    part = Comments([comment(1, ANNA, "12-20", "Done.")])
    part.total = 63
    result = run(Server(issue(1, *part, total=63), comments={"PROJ-1": part}))
    assert result.exit_code == 1
    assert result.stdout == ""
    assert "PROJ-1: read 1 of 63 comments" in result.stderr


def test_a_failed_read_writes_no_file(tmp_path):
    target = tmp_path / "feedback.json"
    result = run(Server(issue(1), issue(2), stop_at=1), "--write-feedback", str(target))
    assert result.exit_code == 1
    assert not target.exists()


# ── Which comments count ─────────────────────────────────────────────────────


def test_only_comments_of_other_people_since_the_date():
    server = Server(
        issue(
            1,
            comment(1, ANNA, "11-30", "Too old."),
            comment(2, ME, "12-02", "I changed the port."),
            comment(3, BUILD, "12-03", "Build is green."),
            comment(4, ANNA, "12-04", "The port is wrong."),
            comment(5, ME, "12-05", "Corrected."),
            comment(6, BOB, "12-06", "Thanks."),
        ),
    )
    found = as_json(server)
    assert [(c["author"], c["body"]) for c in found["comments"]] == [
        ("anna", "The port is wrong."),
        ("bob", "Thanks."),
    ]
    assert [c["own_before"]["body"] for c in found["comments"]] == ["I changed the port.", "Corrected."]
    assert found["bot_comments"] == 1


def test_our_comment_before_it_can_be_older_than_the_date():
    server = Server(issue(1, comment(1, ME, "10-01", "Our proposal."), comment(2, ANNA, "12-04", "No.")))
    assert as_json(server)["comments"][0]["own_before"]["body"] == "Our proposal."


def test_no_comment_of_ours_before_it_is_null():
    server = Server(issue(1, comment(1, ANNA, "12-04", "Hello."), comment(2, ME, "12-05", "Hi.")))
    assert as_json(server)["comments"][0]["own_before"] is None


def test_comments_are_ordered_by_time_not_by_the_answer():
    server = Server(issue(1, comment(2, ANNA, "12-04", "No."), comment(1, ME, "12-03", "Our proposal.")))
    assert as_json(server)["comments"][0]["own_before"]["body"] == "Our proposal."


def test_the_offset_of_a_comment_counts():
    # 00:30 in +0100 is 23:30 UTC of the day before.
    server = Server(issue(1, comment(1, ANNA, "12-01", "Early.", hour="00:30")))
    result, _ = run_cli(_mod, [JQL, "--since", "2026-12-01T00:00:00+00:00", "--json"], server.client())
    assert json.loads(result.stdout)["comments"] == []


def test_more_accounts_of_ours_and_more_bots():
    second = {"name": "me-admin", "displayName": "Robin Admin"}
    sync = {"name": "sync", "displayName": "Mail Handler"}
    server = Server(
        issue(
            1,
            comment(1, second, "12-02", "Ours."),
            comment(2, sync, "12-03", "Mail."),
            comment(3, ANNA, "12-04", "Ok."),
        )
    )
    found = as_json(server, "--self", "ME-admin", "--bot", "sync")
    assert [c["author"] for c in found["comments"]] == ["anna"]
    assert found["comments"][0]["own_before"]["body"] == "Ours."
    assert found["bot_comments"] == 1


@pytest.mark.parametrize(
    ("name", "bot"),
    [("build-bot", True), ("bot.deploy", True), ("bot", True), ("abbott", False), ("botha", False)],
)
def test_a_bot_is_known_by_the_word_bot(name, bot):
    found = as_json(Server(issue(1, comment(1, {"name": name}, "12-04", "Text"))))
    assert found["bot_comments"] == int(bot)


def test_an_app_account_on_cloud_is_a_bot():
    app = {"accountId": "557058:1", "accountType": "app", "displayName": "Automation"}
    assert as_json(Server(issue(1, comment(1, app, "12-04", "Moved."))))["bot_comments"] == 1


def test_a_former_name_of_ours_as_the_key_of_another_person():
    # Server keeps the key when a user is renamed, so it can equal our name.
    renamed = {"name": "carla", "key": "me", "displayName": "Carla New"}
    found = as_json(Server(issue(1, comment(1, renamed, "12-04", "Not ours."))))
    assert [c["author"] for c in found["comments"]] == ["carla"]


def test_the_bots_left_out_are_named():
    server = Server(issue(1, comment(1, BUILD, "12-04", "Green."), comment(2, {"name": "jan.bot"}, "12-05", "Hello.")))
    assert as_json(server)["bots"] == ["build-bot", "jan.bot"]
    assert "2 of bots left out (build-bot, jan.bot)" in run(server).stdout


@pytest.mark.parametrize("option", ["--self", "--bot"])
def test_an_account_that_wrote_nothing_is_reported(option):
    server = Server(issue(1, comment(1, ANNA, "12-04", "Ok.")))
    result = run(server, option, "Anna Other")
    assert result.exit_code == 0
    assert f"{option} Anna Other: no comment of this account" in result.stderr
    assert "no comment of this account" not in run(server, option, "anna").stderr


def test_an_account_id_can_be_copied_from_the_text_output():
    mail = {"accountId": "557058:mail", "displayName": "Mail Handler"}
    server = Server(issue(1, comment(1, mail, "12-04", "Mail.")))
    assert as_json(server, "--bot", "accountid:557058:mail")["bots"] == ["557058:mail"]


def test_comments_on_cloud_are_read_as_wiki_text():
    # The search of Cloud returns a document tree that has no mention in its text.
    tree = {"type": "doc", "content": [{"type": "paragraph", "content": [{"type": "text", "text": " can you look?"}]}]}
    text = Comments(
        [comment(1, {"accountId": "557058:9", "displayName": "Anna"}, "12-04", "[~accountid:557058:7] can you look?")]
    )
    text.total = 1
    server = Server(issue(1, comment(1, ANNA, "12-04", tree)), issue(2), comments={"PROJ-1": text})
    result = run(server, "--json", client=server.client(cloud=True))
    assert result.exit_code == 0, result.output
    found = json.loads(result.stdout)
    assert found["comments"][0]["body"] == "[~accountid:557058:7] can you look?"
    assert found["open_questions"] == []


def test_a_comment_without_an_author_is_not_lost():
    found = as_json(Server(issue(1, comment(1, None, "12-04", "From a deleted account."))))
    assert [c["author"] for c in found["comments"]] == ["unknown"]


def test_the_query_keeps_the_jql_and_adds_the_date():
    server = Server(issue(1))
    as_json(server)
    # Two days earlier, because Jira reads the date in the time zone of the account.
    assert server.queries == [f'({JQL}) AND updated >= "2026-11-29" ORDER BY key ASC']


# ── Questions without an answer ──────────────────────────────────────────────


def questions(*comments, options=()):
    found = as_json(Server(issue(1, *comments)), *options)["open_questions"]
    return [line for entry in found for line in entry["questions"]]


def test_a_question_after_our_last_comment_is_open():
    assert questions(
        comment(1, ANNA, "12-02", "Which port?"),
        comment(2, ME, "12-03", "Port 443."),
        comment(3, ANNA, "12-04", "Thanks.\nAnd who opens the firewall?"),
    ) == ["And who opens the firewall?"]


@pytest.mark.parametrize(
    ("body", "is_question"),
    [
        ("Is it done?", True),
        ("Is it done? Then close it.", True),
        ("(?) Who pays", True),
        ("Is it *done?*", True),
        ("{color:red}Which port?{color}", True),
        ("[Which port?|https://example.com/]", True),
        ("|Port|443?|", True),
        ("It is {{a ? b : c}} now.", False),
        ("Is it https://example.com/page?", True),
        ("Is it (https://example.com/a?b=1)?", True),
        ("*Is it https://example.com/page?*", True),
        ("{color:red}Is it https://example.com/page?{color}", True),
        ('"Is it https://example.com/page?"', True),
        ("See https://example.com/?page=2 for this.", False),
        ("{quote}Which port?{quote}\nPort 443.", False),
        ("{code:sql}select ? from t{code}\nThat is it.", False),
        ("bq. Which port?\nPort 443.", False),
        ("It is done.", False),
    ],
)
def test_what_counts_as_a_question(body, is_question):
    assert bool(questions(comment(1, ANNA, "12-04", body))) == is_question


@pytest.mark.parametrize(
    ("body", "ours"),
    [
        ("[~bob] can you look?", False),
        ("[~ME] can you look?", True),
        ("[~bob] [~me] can you look?", True),
        ("[~bob] fyi. Robin, can you look?", True),
        ("Can somebody look?", True),
    ],
)
def test_a_question_to_somebody_else_is_not_ours(body, ours):
    assert bool(questions(comment(1, ANNA, "12-04", body))) == ours


def test_a_question_is_shown_with_its_links():
    line = "Is https://example.com/?page=2 right?"
    assert questions(comment(1, ANNA, "12-04", line)) == [line]


def test_a_question_of_a_bot_or_before_the_date_is_not_listed():
    assert questions(comment(1, ANNA, "11-20", "Old?"), comment(2, BUILD, "12-04", "Retry?")) == []


# ── Output ───────────────────────────────────────────────────────────────────


def test_the_text_output_names_what_it_read():
    long = "x" * 900
    server = Server(
        issue(1, comment(1, ME, "12-02", long), comment(2, ANNA, "12-04", "Which port?\nSecond line.")),
        issue(2, comment(3, BUILD, "12-04", "Green.")),
    )
    out = run(server).stdout
    assert "PROJ-1: Summary 1 [Open]" in out
    assert "Anna Other (anna)" in out
    assert "Second line." in out
    assert "200 more characters" in out
    assert "https://jira.example.com/browse/PROJ-1?focusedCommentId=2#comment-2" in out
    assert "PROJ-2: " not in out
    assert "Questions without a later comment of ours: 1" in out
    assert "2 issues read, 1 comment of other people, 1 of bots left out" in out


def test_our_own_comments_are_counted_when_they_are_not_listed():
    server = Server(issue(1, comment(1, ME, "11-30", "Too old."), comment(2, ME, "12-04", "Wrong. We want it.")))
    out = run(server).stdout
    assert "Wrong. We want it." not in out
    assert "1 comment under your own account not listed, --own-comments shows those without the mark" in out
    result = as_json(server)
    assert (result["own_comment_count"], result["own_comments"]) == (1, None)


def test_our_own_comments_are_listed_on_request():
    server = Server(
        issue(1, comment(1, ME, "11-30", "Too old."), comment(2, ME, "12-04", "h4. Done\n" + "x" * 300)),
        issue(2, comment(3, ANNA, "12-04", "Fine."), comment(4, ME, "12-05", "Wrong. We want it.")),
    )
    out = run(server, "--own-comments").stdout
    listed = out[out.index("Comments under your own account without the mark of jira-comment.py: 2") :]
    assert "PROJ-1 [Open] 2026-12-04T10:00 Robin Example (me)\n    h4. Done xxx" in listed
    assert "[109 more characters, --json has all]" in listed
    assert "PROJ-2 [Open] 2026-12-05T10:00 Robin Example (me)\n    Wrong. We want it." in listed
    assert "https://jira.example.com/browse/PROJ-2?focusedCommentId=4#comment-4" in listed
    assert "Too old." not in out
    assert "not listed" not in out
    result = as_json(server, "--own-comments")
    assert [(c["key"], len(c["body"])) for c in result["own_comments"]] == [("PROJ-1", 309), ("PROJ-2", 18)]
    assert result["own_comment_count"] == 2
    assert [c["author"] for c in result["comments"]] == ["anna"]


def test_our_own_comment_behind_the_cut_of_the_search_is_listed():
    every = Comments(comment(n, ME if n in (50, 63) else ANNA, "12-20", f"Comment {n}") for n in range(1, 64))
    every.total = 63
    server = Server(issue(1, *every[:50], total=63), comments={"PROJ-1": every})
    result = as_json(server, "--own-comments")
    assert [c["body"] for c in result["own_comments"]] == ["Comment 50", "Comment 63"]
    assert len(result["comments"]) == 61


def test_the_list_of_our_own_comments_names_the_account():
    server = Server(issue(1, comment(1, ME, "12-04", ""), comment(2, BOB, "12-05", "Wrong.")))
    out = run(server, "--own-comments", "--self", "bob").stdout
    assert "2026-12-04T10:00 Robin Example (me)\n    (empty)\n" in out
    assert "2026-12-05T10:00 Bob Third (bob)\n    Wrong.\n" in out
    result = as_json(server, "--own-comments", "--self", "bob")
    assert [c["author"] for c in result["own_comments"]] == ["me", "bob"]


def test_quiet_says_that_our_own_comments_are_left_out():
    server = Server(issue(1, comment(1, ME, "12-04", "Wrong.")))
    result = run(server, "--quiet")
    assert result.stdout == ""
    assert "1 comment under your own account not listed, --own-comments instead of --quiet shows" in result.stderr
    both = run(server, "--quiet", "--own-comments")
    assert both.exit_code == 2
    assert "leave out one of the two" in both.stderr


def test_nothing_is_said_about_our_own_comments_when_there_are_none():
    assert "own account" not in run(Server(issue(1, comment(1, ANNA, "12-04", "a")))).stdout


def test_quiet_prints_the_keys_with_feedback():
    server = Server(issue(1, comment(1, ANNA, "12-04", "a"), comment(2, ANNA, "12-05", "b")), issue(2))
    assert run(server, "--quiet").stdout == "PROJ-1\n"


def test_nothing_found_says_how_much_was_read():
    result = run(Server(issue(1), issue(2)))
    assert result.exit_code == 0
    assert "2 issues read, 0 comments of other people" in result.stdout


def test_a_failed_search_is_an_error_without_a_traceback():
    client = Server().client()

    def broken(*_args, **_kwargs):
        raise RuntimeError("Error in the JQL Query")

    client.jql = broken
    result = run(None, client=client)
    assert result.exit_code == 1
    assert result.stdout == ""
    assert "Error in the JQL Query" in result.stderr


@pytest.mark.parametrize("value", ["yesterday", "2026-13-01", ""])
def test_a_date_that_is_none_is_a_usage_error(value):
    result, _ = run_cli(_mod, [JQL, "--since", value], Server().client())
    assert result.exit_code == 2


# ── The file for a retrospective ─────────────────────────────────────────────


def test_the_feedback_file_follows_the_contract(tmp_path):
    server = Server(
        issue(
            1,
            comment(1, ME, "12-02", "Our proposal."),
            comment(2, ANNA, "12-03", "Please change\r\nthe \x07port."),
            comment(3, BUILD, "12-04", "Red."),
            comment(4, ME, "12-05", "Changed.\nSecond line."),
            comment(5, BOB, "12-06", "Ok."),
            summary="Two\nlines",
        ),
        issue(2),
    )
    target = tmp_path / "feedback.json"
    assert run(server, "--write-feedback", str(target)).exit_code == 0
    written = json.loads(target.read_text(encoding="utf-8"))
    assert list(written) == ["version", "artefacts"]
    assert written["version"] == 1
    first, second = written["artefacts"]
    assert first["url"] == "https://jira.example.com/browse/PROJ-1"
    assert (first["status"], first["title"], first["state"]) == ("fetched", "Two lines", "Open")
    assert first["self_comments"] == 2
    assert second["findings"] == []
    assert [(f["author"], f["author_class"], f["body"], f["last_self_reply"]) for f in first["findings"]] == [
        ("anna", "human", "Please change\nthe port.", "Changed. Second line."),
        ("build-bot", "bot", "Red.", "Changed. Second line."),
        ("bob", "human", "Ok.", None),
    ]
    assert {f["source"] for f in first["findings"]} == {"ticket-comment"}
    assert all(datetime.fromisoformat(f["created_at"]).tzinfo for f in first["findings"])


@pytest.mark.parametrize(
    ("body", "reason"),
    [("ä" * 6_000_000, "10 MiB"), ("\ud800", "surrogate")],
    ids=["too large", "no UTF-8"],
)
def test_a_file_that_cannot_be_right_keeps_the_old_one(tmp_path, body, reason):
    target = tmp_path / "feedback.json"
    target.write_text("old", encoding="utf-8")
    result = run(Server(issue(1, comment(1, ANNA, "12-04", body))), "--write-feedback", str(target))
    assert result.exit_code == 1
    assert reason in result.stderr
    assert target.read_text(encoding="utf-8") == "old"


def test_the_contract_needs_https(tmp_path):
    target = tmp_path / "feedback.json"
    server = Server(issue(1))
    result = run(server, "--write-feedback", str(target), client=server.client(url="http://jira.example.com"))
    assert result.exit_code == 1
    assert "https" in result.stderr
    assert not target.exists()
