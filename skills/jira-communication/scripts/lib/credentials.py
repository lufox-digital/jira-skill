# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: Lufox Digital GmbH

"""Find values in a text that look like a credential, and mask them.

A value counts for one of three reasons:

1. Its format is that of a known token: a GitHub, GitLab, Slack, AWS, Vault, npm
   or Google key, a JSON web token, a private key.
2. It stands where a credential stands: after "Bearer" or "Basic" in a header, or
   between user name and host in an address.
3. A label names it ("Passwort: …", "api_key=…", "|Password|…|") and it does not
   read like a word, a name, a path, a variable or code.

A long hexadecimal text without a label is no reason: it is a commit or a digest
most of the time. So a credential without a label and of no known format passes.
"""

import re
from collections.abc import Iterator
from dataclasses import dataclass

# Longest part of a value after a label that is read.
_MAX_VALUE = 1024
_MIN_VALUE = 8

_FORMATS = [
    ("GitHub token", r"gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,}"),
    ("GitLab token", r"gl(?:pat|dt|rt|cbt|ptt|ft)-[A-Za-z0-9_.-]{20,}"),
    ("Slack token", r"xox[abeoprs]-[A-Za-z0-9-]{16,}"),
    ("AWS access key", r"(?:AKIA|ASIA)[A-Z0-9]{16}(?![A-Za-z0-9])"),
    ("Vault token", r"hv[sbr]\.[A-Za-z0-9_-]{20,}"),
    ("npm token", r"npm_[A-Za-z0-9]{36}"),
    ("Google API key", r"AIza[A-Za-z0-9_-]{35}"),
    ("API key", r"sk-[A-Za-z0-9_-]{32,}"),
    ("JSON web token", r"eyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"),
]
_FORMAT_RES = [(kind, re.compile(rf"(?<![A-Za-z0-9])(?:{pattern})")) for kind, pattern in _FORMATS]
_HEADER_RES = [
    ("bearer token", re.compile(r"\bbearer[ \t]+([A-Za-z0-9._~+/=-]{20,})", re.IGNORECASE)),
    (
        "basic auth",
        re.compile(r"\bauthorization[\"']?[ \t]*[:=][ \t]*[\"']?basic[ \t]+([A-Za-z0-9+/=]{8,})", re.IGNORECASE),
    ),
]
_ADDRESS_RE = re.compile(r"(?<![A-Za-z0-9])[A-Za-z][A-Za-z0-9+.-]{1,20}://[^\s/:@]{0,100}:([^\s/@]{1,200})@")
_KEY_BEGIN_RE = re.compile(r"-----BEGIN [A-Z ]{0,30}PRIVATE KEY(?: BLOCK)?-----")
_KEY_END_RE = re.compile(r"-----END [A-Z ]{0,30}PRIVATE KEY(?: BLOCK)?-----")

# printable() of jira-feedback.py drops the first group, and nobody sees the second.
_INVISIBLE_RE = re.compile(
    r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]|\r(?!\n)|[\u00ad\u200b-\u200f\u202a-\u202e\u2060-\u2069\ufeff]"
)

_BLOCK = r"\{(?:noformat|code)[^}\n]{0,40}\}"
_QUOTE = rf"(?:{_BLOCK}|\{{\{{|[ \t\u00a0\"'`*\\]){{0,8}}"
_LABEL = (
    r"(?P<label>passwor[dt]|passwd|kennwort|passphrase|passcode|(?<![a-z$])p(?:wd?|ass)(?![a-z])"
    r"|(?:api|access|private|secret)[-_ ]?key|secret|token)"
    r"\d?[\"'`*\])}\\]{0,3}"
)
_VALUE = rf"(?P<value>[^\s|]{{1,{_MAX_VALUE}}})"
_LABEL_RE = re.compile(
    _LABEL
    # "Password (new)", "Passwort für admin", "Passwort wie früher"
    + r"(?P<gap>[ \t]\([^()\n]{1,30}\)|(?:[ \t][\w@.-]{1,40}){1,4})?"
    + r"[ \t]*(?:=>|:=|(?P<cell>(?::[*_]?[ \t]*)?\|{1,2})|[:=])"
    + rf"{_QUOTE}(?:(?:\r?\n[ \t]*){{1,3}}(?:{_BLOCK}[ \t]*\r?\n[ \t]*)?{_QUOTE})?"
    + _VALUE,
    re.IGNORECASE,
)
# "Das Passwort lautet …", "The password for admin is …"
_VERB_RE = re.compile(
    _LABEL + r"(?P<gap>(?:[ \t][\w@.-]{1,40}){1,3}?)?[ \t]+(?:lautet|ist|is):?[ \t]+" + _QUOTE + _VALUE,
    re.IGNORECASE,
)

_PLACEHOLDER_RE = re.compile(
    r"changeme|example|placeholder|dummy|your[-_]|xxxx|\*\*\*|\.\.\.|…|\[masked"
    r"|^[a-z:/._-]*#[a-z_-]*(?:password|secret|token|key)\d*$"
    r"|^(?:[@+\\\"']*\$(?:\$?[A-Za-z_{(]|\d(?![\w$]))|%[A-Za-z_]+[%(]|[<{\[]|--|(?:arn|urn|vault):|![A-Za-z]+$)",
    re.IGNORECASE,
)
# Part of a readable name: "session2", "getSecret", "RS256", "argon2id", "90", "15min".
# No text fits two of the alternatives: a repeated part would take exponential time then.
_PART = r"(?:[A-Za-zäöüß][a-zäöüß]*(?:[A-Z][a-zäöüß]+)*(?:\d{1,3}[a-z]{0,2})?|[A-Z]{2,}\d{0,3}|\d{1,3}[a-z]{0,4})"
_NAME_RE = re.compile(rf"[~./$]{{0,3}}{_PART}(?:(?:[-_./\\,:=+]|::|->|\?\.){_PART})*/?")
# "hash(", "bin2hex(random_bytes(", "(string)(", "os.environ[", and parts of a regular expression.
_CODE_RE = re.compile(
    r"^(?:\((?:string|int|bool|array)\))?\$?(?=[a-z0-9_]+[(\[]|[A-Z]{3,}\d*[(\[]|[^(\[]*[A-Za-z][a-z]{2})"
    r"(?:[a-z]++|[A-Z]++|\d{1,3}(?!\d)|[_.$:>\\-])*+[(\[](?![^\"'$)\]A-Za-z_\\\d]|\d{1,4}[^),\d]|\d{5})"
    r"|\\[swdbS][*+)]|\[\[:|\[\^|\[\w-\w|\.[*+]|\(\$"
)
# "/etc/app", "kv/data/app1/db", also with a field: "kv/app1#password".
_PATH_RE = re.compile(
    rf"(?:[~.]?/|{_PART}/[\w.-]+/)[\w./-]*(?:#[A-Za-z_-]+)?"
    rf"|{_PART}(?:[-_.]{_PART})*/[\w.-]+#[A-Za-z_-]+"
)
_OTHER_RE = re.compile(
    r"\d{4}-\d{2}-\d{2}(?:T.*)?"  # date
    r"|[A-Z][A-Z0-9_]+-\d+"  # issue key
    r"|(?i:argon2|base(?:32|58|64)|oauth2|pbkdf2)[A-Za-z-]*"  # algorithm
    r"|[\w.+-]+@[\w-]+\.[\w.-]+"  # mail address
    r"|[A-Za-z][A-Za-z0-9+.-]*://.*"  # address, which has a check of its own
)
# The length of a commit, short or full, or of a digest.
_COMMIT_RE = re.compile(r"[0-9a-f]{7,12}|[0-9a-f]{40}|[0-9a-f]{64}")


@dataclass(frozen=True)
class Finding:
    """Where a value stands and what it looks like, without the value itself."""

    line: int
    kind: str
    start: int
    end: int

    def __str__(self) -> str:
        return f"line {self.line}: {self.kind}"


def _looks_secret(value: str) -> bool:
    if len(value) < _MIN_VALUE or not re.search(r"[A-Za-z]", value):
        return False
    if not re.search(r"\d", value) and not re.search(r"[!#$%§~^*]", value[1:-1]):
        return False
    if _PLACEHOLDER_RE.search(value) or _OTHER_RE.fullmatch(value) or _CODE_RE.search(value):
        return False
    if len(value) < 200 and (_PATH_RE.fullmatch(value) or _NAME_RE.fullmatch(value)):
        # One word with a number can be a password. A name such as "csrfToken2" is none.
        joined = re.search(r"[-_./\\>:,=+]", value.strip("./~$"))
        named = re.search(r"pass|secret|token|key", value, re.IGNORECASE) and not re.search(r"\d[a-z]", value)
        return not joined and not named
    return True


def _strip_closing(value: str) -> str:
    """Drop the markup, quotes and punctuation that end the sentence, not the value."""
    while True:
        shorter = value.rstrip("}]\"'`*,;:.…)\\").removesuffix("{noformat").removesuffix("{code")
        if shorter == value:
            return value
        value = shorter


def _end_of(text: str, found: re.Match[str], value: str) -> int:
    """Return the end of the value in the text.

    The pattern reads only the first part of a very long value. It goes on to the next space or "|".
    """
    end = found.start("value") + len(value)
    if len(found["value"]) == _MAX_VALUE and value == _strip_closing(found["value"]):
        end += len(re.split(r"[\s|]", text[end:], maxsplit=1)[0])
    return end


def _secret_in(text: str, found: re.Match[str]) -> str:
    """Return the part of the match that looks like a credential, or an empty text.

    What follows the value in the same piece of text says nothing about it:
    "example" in `"password": "…","example": "…"` or in `?token=…&redirect=example`.
    """
    start, value = found.start("value"), found["value"]
    quote = text[start - 1]
    if quote in "\"'`":
        escaped = text[start - 2 : start - 1] == "\\"
        value = re.split(rf"\\{quote}" if escaped else rf"(?<!\\){quote}", value, maxsplit=1)[0]
    elif text[max(0, found.start() - 1) : found.start()] in ("?", "&"):
        # "#" ends the query of an address, but can be a sign of a password elsewhere.
        piece = re.split(r"\s", text[max(0, found.start() - _MAX_VALUE) : found.start()])[-1]
        value = re.split(r"[&#]" if "://" in piece else "&", value, maxsplit=1)[0]
    # A password can hold such a sign itself, so the whole value comes first.
    for candidate in (value, re.split(r"[\"'`&<>,;]", value, maxsplit=1)[0]):
        candidate = _strip_closing(candidate)
        if _looks_secret(candidate) and not (found["gap"] and _COMMIT_RE.fullmatch(candidate)):
            return candidate
    return ""


def _kind(label: str) -> str:
    label = label.lower()
    if "key" in label:
        return "key"
    return label if label in ("secret", "token") else "password"


def _labelled(text: str) -> Iterator[tuple[int, int, str]]:
    position = 0
    while found := _LABEL_RE.search(text, position):
        start = found.start("value")
        # "|" separates only in a row of a table, not in "password|secret|token".
        row = text[text.rfind("\n", 0, found.start()) + 1 : found.start()].lstrip().startswith("|")
        # After more words, only ": " or a cell without them leads to the value.
        separated = text[start - 1] not in ":=|" and not found["cell"] if found["gap"] else row or not found["cell"]
        if separated and (value := _secret_in(text, found)):
            position = _end_of(text, found, value)
            yield start, position, _kind(found["label"])
        else:
            # The rejected text can hold a label itself, as in "Token: see token=…".
            position = start


def _after_verb(text: str) -> Iterator[tuple[int, int, str]]:
    for found in _VERB_RE.finditer(text):
        if value := _secret_in(text, found):
            yield found.start("value"), _end_of(text, found, value), _kind(found["label"])


def _private_keys(text: str) -> Iterator[tuple[int, int, str]]:
    position = 0
    while begin := _KEY_BEGIN_RE.search(text, position):
        end = _KEY_END_RE.search(text, begin.end())
        position = end.end() if end else len(text)
        yield begin.start(), position, "private key"


def _spans(text: str) -> Iterator[tuple[int, int, str]]:
    yield from _private_keys(text)
    for kind, pattern in _FORMAT_RES:
        for found in pattern.finditer(text):
            value = found[0].rstrip(".")
            if not _PLACEHOLDER_RE.search(value):
                yield found.start(), found.start() + len(value), kind
    for kind, pattern in _HEADER_RES:
        for found in pattern.finditer(text):
            value = found[1].rstrip(".")
            if re.search(r"\d", value) and not _PLACEHOLDER_RE.search(value):
                yield found.start(1), found.start(1) + len(value), kind
    for found in _ADDRESS_RE.finditer(text):
        if _looks_secret(found[1]):
            yield found.start(1), found.end(1), "password in an address"
    yield from _labelled(text)
    yield from _after_verb(text)


def find_credentials(text: str) -> list[Finding]:
    """Return every value that looks like a credential, in the order of the text.

    The text is searched twice when it holds characters that nobody sees: as it is, and
    without them, because a label or a value reads as usual then. The places are those
    of the given text.
    """
    merged: list[tuple[int, int, str]] = []
    spans = list(_spans(text))
    if hidden := {found.start() for found in _INVISIBLE_RE.finditer(text)}:
        places = [place for place in range(len(text)) if place not in hidden]
        visible = "".join(text[place] for place in places)
        spans += [(places[start], places[end - 1] + 1, kind) for start, end, kind in _spans(visible)]
    for start, end, kind in sorted(spans, key=lambda span: span[:2]):
        if merged and start < merged[-1][1]:
            first, last, name = merged[-1]
            merged[-1] = (first, max(last, end), name)
        else:
            merged.append((start, end, kind))
    return [Finding(text.count("\n", 0, start) + 1, kind, start, end) for start, end, kind in merged]


def mask_credentials(text: str) -> str:
    """Return the text with "[masked: <kind>]" in the place of each such value.

    A question mark at its end stays: it mostly ends the sentence, and a question
    without it is no question any more.
    """
    parts, position = [], 0
    for finding in find_credentials(text):
        parts += [text[position : finding.start], f"[masked: {finding.kind}]"]
        position = finding.end - (text[finding.end - 1] == "?")
    return "".join([*parts, text[position:]])
