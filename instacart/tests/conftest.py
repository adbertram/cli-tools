"""Run the real commands against recorded Instacart answers. No test touches the network."""
import copy
import json
import signal
from pathlib import Path

import pytest
import requests
from typer.testing import CliRunner

from instacart_cli import client as client_module
from instacart_cli import config as config_module
from instacart_cli.main import app

RECORDED = Path(__file__).parent / "recorded"
FUTURE = 4102444800  # 2100-01-01


@pytest.fixture(autouse=True)
def interrupt_handler():
    """``orders create`` leaves SIGINT ignored once an order is sent; a real run ends right after."""
    handler = signal.getsignal(signal.SIGINT)
    yield
    signal.signal(signal.SIGINT, handler)


def recorded(name):
    text = (RECORDED / name).read_text()
    return json.loads(text) if name.endswith(".json") else text


def answer(body="", status=200, content_type=None, headers=None):
    """Build a real requests.Response so header and JSON handling are the library's own."""
    response = requests.Response()
    response.status_code = status
    is_json = not isinstance(body, str)
    response._content = (json.dumps(body) if is_json else body).encode()
    response.headers["Content-Type"] = content_type or ("application/json" if is_json else "text/html")
    response.headers.update(headers or {})
    return response


class Instacart:
    """Stands in for instacart.com. Answers are queued per operation; "receipt" is the receipt page."""

    def __init__(self):
        self.answers = {}
        self.live = {}  # operation -> function of its variables, used when nothing is queued
        self.sent = []

    def queue(self, operation, *answers):
        self.answers.setdefault(operation, []).extend(answers)

    def request(self, method, url, **kwargs):
        payload = kwargs.get("json") or {}
        operation = payload.get("operationName", "receipt")
        self.sent.append({"operation": operation, "url": url, **payload})
        queued = self.answers.get(operation)
        reply = queued.pop(0) if queued else self.live[operation](payload["variables"])
        if isinstance(reply, BaseException):
            raise reply
        return reply

    def variables(self, operation):
        return [sent["variables"] for sent in self.sent if sent["operation"] == operation]


@pytest.fixture
def save_session(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    monkeypatch.setattr(client_module, "_client", None)
    monkeypatch.setattr(config_module, "_configs", {})
    profile = tmp_path / "cli-tools" / "instacart" / "authentication_profiles" / "default"
    profile.mkdir(parents=True)

    def save(expires=FUTURE, **extra):
        cookies = [{"name": "__Host-instacart_sid", "value": "FAKE", "expires": expires}]
        (profile / "session.json").write_text(json.dumps({"cookies": cookies, **extra}))

    return save


@pytest.fixture
def instacart(save_session, monkeypatch):
    save_session()
    site = Instacart()
    monkeypatch.setattr(requests, "request", site.request)
    monkeypatch.setattr(client_module.time, "sleep", lambda seconds: None)
    return site


class Store:
    """A store at the account's address. Keeps a cart, and answers like the recordings.

    The checkout answers that change or finish an order are made up from the names in the
    site's code, because those requests have never been sent.
    """

    def __init__(self, site):
        self.site = site
        self.cart = {}  # item id -> quantity
        self.products = recorded("products.json")["data"]["items"]
        self.session = recorded("checkout_session.json")["data"]["initializeCheckout"]
        self.invoice = recorded("invoice.json")
        for operation, name in (
            ("GetLastUserLocation", "location.json"),
            ("HomepageShopCollection", "shops.json"),
            ("ActiveCartId", "basket.json"),
            ("SearchResultsPlacements", "search.json"),
        ):
            site.live[operation] = lambda variables, name=name: answer(recorded(name))
        site.live["Items"] = self._items
        site.live["CartData"] = lambda variables: answer({"data": {"userCart": self._cart()}})
        site.live["UpdateCartItemsMutation"] = self._update_cart
        site.live["CartTotalsStorefront"] = self._line_totals
        site.live["InitializeCheckout"] = lambda variables: answer({"data": {"initializeCheckout": self.session}})
        site.live["UpdateCheckout"] = self._update_checkout
        site.live["CheckoutDraftOrderInvoiceV2"] = lambda variables: answer(self.invoice)

    def product(self, item_id):
        return next(product for product in self.products if product["id"] == item_id)

    def _items(self, variables):
        return answer({"data": {"items": [p for p in self.products if p["id"] in variables["ids"]]}})

    def _cart(self):
        lines = [
            {"id": f"line-{item_id}", "quantity": quantity, "quantityType": "each", "basketProduct": {"id": item_id}}
            for item_id, quantity in self.cart.items()
        ]
        return {"cartItemCollection": {"cartItems": lines}}

    def _update_cart(self, variables):
        reply = recorded("cart_updated.json")
        for change in variables["cartItemUpdates"]:
            self.cart[change["itemId"]] = float(change["quantity"])
            if not change["quantity"]:
                del self.cart[change["itemId"]]
        reply["data"]["updateCartItems"].update(
            cart=self._cart(), updatedItemIds=[{"itemId": c["itemId"]} for c in variables["cartItemUpdates"]]
        )
        return answer(reply)

    def _line_totals(self, variables):
        lines = []
        for item_id, quantity in self.cart.items():
            price = self.product(item_id)["price"]["viewSection"]["itemCard"]["priceString"]
            total = f"${float(price[1:].split()[0]) * quantity:.2f}"
            view = {"viewSection": {"itemsPriceString": total}}
            lines.append({"cartItemId": f"line-{item_id}", "cartItemPricing": view})
        return answer({"data": {"cartTotals": {"cartLineItems": lines}}})

    def _update_checkout(self, variables):
        updates, session = variables["checkoutUpdates"], copy.deepcopy(self.session)
        tip, slot = session["checkoutResourceSelections"]["selections"]
        if "serviceOptionUpdate" in updates:
            slot["serviceOptionSelectionToken"] = updates["serviceOptionUpdate"]["serviceOptionToken"]
        if "tipsUpdate" in updates:
            tip.update(updates["tipsUpdate"]["tippingFields"], tipInputToken=None)
        self.session = session
        return answer({"data": {"updateCheckout": session}})


@pytest.fixture
def store(instacart):
    return Store(instacart)


@pytest.fixture
def run():
    """Run a command. Returns (exit code, the one JSON value on standard output)."""

    def invoke(*args):
        result = CliRunner().invoke(app, list(args))
        return result.exit_code, json.loads(result.stdout)

    return invoke
