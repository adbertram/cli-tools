"""Ensure list_messages never mistakes a Cloudflare block page for an empty inbox."""
from unittest.mock import MagicMock
import pytest

from brickowl_cli.browser import BrickOwlBrowser


def _make_browser(url: str, title: str, body_text: str, rows=None):
    browser = object.__new__(BrickOwlBrowser)
    page = MagicMock()
    page.url = url
    page.title.return_value = title

    def _wait_for_selector(*_args, **_kwargs):
        if rows is None:
            raise TimeoutError("no rows")

    def _evaluate(script):
        if "document.body" in script:
            return body_text
        return rows if rows is not None else []

    page.wait_for_selector.side_effect = _wait_for_selector
    page.evaluate.side_effect = _evaluate
    browser._page = page
    browser._ensure_authenticated = MagicMock()
    browser.get_user_id = MagicMock(return_value="992223")
    return browser


def test_list_messages_raises_on_cloudflare_block_even_with_messages_url():
    browser = _make_browser(
        url="https://www.brickowl.com/user/992223/messages",
        title="Attention Required! | Cloudflare",
        body_text="Sorry, you have been blocked",
    )
    with pytest.raises(RuntimeError, match="Cloudflare"):
        BrickOwlBrowser.list_messages.__wrapped__(browser)


def test_list_messages_returns_empty_on_real_empty_inbox():
    browser = _make_browser(
        url="https://www.brickowl.com/user/992223/messages",
        title="Messages - Brick Owl",
        body_text="No messages found.",
    )
    assert BrickOwlBrowser.list_messages.__wrapped__(browser) == []
