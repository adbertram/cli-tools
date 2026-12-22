"""DoorDash Webwright browser regressions."""

from pathlib import Path

from cli_tools_shared import auth as auth_module
from cli_tools_shared.auth import WebwrightBrowserAutomation
from cli_tools_shared.browser.webwright import WEBWRIGHT_REQUIREMENT

from doordash_cli.browser import DoorDashBrowser, DoorDashPageBrowser


class _Config:
    _tool_name = "doordash"

    def get_active_profile_name(self):
        return "default"


def test_doordash_browser_uses_webwright_service(monkeypatch):
    from cli_tools_shared.browser import webwright as webwright_module

    class _FakeService:
        instances = []

        def __init__(
            self,
            session,
            *,
            browser_mode="local_persistent",
            timeout=60,
            local_cdp_url=None,
            local_cdp_executable=None,
            local_cdp_new_page=None,
            local_cdp_close_page_on_exit=None,
            local_cdp_close_started_browser_on_exit=None,
        ):
            self.session = session
            self.browser_mode = browser_mode
            self.timeout = timeout
            self.local_cdp_url = local_cdp_url
            self.local_cdp_executable = local_cdp_executable
            self.local_cdp_new_page = local_cdp_new_page
            self.local_cdp_close_page_on_exit = local_cdp_close_page_on_exit
            self.local_cdp_close_started_browser_on_exit = (
                local_cdp_close_started_browser_on_exit
            )
            _FakeService.instances.append(self)

    monkeypatch.setattr(webwright_module, "WebwrightBrowserService", _FakeService)

    browser = DoorDashBrowser(_Config())
    service = browser._get_service()

    assert isinstance(browser, WebwrightBrowserAutomation)
    assert service.session == auth_module._safe_daemon_key("doordash-default")
    assert service.browser_mode == "local_cdp"
    assert service.local_cdp_url == "http://127.0.0.1:9224"
    assert (
        service.local_cdp_executable
        == "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
    )
    assert service.local_cdp_new_page is False
    assert service.local_cdp_close_page_on_exit is None
    assert browser._get_service() is service


def test_only_the_page_browser_is_headed():
    page_browser = DoorDashPageBrowser(_Config())

    assert DoorDashBrowser(_Config())._headless_enabled() is True
    assert page_browser._headless_enabled() is False
    assert isinstance(page_browser, DoorDashBrowser)


def test_cookie_read_opens_headless_chrome_without_a_url(monkeypatch, tmp_path):
    opened = []

    class _Service:
        _opened = False

        def browser_open(self, url, **kwargs):
            opened.append((url, kwargs["headed"]))

        def cookie_list(self):
            return [{"name": "session"}]

    browser = DoorDashBrowser(_Config())
    browser._service = _Service()
    monkeypatch.setattr(browser, "_get_persistent_profile_dir", lambda: tmp_path)

    assert DoorDashBrowser.AUTH_CHECK_URL == ""
    assert browser.live_cookies() == [{"name": "session"}]
    assert opened == [("", False)]


def test_login_is_verified_on_home():
    class _Page:
        def __init__(self):
            self.calls = []

        def goto(self, url):
            self.calls.append(("goto", url))

        def wait_for_timeout(self, ms):
            self.calls.append(("wait", ms))

    page = _Page()
    DoorDashBrowser(_Config())._on_authenticated(page)

    assert page.calls == [("goto", "https://www.doordash.com/home"), ("wait", 2000)]


def test_readme_installs_pinned_webwright_requirement():
    readme = Path(__file__).resolve().parents[1] / "README.md"

    assert WEBWRIGHT_REQUIREMENT in readme.read_text()
