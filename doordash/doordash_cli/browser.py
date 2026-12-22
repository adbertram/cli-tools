"""DoorDash browser automation."""
from cli_tools_shared.auth import WebwrightBrowserAutomation, BrowserAutomationError


class DoorDashBrowser(WebwrightBrowserAutomation):
    SESSION_NAME = "doordash"
    LOGIN_URL = "https://www.doordash.com"
    # No AUTH_CHECK_URL: the HTTP identity call in Config.test_connection() is the
    # session truth. Headless Chrome gets a Cloudflare 403 on DoorDash pages
    # (verified 2026-12-22), so this class loads none and only reads cookies.
    AUTH_URL_PATTERN = r"identity\.doordash\.com|/login|/consumer/login|/sign-in"
    AUTH_STORAGE_KEY = "consumerId"
    # DoorDash/Cloudflare accepts the real local Chrome CDP profile but rejects
    # Playwright's persistent Chrome-for-Testing profile for auth reuse.
    WEBWRIGHT_BROWSER_MODE = "local_cdp"
    WEBWRIGHT_LOCAL_CDP_URL = "http://127.0.0.1:9224"
    WEBWRIGHT_LOCAL_CDP_EXECUTABLE = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
    WEBWRIGHT_LOCAL_CDP_NEW_PAGE = False


class DoorDashPageBrowser(DoorDashBrowser):
    # DoorDash pages need a visible Chrome: Cloudflare blocks headless.
    AUTOMATION_HEADED = True


BrowserError = BrowserAutomationError
