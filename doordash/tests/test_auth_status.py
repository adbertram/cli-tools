"""DoorDash auth status: a live HTTP identity call, never a page load."""

import pytest

from cli_tools_shared.auth_verifier import AuthVerifier
from cli_tools_shared.browser.webwright import WebwrightBrowserService
from cli_tools_shared.credentials import CredentialType

from doordash_cli.browser import DoorDashBrowser, BrowserError
from doordash_cli.client import DoordashClient
from doordash_cli.config import Config


class _FakeConfig:
    CREDENTIAL_TYPES = [CredentialType.BROWSER_SESSION]
    BROWSER_SESSION_REQUIRES_API_TEST = Config.BROWSER_SESSION_REQUIRES_API_TEST
    test_connection = Config.test_connection
    _tool_name = "doordash"

    def __init__(self, tmp_path):
        self.profile_dir = tmp_path / "chromium-profile"

    def get_browser(self):
        return DoorDashBrowser(self)

    def has_saved_session(self):
        return True

    def get_persistent_profile_dir(self):
        return self.profile_dir


@pytest.fixture(autouse=True)
def no_browser_launch(monkeypatch):
    def fail(*_args, **_kwargs):
        pytest.fail("auth status must not load a page")

    monkeypatch.setattr(WebwrightBrowserService, "browser_open", fail)


def _verify_with_consumer(monkeypatch, tmp_path, consumer_id):
    """Run auth status against a client whose identity call returns ``consumer_id``."""
    calls = []

    def graphql(client, operation, variables=None):
        calls.append((operation, client.config))
        return {"consumer": {"id": consumer_id, "defaultAddress": None}}

    monkeypatch.setattr(DoordashClient, "_graphql", graphql)
    monkeypatch.setattr(DoordashClient, "close", lambda _client: calls.append("close"))
    config = _FakeConfig(tmp_path)
    result = AuthVerifier(config).verify()

    assert calls == [("getConsumerProfile", config), "close"]
    return result


def test_auth_status_passes_for_a_signed_in_consumer(monkeypatch, tmp_path):
    result = _verify_with_consumer(monkeypatch, tmp_path, "consumer_123")

    assert result["authenticated"] is True
    assert result["credential_types"]["browser_session"] == {
        "credentials_saved": True,
        "browser_session": True,
        "browser_available": True,
        "api_test": "passed",
        "authenticated": True,
    }


def test_auth_status_fails_when_doordash_says_not_signed_in(monkeypatch, tmp_path):
    result = _verify_with_consumer(monkeypatch, tmp_path, None)

    block = result["credential_types"]["browser_session"]
    assert block["api_test"] == "failed: not signed in to DoorDash"
    assert block["authenticated"] is False
    assert result["authenticated"] is False


def test_auth_status_fails_when_cookies_cannot_be_read(monkeypatch, tmp_path):
    def live_cookies(_browser):
        raise BrowserError("Chrome did not start")

    monkeypatch.setattr(DoorDashBrowser, "live_cookies", live_cookies)

    result = AuthVerifier(_FakeConfig(tmp_path)).verify()

    block = result["credential_types"]["browser_session"]
    assert block["api_test"] == "failed: Chrome did not start"
    assert block["authenticated"] is False
