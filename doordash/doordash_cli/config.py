"""Configuration management for DoorDash CLI."""
from typing import Optional

from cli_tools_shared.config import BaseConfig, resolve_tool_dir, config_for
from cli_tools_shared.credentials import CredentialType


class Config(BaseConfig):
    DIST_NAME = "doordash-cli"
    CREDENTIAL_TYPES = [CredentialType.BROWSER_SESSION]
    DEFAULT_BASE_URL = "https://www.doordash.com"
    # `auth status`/`auth test` prove the session with a live HTTP identity call:
    # headless Chrome gets a Cloudflare 403 on DoorDash pages.
    BROWSER_SESSION_REQUIRES_API_TEST = True

    def __init__(self, profile=None):
        super().__init__(tool_dir=resolve_tool_dir(self.DIST_NAME), profile=profile)

    @property
    def default_latitude(self) -> Optional[float]:
        value = self._get("LATITUDE")
        return float(value) if value else None

    @property
    def default_longitude(self) -> Optional[float]:
        value = self._get("LONGITUDE")
        return float(value) if value else None

    def get_browser(self):
        from .browser import DoorDashBrowser

        return DoorDashBrowser(self)

    def test_connection(self) -> dict:
        """Live identity check over HTTP; Chrome only supplies the cookies."""
        from .client import DoordashClient

        client = DoordashClient(config=self)
        try:
            data = client._graphql("getConsumerProfile")
        finally:
            client.close()
        if (data.get("consumer") or {}).get("id") is None:
            return {"api_test": "failed: not signed in to DoorDash"}
        return {"api_test": "passed"}


_configs = {}


def get_config(profile=None) -> Config:
    return config_for(Config, profile, _configs)
