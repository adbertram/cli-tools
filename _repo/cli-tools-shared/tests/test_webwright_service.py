import asyncio
import sys
import threading
from types import SimpleNamespace

import pytest


class _FakeKeyboard:
    def __init__(self):
        self.pressed = []
        self.typed = []

    async def press(self, key):
        self.pressed.append(key)

    async def type(self, text):
        self.typed.append(text)


class _FakePage:
    def __init__(self):
        self.url = "about:blank"
        self.goto_calls = []
        self.evaluate_calls = []
        self.wait_for_selector_calls = []
        self.keyboard = _FakeKeyboard()

    async def goto(self, url, wait_until=None):
        self.url = url
        self.goto_calls.append((url, wait_until))

    async def title(self):
        return "Fake title"

    async def evaluate(self, js, arg=None):
        self.evaluate_calls.append((js, arg))
        if "document.querySelector" in js:
            return True
        if "localStorage" in js:
            return [{"key": "token", "value": "abc"}]
        return {"js": js, "arg": arg}

    async def wait_for_selector(self, selector, state="visible", timeout=30000):
        self.wait_for_selector_calls.append((selector, state, timeout))
        return object()


class _FakeContext:
    def __init__(self):
        self.cookies_calls = 0
        self.pages = []

    async def cookies(self):
        self.cookies_calls += 1
        return [
            {
                "name": "session",
                "value": "secret",
                "domain": ".example.com",
                "path": "/",
                "expires": 9999999999,
            }
        ]


class _FakeCDPSession:
    def __init__(self, events):
        self.events = events

    async def send(self, method):
        self.events.append(method)
        raise RuntimeError("Target closed")


class _FakeBrowser:
    def __init__(self, events):
        self.events = events

    async def new_browser_cdp_session(self):
        return _FakeCDPSession(self.events)


class _FakeEnvironment:
    instances = []

    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.prepared = []
        self.closed = False
        self.events = []
        self.config = SimpleNamespace(
            local_cdp_url=kwargs.get("local_cdp_url") or "http://cdp.invalid"
        )
        self._browser = _FakeBrowser(self.events)
        self._page = _FakePage()
        self._context = _FakeContext()
        _FakeEnvironment.instances.append(self)

    def prepare(self, **kwargs):
        self.prepared.append(kwargs)
        start_url = kwargs.get("start_url")
        if start_url:
            self._run(self._page.goto(start_url, wait_until="domcontentloaded"))

    def _run(self, coro):
        return asyncio.run(coro)

    def close(self):
        self.events.append("environment.close")
        self.closed = True


@pytest.fixture(autouse=True)
def reset_fake_environment():
    _FakeEnvironment.instances = []


def test_webwright_service_opens_persistent_profile_and_navigates(tmp_path, monkeypatch):
    from cli_tools_shared.browser import webwright as webwright_module
    from cli_tools_shared.browser.webwright import WebwrightBrowserService

    monkeypatch.setattr(
        webwright_module,
        "_load_local_browser_environment",
        lambda: _FakeEnvironment,
    )
    profile_dir = tmp_path / "profile"

    service = WebwrightBrowserService("service-default", timeout=7)
    result = service.browser_open(
        "https://example.com/dashboard",
        headed=True,
        persistent_profile_dir=profile_dir,
        user_agent="CLI Tools",
        window_size="1440x900",
    )

    env = _FakeEnvironment.instances[0]
    assert env.kwargs["browser_mode"] == "local_persistent"
    assert env.kwargs["headless"] is False
    assert env.kwargs["user_data_dir"] == profile_dir
    assert env.kwargs["browser_width"] == 1440
    assert env.kwargs["browser_height"] == 900
    assert env.kwargs["browser_timeout_ms"] == 7000
    assert env.kwargs["browser_navigation_timeout_ms"] == 7000
    assert env.kwargs["launch_args"] == [
        "--restore-last-session",
        "--user-agent=CLI Tools",
    ]
    assert env.prepared == [
        {
            "task": "Open https://example.com/dashboard",
            "task_id": "service-default",
            "start_url": "https://example.com/dashboard",
        }
    ]
    assert result["url"] == "https://example.com/dashboard"
    assert result["title"] == "Fake title"
    service.browser_close()


def test_webwright_service_holds_profile_lifecycle_lock_until_close(tmp_path, monkeypatch):
    from cli_tools_shared.browser import webwright as webwright_module
    from cli_tools_shared.browser.webwright import WebwrightBrowserService

    monkeypatch.setattr(
        webwright_module,
        "_load_local_browser_environment",
        lambda: _FakeEnvironment,
    )
    profile_dir = tmp_path / "chromium-profile"
    service = WebwrightBrowserService("service-default")

    service.browser_open(persistent_profile_dir=profile_dir)

    assert service._lifecycle_lock_file is not None
    assert (tmp_path / ".chromium-profile.lifecycle.lock").is_file()

    service.browser_close()

    assert service._lifecycle_lock_file is None


def test_driver_and_webwright_backends_share_one_resolved_profile_lock(tmp_path):
    from cli_tools_shared.browser.driver import BrowserHarnessService
    from cli_tools_shared.browser.webwright import WebwrightBrowserService

    profile = tmp_path / "profiles" / ".." / "chromium-profile"
    driver = BrowserHarnessService("cdp-owner")
    webwright = WebwrightBrowserService("webwright-owner")
    driver._user_data_dir = profile
    webwright._user_data_dir = profile.resolve()
    driver._acquire_lifecycle_lock()
    acquired = threading.Event()

    def acquire_webwright_owner():
        webwright._acquire_profile_lifecycle_lock()
        acquired.set()

    thread = threading.Thread(target=acquire_webwright_owner)
    thread.start()
    try:
        assert not acquired.wait(timeout=0.1)
    finally:
        driver._release_lifecycle_lock()
    assert acquired.wait(timeout=1)
    webwright._release_profile_lifecycle_lock()
    thread.join(timeout=1)
    assert not thread.is_alive()


def test_webwright_service_releases_lifecycle_lock_after_failed_prepare(tmp_path, monkeypatch):
    from cli_tools_shared.browser import webwright as webwright_module
    from cli_tools_shared.browser.webwright import (
        WebwrightBrowserService,
        WebwrightServiceError,
    )

    class _FailingEnvironment(_FakeEnvironment):
        def prepare(self, **kwargs):
            self.prepared.append(kwargs)
            raise RuntimeError("prepare failed")

    monkeypatch.setattr(
        webwright_module,
        "_load_local_browser_environment",
        lambda: _FailingEnvironment,
    )
    service = WebwrightBrowserService("service-default")

    with pytest.raises(WebwrightServiceError, match="prepare failed"):
        service.browser_open(persistent_profile_dir=tmp_path / "chromium-profile")

    assert service._lifecycle_lock_file is None
    assert _FakeEnvironment.instances[0].closed is True


def test_webwright_service_passes_local_cdp_options(tmp_path, monkeypatch):
    from cli_tools_shared.browser import webwright as webwright_module
    from cli_tools_shared.browser.webwright import WebwrightBrowserService

    _fake_local_cdp(monkeypatch)
    profile_dir = tmp_path / "profile"

    service = WebwrightBrowserService(
        "service-default",
        browser_mode="local_cdp",
        local_cdp_url="http://127.0.0.1:9224",
        local_cdp_executable="/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        local_cdp_new_page=True,
        local_cdp_close_page_on_exit=True,
        local_cdp_close_started_browser_on_exit=False,
    )
    service.browser_open("https://example.com", persistent_profile_dir=profile_dir)

    env = _FakeEnvironment.instances[0]
    assert env.kwargs["browser_mode"] == "local_cdp"
    assert env.kwargs["local_cdp_url"] == "http://127.0.0.1:9224"
    assert (
        env.kwargs["local_cdp_executable"]
        == "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
    )
    assert env.kwargs["local_cdp_new_page"] is True
    assert env.kwargs["local_cdp_close_page_on_exit"] is True
    assert env.kwargs["local_cdp_close_started_browser_on_exit"] is False
    service.browser_close()


def test_webwright_service_exposes_page_helpers_and_deletes_profile(tmp_path, monkeypatch):
    from cli_tools_shared.browser import webwright as webwright_module
    from cli_tools_shared.browser.webwright import WebwrightBrowserService

    monkeypatch.setattr(
        webwright_module,
        "_load_local_browser_environment",
        lambda: _FakeEnvironment,
    )
    profile_dir = tmp_path / "profile"
    (profile_dir / "Default").mkdir(parents=True)
    (profile_dir / "Default" / "Cookies").write_text("cookies")

    service = WebwrightBrowserService("service-default")
    service.browser_open(persistent_profile_dir=profile_dir)
    page = service.page_goto("https://example.com/orders")

    assert page["url"] == "https://example.com/orders"
    assert service.evaluate("() => 42", {"x": 1}) == {
        "js": "() => 42",
        "arg": {"x": 1},
    }
    assert service.page_eval("() => 42") == {
        "result": {"js": "() => 42", "arg": None}
    }
    assert service.cookie_list()[0]["name"] == "session"
    assert service.localstorage_list() == [{"key": "token", "value": "abc"}]
    assert service.query_selector("body") is not None
    assert service.wait_for_selector("body") is not None

    service.keyboard_press("Enter")
    service.type_text("hello")
    env = _FakeEnvironment.instances[0]
    assert env._page.keyboard.pressed == ["Enter"]
    assert env._page.keyboard.typed == ["hello"]

    monkeypatch.setattr(service, "_list_process_table", list)
    service.data_delete()

    assert env.closed is True
    assert not profile_dir.exists()


def test_webwright_data_delete_holds_lifecycle_lock_across_close_and_removal(tmp_path, monkeypatch):
    from cli_tools_shared.browser import webwright as webwright_module
    from cli_tools_shared.browser.webwright import WebwrightBrowserService

    profile_dir = tmp_path / "chromium-profile"
    profile_dir.mkdir()
    service = WebwrightBrowserService("service-default")
    service._user_data_dir = profile_dir
    events = []
    original_rmtree = webwright_module.shutil.rmtree

    def close_browser():
        assert service._lifecycle_lock_file is not None
        events.append("close")

    def verify_owner():
        assert service._lifecycle_lock_file is not None
        events.append("owner-check")

    def cleanup_artifacts():
        assert service._lifecycle_lock_file is not None
        events.append("cleanup")

    def remove_profile(path):
        assert service._lifecycle_lock_file is not None
        events.append("remove")
        original_rmtree(path)

    monkeypatch.setattr(service, "_close_browser_locked", close_browser)
    monkeypatch.setattr(service, "_raise_if_profile_in_use", verify_owner)
    monkeypatch.setattr(service, "_cleanup_stale_profile_locks", cleanup_artifacts)
    monkeypatch.setattr(webwright_module.shutil, "rmtree", remove_profile)

    service.data_delete()

    assert events == ["close", "owner-check", "cleanup", "remove"]
    assert service._lifecycle_lock_file is None
    assert not profile_dir.exists()


def test_webwright_data_delete_refuses_live_external_profile_owner(tmp_path, monkeypatch):
    from cli_tools_shared.browser import webwright as webwright_module
    from cli_tools_shared.browser.processes import ProcessCommand
    from cli_tools_shared.browser.webwright import (
        WebwrightBrowserService,
        WebwrightServiceError,
    )

    profile_dir = tmp_path / "chromium-profile"
    profile_dir.mkdir()
    service = WebwrightBrowserService("service-default")
    service._user_data_dir = profile_dir
    monkeypatch.setattr(
        service,
        "_list_process_table",
        lambda: [
            ProcessCommand(67274, 1, "S", "python external-cli.py"),
            ProcessCommand(
                67275,
                67274,
                "S",
                f"/Applications/Google Chrome --user-data-dir={profile_dir.resolve()}",
            ),
        ],
    )
    monkeypatch.setattr(
        webwright_module.os,
        "kill",
        lambda *_args: pytest.fail("data_delete must not signal an external profile owner"),
    )

    with pytest.raises(WebwrightServiceError, match="PID 67275"):
        service.data_delete()

    assert profile_dir.exists()


def test_webwright_browser_automation_uses_webwright_service(monkeypatch):
    from cli_tools_shared import auth as auth_module
    from cli_tools_shared.auth import WebwrightBrowserAutomation
    from cli_tools_shared.browser import webwright as webwright_module

    class _Config:
        _tool_name = "tool"

        def get_active_profile_name(self):
            return "work"

    class _Browser(WebwrightBrowserAutomation):
        SESSION_NAME = "custom"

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

    browser = _Browser(_Config())
    service = browser._get_service()

    assert service.session == auth_module._safe_daemon_key("custom-work")
    assert service.browser_mode == "local_persistent"
    assert service.local_cdp_url is None
    assert browser._get_service() is service


def _fake_local_cdp(monkeypatch, environment=_FakeEnvironment, endpoint=(False, False)):
    """Fake Webwright, the CDP endpoint probe and the terminate helper.

    ``endpoint`` is what the probe answers before launch and then ever after.
    """
    from cli_tools_shared.browser import webwright as webwright_module

    before_launch, after_close = endpoint
    seen = SimpleNamespace(terminated=[], probed=[])

    def probe(url):
        seen.probed.append(url)
        return before_launch if len(seen.probed) == 1 else after_close

    monkeypatch.setattr(
        webwright_module, "_load_local_browser_environment", lambda: environment
    )
    monkeypatch.setattr(webwright_module, "_cdp_endpoint_answers", probe)
    monkeypatch.setattr(webwright_module, "_CDP_SHUTDOWN_TIMEOUT_SECONDS", 0.02)
    monkeypatch.setattr(webwright_module, "_CDP_SHUTDOWN_POLL_SECONDS", 0.001)
    monkeypatch.setattr(
        webwright_module, "terminate_profile_processes", seen.terminated.append
    )
    return seen


def _forbid_process_table(monkeypatch):
    from cli_tools_shared.browser import webwright as webwright_module

    def forbidden(*_args):
        pytest.fail("the process table must not be read")

    monkeypatch.setattr(webwright_module, "terminate_profile_processes", forbidden)
    monkeypatch.setattr(
        webwright_module.WebwrightBrowserService, "_list_process_table", forbidden
    )


@pytest.mark.parametrize(
    "browser_mode, headed, headless_flag",
    [
        ("local_cdp", False, True),
        ("local_cdp", True, False),
        ("local_persistent", False, False),
        ("local_launch", False, False),
    ],
)
def test_webwright_service_adds_headless_flag_only_for_headless_local_cdp(
    tmp_path, monkeypatch, browser_mode, headed, headless_flag
):
    from cli_tools_shared.browser.webwright import WebwrightBrowserService

    _fake_local_cdp(monkeypatch)
    service = WebwrightBrowserService("service-default", browser_mode=browser_mode)

    service.browser_open(headed=headed, persistent_profile_dir=tmp_path / "profile")

    launch_args = _FakeEnvironment.instances[0].kwargs["launch_args"]
    assert ("--headless=new" in launch_args) is headless_flag
    service.browser_close()


def test_webwright_local_cdp_closes_started_chrome_without_process_table(
    tmp_path, monkeypatch
):
    from cli_tools_shared.browser.webwright import WebwrightBrowserService

    seen = _fake_local_cdp(monkeypatch)
    _forbid_process_table(monkeypatch)
    service = WebwrightBrowserService("service-default", browser_mode="local_cdp")
    service.browser_open(persistent_profile_dir=tmp_path / "profile")

    service.browser_close()
    service.browser_close()

    assert _FakeEnvironment.instances[0].events == ["Browser.close", "environment.close"]
    assert seen.probed == ["http://cdp.invalid", "http://cdp.invalid"]
    assert service._lifecycle_lock_file is None


def test_webwright_local_cdp_never_closes_a_chrome_it_did_not_start(tmp_path, monkeypatch):
    from cli_tools_shared.browser.webwright import WebwrightBrowserService

    seen = _fake_local_cdp(monkeypatch, endpoint=(True, True))
    service = WebwrightBrowserService("service-default", browser_mode="local_cdp")
    service.browser_open(persistent_profile_dir=tmp_path / "profile")

    service.browser_close()

    assert _FakeEnvironment.instances[0].events == ["environment.close"]
    assert _FakeEnvironment.instances[0]._page.goto_calls == []
    assert seen.terminated == []


def test_webwright_local_cdp_terminates_chrome_that_keeps_answering(tmp_path, monkeypatch):
    from cli_tools_shared.browser import webwright as webwright_module
    from cli_tools_shared.browser.webwright import WebwrightBrowserService

    _fake_local_cdp(monkeypatch, endpoint=(False, True))
    profile_dir = tmp_path / "profile"
    service = WebwrightBrowserService("service-default", browser_mode="local_cdp")
    terminated = []

    def terminate(profile):
        assert service._lifecycle_lock_file is not None
        terminated.append(profile)

    monkeypatch.setattr(webwright_module, "terminate_profile_processes", terminate)
    service.browser_open(persistent_profile_dir=profile_dir)

    service.browser_close()
    service.browser_close()

    assert terminated == [profile_dir.resolve()]
    assert service._lifecycle_lock_file is None


def test_webwright_local_cdp_waits_for_chrome_to_release_the_profile(tmp_path, monkeypatch):
    from cli_tools_shared.browser.webwright import WebwrightBrowserService

    seen = _fake_local_cdp(monkeypatch)
    profile_dir = tmp_path / "profile"
    service = WebwrightBrowserService("service-default", browser_mode="local_cdp")
    service.browser_open(persistent_profile_dir=profile_dir)
    # Chrome still holds the profile after its endpoint has gone quiet.
    (profile_dir / "SingletonLock").symlink_to("host-1234")

    service.browser_close()

    assert seen.terminated == [profile_dir.resolve()]


@pytest.mark.parametrize("browser_mode", ["local_persistent", "local_launch"])
def test_webwright_other_modes_never_probe_or_stop_chrome(tmp_path, monkeypatch, browser_mode):
    from cli_tools_shared.browser.webwright import WebwrightBrowserService

    seen = _fake_local_cdp(monkeypatch)
    service = WebwrightBrowserService("service-default", browser_mode=browser_mode)
    service.browser_open(persistent_profile_dir=tmp_path / "profile")

    service.browser_close()

    assert _FakeEnvironment.instances[0].events == ["environment.close"]
    assert seen.probed == []
    assert seen.terminated == []


def test_webwright_local_cdp_open_failure_without_browser_hard_stops(tmp_path, monkeypatch):
    from cli_tools_shared.browser.webwright import (
        WebwrightBrowserService,
        WebwrightServiceError,
    )

    class _FailingEnvironment(_FakeEnvironment):
        def prepare(self, **kwargs):
            self._browser = None
            raise RuntimeError("prepare failed")

    seen = _fake_local_cdp(
        monkeypatch, environment=_FailingEnvironment, endpoint=(False, True)
    )
    profile_dir = tmp_path / "profile"
    service = WebwrightBrowserService("service-default", browser_mode="local_cdp")

    with pytest.raises(WebwrightServiceError, match="prepare failed"):
        service.browser_open(persistent_profile_dir=profile_dir)

    assert seen.terminated == [profile_dir.resolve()]
    assert service._lifecycle_lock_file is None


def test_webwright_local_cdp_refused_launch_never_reads_the_process_table(
    tmp_path, monkeypatch
):
    from cli_tools_shared.browser.webwright import (
        WebwrightBrowserService,
        WebwrightServiceError,
    )

    class _FailingEnvironment(_FakeEnvironment):
        def prepare(self, **kwargs):
            self._browser = None
            raise RuntimeError("Timed out waiting for local CDP endpoint")

    _fake_local_cdp(monkeypatch, environment=_FailingEnvironment)
    _forbid_process_table(monkeypatch)
    service = WebwrightBrowserService("service-default", browser_mode="local_cdp")

    with pytest.raises(WebwrightServiceError, match="Timed out waiting"):
        service.browser_open(persistent_profile_dir=tmp_path / "profile")

    assert service._lifecycle_lock_file is None


def test_webwright_local_cdp_open_failure_after_connect_closes_gracefully(
    tmp_path, monkeypatch
):
    from cli_tools_shared.browser.webwright import (
        WebwrightBrowserService,
        WebwrightServiceError,
    )

    class _FailingEnvironment(_FakeEnvironment):
        def prepare(self, **kwargs):
            raise RuntimeError("navigation failed")

    _fake_local_cdp(monkeypatch, environment=_FailingEnvironment)
    _forbid_process_table(monkeypatch)
    service = WebwrightBrowserService("service-default", browser_mode="local_cdp")

    with pytest.raises(WebwrightServiceError, match="navigation failed"):
        service.browser_open(persistent_profile_dir=tmp_path / "profile")

    assert _FakeEnvironment.instances[0].events == ["Browser.close", "environment.close"]
    assert service._lifecycle_lock_file is None


def test_webwright_local_cdp_open_failure_keeps_both_errors(tmp_path, monkeypatch):
    from cli_tools_shared.browser import webwright as webwright_module
    from cli_tools_shared.browser.processes import ProcessTableUnavailableError
    from cli_tools_shared.browser.webwright import (
        WebwrightBrowserService,
        WebwrightServiceError,
    )

    class _FailingEnvironment(_FakeEnvironment):
        def prepare(self, **kwargs):
            self._browser = None
            raise RuntimeError("prepare failed")

    # Chrome is still answering, so the hard stop runs and fails.
    _fake_local_cdp(
        monkeypatch, environment=_FailingEnvironment, endpoint=(False, True)
    )

    def terminate(profile):
        raise ProcessTableUnavailableError("ps is blocked")

    monkeypatch.setattr(webwright_module, "terminate_profile_processes", terminate)
    service = WebwrightBrowserService("service-default", browser_mode="local_cdp")

    with pytest.raises(WebwrightServiceError) as error:
        service.browser_open(persistent_profile_dir=tmp_path / "profile")

    assert "prepare failed" in str(error.value)
    assert "ps is blocked" in str(error.value)
    assert service._lifecycle_lock_file is None


def test_webwright_local_cdp_close_failure_still_stops_chrome(tmp_path, monkeypatch):
    from cli_tools_shared.browser.webwright import (
        WebwrightBrowserService,
        WebwrightServiceError,
    )

    class _FailingCloseEnvironment(_FakeEnvironment):
        def close(self):
            raise RuntimeError("close failed")

    seen = _fake_local_cdp(
        monkeypatch, environment=_FailingCloseEnvironment, endpoint=(False, True)
    )
    profile_dir = tmp_path / "profile"
    service = WebwrightBrowserService("service-default", browser_mode="local_cdp")
    service.browser_open(persistent_profile_dir=profile_dir)

    with pytest.raises(WebwrightServiceError, match="close failed"):
        service.browser_close()

    assert seen.terminated == [profile_dir.resolve()]
    assert service._lifecycle_lock_file is None


def test_webwright_local_cdp_termination_failure_surfaces(tmp_path, monkeypatch):
    from cli_tools_shared.browser import webwright as webwright_module
    from cli_tools_shared.browser.processes import ProcessTableUnavailableError
    from cli_tools_shared.browser.webwright import (
        WebwrightBrowserService,
        WebwrightServiceError,
    )

    _fake_local_cdp(monkeypatch, endpoint=(False, True))

    def terminate(profile):
        raise ProcessTableUnavailableError("ps is blocked")

    monkeypatch.setattr(webwright_module, "terminate_profile_processes", terminate)
    service = WebwrightBrowserService("service-default", browser_mode="local_cdp")
    service.browser_open(persistent_profile_dir=tmp_path / "profile")

    with pytest.raises(WebwrightServiceError, match="ps is blocked"):
        service.browser_close()

    assert service._lifecycle_lock_file is None


@pytest.mark.parametrize(
    "outcome, answers",
    [
        ("ok", True),
        ("http_error", True),
        ("refused", False),
        ("timeout", False),
    ],
)
def test_cdp_endpoint_probe_reads_json_version_without_proxy(monkeypatch, outcome, answers):
    import contextlib
    import urllib.error
    import urllib.request

    from cli_tools_shared.browser import webwright as webwright_module

    opened = []

    class _Opener:
        def open(self, url, timeout):
            opened.append((url, timeout))
            if outcome == "http_error":
                raise urllib.error.HTTPError(url, 404, "missing", {}, None)
            if outcome == "refused":
                raise urllib.error.URLError("refused")
            if outcome == "timeout":
                raise TimeoutError
            return contextlib.nullcontext()

    def build_opener(handler):
        assert handler.proxies == {}
        return _Opener()

    monkeypatch.setattr(urllib.request, "build_opener", build_opener)

    result = webwright_module._cdp_endpoint_answers("http://127.0.0.1:9/devtools?x=1")

    assert result is answers
    assert opened == [("http://127.0.0.1:9/json/version", 0.5)]


def test_webwright_local_persistent_open_failure_reports_only_the_launch_error(
    tmp_path, monkeypatch
):
    from cli_tools_shared.browser.webwright import (
        WebwrightBrowserService,
        WebwrightServiceError,
    )

    class _FailingEnvironment(_FakeEnvironment):
        def prepare(self, **kwargs):
            raise RuntimeError("prepare failed")

        def close(self):
            raise RuntimeError("close failed")

    _fake_local_cdp(monkeypatch, environment=_FailingEnvironment)
    service = WebwrightBrowserService("service-default")

    with pytest.raises(WebwrightServiceError) as error:
        service.browser_open(persistent_profile_dir=tmp_path / "profile")

    assert str(error.value) == "Failed to open Webwright browser: prepare failed"
    assert service._lifecycle_lock_file is None


class _FakeTab:
    def __init__(self, events, name, goto_error=None):
        self.events = events
        self.name = name
        self.goto_error = goto_error

    async def goto(self, url):
        if self.goto_error:
            raise self.goto_error
        self.events.append(f"{self.name} goto {url}")

    async def close(self):
        self.events.append(f"close {self.name}")


@pytest.mark.parametrize(
    "goto_error, reset_events",
    [
        (None, ["close restored", "kept goto about:blank"]),
        (RuntimeError("page crashed"), ["close restored"]),
    ],
)
def test_webwright_local_cdp_resets_tabs_before_closing_chrome(
    tmp_path, monkeypatch, goto_error, reset_events
):
    from cli_tools_shared.browser.webwright import WebwrightBrowserService

    _fake_local_cdp(monkeypatch)
    service = WebwrightBrowserService("service-default", browser_mode="local_cdp")
    service.browser_open(persistent_profile_dir=tmp_path / "profile")
    environment = _FakeEnvironment.instances[0]
    environment._page = _FakeTab(environment.events, "kept", goto_error)
    environment._context.pages = [
        _FakeTab(environment.events, "restored"),
        environment._page,
    ]

    service.browser_close()

    assert environment.events == reset_events + ["Browser.close", "environment.close"]


def test_webwright_service_passes_no_start_url_for_an_empty_url(tmp_path, monkeypatch):
    from cli_tools_shared.browser.webwright import WebwrightBrowserService

    _fake_local_cdp(monkeypatch)
    service = WebwrightBrowserService("service-default", browser_mode="local_cdp")

    service.browser_open("", persistent_profile_dir=tmp_path / "profile")

    assert _FakeEnvironment.instances[0].prepared[0]["start_url"] is None
    service.browser_close()


def test_missing_webwright_hint_names_pinned_requirement(monkeypatch):
    from cli_tools_shared.browser import webwright as webwright_module

    monkeypatch.setitem(sys.modules, "webwright", None)
    monkeypatch.setitem(sys.modules, "webwright.environments.local_browser", None)

    with pytest.raises(webwright_module.WebwrightServiceError) as raised:
        webwright_module._load_local_browser_environment()

    assert webwright_module.WEBWRIGHT_REQUIREMENT in str(raised.value)
