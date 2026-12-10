# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: Lufox Digital GmbH

"""Search for possible duplicates before an issue is created.

On 2026-12-09 an agent created "Google sign-in on academy.lufox.de fails with
redirect_uri_mismatch" two minutes after a colleague had filed "Academy: Google
login fails with redirect_uri_mismatch after lufox.de move" in another
project, because nothing searched before the create.

:func:`find_possible_duplicates` takes the distinctive words of the new
summary, searches every project for recent open issues containing any of them,
and ranks the hits by how many of those words their summary shares. It only
reads; the caller decides what to print and never blocks the create on it.
"""

import re

from lib.jql import jql_escape

DAYS = 14
SHOWN = 5
# The OR of single words matches a lot: 108 open issues in 14 days for the
# summary in the module docstring on jira.lufox.de, 2026-12-09. The newest five
# were noise, and an issue sharing two words was the 59th newest, so a fetch
# of 50 missed it. Fetch enough to cover such a result, rank by shared words,
# show the best few, and report what was left unranked.
FETCHED = 200
MAX_TERMS = 10
# A hit must share this many terms (or all of them, for a shorter summary).
# One shared word was noise on 2026-12-09: all five hits for a new summary
# shared only one word, mostly "lufox" from the domain move, while the real
# duplicate shared five.
MIN_SHARED = 2
MIN_LENGTH = 4

_WORD_RE = re.compile(r"\w+")

# English and German function words of MIN_LENGTH or more characters. Shorter
# words are dropped by length already. Includes the Lucene English stop words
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
    ``redirect_uri_mismatch`` stays whole; ``academy.lufox.de`` splits.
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


def find_possible_duplicates(client, summary: str) -> tuple[list[dict], int]:
    """Search and rank. Returns the hits and how many matches were not fetched.

    No distinctive word in the summary means no search: ``([], 0)``. Raises
    on any search failure or on a response without an issue list, so the
    caller can tell "searched, nothing found" from "did not search".
    """
    terms = extract_terms(summary)
    if not terms:
        return [], 0
    result = client.jql(build_jql(terms), fields=["summary", "status", "created"], limit=FETCHED)
    issues = result.get("issues") if isinstance(result, dict) else None
    if not isinstance(issues, list):
        raise TypeError(f"unexpected search response: {type(result).__name__}")
    total = result.get("total")
    unranked = total - len(issues) if isinstance(total, int) and total > len(issues) else 0
    return rank_hits(terms, issues), unranked


def format_hits(hits: list[dict], unranked: int = 0) -> list[str]:
    """The text block: a header, one line per hit, and a note on unranked matches; nothing for no hits."""
    if not hits:
        return []
    lines = [f"Possible duplicates (created in the last {DAYS} days, not done):"]
    for hit in hits:
        created = (hit.get("created") or "?")[:16].replace("T", " ")
        lines.append(f"  {hit['key']} [{hit.get('status') or '?'}] {hit['summary']} (created {created})")
    if unranked:
        lines.append(f"  ({unranked} older matches not ranked: only the newest {FETCHED} were fetched)")
    return lines
