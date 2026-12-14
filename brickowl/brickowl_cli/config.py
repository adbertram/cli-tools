"""Configuration management for Brick Owl CLI.

Brick Owl uses a simple API key for REST API auth and
browser automation (via shared BrowserAutomation module) for
features not available via API (messages, refunds, coupons).
"""

from cli_tools_shared.config import BaseConfig, resolve_tool_dir, config_for
from cli_tools_shared.credentials import CredentialType
from cli_tools_shared.browser.user_agent import derive_real_chrome_user_agent


class Config(BaseConfig):
    """Brick Owl CLI configuration.

    Uses API_KEY credential type. Browser automation is handled by
    the shared BrowserAutomation module via get_browser().
    """

    DIST_NAME = "brickowl-cli"

    CREDENTIAL_TYPES = [CredentialType.API_KEY, CredentialType.BROWSER_SESSION]
    DEFAULT_BASE_URL = "https://api.brickowl.com/v1"
    ADDITIONAL_AUTH_FIELDS = ("USERNAME", "PASSWORD")
    ADDITIONAL_SENSITIVE_AUTH_FIELDS = ("USERNAME", "PASSWORD")

    def __init__(self, profile=None):
        super().__init__(
            tool_dir=resolve_tool_dir(self.DIST_NAME),
            profile=profile,
        )

    @property
    def headless(self) -> bool:
        """Whether to run browser in headless mode."""
        import os
        return os.getenv("HEADLESS", "true").lower() == "true"

    @property
    def browser_user_agent(self) -> str:
        """Same real-Chrome UA headed and headless.

        Cloudflare clearance earned during the headed login is UA-bound;
        the default HeadlessChrome token on later headless commands
        invalidates it and re-triggers the challenge.
        """
        override = self._get("BROWSER_USER_AGENT")
        if override:
            return override
        return derive_real_chrome_user_agent()

    def get_browser(self):
        """Return BrickOwlBrowser instance for browser-based automation."""
        from .browser import BrickOwlBrowser
        return BrickOwlBrowser(self)

    def has_api_credentials(self) -> bool:
        """Check if API key credential is configured (ignores browser session)."""
        return bool(self.api_key)


_configs = {}


def get_config(profile=None) -> Config:
    """Get or create a config instance for the given profile."""
    return config_for(Config, profile, _configs)
