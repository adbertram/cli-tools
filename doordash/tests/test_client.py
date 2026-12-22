"""DoorDash client regressions."""

from types import SimpleNamespace

import pytest

from doordash_cli import client as client_module
from doordash_cli.browser import DoorDashBrowser, DoorDashCheckoutBrowser
from doordash_cli.client import DoordashClient
from doordash_cli.reorder import ReorderResult

ORDER_UUID = "0c3b80bc-fdf9-4ce8-9b32-5e1fbca9c900"


def test_http_client_adds_csrf_headers_from_browser_cookies(monkeypatch):
    client = DoordashClient()

    monkeypatch.setattr(
        client,
        "_load_session_cookies",
        lambda: {
            "ddweb_session_id": "session",
            "XSRF-TOKEN": "csrf-token",
        },
    )

    http_client = client._create_http_client()

    assert http_client.headers["x-csrf-token"] == "csrf-token"
    assert http_client.headers["x-csrftoken"] == "csrf-token"
    assert http_client.headers["x-xsrf-token"] == "csrf-token"
    assert http_client.cookies.get("ddweb_session_id") == "session"


class _Closable:
    def __init__(self, events, name):
        self.events = events
        self.name = name

    def close(self):
        self.events.append(f"close {self.name}")


def _reorder_client(monkeypatch, events, run_flow, prewarmed=None):
    config = SimpleNamespace(_prewarmed_browser=prewarmed)
    monkeypatch.setattr(client_module, "get_config", lambda: config)
    monkeypatch.setattr(client_module, "run_reorder_flow", run_flow)
    monkeypatch.setattr(
        DoorDashCheckoutBrowser,
        "get_page",
        lambda self, url=None: events.append("open checkout") or self,
    )
    monkeypatch.setattr(
        DoorDashCheckoutBrowser, "close", lambda self: events.append("close checkout")
    )
    client = DoordashClient()
    order = SimpleNamespace(orderUuid=ORDER_UUID, cart_summary=lambda: [])
    monkeypatch.setattr(client, "list_orders", lambda **_kwargs: [order])
    monkeypatch.setattr(client, "reorder_order_via_api", lambda _uuid: "cart-1")
    return client


def test_confirmed_reorder_runs_checkout_in_its_own_headed_browser(monkeypatch):
    events = []

    def run_flow(page, **_kwargs):
        assert type(page) is DoorDashCheckoutBrowser
        events.append("flow")
        return ReorderResult(
            order_id=ORDER_UUID, order_uuid=ORDER_UUID, confirm=True, submitted=True
        )

    prewarmed = _Closable(events, "prewarmed")
    client = _reorder_client(monkeypatch, events, run_flow, prewarmed=prewarmed)
    client._browser = _Closable(events, "held")

    result = client.reorder(ORDER_UUID, confirm=True)

    assert result.submitted is True
    assert events == [
        "close held",
        "close prewarmed",
        "open checkout",
        "flow",
        "close checkout",
    ]
    assert client.config._prewarmed_browser is None


def test_failed_checkout_still_closes_its_browser(monkeypatch):
    events = []

    def run_flow(page, **_kwargs):
        raise RuntimeError("checkout failed")

    client = _reorder_client(monkeypatch, events, run_flow)

    with pytest.raises(RuntimeError, match="checkout failed"):
        client.reorder(ORDER_UUID, confirm=True)

    assert events == ["open checkout", "close checkout"]


def test_list_stores_closes_its_browser(monkeypatch):
    events = []
    page = SimpleNamespace(
        wait_for_selector=lambda *_args, **_kwargs: None,
        wait_for_timeout=lambda _ms: None,
        evaluate=lambda _js: [],
    )
    monkeypatch.setattr(client_module, "get_config", lambda: SimpleNamespace())
    monkeypatch.setattr(DoorDashBrowser, "get_page", lambda self, url=None: page)
    monkeypatch.setattr(
        DoorDashBrowser, "close", lambda self: events.append("close")
    )
    client = DoordashClient()
    client._browser = DoorDashBrowser(client.config)

    assert DoordashClient.list_stores.__wrapped__(client) == []
    assert events == ["close"]
