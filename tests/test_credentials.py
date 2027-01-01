# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: Lufox Digital GmbH

"""What counts as a credential in a comment, and what the two scripts do with it.

The values are made up. Those in a known token format are put together at run
time, so that a secret scanner does not report this file.
"""

import json
import time

import click.testing
import pytest
from conftest import load_script, make_mock_client, run_cli
from lib.credentials import find_credentials, mask_credentials

WORD = "Kr7" + "nQ2" + "vXw9"
SIGNS = "Tulpe" + "!" + "Regen" + "#" + "Dach"
LONG = "a1B2c3D4" * 6
COMMIT = "48f0487f" + "86971883cdec82054acd3eacaebfd82b"

REFUSED = {
    "German label": f"Passwort: {WORD}",
    "value without a digit": f"Kennwort: {SIGNS}",
    "bold label in wiki markup": f"*Passwort:* {WORD}",
    "value in monospace": f"Passwort: {{{{{WORD}}}}}",
    "value in a noformat block": f"Passwort:\n{{noformat}}\n{WORD}\n{{noformat}}",
    "value on the next line": f"Password:\n{WORD}",
    "table row": f"|Passwort|{WORD}|",
    "table row with a heading cell": f"||Password||{WORD}||",
    "table row with a colon in the label cell": f"|Passwort:|{WORD}|",
    "table row with a colon in the heading cell": f"||Password: || {WORD} ||",
    "table row with a bold label and a colon": f"|*Passwort:*|{WORD}|",
    "table row with a colon after a bold label": f"|*Passwort*:|{WORD}|",
    "sentence with a value of many signs": "Mit demselben Passwort wie früher: " + "Uvw(47" + "&3k*m5!8rrT",
    "label with an owner": f"Passwort für admin: {WORD}",
    "label with a note": f"Password (new): {WORD}",
    "short label": f"User: anna / PW: {WORD}",
    "Windows line ends": f"Passwort:\r\n{WORD}\r\n",
    "Windows line ends in a block": f"Passwort:\r\n{{noformat}}\r\n{WORD}\r\n{{noformat}}",
    "hexadecimal key after more words": "API key for prod: " + "5f4dcc3b" * 4,
    "label with a verb": f"Das Passwort ist {WORD}.",
    "verb before another label": f"Das Passwort ist {WORD}: bitte ändern",
    "verb before more text with a colon": f"The password for admin is {WORD} until user: anna",
    "sign before a label word": "Passwort: " + "Kr7n#Turk" + "ey22",
    "short variable": f"DB_PASS={WORD}",
    "protected space": f"Passwort:\u00a0{WORD}",
    "private key without an end": "-----BEGIN RSA " + f"PRIVATE KEY-----\nProc-Type: 4,ENCRYPTED\n\n{LONG}",
    "word with a digit for a letter": "Password: Pas" + "sw0rd",
    "word with a number": "Passwort: Som" + "mer12",
    "German verb": f"Das Passwort lautet {WORD}",
    "environment variable": f"DB_PASSWORD={WORD}",
    "quoted value in YAML": f'client_secret: "{WORD}"',
    "PHP array": f"'password' => '{WORD}',",
    "API key": f"API-Key: {WORD}",
    "hexadecimal token": "token=" + "5f4dcc3b" * 4,
    "UUID as a token": "Token: 1b9d6bcd-" + "bbfd-4b2d-9b5d-ab8dfbbd4bed",
    "parameter of an address": f"https://example.org/hook?token={WORD}",
    "address with a password": f"https://deploy:{WORD}@example.org/repo.git",
    "bearer header": f"Authorization: Bearer {LONG}",
    "basic header": "Authorization: Basic " + "YW5uYTpL" + "cjduUTJ2WHc5",
    "GitHub token": "gh" + f"p_{LONG[:36]}",
    "GitLab token": "glp" + f"at-{LONG[:20]}",
    "Slack token": "xox" + f"b-{LONG[:24]}",
    "AWS access key": "AK" + "IAQ7RT5WXK2MNP4LZD",
    "Vault token": "hv" + f"s.{LONG[:24]}",
    "JSON web token": "ey" + f"J{LONG[:20]}.ey" + f"J{LONG[:20]}.{LONG[:20]}",
    "example beside a quoted value": f'password: "{SIGNS}","example": "..."',
    "example beside a value in escaped JSON": f'{{\\"password\\":\\"{WORD}\\",\\"note\\":\\"example\\"}}',
    "example beside a value in an address": f"https://host.test/cb?token={WORD}&redirect=example",
    "example after a comma": f"password={WORD},mode=example",
    "example after a tag": f"Passwort: {WORD}<br>example",
    "example before the value": f'"password":"example","token":"{WORD}"',
    "bearer header with dots at the end": f"Authorization: Bearer {LONG}...",
    "label with dots at the end": f"token: {WORD}...",
    "GitLab token with dots at the end": "glp" + f"at-{LONG[:20]}...",
    "address with an empty user name": f"redis://:{WORD}@cache.test:6379",
    "control character in the label": f"pass\x07word: {WORD}",
    "carriage return in the label": f"pass\rword: {WORD}",
    "invisible character in the label": f"pass\u200bword: {WORD}",
    "control character in the value": f"Passwort: {WORD[:4]}\x07{WORD[4:]}",
    "invisible character before a token": "abc\u200bgh" + f"p_{LONG[:36]}",
    "invisible character after a token": "AK" + "IAQ7RT5WXK2MNP4LZD\x07Z9",
    "number sign after an ampersand outside of an address": f"user=anna&password={WORD[:3]}#{WORD}",
    "signs after an ampersand outside of an address": f"user=anna&password={SIGNS}",
    "fragment of an address": f"https://host.test/cb?a=1&token={WORD}#example",
    "empty line below the label": f"Password:\n\n{WORD}",
    "two empty lines below the label": f"Passwort:\r\n\r\n\r\n{WORD}",
    "private key": "-----BEGIN OPENSSH " + "PRIVATE KEY-----\n" + LONG + "\n-----END OPENSSH " + "PRIVATE KEY-----",
}

ACCEPTED = {
    "commit": "Fixed in 48f0487f86971883cdec82054acd3eacaebfd82b.",
    "short commit": "Fixed in 48f0487f.",
    "commit after the word token": f"The token for commit: {COMMIT}",
    "digest": "Image registry.example.org/app@sha256:" + "0f1e2d3c" * 8,
    "issue key after the label": "Token: PROJ-12345",
    "issue keys": "See PROJ-123 and OPS-4711.",
    "UUID without a label": "Request 1b9d6bcd-bbfd-4b2d-9b5d-ab8dfbbd4bed failed.",
    "place of the password": "Passwort: siehe Vault, Pfad kv/data/app1/db",
    "path as the value": "Secret: kv/data/app1/database",
    "name of a secret": "secret: app1-db-credentials",
    "mechanism": "Token: RS256-signed, password: sha256-hashed",
    "question about a password": "Password: does the reset of 2026-12-31 work for user42?",
    "sentence about a password": "The password reset works again since version 13.4.42.",
    "German sentence": "Das Passwort wurde am 31.12.2026 geändert.",
    "date": "Token: 2026-12-31T10:00:00Z",
    "number": "max_token: 128000000",
    "variable in a shell": 'curl -H "Authorization: Bearer $GITLAB_TOKEN" https://example.org',
    "variable in braces": "password=${DB_PASSWORD_2}",
    "expression of a workflow": "token: ${{ secrets.DEPLOY_TOKEN_2 }}",
    "placeholder in angle brackets": "Password: <your-password-1>",
    "placeholder word": "password: changeme123",
    "example in a quoted value": 'password: "changeme123","user": "anna2"',
    "example in an address": "https://host.test/cb?token=example&build=anna2",
    "example in a bearer header": "Authorization: Bearer xxxxxxxxxxxxxxxxxxxxxxxx1...",
    "address with an empty user name": "redis://:password@cache.test:6379",
    "invisible character in a sentence": "The pass\u200bword reset works for user42.",
    "stars": "Passwort: ********",
    "call in PHP": "$token = hash('sha256', $value1);",
    "method call": "password = config.getSecret2()",
    "environment lookup": 'password = os.environ["DB_PASSWORD_2"]',
    "call with a number in its name": "$apiKey = bin2hex(random_bytes(32));",
    "short call with a number in its name": "$token = md5(time() . $user);",
    "method of a class": "$token = Uuid::v4()->toBase58();",
    "regular expression": r"rg -i '(password|secret|token)\s*=\s*[\"\x27][^\"]{8,}'",
    "file for a header": 'TOKEN=@"$1/token" run',
    "digest in a formula": "sharedSecret = SHA256(ephemeralKey1 || nonce)",
    "Symfony parameter": "secret: '%env(S3_SECRET)%'",
    "sentence in a table": "|The token for that comparison|sha256-v2x-prefix|",
    "description in a table with a colon": "|Token:|sha256-hashed value of PROJ-123|",
    "alternatives with a colon outside of a table": f"rg 'password:|token:|{WORD}'",
    "directory of a shell": "docker run -v $PWD:/app/src:ro example",
    "link after the label": "Token: [https://example.org/settings/tokens2]",
    "sentence with a date": "The password reset for all users: 2026-12-31T10:00, see PROJ-123",
    "sentence with a name": "Das Passwort liegt im Vault: kv/data/app1/database",
    "sentence with a commit": f"The token check is fixed: {COMMIT}",
    "limit": "Token limit: 128k/200k, token lifetime: 15min/30d",
    "algorithm": "Password hash: bcrypt/cost=12, password hash algorithm: argon2id, m=65536",
    "encoding": "Token format: base64url",
    "rules": "Password rules: a-z,A-Z,0-9",
    "selector": "Password field: input#password2",
    "sentence with is": "The token check is fixed, the password is sha256-hashed, the token is base64url",
    "commit after is": f"The token fix is {COMMIT}",
    "scopes": "Token scope: read:user,write:repo2",
    "version": "Token version: v2.4.1-rc.1+build.77",
    "type of a token": "Token type: urn:ietf:params:oauth:grant-type:jwt-bearer2",
    "pattern of a token": "Token pattern: glp" + "at-[0-9a-zA-Z_-]{20}",
    "address of a secret": "Secret: arn:aws:secretsmanager:eu-central-1:123456789012:secret:app1",
    "path with a field": "Secret: kv/data/app1/db#password, token: kv/shop2/ci#token, API key: kv/app1/mail#api_key",
    "field of a secret": "secret: vault:kv/app1#db_password",
    "result of a test": "PASS: tests/Unit/Login2Test.php",
    "property": "token: this.session2.token",
    "type annotation": "password: string|null, token: Optional[str]",
    "YAML tag": "token: !reference [.default, token]",
    "address with a port": "https://example.org:8443/path?x=1",
    "address of an example": "postgres://user:password@db:5432/app",
    "address with a mail address": "https://example.org/users/anna@example.org",
    "wiki code block": "{code:php}\nif ($password === '') {\n    return $this->token2;\n}\n{code}",
    "empty value": "Password:\n\nh3. Next steps for PROJ-12",
    "public key": "-----BEGIN PUBLIC KEY-----",
}


@pytest.mark.parametrize("text", REFUSED.values(), ids=REFUSED.keys())
def test_a_credential_is_found_and_masked(text):
    assert find_credentials(text)
    masked = mask_credentials(text)
    for value in (WORD, SIGNS, LONG[:20]):
        assert value not in masked
    assert "[masked: " in masked
    assert not find_credentials(masked)


@pytest.mark.parametrize("text", ACCEPTED.values(), ids=ACCEPTED.keys())
def test_other_text_is_left_alone(text):
    assert find_credentials(text) == []
    assert mask_credentials(text) == text


def test_the_text_around_the_value_stays():
    text = f"Hello,\n*Passwort:* {{{{{WORD}}}}}, valid until Friday.\nBye"
    assert mask_credentials(text) == "Hello,\n*Passwort:* {{[masked: password]}}, valid until Friday.\nBye"


def test_only_the_value_is_masked():
    assert (
        mask_credentials(f'password: "{SIGNS}","example": "..."') == 'password: "[masked: password]","example": "..."'
    )
    address = f"https://host.test/cb?token={WORD}&redirect=example"
    assert mask_credentials(address) == "https://host.test/cb?token=[masked: token]&redirect=example"
    assert mask_credentials(f"a\x07b pass\x07word: {WORD} c\x07d") == "a\x07b pass\x07word: [masked: password] c\x07d"


@pytest.mark.parametrize(
    "kind", ["GitHub token", "GitLab token", "Slack token", "AWS access key", "Vault token", "JSON web token"]
)
def test_a_token_of_a_known_format_is_masked_to_its_end(kind):
    assert mask_credentials(f"See {REFUSED[kind]} here") == f"See [masked: {kind}] here"


@pytest.mark.parametrize("text", ["token: {}", "|token|{}|", "The token is {}", 'token: "{}"'])
def test_a_very_long_value_is_masked_to_its_end(text):
    masked = mask_credentials(text.format(LONG * 30) + " and more")
    assert LONG[:8] not in masked
    assert masked.endswith(" and more")


def test_a_question_mark_at_the_end_of_the_sentence_stays():
    assert mask_credentials(f"Is it Passwort: {WORD}?\nYes?") == "Is it Passwort: [masked: password]?\nYes?"
    assert mask_credentials(f"password={WORD[:5]}?{WORD[5:]} is set") == "password=[masked: password] is set"


def test_the_finding_names_line_and_kind_but_not_the_value():
    (found,) = find_credentials(f"First line\nPasswort: {WORD}")
    assert (found.line, found.kind) == (2, "password")
    assert WORD not in str(found)


@pytest.mark.parametrize(
    "part",
    [
        "password",
        "password (",
        "token=",
        "a",
        "aB1-",
        "|token|",
        "|token:|",
        "Token: {{",
        "://a:",
        "-----BEGIN PRIVATE KEY-----",
    ],
)
def test_a_long_text_is_read_in_a_short_time(part):
    start = time.monotonic()
    find_credentials(part * (256 * 1024 // len(part)))
    assert time.monotonic() - start < 5


@pytest.mark.parametrize("part", ["A1-", "A-", "Ab1-", "a1-", "1a-", "AB1-", "AbCd/"])
@pytest.mark.parametrize("end", ["A1", "%", "#", "/"])
def test_a_value_of_many_parts_is_read_in_a_short_time(part, end):
    start = time.monotonic()
    find_credentials("token: " + part * (180 // len(part)) + end)
    assert time.monotonic() - start < 1


# ── jira-comment.py add and edit ─────────────────────────────────────────────

WRITES = {"add": ["add", "PROJ-1"], "edit": ["edit", "PROJ-1", "12345"]}


def write_comment(command, text, *options):
    client = make_mock_client()
    client.issue_add_comment.return_value = {"id": "10001"}
    client.issue_edit_comment.return_value = {"id": "12345"}
    argv = [*WRITES[command], text, "--no-verify-mentions", *options]
    result, client = run_cli(load_script("jira-comment", "workflow"), argv, client)
    return result, client.issue_add_comment.call_args_list + client.issue_edit_comment.call_args_list


@pytest.mark.parametrize("command", WRITES)
@pytest.mark.parametrize("options", [(), ("--dry-run",)])
def test_a_comment_with_a_credential_is_refused(command, options):
    result, sent = write_comment(command, f"Access is ready.\nPasswort: {WORD}", *options)
    assert result.exit_code == 1
    assert sent == []
    assert "line 2: password" in result.stderr
    assert "--force" in result.stderr
    assert WORD not in result.output


@pytest.mark.parametrize("command", WRITES)
def test_force_posts_it_with_a_warning(command):
    text = f"Passwort: {WORD}"
    result, sent = write_comment(command, text, "--force")
    assert result.exit_code == 0, result.output
    assert text in sent[0].args
    assert "line 1: password" in result.stderr
    assert WORD not in result.output


@pytest.mark.parametrize("command", WRITES)
def test_a_comment_without_a_credential_is_posted(command):
    result, sent = write_comment(command, "Fixed in 48f0487f86971883cdec82054acd3eacaebfd82b.")
    assert result.exit_code == 0, result.output
    assert len(sent) == 1
    assert "credential" not in result.stderr


@pytest.mark.parametrize(("options", "marks"), [((), 0), (("--force",), 1)])
def test_only_a_posted_comment_gets_the_mark(options, marks):
    client = make_mock_client()
    client.issue_add_comment.return_value = {"id": "10001"}
    argv = ["add", "PROJ-1", f"Passwort: {WORD}", "--no-verify-mentions", *options]
    run_cli(load_script("jira-comment", "workflow"), argv, client)
    assert client.issue_add_comment.call_count == marks
    assert client.put.call_count == marks


def test_a_credential_from_stdin_is_refused(monkeypatch):
    module, client = load_script("jira-comment", "workflow"), make_mock_client()
    monkeypatch.setattr(module, "LazyJiraClient", lambda **_: client)
    result = click.testing.CliRunner().invoke(module.cli, ["add", "PROJ-1", "-"], input=f"Passwort: {WORD}\n")
    assert result.exit_code == 1
    assert WORD not in result.output
    client.issue_add_comment.assert_not_called()


# ── jira-feedback.py ─────────────────────────────────────────────────────────


def comment(number, author, body):
    return {
        "id": str(number),
        "author": {"name": author, "key": author, "displayName": author},
        "created": f"2026-12-0{number}T10:00:00.000+0000",
        "body": body,
    }


def feedback(*options, bodies=(), summary=f"Login with Passwort: {WORD}"):
    comments = [
        comment(1, "me", f"Old one: token={WORD}"),
        comment(2, "anna", f"Now it is Passwort: {WORD}"),
        comment(3, "me", f"Changed to Passwort: {SIGNS}"),
        comment(4, "bob", f"Is Passwort: {SIGNS} still valid?"),
        *(comment(5 + number, author, body) for number, (author, body) in enumerate(bodies)),
    ]
    fields = {
        "summary": summary,
        "status": {"name": "Open"},
        "comment": {"comments": comments, "total": len(comments)},
    }
    client = make_mock_client(cloud=False)
    client.jql = lambda *_, **__: {"issues": [{"key": "PROJ-1", "fields": fields}], "total": 1}
    # The second read of --own-comments: the newer comment of "me" has the mark of jira-comment.py.
    marked = [c | {"properties": [{"key": "jira-skill"}] if c["id"] == "3" else []} for c in comments]
    client.get = lambda _path, params: {"comments": marked[params["startAt"] :], "total": len(marked)}
    client.myself = lambda: {"name": "me", "key": "me", "displayName": "Me Myself"}
    argv = ["project = PROJ", "--since", "2026-12-01", *options]
    result, _ = run_cli(load_script("jira-feedback", "utility"), argv, client)
    assert result.exit_code == 0, result.output
    return result


@pytest.mark.parametrize("option", [(), ("--json",)])
def test_the_feedback_shows_no_credential(option):
    output = feedback(*option).output
    assert "Now it is Passwort: [masked: password]" in output
    assert "Old one: token=[masked: token]" in output
    assert "Is Passwort: [masked: password] still valid?" in output
    assert WORD not in output
    assert SIGNS not in output


@pytest.mark.parametrize("option", [(), ("--json",)])
def test_the_list_of_our_own_comments_shows_no_credential(option):
    output = feedback("--own-comments", *option).output
    assert "Now it is Passwort: [masked: password]" in output
    assert "Old one: token=[masked: token]" in output
    assert WORD not in output
    assert SIGNS not in output


def test_masking_keeps_the_mark():
    result = json.loads(feedback("--own-comments", "--json").output)
    assert [c["body"] for c in result["own_comments"]] == ["Old one: token=[masked: token]"]
    assert (result["own_comment_count"], result["marked_comment_count"]) == (2, 1)


@pytest.mark.parametrize("option", [(), ("--json",)])
def test_a_control_character_hides_no_label(option):
    bodies = [("anna", f"Now pass\x07word: {WORD}"), ("bob", f"Or pass\x9bword: {SIGNS}?")]
    output = feedback(*option, bodies=bodies).output
    assert "Now password: [masked: password]" in output
    assert WORD not in output
    assert SIGNS not in output


@pytest.mark.parametrize("option", [(), ("--json",)])
def test_a_control_character_before_a_token_hides_nothing(option):
    token = "gh" + f"p_{LONG[:36]}"
    output = feedback(*option, bodies=[("anna", f"prefix\x07{token}")], summary=f"Title prefix\x07{token}").output
    assert "prefix[masked: GitHub token]" in output
    assert LONG[:20] not in output


@pytest.mark.parametrize("value", [WORD, SIGNS])
def test_a_question_that_ends_with_a_credential_stays_a_question(value):
    result = json.loads(feedback("--json", bodies=[("anna", f"Is this the right token: {value}?")]).output)
    (asked,) = [q["questions"] for q in result["open_questions"] if q["author"] == "anna"]
    assert asked == ["Is this the right token: [masked: token]?"]


@pytest.mark.parametrize(
    "address",
    [f"https://deploy:{WORD}@example.org/repo.git?ref=main", f"https://example.org/hook?token={WORD}&ref=main"],
)
def test_an_address_with_a_credential_is_no_question(address):
    result = json.loads(feedback("--json", bodies=[("anna", f"The hook is {address}")]).output)
    assert [q["author"] for q in result["open_questions"]] == ["bob"]
    assert "[masked: " in result["comments"][-1]["body"]


def test_lines_that_the_feedback_joins_show_no_credential(tmp_path):
    target = tmp_path / "feedback.json"
    feedback(
        "--quiet", "--write-feedback", str(target), bodies=[("anna", "Which one?"), ("me", f"Password:\n\n{WORD}")]
    )
    replies = [f["last_self_reply"] for f in json.loads(target.read_text(encoding="utf-8"))["artefacts"][0]["findings"]]
    assert "Password: [masked: password]" in replies


@pytest.mark.parametrize("breaks", ["\n", "\n\n", "\r\n\r\n\r\n"])
def test_a_value_below_empty_lines_is_in_no_output(tmp_path, breaks):
    target = tmp_path / "feedback.json"
    bodies = [("anna", f"Password:{breaks}{WORD}"), ("me", f"Password:{breaks}{SIGNS}")]
    outputs = [
        feedback(bodies=bodies).output,
        feedback("--json", bodies=bodies).output,
        feedback("--quiet", "--write-feedback", str(target), bodies=bodies).output + target.read_text(encoding="utf-8"),
    ]
    for output in outputs:
        assert WORD not in output
        assert SIGNS not in output


def test_the_feedback_file_holds_no_credential(tmp_path):
    target = tmp_path / "feedback.json"
    feedback("--quiet", "--write-feedback", str(target))
    content = target.read_text(encoding="utf-8")
    assert "Now it is Passwort: [masked: password]" in json.loads(content)["artefacts"][0]["findings"][0]["body"]
    assert WORD not in content
    assert SIGNS not in content
