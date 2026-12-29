# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: Lufox Digital GmbH

"""Search for possible duplicates before an issue is created.

The same failure is easily filed twice, in two projects and in other words:
"Google sign-in on shop.example.org fails with redirect_uri_mismatch" and
"Shop: Google login fails with redirect_uri_mismatch after example.org move".

:func:`find_possible_duplicates` takes the distinctive words of the new
summary, searches every project for recent open issues containing any of them,
and ranks the hits by how many of those words their summary shares. It only
reads; the caller decides what to print and never blocks the create on it.
"""

import re
from contextlib import contextmanager

from urllib3.util.retry import Retry

from lib.client import LazyJiraClient
from lib.jql import jql_escape

DAYS = 14
SHOWN = 5
# The OR of single words matches many issues, and the relevant one can be far
# down in a list sorted by date. So fetch many, rank by shared words, show the
# best few, and report when older matches were left out.
FETCHED = 200
MAX_TERMS = 10
# A hit must share this many terms (or all of them, for a shorter summary).
# One shared word is noise: a product or domain name occurs in many issues.
MIN_SHARED = 2
MIN_LENGTH = 4
# Seconds for a request of this search, sent once (up to three times when Jira
# loses the login). The client's usual 30 seconds,
# three retries and a server's Retry-After can keep a create waiting for minutes,
# longer than a caller may wait, and the issue would never be created.
TIMEOUT = 10


class NoSearchTermsError(ValueError):
    """The summary holds no distinctive word, so nothing was searched."""


_WORD_RE = re.compile(r"\w+")

# English and German function words. Words shorter than MIN_LENGTH are dropped
# by length already. Includes the Lucene English stop words
# Jira's index drops, so a query never consists of a word Jira ignores.
STOPWORDS = frozenset(
    """
    about above after again against also been before being below between both
    cannot could does doing down during each from further have having here into
    more most must only other over same should some such than that their theirs
    them then there these they this those through under until upon very were
    what when where which while whom will with within without would your yours
    aber alle allem allen aller alles also anders auch beim bereits beide bitte
    dann dass dein deine dem den denn deren dessen dies diese diesem diesen
    dieser dieses doch dort durch eine einem einen einer eines etwa euch eure
    für gegen hatte hätte hier ihre ihrem ihren ihrer immer jede jedem jeden
    jeder jedes jetzt kann kein keine keinem keinen keiner können machen mehr
    mein meine mich mit muss müssen nach nicht noch nur oder ohne schon sehr
    sein seine selbst sich sind sollte sowie über unter vom von vor wann warum
    was weil welche welchem welchen welcher welches wenn werden wird wieder wir
    wurde wurden zum zur zwischen
    """.split()
)


def _words(text: str) -> list[str]:
    """Lowercased word tokens. ``\\w`` keeps underscores and umlauts in a word."""
    return _WORD_RE.findall(text.lower())


def extract_terms(summary: str, max_terms: int = MAX_TERMS) -> list[str]:
    """The distinctive words of ``summary``, in order, without repeats.

    Drops words shorter than MIN_LENGTH characters, stop words and pure
    numbers (version strings split into numbers). A token such as
    ``redirect_uri_mismatch`` stays whole; ``shop.example.org`` splits.
    """
    terms: list[str] = []
    for word in _words(summary):
        if len(word) < MIN_LENGTH or word in STOPWORDS or word.isdigit() or word in terms:
            continue
        terms.append(word)
    return terms[:max_terms]


def build_jql(terms: list[str], days: int = DAYS) -> str:
    """JQL for open issues of all projects created in the last ``days`` days containing any term.

    Each term is a run of word characters, so it holds no Lucene operator; it
    is still escaped for the JQL string literal.
    """
    if not terms:
        raise ValueError("no search terms")
    text = " OR ".join(f'text ~ "{jql_escape(term)}"' for term in terms)
    return f"created >= -{days}d AND statusCategory != Done AND ({text}) ORDER BY created DESC"


def _is_family(issue: dict, parent: str | None) -> bool:
    """Whether ISSUE is the parent of the new sub-task or another sub-task of it."""
    if not parent:
        return False
    own_parent = (issue.get("fields") or {}).get("parent") or {}
    return parent.upper() in (issue.get("key"), own_parent.get("key"))


def _hit(issue: dict) -> dict:
    fields = issue.get("fields") or {}
    return {
        "key": issue.get("key"),
        "status": (fields.get("status") or {}).get("name"),
        "summary": fields.get("summary") or "",
        "created": fields.get("created"),
    }


def rank_hits(terms: list[str], issues: list, limit: int = SHOWN) -> list[dict]:
    """The ``limit`` hits whose summaries share the most terms; ties keep the search order (newest first).

    A hit sharing fewer than MIN_SHARED terms (or fewer than all terms, when
    the summary has fewer) is dropped.
    """
    wanted = set(terms)
    floor = min(MIN_SHARED, len(wanted))
    hits = [_hit(issue) for issue in issues if isinstance(issue, dict)]
    scored = [(len(wanted & set(_words(hit["summary"]))), n, hit) for n, hit in enumerate(hits)]
    scored = [item for item in scored if item[0] >= floor]
    scored.sort(key=lambda item: (-item[0], item[1]))
    return [hit for _, _, hit in scored[:limit]]


@contextmanager
def _short_request(client):
    """Limit each request of the search to TIMEOUT seconds, without retries of a slow or busy server."""
    if isinstance(client, LazyJiraClient):
        client = client._ensure_client()
    adapters = list(client._session.adapters.values())
    policies = [adapter.max_retries for adapter in adapters]
    timeout, retry_with_header = client.timeout, getattr(client, "retry_with_header", True)
    client.timeout = TIMEOUT
    # The library repeats a request itself when the answer has a Retry-After.
    client.retry_with_header = False
    for adapter in adapters:
        adapter.max_retries = Retry(0, read=False)
    try:
        yield
    finally:
        client.timeout = timeout
        client.retry_with_header = retry_with_header
        for adapter, policy in zip(adapters, policies, strict=True):
            adapter.max_retries = policy


def find_possible_duplicates(client, summary: str, parent: str | None = None) -> tuple[list[dict], bool]:
    """Search and rank. Returns the hits and whether older matches were left out.

    With ``parent``, the parent issue and its sub-tasks are no hits. Raises
    NoSearchTermsError when the summary has no distinctive word, and on any
    search failure or a response without an issue list, so the caller can tell
    "searched, nothing found" from "did not search".
    """
    terms = extract_terms(summary)
    if not terms:
        raise NoSearchTermsError("the summary has no distinctive word")
    with _short_request(client):
        result = client.jql(build_jql(terms), fields=["summary", "status", "created", "parent"], limit=FETCHED)
    issues = result.get("issues") if isinstance(result, dict) else None
    if not isinstance(issues, list):
        raise TypeError(f"unexpected search response: {type(result).__name__}")
    total = result.get("total")
    truncated = isinstance(total, int) and total > len(issues)
    return rank_hits(terms, [i for i in issues if isinstance(i, dict) and not _is_family(i, parent)]), truncated


def format_hits(hits: list[dict], truncated: bool = False) -> list[str]:
    """The text block: a header, one line per hit, and a note when older matches were left out."""
    lines = []
    if hits:
        lines.append(f"Possible duplicates (created in the last {DAYS} days, not done):")
    for hit in hits:
        created = (hit.get("created") or "?")[:16].replace("T", " ")
        lines.append(f"  {hit['key']} [{hit.get('status') or '?'}] {hit['summary']} (created {created})")
    if truncated:
        lines.append(f"Duplicate check: only the newest {FETCHED} matches were compared, older ones were not")
    return lines
