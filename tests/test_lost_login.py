# SPDX-License-Identifier: MIT
# SPDX-FileCopyrightText: Lufox Digital GmbH

"""Tests for requests whose login Jira loses (JRASERVER-76340)."""

import importlib.util
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest import mock

import pytest

_test_dir = Path(__file__).parent
_scripts_path = _test_dir.parent / "skills" / "jira-communication" / "scripts"
sys.path.insert(0, str(_scripts_path))

from lib.client import SessionExpiredError, get_jira_client
from lib.errors import AuthenticationError, CaptchaError, LostLoginError

NAMED = (200, "jdoe")
LOST_401 = (401, "anonymous")
LOST_400 = (400, "anonymous")
LOST_200 = (200, "anonymous")


class FakeJira:
    """A Jira that gives the scripted answers in order and then repeats the last one."""

    def __init__(self) -> None:
        self.answers: list[tuple[int, str | None]] = [NAMED]
        self.headers: dict[str, str] = {}
        self.content_type = "application/json"
        self.requests: list[tuple[str, bytes]] = []
        self.waits: list[float] = []
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def _answer(self) -> None:
                length = int(self.headers.get("Content-Length") or 0)
                fake.requests.append((self.command, self.rfile.read(length)))
                status, user = fake.answers[min(len(fake.requests), len(fake.answers)) - 1]
                body = json.dumps({"user": user}).encode()
                self.send_response(status)
                self.send_header("Content-Type", fake.content_type)
                self.send_header("Content-Length", str(len(body)))
                if user:
                    self.send_header("X-AUSERNAME", user)
                for name, value in fake.headers.items():
                    self.send_header(name, value)
                self.end_headers()
                self.wfile.write(body)

            do_GET = do_POST = _answer

            def log_message(self, format: str, *args: object) -> None:
                pass

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"


@pytest.fixture
def jira():
    fake = FakeJira()
    threading.Thread(target=fake.server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
    with mock.patch("lib.client.time.sleep", side_effect=fake.waits.append):
        yield fake
    fake.server.shutdown()
    fake.server.server_close()


def _client(jira, **config):
    config = {"JIRA_URL": jira.url, **(config or {"JIRA_PERSONAL_TOKEN": "test-token"})}
    with mock.patch("lib.client.load_config", return_value=config):
        return get_jira_client()


@pytest.mark.parametrize("lost", [LOST_401, LOST_400, LOST_200])
def test_a_read_is_repeated_until_jira_knows_the_user(jira, lost):
    jira.answers = [lost, lost, NAMED]
    assert _client(jira).get("rest/api/2/search") == {"user": "jdoe"}
    assert len(jira.requests) == 3
    assert jira.waits == [1, 2]


@pytest.mark.parametrize("lost", [LOST_401, LOST_400, LOST_200])
def test_a_read_that_stays_anonymous_is_an_error(jira, lost):
    jira.answers = [lost]
    client = _client(jira)
    with pytest.raises(LostLoginError, match=f"as if no token was sent .HTTP {lost[0]}"):
        client.get("rest/api/2/search")
    assert len(jira.requests) == 3


def test_a_login_page_is_named_as_such(jira):
    jira.answers = [LOST_200]
    jira.content_type = "text/html"
    client = _client(jira)
    with pytest.raises(SessionExpiredError, match="session") as caught:
        client.get("rest/api/2/search")
    # The Tempo detection and handlers of AuthenticationError must see it too.
    assert isinstance(caught.value, LostLoginError)


def test_a_login_page_for_a_known_user_is_no_lost_login(jira):
    jira.content_type = "text/html"
    client = _client(jira)
    with pytest.raises(SessionExpiredError) as caught:
        client.get("rest/api/2/search")
    assert not isinstance(caught.value, LostLoginError)
    assert len(jira.requests) == 1


def test_a_known_user_is_asked_once(jira):
    assert _client(jira).get("rest/api/2/search") == {"user": "jdoe"}
    assert len(jira.requests) == 1


def test_an_answer_without_the_header_is_accepted(jira):
    jira.answers = [(200, None)]
    assert _client(jira).get("rest/api/2/search") == {"user": None}
    assert len(jira.requests) == 1


@pytest.mark.parametrize("lost", [LOST_401, LOST_400])
def test_a_refused_write_is_repeated_with_its_body(jira, lost):
    jira.answers = [lost, NAMED]
    _client(jira).post("rest/api/2/issue", data={"summary": "x"})
    assert [method for method, _ in jira.requests] == ["POST", "POST"]
    first, second = (body for _, body in jira.requests)
    assert first == second
    assert b"summary" in first


@pytest.mark.parametrize("lost", [LOST_401, LOST_400])
def test_a_write_that_stays_refused_names_the_lost_login(jira, lost):
    jira.answers = [lost]
    client = _client(jira)
    with pytest.raises(LostLoginError):
        client.post("rest/api/2/issue", data={"summary": "x"})
    assert len(jira.requests) == 3


@pytest.mark.parametrize("status", [200, 500])
def test_a_write_that_jira_can_have_carried_out_is_never_repeated(jira, status):
    jira.answers = [(status, "anonymous")]
    _client(jira)._session.request("POST", f"{jira.url}/rest/api/2/issue", json={"summary": "x"})
    assert len(jira.requests) == 1


def test_a_write_that_ends_in_a_redirect_is_never_repeated(jira):
    jira.answers = [(303, "jdoe"), LOST_401]
    jira.headers = {"Location": "/rest/api/2/issue/A-1"}
    client = _client(jira)
    with pytest.raises(AuthenticationError):
        client._session.request("POST", f"{jira.url}/rest/api/2/issue", json={"summary": "x"})
    assert [method for method, _ in jira.requests] == ["POST", "GET"]


def test_an_upload_is_never_repeated(jira, tmp_path):
    jira.answers = [LOST_401, NAMED]
    upload = tmp_path / "a.txt"
    upload.write_text("content")
    client = _client(jira)
    with upload.open("rb") as handle, pytest.raises(AuthenticationError):
        client._session.request("POST", f"{jira.url}/rest/api/2/issue/A-1/attachments", files={"file": handle})
    assert len(jira.requests) == 1


def test_a_captcha_is_reported_at_once(jira):
    jira.answers = [LOST_401]
    jira.headers = {"X-Authentication-Denied-Reason": "CAPTCHA_CHALLENGE; login-url=http://127.0.0.1/login.jsp"}
    client = _client(jira)
    with pytest.raises(CaptchaError):
        client.get("rest/api/2/search")
    assert len(jira.requests) == 1


def test_a_password_login_is_not_repeated(jira):
    jira.answers = [LOST_401, NAMED]
    client = _client(jira, JIRA_USERNAME="jdoe", JIRA_API_TOKEN="test-token")
    with pytest.raises(AuthenticationError):
        client.get("rest/api/2/search")
    assert len(jira.requests) == 1


@pytest.fixture
def setup_module():
    path = _scripts_path / "core" / "jira-setup.py"
    spec = importlib.util.spec_from_file_location("jira_setup_lost_login", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_setup_accepts_a_token_after_a_lost_login(jira, setup_module):
    jira.answers = [LOST_401, NAMED]
    assert setup_module.validate_credentials(jira.url, "server", personal_token="test-token")[0] is True


def test_the_setup_says_that_jira_ignored_the_token(jira, setup_module):
    jira.answers = [LOST_401]
    valid, message = setup_module.validate_credentials(jira.url, "server", personal_token="test-token")
    assert valid is False
    assert "as if no token was sent" in message
