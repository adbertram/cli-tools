"""Webwright-backed browser service for CLI tools.

This module adapts Webwright's deterministic local browser environment to the
same synchronous, Playwright-shaped surface used by ``BrowserAutomation``. It
does not run Webwright's model loop; CLI commands keep deterministic control of
navigation, selectors, cookies, and storage.
"""

from __future__ import annotations

import http.client
import json
import logging
import os
import shutil
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import parse_qsl, urlsplit, urlunsplit

from . import BrowserHarnessError
from ._elements import _ServiceElement, _ServiceLocator
from .processes import (
    ProcessCommand,
    ProcessTableUnavailableError,
    ProfileInUseError,
    acquire_profile_lifecycle_lock,
    format_profile_in_use_message,
    list_process_commands,
    pid_is_running,
    profile_process_owner,
    release_profile_lifecycle_lock,
    remove_stale_profile_artifacts,
    resolve_user_data_dir,
    terminate_profile_processes,
)


logger = logging.getLogger(__name__)

_CDP_PROBE_TIMEOUT_SECONDS = 0.5
_CDP_SHUTDOWN_TIMEOUT_SECONDS = 10.0
_CDP_SHUTDOWN_POLL_SECONDS = 0.1
# Pinned: later upstream commits rename the distribution to ``cuawright``.
WEBWRIGHT_REQUIREMENT = (
    "webwright @ git+https://github.com/microsoft/Webwright.git"
    "@ff18247535f85b39fe87fb4cdfae22920ea6f86f"
)


class WebwrightServiceError(BrowserHarnessError):
    """Error from WebwrightBrowserService operations."""


def _load_local_browser_environment():
    try:
        from webwright.environments.local_browser import LocalBrowserEnvironment
    except ImportError as exc:
        raise WebwrightServiceError(
            "Webwright is not installed in this CLI environment. Install it for "
            "the tool: uv tool install -e <tool directory> --with "
            f"'{WEBWRIGHT_REQUIREMENT}'"
        ) from exc
    return LocalBrowserEnvironment


def _parse_window_size(window_size: str | None) -> tuple[int, int] | None:
    if not window_size:
        return None
    cleaned = window_size.lower().replace(",", "x")
    parts = cleaned.split("x")
    if len(parts) != 2:
        raise WebwrightServiceError(
            f"window_size must be formatted as WIDTHxHEIGHT, got {window_size!r}."
        )
    try:
        width = int(parts[0].strip())
        height = int(parts[1].strip())
    except ValueError as exc:
        raise WebwrightServiceError(
            f"window_size must contain integer width and height, got {window_size!r}."
        ) from exc
    if width <= 0 or height <= 0:
        raise WebwrightServiceError(
            f"window_size values must be positive, got {window_size!r}."
        )
    return width, height


def _cdp_endpoint_answers(cdp_url: str) -> bool:
    """Return whether a Chrome DevTools endpoint answers at ``cdp_url``."""
    parts = urlsplit(cdp_url)
    version_url = f"{parts.scheme.replace('ws', 'http')}://{parts.netloc}/json/version"
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(version_url, timeout=_CDP_PROBE_TIMEOUT_SECONDS):
            return True
    except urllib.error.HTTPError:
        return True
    except (OSError, http.client.HTTPException):
        return False


class WebwrightBrowserService:
    """Synchronous browser service backed by Webwright LocalBrowserEnvironment."""

    def __init__(
        self,
        session: str,
        *,
        browser_mode: str = "local_persistent",
        timeout: int = 60,
        local_cdp_url: Optional[str] = None,
        local_cdp_executable: Optional[str] = None,
        local_cdp_new_page: Optional[bool] = None,
        local_cdp_close_page_on_exit: Optional[bool] = None,
        local_cdp_close_started_browser_on_exit: Optional[bool] = None,
    ):
        self.session = session
        self.browser_mode = browser_mode
        self.default_timeout = timeout
        self.local_cdp_url = local_cdp_url
        self.local_cdp_executable = local_cdp_executable
        self.local_cdp_new_page = local_cdp_new_page
        self.local_cdp_close_page_on_exit = local_cdp_close_page_on_exit
        self.local_cdp_close_started_browser_on_exit = local_cdp_close_started_browser_on_exit
        self._environment = None
        self._opened = False
        self._user_data_dir: Optional[Path] = None
        self._lifecycle_lock_file = None
        self._lifecycle_lock_profile: Optional[Path] = None
        self._started_browser = False
        self._cdp_url: Optional[str] = None

    @staticmethod
    def _safe_url_for_log(url: str) -> str:
        if not url:
            return ""
        try:
            parts = urlsplit(url)
            query = "&".join(
                f"{name}=<redacted>"
                for name, _value in parse_qsl(parts.query, keep_blank_values=True)
            )
            fragment = "<redacted>" if parts.fragment else ""
            return urlunsplit((parts.scheme, parts.netloc, parts.path, query, fragment))
        except Exception:
            return "<unparseable url>"

    def _resolved_user_data_dir(self) -> Optional[Path]:
        if self._user_data_dir is None:
            return None
        return resolve_user_data_dir(self._user_data_dir)

    def _list_process_table(self) -> List[ProcessCommand]:
        """Return process-table rows for profile ownership diagnostics."""
        try:
            return list_process_commands()
        except ProcessTableUnavailableError:
            raise
        except RuntimeError as exc:
            raise WebwrightServiceError(f"Failed to inspect process table: {exc}") from exc

    def _profile_owner(self):
        user_data_dir = self._resolved_user_data_dir()
        if user_data_dir is None:
            return None
        return profile_process_owner(
            user_data_dir,
            processes=self._list_process_table(),
        )

    def _profile_owner_error(
        self,
        owner,
        *,
        parent_command_unavailable: bool = False,
    ) -> WebwrightServiceError:
        return WebwrightServiceError(
            format_profile_in_use_message(
                self._resolved_user_data_dir(),
                owner,
                parent_command_unavailable=parent_command_unavailable,
            )
        )

    def _acquire_profile_lifecycle_lock(self) -> None:
        """Serialize Webwright with every other backend using this profile."""
        user_data_dir = self._resolved_user_data_dir()
        if user_data_dir is None:
            raise WebwrightServiceError("Cannot lock a browser profile before it is resolved.")
        if self._lifecycle_lock_file is not None:
            if self._lifecycle_lock_profile == user_data_dir:
                return
            raise WebwrightServiceError("Cannot switch Chrome profiles while the current profile is open.")
        self._lifecycle_lock_file = acquire_profile_lifecycle_lock(user_data_dir)
        self._lifecycle_lock_profile = user_data_dir

    def _release_profile_lifecycle_lock(self) -> None:
        """Release this service's persistent-profile ownership lock."""
        if self._lifecycle_lock_file is None:
            return
        try:
            release_profile_lifecycle_lock(self._lifecycle_lock_file)
        finally:
            self._lifecycle_lock_file = None
            self._lifecycle_lock_profile = None

    def _raise_if_profile_in_use(self) -> None:
        try:
            owner = self._profile_owner()
        except ProcessTableUnavailableError as exc:
            raise WebwrightServiceError(
                f"Cannot verify whether Chrome profile {self._resolved_user_data_dir()} is in use "
                "because the process table cannot be inspected."
            ) from exc
        if owner is not None:
            raise self._profile_owner_error(owner)

    def _cleanup_stale_profile_locks(self) -> None:
        """Remove runtime artifacts only when no live Chrome owns this profile."""
        user_data_dir = self._resolved_user_data_dir()
        if user_data_dir is None:
            return
        try:
            remove_stale_profile_artifacts(
                user_data_dir,
                owner_lookup=self._profile_owner,
                process_is_running=pid_is_running,
            )
        except ProfileInUseError as exc:
            raise self._profile_owner_error(
                exc.owner,
                parent_command_unavailable=exc.parent_command_unavailable,
            ) from exc
        except ProcessTableUnavailableError as exc:
            raise WebwrightServiceError(
                f"Cannot remove stale Chrome profile artifacts for {user_data_dir} because "
                "the process table cannot be inspected."
            ) from exc
        except OSError as exc:
            raise WebwrightServiceError(
                f"Failed to remove stale browser lock file for {user_data_dir}: {exc}"
            ) from exc

    @staticmethod
    def _reset_tabs_for_restore(environment) -> None:
        """Leave one blank tab so ``--restore-last-session`` reloads no site page."""
        page = environment._page
        if page is None:
            raise WebwrightServiceError("Webwright exposed no page to keep")
        for other in list(environment._context.pages):
            if other is not page:
                environment._run(other.close())
        environment._run(page.goto("about:blank"))

    def _request_started_browser_close(self, environment) -> Optional[bool]:
        """Ask the Chrome this service started in ``local_cdp`` mode to exit.

        Returns ``None`` when this service started no Chrome, otherwise whether
        CDP ``Browser.close`` could be sent.
        """
        if not self._started_browser:
            return None
        # Cleared first: a retry would run without the lock and could kill
        # another command's Chrome.
        self._started_browser = False
        browser = getattr(environment, "_browser", None)
        if browser is None:
            return False
        try:
            self._reset_tabs_for_restore(environment)
        except Exception as exc:  # noqa: BLE001 - never blocks the close.
            logger.warning("Tab reset before Browser.close failed: %s", exc)
        try:
            session = environment._run(browser.new_browser_cdp_session())
        except Exception as exc:  # noqa: BLE001 - the hard stop covers it.
            logger.debug("No CDP session to close Chrome: %s", exc)
            return False
        try:
            environment._run(session.send("Browser.close"))
        except Exception as exc:  # noqa: BLE001
            # Chrome can disconnect before acknowledging.
            logger.debug("Browser.close was not acknowledged: %s", exc)
        return True

    def _finish_started_browser_close(self, requested: Optional[bool]) -> None:
        """Hard-stop the started Chrome unless it exited when asked.

        Webwright leaves it running on close. A clean exit never reads the
        process table, which some command sandboxes block. Callers must still
        hold the profile lifecycle lock.
        """
        if requested is None:
            return
        # The endpoint goes quiet before Chrome has exited; Chrome removes its
        # SingletonLock last. Reopening the profile before that would fail as
        # already in use. Neither present means no Chrome of ours is left, which
        # is also how a launch the sandbox refused looks.
        singleton_lock = self._resolved_user_data_dir() / "SingletonLock"
        deadline = time.monotonic() + (_CDP_SHUTDOWN_TIMEOUT_SECONDS if requested else 0)
        while _cdp_endpoint_answers(self._cdp_url) or singleton_lock.is_symlink():
            if time.monotonic() >= deadline:
                break
            time.sleep(_CDP_SHUTDOWN_POLL_SECONDS)
        else:
            return
        try:
            terminate_profile_processes(self._resolved_user_data_dir())
        except RuntimeError as exc:
            raise WebwrightServiceError(
                f"Failed to stop Chrome for profile {self._resolved_user_data_dir()}: {exc}"
            ) from exc

    def _require_open(self) -> None:
        if not self._opened or self._environment is None:
            raise WebwrightServiceError(
                f"No browser open for session '{self.session}'. Call browser_open() first."
            )

    def _page(self):
        self._require_open()
        page = getattr(self._environment, "_page", None)
        if page is None:
            raise WebwrightServiceError(
                f"Webwright did not expose a page for session '{self.session}'."
            )
        return page

    def _context(self):
        self._require_open()
        context = getattr(self._environment, "_context", None)
        if context is None:
            raise WebwrightServiceError(
                f"Webwright did not expose a browser context for session '{self.session}'."
            )
        return context

    def _run(self, coro):
        self._require_open()
        return self._environment._run(coro)

    def _run_on_page(self, factory):
        page = self._page()
        return self._run(factory(page))

    def _page_info(self) -> Dict[str, Any]:
        if not self._opened or self._environment is None:
            return {"url": "", "title": "", "console_errors": 0, "console_warnings": 0}
        page = self._page()
        title = ""
        try:
            title = self._run(page.title())
        except Exception:
            title = ""
        return {
            "url": getattr(page, "url", "") or "",
            "title": title,
            "console_errors": 0,
            "console_warnings": 0,
        }

    def browser_open(
        self,
        url: Optional[str] = None,
        headed: bool = False,
        persistent_profile_dir: Optional[Path] = None,
        user_agent: Optional[str] = None,
        window_size: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Open a Webwright local browser against a persistent profile."""
        if persistent_profile_dir is None:
            raise WebwrightServiceError(
                "browser_open: persistent_profile_dir is required. "
                "Pass config.get_persistent_profile_dir() from the caller."
            )
        if headed and os.getenv("CLI_TOOL_TEST_NO_HEADED_BROWSER") == "1":
            headed = False
        if self._opened:
            self.browser_close()

        profile_dir = resolve_user_data_dir(persistent_profile_dir)
        profile_dir.mkdir(parents=True, exist_ok=True)
        self._user_data_dir = profile_dir

        width_height = _parse_window_size(window_size)
        self._acquire_profile_lifecycle_lock()
        try:
            self._cleanup_stale_profile_locks()

            launch_args: list[str] = ["--restore-last-session"]
            if user_agent:
                launch_args.append(f"--user-agent={user_agent}")
            # Webwright ignores ``headless`` in local_cdp mode.
            if self.browser_mode == "local_cdp" and not headed:
                launch_args.append("--headless=new")

            output_dir = profile_dir.parent / "webwright" / self.session
            kwargs: dict[str, Any] = {
                "browser_mode": self.browser_mode,
                "headless": not headed,
                "output_dir": output_dir,
                "user_data_dir": profile_dir,
                "browser_timeout_ms": self.default_timeout * 1000,
                "browser_navigation_timeout_ms": self.default_timeout * 1000,
                "launch_args": launch_args,
            }
            if self.local_cdp_url is not None:
                kwargs["local_cdp_url"] = self.local_cdp_url
            if self.local_cdp_executable is not None:
                kwargs["local_cdp_executable"] = self.local_cdp_executable
            if self.local_cdp_new_page is not None:
                kwargs["local_cdp_new_page"] = self.local_cdp_new_page
            if self.local_cdp_close_page_on_exit is not None:
                kwargs["local_cdp_close_page_on_exit"] = self.local_cdp_close_page_on_exit
            if self.local_cdp_close_started_browser_on_exit is not None:
                kwargs["local_cdp_close_started_browser_on_exit"] = (
                    self.local_cdp_close_started_browser_on_exit
                )
            if width_height is not None:
                kwargs["browser_width"], kwargs["browser_height"] = width_height

            env_cls = _load_local_browser_environment()
            environment = env_cls(**kwargs)
            self._environment = environment
            if self.browser_mode == "local_cdp":
                # Webwright starts Chrome only when nothing answers here, and
                # only a Chrome it starts is ours to close.
                self._cdp_url = environment.config.local_cdp_url
                self._started_browser = not _cdp_endpoint_answers(self._cdp_url)
            environment.prepare(
                task=f"Open {url}" if url else "Open browser",
                task_id=self.session,
                start_url=url or None,
            )
            self._opened = True
            return self._page_info()
        except Exception as exc:
            try:
                self._close_browser_locked()
            except WebwrightServiceError as close_exc:
                if self.browser_mode == "local_cdp":
                    # The user needs to know Chrome may still be running.
                    raise WebwrightServiceError(
                        f"Failed to open Webwright browser: {exc}. {close_exc}"
                    ) from exc
                logger.debug("Failed to close Webwright after open error: %s", close_exc)
            finally:
                self._release_profile_lifecycle_lock()
            if isinstance(exc, WebwrightServiceError):
                raise
            raise WebwrightServiceError(f"Failed to open Webwright browser: {exc}") from exc

    def _close_browser_locked(self) -> None:
        """Close Webwright-owned state while the profile lock remains held."""
        environment = self._environment
        self._environment = None
        self._opened = False
        requested = self._request_started_browser_close(environment)
        try:
            if environment is not None:
                environment.close()
        except Exception as exc:
            raise WebwrightServiceError(
                f"Failed to close Webwright browser: {exc}"
            ) from exc
        finally:
            self._finish_started_browser_close(requested)

    def browser_close(self) -> Dict[str, Any]:
        try:
            self._close_browser_locked()
            return {"success": True, "message": "Browser closed"}
        finally:
            self._release_profile_lifecycle_lock()

    def page_goto(self, url: str, wait_until: str | None = "domcontentloaded") -> Dict[str, Any]:
        self._run_on_page(lambda page: page.goto(url, wait_until=wait_until))
        return self._page_info()

    def goto(self, url: str, wait_until: str = None) -> None:
        self.page_goto(url, wait_until=wait_until or "domcontentloaded")

    def evaluate(self, js: str, arg: Any = None) -> Any:
        if arg is None:
            return self._run_on_page(lambda page: page.evaluate(js))
        return self._run_on_page(lambda page: page.evaluate(js, arg))

    def iframe_target(self, url_substr: str) -> Optional[str]:
        """Return the URL of the first iframe containing ``url_substr``."""
        if not url_substr:
            raise WebwrightServiceError("iframe_target: url_substr must be non-empty")
        page = self._page()
        for frame in page.frames:
            if url_substr in (frame.url or ""):
                return frame.url
        return None

    def evaluate_in_iframe(self, url_substr: str, js: str, arg: Any = None) -> Any:
        """Run JS inside the first iframe whose URL contains ``url_substr``."""
        page = self._page()
        frame = next((candidate for candidate in page.frames if url_substr in (candidate.url or "")), None)
        if frame is None:
            return None
        if arg is None:
            return self._run(frame.evaluate(js))
        return self._run(frame.evaluate(js, arg))

    def page_eval(self, js: str, arg: Any = None) -> Dict[str, Any]:
        return {"result": self.evaluate(js, arg)}

    def keyboard_press(self, key: str) -> Dict[str, Any]:
        self._run_on_page(lambda page: page.keyboard.press(key))
        return self._page_info()

    def type_text(self, text: str) -> Dict[str, Any]:
        self._run_on_page(lambda page: page.keyboard.type(text))
        return self._page_info()

    def cookie_list(self) -> List[Dict[str, Any]]:
        context = self._context()
        cookies = self._run(context.cookies())
        if not isinstance(cookies, list):
            raise WebwrightServiceError(
                f"Webwright context.cookies() returned unexpected payload: {cookies!r}"
            )
        return cookies

    def localstorage_list(self) -> List[Dict[str, str]]:
        result = self.evaluate(
            "() => Object.entries(localStorage).map(([key, value]) => ({key, value}))"
        )
        return result or []

    def data_delete(self) -> Dict[str, Any]:
        user_data_dir = self._resolved_user_data_dir()
        if user_data_dir is None:
            return {"success": True, "message": "Session data deleted"}
        try:
            self._acquire_profile_lifecycle_lock()
            self._close_browser_locked()
            self._raise_if_profile_in_use()
            self._cleanup_stale_profile_locks()
            if user_data_dir.exists():
                shutil.rmtree(user_data_dir)
            return {"success": True, "message": "Session data deleted"}
        finally:
            self._release_profile_lifecycle_lock()

    def locator(self, selector: str) -> _ServiceLocator:
        return _ServiceLocator(self, selector)

    def get_by_role(self, role: str, *, name=None, exact: bool = False) -> _ServiceLocator:
        return _ServiceLocator.from_role(self, role, name, exact=exact)

    def get_by_placeholder(self, text: str) -> _ServiceLocator:
        return _ServiceLocator(self, f'[placeholder="{text}"]')

    def wait_for_timeout(self, ms: int) -> None:
        time.sleep(ms / 1000)

    def wait_for_selector(
        self,
        selector: str,
        *,
        state: str = "visible",
        timeout: int = 30000,
    ) -> Optional[_ServiceElement]:
        valid_states = ("attached", "visible", "hidden", "detached")
        if state not in valid_states:
            raise WebwrightServiceError(
                f"wait_for_selector: state must be one of {valid_states}, got {state!r}"
            )
        self._run_on_page(
            lambda page: page.wait_for_selector(selector, state=state, timeout=timeout)
        )
        if state in ("hidden", "detached"):
            return None
        return _ServiceElement(self, css=selector)

    def query_selector(self, selector: str) -> Optional[_ServiceElement]:
        present = self.evaluate(
            f"() => !!document.querySelector({json.dumps(selector)})"
        )
        if not present:
            return None
        return _ServiceElement(self, css=selector)

    def aria_snapshot(self, selector: str = "body", *, timeout: int = 5000) -> str:
        async def _snapshot(page):
            return await page.locator(selector).aria_snapshot(timeout=timeout)

        return self._run_on_page(_snapshot)

    @property
    def url(self) -> str:
        try:
            return self._page_info().get("url", "")
        except Exception:
            return ""
