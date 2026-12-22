"""Every failure exits non-zero and prints one {"error": {"code", "message"}} value."""
import pytest
import requests
from typer.testing import CliRunner

from conftest import answer, recorded
from instacart_cli.main import app


def test_expired_session_reported_by_instacart(instacart, run):
    instacart.queue("PersonalOrderHistory", answer(recorded("signed_out.json")))
    code, output = run("orders", "list")
    assert code == 2
    assert output["error"]["code"] == "session_expired"


def test_expired_cookie_and_missing_session_send_nothing(instacart, save_session, run):
    save_session(expires=1)
    code, output = run("orders", "list")
    assert (code, output["error"]["code"]) == (2, "session_expired")
    assert instacart.sent == []


def test_no_saved_session(instacart, tmp_path, run):
    next(tmp_path.rglob("session.json")).unlink()
    code, output = run("orders", "list")
    assert (code, output["error"]["code"]) == (2, "session_expired")


@pytest.mark.parametrize(
    "blocked",
    [
        answer("Forbidden", status=403),
        answer("Too many", status=429),
        answer("", status=202, headers={"x-amzn-waf-action": "challenge"}),
        answer("<html>Are you human?</html>"),
    ],
    ids=["403", "429", "challenge", "page-instead-of-data"],
)
def test_bot_block_stops_after_one_request(instacart, run, blocked):
    instacart.queue("PersonalOrderHistory", blocked)
    code, output = run("orders", "list", "--all")
    assert code == 1
    assert output["error"]["code"] == "bot_blocked"
    assert len(instacart.sent) == 1


def test_bot_block_on_the_receipt_page(instacart, run):
    instacart.queue("PersonalOrderHistory", answer(recorded("history_page_1.json")))
    instacart.queue("PostCheckoutOrderDelivery", answer(recorded("order_delivery.json")))
    instacart.queue("Items", answer(recorded("items.json")))
    instacart.queue("receipt", answer("Forbidden", status=403))
    _, output = run("orders", "get", "90000000000000040")
    assert output["error"]["code"] == "bot_blocked"


def test_cart_does_not_carry_on_after_a_block(instacart, run):
    cart = {"id": "1", "retailer": {"name": "Test Market"}, "cartItemCollection": {"cartItems": []}}
    instacart.queue("PersonalActiveCarts", answer({"data": {"userCarts": {"carts": [cart, cart]}}}))
    instacart.queue("UserCart", answer("Forbidden", status=403))
    _, output = run("cart", "list")
    assert output["error"]["code"] == "bot_blocked"
    assert len(instacart.sent) == 2


def test_network_failure_is_retried_then_reported(instacart, run):
    instacart.queue("PersonalOrderHistory", *[requests.exceptions.Timeout("slow")] * 4)
    _, output = run("orders", "list")
    assert output["error"]["code"] == "network"
    assert len(instacart.sent) == 4


@pytest.mark.parametrize("kind", [requests.exceptions.ConnectionError, requests.exceptions.InvalidURL])
def test_a_failed_receipt_request_never_prints_its_private_link(instacart, kind):
    page = recorded("history_page_1.json")
    page["data"]["orderDeliveriesConnection"]["nodes"][0]["receiptUrl"] = "https://example.com/r?token=PRIVATE"
    instacart.queue("PersonalOrderHistory", answer(page))
    instacart.queue("PostCheckoutOrderDelivery", answer(recorded("order_delivery.json")))
    instacart.queue("Items", answer(recorded("items.json")))
    # requests puts the address it was called with into its own error text.
    instacart.queue("receipt", *[kind("Max retries exceeded with url: /r?token=PRIVATE")] * 4)
    result = CliRunner().invoke(app, ["orders", "get", "90000000000000040"])
    assert result.exit_code == 1
    assert '"network"' in result.stdout and kind.__name__ in result.stdout
    assert "PRIVATE" not in result.output + result.stderr
    assert "token" not in result.output + result.stderr


def test_an_interrupt_prints_an_error_value(instacart, run):
    instacart.queue("PersonalOrderHistory", KeyboardInterrupt())
    code, output = run("orders", "list")
    assert (code, output["error"]["code"]) == (130, "internal")


@pytest.mark.parametrize(
    "args",
    [
        ("orders", "list", "--since", "yesterday"),
        ("orders", "list", "--nope"),
        ("orders", "get"),
        ("orders", "get", "not-a-number"),
        ("orders", "list", "--filter", "store_name:eq:ALDI"),
    ],
)
def test_bad_arguments_send_nothing(instacart, run, args):
    code, output = run(*args)
    assert code != 0
    assert instacart.sent == []
    assert output["error"]["code"] == "bad_arguments"
