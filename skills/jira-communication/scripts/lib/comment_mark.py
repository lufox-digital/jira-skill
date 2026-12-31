# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: Lufox Digital GmbH
"""A mark on each comment that these scripts write.

A person and an agent often use the same Jira account. The author field is then
the same for both, so a comment of the person looks like one of the agent. The
mark is a comment property: the web page of Jira does not show it, only the REST
API returns it. Setting it changes neither the comment nor the date of the issue.
"""

MARK_KEY = "jira-skill"
MARK_VALUE = {"tool": "jira-comment.py"}


def set_mark(client, comment_id: str) -> None:
    client.put(f"rest/api/2/comment/{comment_id}/properties/{MARK_KEY}", data=MARK_VALUE)


def has_mark(comment: dict) -> bool:
    """Whether the comment has the mark. Without ``expand=properties`` Jira does not send it."""
    return any(entry.get("key") == MARK_KEY for entry in comment.get("properties") or [])
