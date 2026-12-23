"""``orders create``: quotes, stop rules, the single order request, and leaving the cart as it was."""
import json
import signal
import threading
import time

import pytest
import requests

from conftest import answer
from instacart_cli import ordering
from instacart_cli.checkout import Checkout
from instacart_cli.client import get_client
from instacart_cli.storefront import Storefront

CILANTRO = "items_8801-3177720"  # $0.99
LIMES = "items_8801-17498856"  # $2.75
ORANGES = "items_8801-16553260"  # $2.69
TOTAL = 1497  # the recorded invoice
EARLIEST, LATER = "383696970", "10608645160"


@pytest.fixture
def create(tmp_path, run):
    def invoke(*options, items=((CILANTRO, 1),), max_total=TOTAL):
        path = tmp_path / "items.json"
        path.write_text(json.dumps([{"item_id": i, "quantity": q, "name": f"wanted {i}"} for i, q in items]))
        return run(
            "orders", "create", "--retailer", "12", "--items", str(path), "--max-total", str(max_total), *options
        )

    return invoke


def order_requests(instacart):
    return len(instacart.variables("FinalizeCheckout"))


def finalize(typename, **fields):
    return answer({"data": {"finalizeCheckout": {"__typename": typename, **fields}}})


PLACED = {"orderDeliveryId": "90000000000000099", "legacyOrderId": "90000000000000098"}


# ==================== Dry run ====================


def test_quote(store, instacart, create):
    code, quote = create("--dry-run")
    assert code == 0
    slots = quote.pop("slots")
    assert quote == {
        "outcome": "quote",
        "reason": None,
        "reason_detail": None,
        "retailer_id": "12",
        "items": [
            {
                "item_id": CILANTRO,
                "product_id": "3177720",
                "name": "Cilantro Bunch, each",
                "quantity_requested": 1.0,
                "quantity_available": 1.0,
                "quantity_before": 0.0,
                "unit_price_cents": 99,
                "total_cents": 99,
                "in_stock": True,
                "substituted": False,
            }
        ],
        "already_in_cart": [],
        "subtotal_cents": 99,
        "fees": [
            {"name": "Delivery fee", "cents": 799},
            {"name": "Service fee", "cents": 299},
            {"name": "Priority fee", "cents": 100},
        ],
        "fees_cents": 1198,
        "tax_cents": 0,
        "tip_cents": 200,
        "total_cents": TOTAL,
        "slot_id": EARLIEST,
        "order_id": None,
        "submitted_at": None,
    }
    assert [slot["slot_id"] for slot in slots][:2] == [EARLIEST, "196625589"]
    assert [slot["fee_cents"] for slot in slots] == [899, 799, 199, 199, 199]
    assert order_requests(instacart) == 0
    assert store.cart == {}


def test_free_delivery_shown_as_zero_dollars(store, create):
    offered = store.session["checkoutResourceCollection"]["resources"][0]["pricedServiceOptions"]
    for layer in offered["presentableFormat"]["layeredOptions"]:
        option = layer["layeredOption"]
        lines = [line for day in option.get("dateGroups") or [] for line in day["serviceOptionLines"]]
        for slot in [*([option["serviceOption"]] if option.get("serviceOption") else []), *lines]:
            slot["viewSection"]["priceFormattedAttributesString"] = {"sections": [{"text": "$0"}]}
    _, quote = create("--dry-run")
    assert [slot["fee_cents"] for slot in quote["slots"]] == [0, 0, 0, 0, 0]


def test_a_dry_run_checkout_refuses_to_place_the_order(store, instacart):
    checkout = Checkout(get_client(), Storefront(get_client(), "12"), dry_run=True)
    with pytest.raises(RuntimeError):
        checkout.place()
    assert order_requests(instacart) == 0


def test_slot_times_match_what_the_page_shows(store, create, monkeypatch):
    monkeypatch.setenv("TZ", "America/Chicago")
    import time

    time.tzset()
    try:
        _, quote = create("--dry-run")
    finally:
        monkeypatch.undo()
        time.tzset()
    # The page showed "Tomorrow, Dec 23" and "9am-11am" for this one.
    slot = next(slot for slot in quote["slots"] if slot["slot_id"] == LATER)
    assert (slot["starts_at"], slot["ends_at"]) == ("2026-12-23T09:00:00-06:00", "2026-12-23T11:00:00-06:00")


@pytest.mark.parametrize(
    "before, during",
    [
        ({LIMES: 2.0}, {LIMES: 2.0, CILANTRO: 3.0}),  # other items only
        ({LIMES: 2.0, CILANTRO: 1.0}, {LIMES: 2.0, CILANTRO: 3.0}),  # wanted item there, fewer of it
        ({CILANTRO: 5.0}, {CILANTRO: 5.0}),  # wanted item there, more of it: never lowered
    ],
)
def test_dry_run_leaves_the_cart_as_it_was(store, instacart, create, before, during):
    store.cart = dict(before)
    seen = []
    checkout = instacart.live["InitializeCheckout"]
    instacart.live["InitializeCheckout"] = lambda variables: seen.append(dict(store.cart)) or checkout(variables)
    code, quote = create("--dry-run", items=[(CILANTRO, 3)])
    assert (code, quote["outcome"]) == (0, "quote")
    assert seen == [during]
    assert store.cart == before
    # Each cart line is in one list only, whole.
    assert {item["item_id"]: item["quantity"] for item in quote["already_in_cart"]} == {
        item_id: amount for item_id, amount in before.items() if item_id != CILANTRO
    }
    cilantro = quote["items"][0]
    assert cilantro["quantity_before"] == before.get(CILANTRO, 0.0)
    assert cilantro["quantity_available"] == during[CILANTRO]
    assert cilantro["total_cents"] == 99 * during[CILANTRO]
    assert order_requests(instacart) == 0


def test_item_id_from_an_order_at_another_location(store, create):
    # Past orders at one retailer come from more than one location; the id asked for is the one reported.
    old = "items_7777-3177720"
    store.cart = {CILANTRO: 1.0}
    code, quote = create("--dry-run", "--required", old, items=[(old, 2)])
    item = quote["items"][0]
    assert (code, item["item_id"], item["product_id"]) == (0, old, "3177720")
    assert (item["quantity_before"], item["quantity_available"], item["total_cents"]) == (1.0, 2.0, 198)
    assert quote["already_in_cart"] == []
    assert store.cart == {CILANTRO: 1.0}


def test_already_in_cart_prices(store, create):
    store.cart = {LIMES: 2.0}
    _, quote = create("--dry-run")
    assert quote["already_in_cart"] == [
        {
            "item_id": LIMES,
            "product_id": "17498856",
            "name": "Limes",
            "quantity": 2.0,
            "unit_price_cents": 275,
            "total_cents": 550,
        }
    ]


def test_quote_reports_an_optional_item_that_is_out_of_stock(store, instacart, create):
    store.product(LIMES)["availability"]["available"] = False
    code, quote = create("--dry-run", items=[(CILANTRO, 1), (LIMES, 1)])
    assert (code, quote["outcome"]) == (0, "quote")
    limes = quote["items"][1]
    assert (limes["in_stock"], limes["quantity_available"], limes["total_cents"]) == (False, 0.0, None)
    assert [c["itemId"] for c in instacart.variables("UpdateCartItemsMutation")[0]["cartItemUpdates"]] == [CILANTRO]


def test_quote_for_a_chosen_slot_and_tip(store, instacart, create):
    # The recorded invoice still holds a $2.00 tip, so with $5.00 the lines no longer add up.
    code, quote = create("--dry-run", "--slot", LATER, "--tip-cents", "500")
    assert (code, quote["slot_id"]) == (0, LATER)
    slot, tip = (sent["checkoutUpdates"] for sent in instacart.variables("UpdateCheckout"))
    assert "serviceOptionToken" in slot["serviceOptionUpdate"]
    assert tip["tipsUpdate"] == {"tippingFields": {"customTipAmount": {"amount": 5.0, "currencyCode": "USD"}}}
    assert quote["total_cents"] == TOTAL
    assert quote["subtotal_cents"] is quote["fees_cents"] is quote["tax_cents"] is quote["tip_cents"] is None


def test_a_slot_that_is_disabled_is_not_offered(store, create):
    offered = store.session["checkoutResourceCollection"]["resources"][0]["pricedServiceOptions"]
    offered["presentableFormat"]["layeredOptions"][0]["layeredOption"]["disabled"] = True
    code, quote = create("--dry-run")
    assert (code, quote["slot_id"]) == (0, "196625589")
    assert EARLIEST not in [slot["slot_id"] for slot in quote["slots"]]


def test_preselected_slot_and_tip_change_nothing(store, instacart, create):
    create("--dry-run", "--slot", EARLIEST, "--tip-cents", "200")
    assert not instacart.variables("UpdateCheckout")


def charge_rows(store):
    return store.invoice["data"]["checkoutDraftOrderInvoiceV2"]["checkoutTotalsPresenter"]["viewSection"][
        "checkoutTotalsV2"
    ]["checkoutTotals"]


def row(label, *sections):
    parts = [{"name": name, "content": text} for name, text in sections]
    return {
        "labelStringFormatted": {"sections": [{"content": label}]},
        "amountStringFormatted": {"sections": parts},
    }


def test_a_tip_row_with_the_accepted_tip_counts_once(store, create):
    charge_rows(store).insert(-1, row("Tip", (None, "$2.00")))
    _, quote = create("--dry-run")
    assert (quote["tip_cents"], quote["fees_cents"], quote["total_cents"]) == (200, 1198, TOTAL)


def test_tax_discount_and_struck_through_prices(store, create):
    rows = charge_rows(store)
    rows[1] = row("Delivery fee", ("line_through", "$7.99"), (None, " "), ("bold", "Free"))
    rows[-1:] = [row("Sales tax", (None, "$0.07")), row("Coupon", (None, "-$1.00")), row("Total", (None, "$6.05"))]
    _, quote = create("--dry-run")
    assert (quote["tax_cents"], quote["fees_cents"], quote["total_cents"]) == (7, 299, 605)
    assert quote["fees"][0] == {"name": "Delivery fee", "cents": 0}
    assert quote["fees"][-1] == {"name": "Coupon", "cents": -100}


# ==================== Stop rules, all before the order request ====================


def stopped(store, instacart, value, reason):
    code, result = value
    assert (code, result["outcome"], result["reason"]) == (3, "rejected", reason)
    assert result["reason_detail"]
    assert result["order_id"] is result["submitted_at"] is None
    assert order_requests(instacart) == 0
    assert store.cart == {LIMES: 2.0}
    return result


@pytest.fixture
def stocked(store):
    store.cart = {LIMES: 2.0}
    return store


@pytest.fixture(params=[("--dry-run",), ("--slot", EARLIEST)], ids=["dry-run", "real"])
def mode(request):
    return request.param


def test_total_at_the_limit_passes(stocked, instacart, create):
    assert create("--dry-run", max_total=TOTAL)[0] == 0
    instacart.queue("FinalizeCheckout", finalize("CheckoutFinalizeCheckoutSuccessResponse", **PLACED))
    assert create("--slot", EARLIEST, max_total=TOTAL)[1]["outcome"] == "placed"


def test_one_cent_over_the_limit_stops(stocked, instacart, create, mode):
    result = stopped(stocked, instacart, create(*mode, max_total=TOTAL - 1), "over_max_total")
    assert result["total_cents"] == TOTAL


def test_required_item_out_of_stock(stocked, instacart, create, mode):
    stocked.product(CILANTRO)["availability"]["available"] = False
    result = stopped(stocked, instacart, create(*mode, "--required", CILANTRO), "required_item_unavailable")
    assert "Cilantro" in result["reason_detail"]


@pytest.mark.parametrize("cart", [{LIMES: 2.0}, {LIMES: 2.0, CILANTRO: 1.0}, {}])
def test_none_of_the_items_can_be_ordered(store, instacart, create, mode, cart):
    store.cart = dict(cart)
    for item_id in (CILANTRO, ORANGES):
        store.product(item_id)["availability"]["available"] = False
    code, result = create(*mode, items=[(CILANTRO, 1), (ORANGES, 1)])
    assert (code, result["outcome"], result["reason"]) == (3, "rejected", "no_items_available")
    assert result["reason_detail"]
    assert [item["quantity_available"] for item in result["items"]] == [0.0, 0.0]
    assert result["items"][0]["quantity_before"] == cart.get(CILANTRO, 0.0)
    assert not instacart.variables("InitializeCheckout") and not instacart.variables("UpdateCartItemsMutation")
    assert store.cart == cart


def test_only_a_substitute_went_into_the_cart(stocked, instacart, create, mode):
    swap_cilantro_for(ORANGES, instacart)
    result = stopped(stocked, instacart, create(*mode), "no_items_available")
    assert result["items"][0]["substituted"] is True


def test_required_item_short(stocked, instacart, create, mode):
    stocked.product(CILANTRO)["quantityAttributes"]["max"] = 2.0
    value = create(*mode, "--required", CILANTRO, items=[(CILANTRO, 3)])
    result = stopped(stocked, instacart, value, "required_item_unavailable")
    assert result["items"][0]["quantity_available"] == 2.0


def test_a_rejected_run_puts_back_a_quantity_it_raised(store, instacart, create, mode):
    store.cart = {CILANTRO: 1.0, LIMES: 2.0}
    code, result = create(*mode, items=[(CILANTRO, 3)], max_total=TOTAL - 1)
    assert (code, result["reason"]) == (3, "over_max_total")
    sent = [change["cartItemUpdates"][0]["quantity"] for change in instacart.variables("UpdateCartItemsMutation")]
    assert sent == [3.0, 1.0]
    assert store.cart == {CILANTRO: 1.0, LIMES: 2.0}


def swap_cilantro_for(substitute_id, instacart):
    real = instacart.live["UpdateCartItemsMutation"]

    def substitute(variables):
        for change in variables["cartItemUpdates"]:
            if change["itemId"] == CILANTRO:
                change["itemId"] = substitute_id
        return real(variables)

    instacart.live["UpdateCartItemsMutation"] = substitute


def test_required_item_substituted(stocked, instacart, create, mode):
    swap_cilantro_for(ORANGES, instacart)
    value = create(*mode, "--required", CILANTRO)
    result = stopped(stocked, instacart, value, "required_item_unavailable")
    assert result["items"][0]["substituted"] is True


def test_unknown_item(stocked, instacart, create, mode):
    value = create(*mode, items=[(CILANTRO, 1), ("items_8801-1", 1)])
    result = stopped(stocked, instacart, value, "item_not_found")
    assert result["items"][1]["name"] == "wanted items_8801-1"
    assert not instacart.variables("UpdateCartItemsMutation")


def test_slot_no_longer_offered(stocked, instacart, create):
    result = stopped(stocked, instacart, create("--slot", "1"), "slot_unavailable")
    assert result["slots"]


def test_a_store_with_no_slots(stocked, instacart, create, mode):
    stocked.session["checkoutResourceCollection"]["resources"][0]["pricedServiceOptions"]["presentableFormat"] = None
    result = stopped(stocked, instacart, create(*mode), "slot_unavailable")
    assert result["slots"] == []


@pytest.mark.parametrize(
    "options, reason", [(("--slot", LATER), "slot_unavailable"), (("--slot", EARLIEST, "--tip-cents", "500"), "checkout_blocked")]
)
@pytest.mark.parametrize("dry_run", [("--dry-run",), ()], ids=["dry-run", "real"])
def test_a_slot_or_tip_instacart_did_not_accept(stocked, instacart, create, options, dry_run, reason):
    # The answer still holds the slot and tip from before.
    instacart.live["UpdateCheckout"] = lambda variables: answer({"data": {"updateCheckout": stocked.session}})
    result = stopped(stocked, instacart, create(*options, *dry_run), reason)
    assert "did not accept" in result["reason_detail"]


def security_code(session):
    payment = session["checkoutResourceCollection"]["resources"][2]["buyFlowInstruments"]
    payment["ownershipVerificationRequiredInstruments"] = {"instruments": [{"instrumentReference": "credit_1"}]}


def missing_phone(session):
    session["checkoutResourceRequirements"]["pendingRequirements"] = [
        {"__typename": "CheckoutCheckoutRequirementsUserPhoneNumberRequirement"}
    ]


def terms(session):
    session["viewSection"]["buttons"]["optInTermsAndConditionsVariant"] = "true"


@pytest.mark.parametrize("block", [security_code, missing_phone, terms])
def test_checkout_needs_a_person(stocked, instacart, create, mode, block):
    block(stocked.session)
    stopped(stocked, instacart, create(*mode), "checkout_blocked")


def test_checkout_will_not_open(stocked, instacart, create, mode):
    stocked.session = {"__typename": "CheckoutCheckoutErrorsAddressServiceabilityError"}
    result = stopped(stocked, instacart, create(*mode), "checkout_blocked")
    assert "AddressServiceability" in result["reason_detail"]


def test_lines_that_do_not_add_up_to_the_total_stop_a_real_order(stocked, instacart, create):
    # The recorded invoice still holds a $2.00 tip, so with $5.00 the lines no longer add up.
    result = stopped(stocked, instacart, create("--slot", EARLIEST, "--tip-cents", "500"), "checkout_blocked")
    assert "add up" in result["reason_detail"]


@pytest.mark.parametrize("total", [1597, TOTAL])  # adds up with the page's tip, or with the accepted one
def test_a_page_with_another_tip_than_the_accepted_one_stops_a_real_order(stocked, instacart, create, total):
    # The page shows a $3.00 tip; the session accepted $2.00.
    charge_rows(stocked)[-1:] = [row("Tip", (None, "$3.00")), row("Total", (None, f"${total / 100:.2f}"))]
    _, quote = create("--dry-run", max_total=2000)
    assert (quote["outcome"], quote["total_cents"], quote["tip_cents"], quote["fees"]) == ("quote", total, None, [])
    stopped(stocked, instacart, create("--slot", EARLIEST, max_total=2000), "checkout_blocked")


# ==================== The order request ====================


def test_placed(stocked, instacart, create):
    instacart.queue("FinalizeCheckout", finalize("CheckoutFinalizeCheckoutSuccessResponse", **PLACED))
    code, result = create("--slot", EARLIEST)
    assert (code, result["outcome"], result["order_id"]) == (0, "placed", PLACED["orderDeliveryId"])
    assert result["submitted_at"]
    assert order_requests(instacart) == 1
    sent = instacart.variables("FinalizeCheckout")[0]
    assert sent["checkoutSessionId"] == "checkoutsessionv1_FAKE"
    # Instacart empties the cart itself; nothing is taken out afterwards.
    assert instacart.sent[-1]["operation"] == "FinalizeCheckout"


@pytest.mark.parametrize(
    "reply",
    [
        requests.exceptions.ReadTimeout("no answer"),
        requests.exceptions.ConnectionError("dropped"),
        answer("oops", status=502),
        answer("unavailable", status=503),
        answer("not json", content_type="application/json"),
        answer("blocked", status=403),
        answer({"errors": [{"message": "boom"}]}),
        answer({"data": {"finalizeCheckout": None}}),
        finalize("CheckoutNextAction", nextAction={}),
        finalize("SomethingNew"),
        finalize("CheckoutFinalizeCheckoutSuccessResponse"),
        finalize("CheckoutFinalizeCheckoutSuccessResponse", orderDeliveryId=None),
        finalize("CheckoutFinalizeCheckoutSuccessResponse", orderDeliveryId=""),
        KeyboardInterrupt(),
    ],
    ids=lambda reply: type(reply).__name__,
)
def test_no_clear_answer_is_unknown_and_never_sent_again(stocked, instacart, create, reply):
    instacart.live["FinalizeCheckout"] = lambda variables: reply if not isinstance(reply, BaseException) else _raise(reply)
    code, result = create("--slot", EARLIEST)
    assert (code, result["outcome"], result["order_id"]) == (4, "unknown", None)
    assert result["submitted_at"] and result["reason_detail"]
    assert order_requests(instacart) == 1
    assert instacart.sent[-1]["operation"] == "FinalizeCheckout"


def _raise(error):
    raise error


@pytest.mark.parametrize(
    "typename",
    [
        "CheckoutCheckoutErrorsFinalizeCheckoutError",
        "CheckoutCheckoutErrorsCheckoutReinitializeError",
        "CheckoutCheckoutErrorsSoftSpendLimitExceededError",
    ],
)
def test_plain_refusal(stocked, instacart, create, typename):
    instacart.queue("FinalizeCheckout", finalize(typename))
    code, result = create("--slot", EARLIEST)
    assert (code, result["outcome"], result["reason"]) == (3, "rejected", "checkout_blocked")
    assert "refused the order" in result["reason_detail"]
    assert result["submitted_at"]
    assert order_requests(instacart) == 1
    assert stocked.cart == {LIMES: 2.0}


# ==================== Failures on the way ====================


@pytest.mark.parametrize(
    "operation", ["CartData", "InitializeCheckout", "UpdateCheckout", "CheckoutDraftOrderInvoiceV2"]
)
def test_one_503_before_the_order_is_retried(store, instacart, create, operation):
    instacart.queue(operation, answer("unavailable", status=503))
    code, quote = create("--dry-run", "--slot", LATER)
    assert (code, quote["outcome"], quote["slot_id"]) == (0, "quote", LATER)
    first, again = instacart.variables(operation)[:2]
    assert first == again
    assert order_requests(instacart) == 0
    assert store.cart == {}


def test_failure_after_filling_the_cart_puts_it_back(stocked, instacart, create, mode):
    instacart.queue("InitializeCheckout", *[answer("oops", status=500)] * 4)
    code, value = create(*mode)
    assert (code, value["error"]["code"]) == (1, "network")
    assert stocked.cart == {LIMES: 2.0}
    assert order_requests(instacart) == 0


def interrupted(store, instacart, value, before):
    code, output = value
    assert (code, output["error"]["code"]) == (130, "internal")
    assert store.cart == before
    assert order_requests(instacart) == 0


@pytest.mark.parametrize("operation", ["UpdateCartItemsMutation", "InitializeCheckout", "CheckoutDraftOrderInvoiceV2"])
def test_an_interrupt_before_the_order_puts_the_cart_back(stocked, instacart, create, mode, operation):
    stocked.cart[CILANTRO] = 1.0
    instacart.queue(operation, KeyboardInterrupt())
    interrupted(stocked, instacart, create(*mode, items=[(CILANTRO, 3)]), {LIMES: 2.0, CILANTRO: 1.0})


def test_an_interrupt_while_waiting_to_send_the_order_stops_it(stocked, instacart, create, monkeypatch):
    def sleep(seconds):
        if instacart.sent[-1:] and instacart.sent[-1]["operation"] == "CheckoutDraftOrderInvoiceV2":
            instacart.sent.append({"operation": "interrupt"})
            raise KeyboardInterrupt

    monkeypatch.setattr("instacart_cli.client.time.sleep", sleep)
    interrupted(stocked, instacart, create("--slot", EARLIEST), {LIMES: 2.0})


def test_an_interrupt_while_the_cart_is_put_back_does_not_stop_that(stocked, instacart, create):
    cart = answer({"data": {"userCart": stocked._cart()}})
    instacart.queue("CartData", cart, KeyboardInterrupt())  # read before the run, then to put it back
    interrupted(stocked, instacart, create("--dry-run"), {LIMES: 2.0})


def test_a_second_interrupt_names_what_is_left_in_the_cart(stocked, instacart, create):
    cart = answer({"data": {"userCart": stocked._cart()}})
    instacart.queue("CartData", cart, KeyboardInterrupt(), KeyboardInterrupt())
    code, value = create("--dry-run")
    assert (code, value["error"]["code"]) == (1, "cart_not_restored")
    assert f"wanted {CILANTRO}" in value["error"]["message"]
    assert value["error"]["left_in_cart"] == [{"item_id": CILANTRO, "quantity": 1.0}]


def test_nothing_more_is_sent_after_a_block(stocked, instacart, create, mode):
    instacart.queue("InitializeCheckout", answer("blocked", status=403))
    code, value = create(*mode)
    assert (code, value["error"]["code"]) == (1, "cart_not_restored")
    assert "blocked" in value["error"]["message"] and f"wanted {CILANTRO}" in value["error"]["message"]
    assert value["error"]["left_in_cart"] == [{"item_id": CILANTRO, "quantity": 1.0}]
    assert instacart.sent[-1]["operation"] == "InitializeCheckout"


def test_a_cart_that_could_not_be_put_back_is_an_error(store, instacart, create):
    real = instacart.live["UpdateCartItemsMutation"]
    ignore_removal = lambda variables: real(
        {"cartItemUpdates": [change for change in variables["cartItemUpdates"] if change["quantity"]]}
    )
    instacart.live["UpdateCartItemsMutation"] = ignore_removal
    code, value = create("--dry-run")
    assert (code, value["error"]["code"]) == (1, "cart_not_restored")
    assert f"wanted {CILANTRO}" in value["error"]["message"]
    assert value["error"]["left_in_cart"] == [{"item_id": CILANTRO, "quantity": 1.0}]


@pytest.mark.parametrize(
    "reply", [answer("not json", content_type="application/json"), answer({"data": {"userCart": None}})]
)
def test_an_unreadable_cart_while_putting_it_back_names_what_is_left(store, instacart, create, reply):
    empty = answer({"data": {"userCart": {"cartItemCollection": {"cartItems": []}}}})
    instacart.queue("CartData", empty, reply)  # read once before the run, once to put it back
    code, value = create("--dry-run")
    assert (code, value["error"]["code"]) == (1, "cart_not_restored")
    assert f"wanted {CILANTRO}" in value["error"]["message"]
    assert value["error"]["left_in_cart"] == [{"item_id": CILANTRO, "quantity": 1.0}]
    assert store.cart == {CILANTRO: 1.0}


# ==================== A cart that could not be put back ====================


def not_restored(value, left):
    code, output = value
    assert set(output) == {"error"} and set(output["error"]) == {"code", "message", "left_in_cart"}
    assert (code, output["error"]["code"]) == (1, "cart_not_restored")
    assert output["error"]["left_in_cart"] == left
    return output["error"]["message"]


def one_cart_read_then_no_network(store, instacart):
    """The read before the run works; every try at putting the cart back fails."""
    before = answer({"data": {"userCart": store._cart()}})
    instacart.queue("CartData", before, *[requests.exceptions.ConnectionError("down")] * 4)


def test_restore_failing_on_the_network_after_a_failed_dry_run(stocked, instacart, create):
    stocked.cart[CILANTRO] = 1.0
    one_cart_read_then_no_network(stocked, instacart)
    instacart.queue("InitializeCheckout", *[answer("oops", status=500)] * 4)
    # Only what this run added on top of the one already there.
    message = not_restored(create("--dry-run", items=[(CILANTRO, 3)]), [{"item_id": CILANTRO, "quantity": 2.0}])
    assert "ConnectionError" in message and f"wanted {CILANTRO}" in message


def test_restore_failing_after_an_interrupt(stocked, instacart, create, mode):
    one_cart_read_then_no_network(stocked, instacart)
    interrupt_once(instacart, "InitializeCheckout")
    not_restored(create(*mode), [{"item_id": CILANTRO, "quantity": 1.0}])
    assert order_requests(instacart) == 0


def test_a_substitute_left_in_the_cart_is_listed(stocked, instacart, create):
    swap_cilantro_for(ORANGES, instacart)
    one_cart_read_then_no_network(stocked, instacart)
    not_restored(create("--dry-run"), [{"item_id": ORANGES, "quantity": 1.0}])


def oranges_go_in_and_the_answer_is_lost(store, instacart, tries=1, error=None):
    """The first request to fill the cart adds an orange and gets no answer, ``tries`` times. Later ones work."""
    real = instacart.live["UpdateCartItemsMutation"]

    def reply(variables):
        instacart.live["UpdateCartItemsMutation"] = real
        store.cart[ORANGES] = store.cart.get(ORANGES, 0.0) + 1
        if error:
            raise error
        instacart.queue("UpdateCartItemsMutation", *[answer("oops", status=500)] * (tries - 1))
        return answer("oops", status=500)

    instacart.live["UpdateCartItemsMutation"] = reply


def items_changed(instacart):
    return {c["itemId"] for sent in instacart.variables("UpdateCartItemsMutation") for c in sent["cartItemUpdates"]}


# Nobody said who put them there, so they are not taken out: they may be the family's own.
@pytest.mark.parametrize("before", [0.0, 2.0], ids=["new", "on-top"])
@pytest.mark.parametrize(
    "lost", [{"tries": 4}, {"tries": 1}, {"error": KeyboardInterrupt()}], ids=["no-answer", "retry-answered", "interrupt"]
)
def test_a_substitute_nobody_named_is_listed(stocked, instacart, create, mode, lost, before):
    if before:
        stocked.cart[ORANGES] = before
    oranges_go_in_and_the_answer_is_lost(stocked, instacart, **lost)
    message = not_restored(create(*mode), [{"item_id": ORANGES, "quantity": 1.0}])
    assert ORANGES in message
    assert stocked.cart == {LIMES: 2.0, ORANGES: before + 1}
    assert items_changed(instacart) == {CILANTRO}
    assert not instacart.variables("InitializeCheckout")
    assert order_requests(instacart) == 0


def test_a_requested_item_the_cart_already_held_is_not_lowered(stocked, instacart, create, mode):
    stocked.cart[ORANGES] = 2.0
    oranges_go_in_and_the_answer_is_lost(stocked, instacart)
    value = create(*mode, items=[(CILANTRO, 1), (ORANGES, 2)])
    not_restored(value, [{"item_id": ORANGES, "quantity": 1.0}])
    assert stocked.cart == {LIMES: 2.0, ORANGES: 3.0}
    assert order_requests(instacart) == 0


def test_a_named_substitute_is_taken_out_and_an_unnamed_one_is_listed(store, instacart, create, mode):
    swap_cilantro_for(LIMES, instacart)
    oranges_go_in_and_the_answer_is_lost(store, instacart)
    not_restored(create(*mode), [{"item_id": ORANGES, "quantity": 1.0}])
    assert store.cart == {ORANGES: 1.0}
    assert order_requests(instacart) == 0


def test_an_unnamed_substitute_is_listed_when_the_cart_cannot_be_read_again(stocked, instacart, create):
    one_cart_read_then_no_network(stocked, instacart)
    oranges_go_in_and_the_answer_is_lost(stocked, instacart)
    left = [{"item_id": CILANTRO, "quantity": 1.0}, {"item_id": ORANGES, "quantity": 1.0}]
    not_restored(create("--dry-run"), left)


def test_what_the_family_adds_during_a_run_is_no_leftover(stocked, instacart, create):
    def add_oranges(variables):
        stocked.cart[ORANGES] = 1.0
        return answer("oops", status=500)

    instacart.live["InitializeCheckout"] = add_oranges
    code, value = create("--dry-run")
    assert (code, value["error"]["code"]) == (1, "network")
    assert stocked.cart == {LIMES: 2.0, ORANGES: 1.0}


def test_left_in_cart_uses_the_item_id_that_was_asked_for(stocked, instacart, create):
    old = "items_7777-3177720"
    one_cart_read_then_no_network(stocked, instacart)
    not_restored(create("--dry-run", items=[(old, 2)]), [{"item_id": old, "quantity": 2.0}])


# ==================== SIGINT ====================


def interrupt_once(instacart, operation):
    """A real SIGINT after Instacart has acted on the request and before the answer is read."""
    real = instacart.live[operation]

    def reply(variables):
        instacart.live[operation] = real
        acted = real(variables)
        signal.raise_signal(signal.SIGINT)
        return acted

    instacart.live[operation] = reply


@pytest.mark.parametrize("started_ignored", [False, True], ids=["default", "started-ignored"])
@pytest.mark.parametrize("operation", ["UpdateCartItemsMutation", "InitializeCheckout", "CheckoutDraftOrderInvoiceV2"])
def test_sigint_before_the_order_puts_the_cart_back(stocked, instacart, create, mode, operation, started_ignored):
    if started_ignored:
        signal.signal(signal.SIGINT, signal.SIG_IGN)
    interrupt_once(instacart, operation)
    interrupted(stocked, instacart, create(*mode), {LIMES: 2.0})


def test_sigint_while_the_order_is_being_sent_leaves_the_cart_alone(stocked, instacart, create):
    instacart.live["FinalizeCheckout"] = lambda variables: finalize("CheckoutFinalizeCheckoutSuccessResponse", **PLACED)
    interrupt_once(instacart, "FinalizeCheckout")
    code, result = create("--slot", EARLIEST)
    assert (code, result["outcome"], result["order_id"]) == (4, "unknown", None)
    assert result["submitted_at"] and "KeyboardInterrupt" in result["reason_detail"]
    assert instacart.sent[-1]["operation"] == "FinalizeCheckout"
    assert stocked.cart == {LIMES: 2.0, CILANTRO: 1.0}


class InterruptedAgain(Exception):
    """A second SIGINT arriving while the first failure is being written down."""

    def __repr__(self):
        raise KeyboardInterrupt


def test_a_second_sigint_right_after_the_order_was_sent_leaves_the_cart_alone(stocked, instacart, create):
    instacart.queue("FinalizeCheckout", InterruptedAgain())
    code, result = create("--slot", EARLIEST)
    assert (code, result["outcome"]) == (4, "unknown")
    assert result["submitted_at"]
    assert instacart.sent[-1]["operation"] == "FinalizeCheckout"
    assert stocked.cart == {LIMES: 2.0, CILANTRO: 1.0}


@pytest.mark.parametrize(
    "reply, code, outcome",
    [
        (finalize("CheckoutFinalizeCheckoutSuccessResponse", **PLACED), 0, "placed"),
        (requests.exceptions.ReadTimeout("no answer"), 4, "unknown"),
        (finalize("CheckoutCheckoutErrorsFinalizeCheckoutError"), 3, "rejected"),
    ],
    ids=["placed", "unknown", "refused"],
)
def test_sigint_after_the_answer_does_not_cut_off_the_report(
    stocked, instacart, create, monkeypatch, reply, code, outcome
):
    from instacart_cli.commands import orders

    def print_after_a_sigint(value, real=orders.print_json):
        signal.raise_signal(signal.SIGINT)
        real(value)

    monkeypatch.setattr(orders, "print_json", print_after_a_sigint)
    instacart.queue("FinalizeCheckout", reply)
    got, result = create("--slot", EARLIEST)
    assert (got, result["outcome"]) == (code, outcome)
    assert result["submitted_at"]


def test_sigint_while_a_refused_order_is_cleaned_up(stocked, instacart, create):
    def refuse(variables):
        interrupt_once(instacart, "CartData")  # the next cart read is the one that puts it back
        return finalize("CheckoutCheckoutErrorsFinalizeCheckoutError")

    instacart.live["FinalizeCheckout"] = refuse
    code, result = create("--slot", EARLIEST)
    assert (code, result["outcome"]) == (3, "rejected")
    assert result["submitted_at"]
    assert stocked.cart == {LIMES: 2.0}


# ==================== The time limit on putting the cart back ====================


def hang(variables):
    threading.Event().wait(5)
    raise AssertionError("the time limit did not cut the request off")


def test_the_time_limit_fits_inside_the_runner_kill():
    assert ordering.RESTORE_SECONDS <= 45


@pytest.mark.parametrize("operation", ["CartData", "UpdateCartItemsMutation"])
def test_putting_the_cart_back_after_sigint_is_cut_off(stocked, instacart, create, monkeypatch, operation):
    monkeypatch.setattr(ordering, "RESTORE_SECONDS", 0.2)

    def interrupt(variables):
        instacart.live[operation] = hang  # from here on, the request that puts the cart back
        signal.raise_signal(signal.SIGINT)

    instacart.live["InitializeCheckout"] = interrupt
    started = time.monotonic()
    message = not_restored(create("--dry-run"), [{"item_id": CILANTRO, "quantity": 1.0}])
    assert time.monotonic() - started < 2
    assert "took more than" in message


def test_a_sigint_during_the_restore_does_not_start_the_time_limit_again(stocked, instacart, create, monkeypatch):
    monkeypatch.setattr(ordering, "RESTORE_SECONDS", 1.0)

    def slow_then_interrupted(variables):
        instacart.live["CartData"] = hang
        threading.Event().wait(0.8)
        signal.raise_signal(signal.SIGINT)

    instacart.queue("CartData", answer({"data": {"userCart": stocked._cart()}}))
    instacart.live["CartData"] = slow_then_interrupted
    started = time.monotonic()
    not_restored(create("--dry-run"), [{"item_id": CILANTRO, "quantity": 1.0}])
    assert time.monotonic() - started < 1.5


@pytest.mark.parametrize(
    "options, items",
    [
        ((), [(CILANTRO, 1)]),  # a real order without a slot
        (("--dry-run", "--required", LIMES), [(CILANTRO, 1)]),
        (("--dry-run",), []),
        (("--dry-run",), [(CILANTRO, 0)]),
        (("--dry-run",), [(CILANTRO, 1), (CILANTRO, 2)]),
    ],
)
def test_bad_arguments_send_nothing(store, instacart, create, options, items):
    code, value = create(*options, items=items)
    assert (code, value["error"]["code"]) == (1, "bad_arguments")
    assert instacart.sent == []
