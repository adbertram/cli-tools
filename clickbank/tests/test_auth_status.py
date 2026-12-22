"""``auth status`` checks the marketplace over HTTP and never drives a browser."""
import json

import pytest
import requests

from cli_tools_shared.auth_verifier import AuthVerifier
from cli_tools_shared.exceptions import ClientError

from clickbank_cli import marketplace_client
from clickbank_cli.browser import ClickBankBrowser
from clickbank_cli.config import Config

OK_BODY = {"data": {"marketplaceSearch": {"facets": []}}}
KEY_PASSED = {"api_test": "passed"}


def _response(status_code=200, body=OK_BODY):
    response = requests.Response()
    response.status_code = status_code
    text = body if isinstance(body, str) else json.dumps(body)
    response._content = text.encode("utf-8")
    response.encoding = "utf-8"
    return response


@pytest.fixture
def http(monkeypatch):
    """Fake ``requests.post``: set ``reply``; read back ``calls``."""

    class FakePost:
        reply = _response()

        def __init__(self):
            self.calls = []

        def __call__(self, url, **kwargs):
            self.calls.append((url, kwargs))
            if isinstance(self.reply, Exception):
                raise self.reply
            return self.reply

    fake = FakePost()
    monkeypatch.setattr(requests, "post", fake)
    return fake


@pytest.fixture
def browser_calls(monkeypatch):
    """Every browser service use is recorded; the test fails if there is one."""
    calls = []

    class ForbiddenService:
        def __getattr__(self, name):
            calls.append(name)
            pytest.fail(f"auth status drove the browser: {name}")

    def get_service(self):
        calls.append("_get_service")
        return ForbiddenService()

    monkeypatch.setattr(ClickBankBrowser, "_get_service", get_service)
    for name in ("is_authenticated", "get_page", "close"):
        def forbidden(self, *args, _name=name, **kwargs):
            calls.append(_name)
            pytest.fail(f"auth status drove the browser: {_name}")

        monkeypatch.setattr(ClickBankBrowser, name, forbidden)
    return calls


@pytest.fixture
def config(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    monkeypatch.setenv("API_KEY", "API-test")
    monkeypatch.setattr(Config, "has_saved_session", lambda self: True)
    monkeypatch.setattr(Config, "test_connection", lambda self: dict(KEY_PASSED))
    config = Config()
    assert str(config.get_profile_data_dir()).startswith(str(tmp_path))
    assert isinstance(config.get_browser(), ClickBankBrowser)
    return config


def _blocks(config):
    return AuthVerifier(config).verify()["credential_types"]


def test_marketplace_answer_authenticates_without_a_browser(config, http, browser_calls):
    block = _blocks(config)["browser_session"]

    assert block["authenticated"] is True
    assert block["browser_session"] is True
    assert block["api_test"] == "passed"
    assert browser_calls == []


def test_request_carries_a_browser_user_agent_and_no_cookies(config, http, browser_calls):
    _blocks(config)

    assert len(http.calls) == 1
    url, kwargs = http.calls[0]
    assert url == "https://accounts.clickbank.com/graphql"
    assert kwargs["headers"]["User-Agent"].startswith("Mozilla/5.0")
    assert kwargs["headers"]["Accept"] == "application/json"
    assert not {"cookie"} & {name.lower() for name in kwargs["headers"]}
    assert "cookies" not in kwargs
    assert kwargs["allow_redirects"] is False
    assert kwargs["timeout"]
    assert kwargs["json"] == {
        "query": marketplace_client.FACETS_QUERY,
        "variables": {"parameters": {}},
    }


@pytest.mark.parametrize(
    ("reply", "reason"),
    [
        (_response(403, "<!DOCTYPE html>\n<html></html>"), "HTTP 403: '<!DOCTYPE html>'"),
        (_response(200, {"errors": [{"message": "nope"}], **OK_BODY}), "nope"),
        (requests.ConnectionError("network down"), "network down"),
    ],
    ids=["403-html", "graphql-errors", "network-error"],
)
def test_bad_marketplace_answer_is_not_authenticated(config, http, browser_calls, reply, reason):
    http.reply = reply

    blocks = _blocks(config)

    assert blocks["browser_session"]["authenticated"] is False
    assert blocks["browser_session"]["browser_session"] is False
    assert blocks["browser_session"]["api_test"].startswith("failed: ")
    assert reason in blocks["browser_session"]["api_test"]
    assert blocks["api_key"]["authenticated"] is True
    assert browser_calls == []


def test_api_key_is_still_decided_by_test_connection(config, http, browser_calls, monkeypatch):
    monkeypatch.setattr(Config, "test_connection", lambda self: {"api_test": "failed: bad key"})

    blocks = _blocks(config)

    assert blocks["api_key"]["api_test"] == "failed: bad key"
    assert blocks["api_key"]["authenticated"] is False
    assert blocks["browser_session"]["authenticated"] is True
    assert browser_calls == []


def test_check_marketplace_passes_on_a_marketplace_answer(http):
    assert marketplace_client.check_marketplace() is None


@pytest.mark.parametrize(
    "reply",
    [
        _response(403, "<html>"),
        _response(302, ""),
        _response(200, "<html>"),
        _response(200, []),
        _response(200, {"data": None}),
        _response(200, {"data": {"marketplaceSearch": None}}),
        _response(200, {"errors": [{"message": "nope"}]}),
        requests.Timeout("slow"),
    ],
    ids=["403", "redirect", "not-json", "not-object", "no-data", "no-search", "errors", "timeout"],
)
def test_check_marketplace_raises_on_anything_else(http, reply):
    http.reply = reply

    with pytest.raises(ClientError):
        marketplace_client.check_marketplace()
