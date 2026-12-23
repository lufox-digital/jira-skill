# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: Lufox Digital GmbH

"""Tests for the duplicate search before `jira-create issue`.

NEW_SUMMARY and EXISTING_SUMMARY describe the same failure in other words.
"""

import json

import pytest
import requests
from conftest import load_script, make_mock_client, run_cli
from lib import duplicates
from lib.client import LazyJiraClient
from lib.errors import AuthenticationError
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

_create_mod = load_script("jira-create", "workflow")

NEW_SUMMARY = "Google sign-in on shop.example.org fails with redirect_uri_mismatch"
EXISTING_SUMMARY = "Shop: Google login fails with redirect_uri_mismatch after example.org move"


def _issue(key, summary, status="Open", created="2026-01-15T20:28:47.000+0000"):
    return {"key": key, "fields": {"summary": summary, "status": {"name": status}, "created": created}}


def _client(issues=None, jql_error=None):
    client = make_mock_client()
    client._session.adapters = {}
    if jql_error is not None:
        client.jql.side_effect = jql_error
    else:
        client.jql.return_value = {"issues": issues or []}
    client.create_issue.return_value = {"key": "PROJ-2", "id": "1"}
    return client


def _create(client, *extra, flags=()):
    return run_cli(_create_mod, [*flags, "issue", "PROJ", NEW_SUMMARY, "--type", "Bug", *extra], client)[0]


class TestTerms:
    def test_terms_keep_the_distinctive_words(self):
        terms = duplicates.extract_terms(NEW_SUMMARY)
        assert {"redirect_uri_mismatch", "google", "shop"} <= set(terms)

    def test_terms_drop_stopwords_and_short_words(self):
        terms = duplicates.extract_terms(NEW_SUMMARY)
        assert "with" not in terms
        assert not set(terms) & duplicates.STOPWORDS
        assert all(len(term) >= duplicates.MIN_LENGTH for term in terms)

    def test_terms_are_unique_lowercase_and_skip_numbers(self):
        assert duplicates.extract_terms("Update Moodle 2026 moodle MOODLE über Über") == ["update", "moodle"]

    def test_terms_are_capped(self):
        summary = " ".join(f"word{n:02d}" for n in range(30))
        assert len(duplicates.extract_terms(summary)) == duplicates.MAX_TERMS

    def test_query_would_match_the_existing_issue(self):
        terms = duplicates.extract_terms(NEW_SUMMARY)
        jql = duplicates.build_jql(terms)
        shared = set(terms) & set(duplicates.extract_terms(EXISTING_SUMMARY))
        assert {"redirect_uri_mismatch", "google", "shop"} <= shared
        for term in shared:
            assert f'text ~ "{term}"' in jql


class TestJql:
    def test_shape(self):
        jql = duplicates.build_jql(["google", "redirect_uri_mismatch"])
        assert jql == (
            "created >= -14d AND statusCategory != Done AND "
            '(text ~ "google" OR text ~ "redirect_uri_mismatch") ORDER BY created DESC'
        )
        assert "project" not in jql

    def test_terms_are_escaped(self):
        assert 'text ~ "a\\"b"' in duplicates.build_jql(['a"b'])

    def test_no_terms_is_an_error(self):
        with pytest.raises(ValueError):
            duplicates.build_jql([])

    def test_search_fetches_more_than_it_shows(self):
        client = _client([])
        duplicates.find_possible_duplicates(client, NEW_SUMMARY)
        args, kwargs = client.jql.call_args
        assert args[0] == duplicates.build_jql(duplicates.extract_terms(NEW_SUMMARY))
        assert kwargs["limit"] == duplicates.FETCHED > duplicates.SHOWN

    def test_summary_without_terms_does_not_search(self):
        client = _client([])
        with pytest.raises(duplicates.NoSearchTermsError):
            duplicates.find_possible_duplicates(client, "Fix it on the box")
        client.jql.assert_not_called()

    @pytest.mark.parametrize(("extra", "expected"), [(0, False), (1, True)])
    def test_matches_beyond_the_fetch_are_reported(self, extra, expected):
        client = _client([_issue("OTHER-1", EXISTING_SUMMARY)])
        client.jql.return_value["total"] = 1 + extra
        assert duplicates.find_possible_duplicates(client, NEW_SUMMARY)[1] is expected

    @pytest.mark.parametrize("error", [None, RuntimeError("search down")])
    def test_search_uses_a_short_timeout_and_restores_it(self, error):
        client = _client([])
        client.timeout = 30
        seen = []

        def jql(*_args, **_kwargs):
            seen.append(client.timeout)
            if error:
                raise error
            return {"issues": []}

        client.jql.side_effect = jql
        if error:
            with pytest.raises(RuntimeError):
                duplicates.find_possible_duplicates(client, NEW_SUMMARY)
        else:
            duplicates.find_possible_duplicates(client, NEW_SUMMARY)
        assert seen == [duplicates.TIMEOUT]
        assert client.timeout == 30

    def test_search_does_not_retry_and_restores_the_policy(self):
        session = requests.Session()
        policy = Retry(total=3, status_forcelist=[429, 503])
        session.mount("https://", HTTPAdapter(max_retries=policy))
        client = _client([])
        client._session = session
        client.retry_with_header = True
        seen = []

        def jql(*_args, **_kwargs):
            seen.append((session.get_adapter("https://jira.example.org").max_retries.total, client.retry_with_header))
            return {"issues": []}

        client.jql.side_effect = jql
        duplicates.find_possible_duplicates(client, NEW_SUMMARY)
        assert seen == [(0, False)]
        assert client.retry_with_header is True
        assert session.get_adapter("https://jira.example.org").max_retries is policy

    def test_short_timeout_reaches_the_client_behind_the_lazy_one(self):
        inner = _client([])
        inner.timeout = 30
        lazy = LazyJiraClient()
        object.__setattr__(lazy, "_client", inner)
        with duplicates._short_request(lazy):
            assert inner.timeout == duplicates.TIMEOUT
        assert inner.timeout == 30


class TestRanking:
    def test_duplicate_outranks_newer_noise(self):
        noise = [
            _issue(f"NOISE-{n}", f"Update example host {n}", created="2026-01-15T20:30:00.000+0000") for n in range(6)
        ]
        hits = duplicates.rank_hits(
            duplicates.extract_terms(NEW_SUMMARY), [*noise, _issue("OTHER-1", EXISTING_SUMMARY)]
        )
        assert hits[0]["key"] == "OTHER-1"

    def test_one_shared_word_is_not_a_hit(self):
        terms = duplicates.extract_terms(NEW_SUMMARY)
        noise = [_issue(f"NOISE-{n}", f"Update example host {n}") for n in range(6)]
        hits = duplicates.rank_hits(terms, [*noise, _issue("OTHER-1", EXISTING_SUMMARY)])
        assert [hit["key"] for hit in hits] == ["OTHER-1"]

    def test_two_shared_words_are_a_hit(self):
        terms = duplicates.extract_terms(NEW_SUMMARY)
        issues = [_issue("A-1", "Google Workspace on example.org")]
        assert [hit["key"] for hit in duplicates.rank_hits(terms, issues)] == ["A-1"]

    def test_noise_fills_the_list_up_to_the_limit(self):
        terms = duplicates.extract_terms(NEW_SUMMARY)
        noise = [_issue(f"N-{n}", f"Shop example host {n}") for n in range(8)]
        assert len(duplicates.rank_hits(terms, noise)) == duplicates.SHOWN

    def test_ties_keep_search_order(self):
        issues = [_issue("A-2", "google one"), _issue("A-1", "google two")]
        assert [hit["key"] for hit in duplicates.rank_hits(["google"], issues)] == ["A-2", "A-1"]

    def test_score_counts_whole_words_only(self):
        # "Signatur" must not count as "sign".
        issues = [_issue("A-1", "Mail Signatur"), _issue("A-2", "Google sign-in")]
        assert duplicates.rank_hits(["sign"], issues)[0]["key"] == "A-2"


class TestCreateCommand:
    def test_hits_are_printed_before_the_create(self):
        client = _client([_issue("OTHER-1", EXISTING_SUMMARY)])
        result = _create(client)
        assert result.exit_code == 0, result.output
        assert "Possible duplicates (created in the last 14 days, not done):" in result.stderr
        assert f"OTHER-1 [Open] {EXISTING_SUMMARY} (created 2026-01-15 20:28)" in result.stderr
        names = [call[0] for call in client.method_calls]
        assert names.index("jql") < names.index("create_issue")

    @pytest.mark.parametrize("found", [EXISTING_SUMMARY, "Unrelated"])
    def test_a_cut_off_search_is_named_with_and_without_hits(self, found):
        client = _client([_issue("OTHER-1", found)])
        client.jql.return_value["total"] = 300
        result = _create(client)
        assert result.exit_code == 0, result.output
        assert f"only the newest {duplicates.FETCHED} matches were compared" in result.stderr

    def test_sub_task_does_not_list_its_parent_or_siblings(self):
        sibling = _issue("PROJ-8", EXISTING_SUMMARY)
        sibling["fields"]["parent"] = {"key": "PROJ-1"}
        client = _client([_issue("PROJ-1", EXISTING_SUMMARY), sibling, _issue("OTHER-1", EXISTING_SUMMARY)])
        data = _create_mod._duplicate_check(client, {"summary": NEW_SUMMARY, "parent": {"key": "proj-1"}}, {})
        assert [hit["key"] for hit in data["possible_duplicates"]] == ["OTHER-1"]

    def test_the_parent_from_fields_json_is_the_one_left_out(self):
        client = _client([_issue("PROJ-1", EXISTING_SUMMARY), _issue("PROJ-7", EXISTING_SUMMARY)])
        result = _create(client, "--fields-json", json.dumps({"parent": {"key": "PROJ-7"}}))
        assert result.exit_code == 0, result.output
        assert "PROJ-1 [Open]" in result.stderr
        assert "PROJ-7 [Open]" not in result.stderr

    def test_a_malformed_hit_does_not_stop_the_create(self):
        client = _client([_issue("OTHER-1", EXISTING_SUMMARY, created=123)])
        result = _create(client)
        assert result.exit_code == 0, result.output
        assert "Duplicate check did not run" in result.stderr
        client.create_issue.assert_called_once()

    def test_the_summary_from_fields_json_is_searched(self):
        client = _client([])
        result = _create(client, "--fields-json", json.dumps({"summary": "Printer offline"}))
        assert result.exit_code == 0, result.output
        assert client.jql.call_args.args[0] == duplicates.build_jql(["printer", "offline"])

    def test_summary_without_terms_says_that_nothing_was_searched(self):
        client = _client([])
        result = run_cli(_create_mod, ["issue", "PROJ", "VPN is up", "--type", "Bug"], client)[0]
        assert result.exit_code == 0, result.output
        assert "Duplicate check did not run" in result.stderr
        client.jql.assert_not_called()
        client.create_issue.assert_called_once()

    def test_no_hits_prints_nothing(self):
        client = _client([])
        result = _create(client)
        assert result.exit_code == 0, result.output
        assert "Possible duplicates" not in result.stderr
        assert "Duplicate check" not in result.stderr
        client.create_issue.assert_called_once()

    def test_flag_skips_the_search(self):
        client = _client([_issue("OTHER-1", EXISTING_SUMMARY)])
        result = _create(client, "--no-duplicate-check")
        assert result.exit_code == 0, result.output
        client.jql.assert_not_called()
        client.create_issue.assert_called_once()
        assert "Possible duplicates" not in result.stderr

    @pytest.mark.parametrize("exc", [RuntimeError("search down"), AuthenticationError("403")])
    def test_search_failure_warns_and_still_creates(self, exc):
        client = _client(jql_error=exc)
        result = _create(client)
        assert result.exit_code == 0, result.output
        assert "Duplicate check did not run" in result.stderr
        client.create_issue.assert_called_once()

    def test_unexpected_response_counts_as_failure(self):
        client = _client()
        client.jql.return_value = {"errorMessages": ["field 'text' is not searchable"]}
        result = _create(client)
        assert result.exit_code == 0, result.output
        assert "Duplicate check did not run" in result.stderr
        client.create_issue.assert_called_once()

    def test_dry_run_shows_hits_and_does_not_create(self):
        client = _client([_issue("OTHER-1", EXISTING_SUMMARY)])
        result = _create(client, "--dry-run")
        assert result.exit_code == 0, result.output
        assert "OTHER-1" in result.stderr
        client.create_issue.assert_not_called()

    def test_quiet_skips_the_search_and_prints_only_the_key(self):
        client = _client([_issue("OTHER-1", EXISTING_SUMMARY)])
        result = _create(client, flags=("--quiet",))
        assert result.exit_code == 0, result.output
        assert result.stdout == "PROJ-2\n"
        client.jql.assert_not_called()


class TestJsonOutput:
    def _json(self, client, *extra):
        result = _create(client, *extra, flags=("--json",))
        assert result.exit_code == 0, result.output
        return json.loads(result.stdout)

    def test_hits_are_a_field(self):
        data = self._json(_client([_issue("OTHER-1", EXISTING_SUMMARY)]))
        assert data["key"] == "PROJ-2"
        assert data["possible_duplicates"] == [
            {"key": "OTHER-1", "status": "Open", "summary": EXISTING_SUMMARY, "created": "2026-01-15T20:28:47.000+0000"}
        ]
        assert "duplicate_check_error" not in data

    @pytest.mark.parametrize(("total", "truncated"), [(1, False), (300, True)])
    def test_a_cut_off_search_is_a_field(self, total, truncated):
        client = _client([_issue("OTHER-1", "Unrelated")])
        client.jql.return_value["total"] = total
        data = self._json(client)
        assert data["possible_duplicates"] == []
        assert data["possible_duplicates_truncated"] is truncated

    def test_no_hits_is_an_empty_list(self):
        data = self._json(_client([]))
        assert data["possible_duplicates"] == []

    def test_failure_is_null_with_an_error_field(self):
        data = self._json(_client(jql_error=RuntimeError("search down")))
        assert data["possible_duplicates"] is None
        assert data["duplicate_check_error"] == "RuntimeError"
        assert "possible_duplicates_truncated" not in data

    def test_flag_leaves_both_fields_out(self):
        data = self._json(_client([]), "--no-duplicate-check")
        assert "possible_duplicates" not in data
        assert "possible_duplicates_truncated" not in data
        assert "duplicate_check_error" not in data
