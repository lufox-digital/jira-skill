# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: Lufox Digital GmbH

"""Tests for the duplicate search before `jira-create issue`.

Case one is a real pair from 2026-12-09: NEW_SUMMARY was filed two minutes
after EXISTING_SUMMARY, in another project, about the same failure, with no
search in between.
"""

import json

import pytest
from conftest import load_script, make_mock_client, run_cli
from lib import duplicates
from lib.errors import AuthenticationError

_create_mod = load_script("jira-create", "workflow")

NEW_SUMMARY = "Google sign-in on academy.lufox.de fails with redirect_uri_mismatch"
EXISTING_SUMMARY = "Academy: Google login fails with redirect_uri_mismatch after lufox.de move"


def _issue(key, summary, status="Open", created="2026-12-09T20:28:47.000+0000"):
    return {"key": key, "fields": {"summary": summary, "status": {"name": status}, "created": created}}


def _client(issues=None, jql_error=None):
    client = make_mock_client()
    if jql_error is not None:
        client.jql.side_effect = jql_error
    else:
        client.jql.return_value = {"issues": issues or []}
    client.create_issue.return_value = {"key": "PROJ-2", "id": "1"}
    return client


def _create(client, *extra, flags=()):
    return run_cli(_create_mod, [*flags, "issue", "PROJ", NEW_SUMMARY, "--type", "Bug", *extra], client)[0]


class TestTerms:
    def test_real_case_terms_keep_the_distinctive_words(self):
        terms = duplicates.extract_terms(NEW_SUMMARY)
        assert {"redirect_uri_mismatch", "google", "academy"} <= set(terms)

    def test_real_case_terms_drop_stopwords_and_short_words(self):
        terms = duplicates.extract_terms(NEW_SUMMARY)
        assert "with" not in terms
        assert not set(terms) & duplicates.STOPWORDS
        assert all(len(term) >= duplicates.MIN_LENGTH for term in terms)

    def test_terms_are_unique_lowercase_and_skip_numbers(self):
        assert duplicates.extract_terms("Update Moodle 2026 moodle MOODLE über Über") == ["update", "moodle"]

    def test_terms_are_capped(self):
        summary = " ".join(f"word{n:02d}" for n in range(30))
        assert len(duplicates.extract_terms(summary)) == duplicates.MAX_TERMS

    def test_real_case_query_would_match_the_existing_issue(self):
        terms = duplicates.extract_terms(NEW_SUMMARY)
        jql = duplicates.build_jql(terms)
        shared = set(terms) & set(duplicates.extract_terms(EXISTING_SUMMARY))
        assert {"redirect_uri_mismatch", "google", "academy"} <= shared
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

    def test_fetch_covers_the_measured_real_case(self):
        # 108 open issues matched NEW_SUMMARY's terms on 2026-12-09; the best
        # hit after the top one was the 59th newest.
        assert duplicates.FETCHED >= 108

    def test_summary_without_terms_does_not_search(self):
        client = _client([])
        assert duplicates.find_possible_duplicates(client, "Fix it on the box") == ([], 0)
        client.jql.assert_not_called()

    def test_matches_beyond_the_fetch_are_counted(self):
        client = _client([_issue("OTHER-1", EXISTING_SUMMARY)])
        client.jql.return_value["total"] = duplicates.FETCHED + 7
        _, unranked = duplicates.find_possible_duplicates(client, NEW_SUMMARY)
        assert unranked == duplicates.FETCHED + 6


class TestRanking:
    def test_duplicate_outranks_newer_noise(self):
        noise = [
            _issue(f"NOISE-{n}", f"Update lufox host {n}", created="2026-12-09T20:30:00.000+0000") for n in range(6)
        ]
        hits = duplicates.rank_hits(
            duplicates.extract_terms(NEW_SUMMARY), [*noise, _issue("OTHER-1", EXISTING_SUMMARY)]
        )
        assert hits[0]["key"] == "OTHER-1"

    def test_one_shared_word_is_not_a_hit(self):
        # 2026-12-09: all five hits for a real summary shared one word ("lufox")
        terms = duplicates.extract_terms(NEW_SUMMARY)
        noise = [_issue(f"NOISE-{n}", f"Update lufox host {n}") for n in range(6)]
        hits = duplicates.rank_hits(terms, [*noise, _issue("OTHER-1", EXISTING_SUMMARY)])
        assert [hit["key"] for hit in hits] == ["OTHER-1"]

    def test_two_shared_words_are_a_hit(self):
        terms = duplicates.extract_terms(NEW_SUMMARY)
        issues = [_issue("A-1", "Google Workspace on lufox.de")]
        assert [hit["key"] for hit in duplicates.rank_hits(terms, issues)] == ["A-1"]

    def test_noise_fills_the_list_up_to_the_limit(self):
        terms = duplicates.extract_terms(NEW_SUMMARY)
        noise = [_issue(f"N-{n}", f"Academy lufox host {n}") for n in range(8)]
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
        assert f"OTHER-1 [Open] {EXISTING_SUMMARY} (created 2026-12-09 20:28)" in result.stderr
        names = [call[0] for call in client.method_calls]
        assert names.index("jql") < names.index("create_issue")

    def test_unranked_matches_are_named(self):
        client = _client([_issue("OTHER-1", EXISTING_SUMMARY)])
        client.jql.return_value["total"] = 300
        result = _create(client)
        assert result.exit_code == 0, result.output
        assert f"(299 older matches not ranked: only the newest {duplicates.FETCHED} were fetched)" in result.stderr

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
            {"key": "OTHER-1", "status": "Open", "summary": EXISTING_SUMMARY, "created": "2026-12-09T20:28:47.000+0000"}
        ]
        assert "duplicate_check_error" not in data

    def test_no_hits_is_an_empty_list(self):
        data = self._json(_client([]))
        assert data["possible_duplicates"] == []

    def test_failure_is_null_with_an_error_field(self):
        data = self._json(_client(jql_error=RuntimeError("search down")))
        assert data["possible_duplicates"] is None
        assert data["duplicate_check_error"] == "RuntimeError"

    def test_flag_leaves_both_fields_out(self):
        data = self._json(_client([]), "--no-duplicate-check")
        assert "possible_duplicates" not in data
        assert "duplicate_check_error" not in data
