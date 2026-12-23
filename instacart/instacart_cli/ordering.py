"""One run of ``orders create``: fill the cart, read the price, then stop, quote or order."""
import signal
from datetime import datetime
from typing import Any, Dict, List, Optional, Sequence

from .checkout import Checkout, Rejected, refusal
from .errors import ClientError
from .storefront import Quantity, Storefront, price_cents, product_number

# Answers to the order request that say plainly no order was placed.
REFUSED = {
    "CheckoutCheckoutErrorsFinalizeCheckoutError",
    "CheckoutCheckoutErrorsCheckoutReinitializeError",
    "CheckoutCheckoutErrorsSoftSpendLimitExceededError",
}

# The order request went out and was not refused: the cart belongs to that order now.
SENT = ("unknown", "placed")

# All of putting the cart back, retries included. A job runner kills the process 60 s after its SIGINT.
RESTORE_SECONDS = 45


class _OutOfTime(BaseException):
    """Putting the cart back ran too long. Not an Exception, so nothing on the way retries or wraps it."""


def _out_of_time(signum, frame):
    raise _OutOfTime(f"Putting the cart back took more than {RESTORE_SECONDS} seconds.")


def create_order(
    client,
    retailer_id: str,
    items: List[Dict[str, Any]],
    max_total: int,
    slot_id: Optional[str] = None,
    required: Sequence[str] = (),
    tip_cents: Optional[int] = None,
    dry_run: bool = False,
) -> Dict[str, Any]:
    """Quote or place an order for ``items`` plus whatever is already in the store's cart.

    Unless the order was sent and may have gone through, the cart is put back as it was.
    Once the order request is sent, the result is always returned and SIGINT ends up ignored.
    """
    signal.signal(signal.SIGINT, signal.default_int_handler)  # a runner may start us with it ignored
    store = Storefront(client, retailer_id)
    before = store.lines()
    result = {
        "outcome": None,
        "reason": None,
        "reason_detail": None,
        "retailer_id": retailer_id,
        "items": [],
        "already_in_cart": [],
        "subtotal_cents": None,
        "fees": [],
        "fees_cents": None,
        "tax_cents": None,
        "tip_cents": None,
        "total_cents": None,
        "slots": [],
        "slot_id": None,
        "order_id": None,
        "submitted_at": None,
    }
    changed: Dict[str, Quantity] = {}  # every item this run may have touched, with the quantity it had before
    held: Dict[str, float] = {}  # and how many of it the cart held when this run last knew
    unanswered: List[Dict[str, Quantity]] = []  # the cart before a request to fill it that got no answer
    asked = {store.local_id(item["item_id"]): item for item in items}
    if len(asked) < len(items):
        raise ClientError("bad_arguments", "The items file lists a product twice.")
    restoring = False
    try:
        try:
            _fill_cart(store, before, items, required, result, changed, held, unanswered)
            checkout = _price(client, store, max_total, slot_id, tip_cents, dry_run, result)
            if dry_run:
                result["outcome"] = "quote"
            else:
                client.wait_turn()  # an interrupt up to here still stops the order
                _submit(checkout, result)
        except Rejected as stop:
            result.update(outcome="rejected", reason=stop.reason, reason_detail=str(stop))
        if result["outcome"] in ("quote", "rejected"):
            restoring = True
            _restore(store, changed, held, asked, unanswered)
    except BaseException as error:
        if result["outcome"] in SENT:
            return result
        if not restoring:
            _restore(store, changed, held, asked, unanswered, error)
        raise
    return result


def _fill_cart(store, before, items, required, result, changed, held, unanswered) -> None:
    wanted_ids = [store.local_id(item["item_id"]) for item in items]
    products = store.products([*before, *wanted_ids])
    totals = store.line_totals() if before else {}
    result["already_in_cart"] = [
        {
            "item_id": item_id,
            "product_id": product_number(item_id),
            "name": products.get(item_id, {}).get("name"),
            "quantity": amount,
            "unit_price_cents": price_cents(products.get(item_id)),
            "total_cents": totals.get(item_id),
        }
        for item_id, (amount, _) in before.items()
        if item_id not in wanted_ids
    ]

    to_set: Dict[str, Quantity] = {}
    for item, item_id in zip(items, wanted_ids):
        wanted = item["quantity"]
        product = products.get(item_id)
        in_stock = bool(product and product["availability"]["available"])
        have, kind = before.get(item_id, (0.0, None))
        result["items"].append(
            {
                "item_id": item["item_id"],
                "product_id": product_number(item_id),
                "name": product["name"] if product else item["name"],
                "quantity_requested": wanted,
                "quantity_available": have if in_stock else 0.0,
                "quantity_before": have,
                "unit_price_cents": price_cents(product),
                "total_cents": totals.get(item_id),
                "in_stock": in_stock,
                "substituted": False,
            }
        )
        if in_stock:
            limits = product["quantityAttributes"]
            amount = min(wanted, limits["max"])
            if amount > have:
                kind = kind or limits["quantityType"]
                to_set[item_id] = (amount, kind)
                changed[item_id] = (have, kind)
                held[item_id] = amount

    unknown = [item["name"] for item, item_id in zip(items, wanted_ids) if item_id not in products]
    if unknown:
        changed.clear()
        raise Rejected("item_not_found", f"This store has no such item: {', '.join(unknown)}")

    if to_set:
        unanswered.append(before)
        lines, updated = store.set_quantities(to_set)
        substitutes = [item_id for item_id in updated if item_id not in to_set]
        for item_id in substitutes:
            changed[item_id] = before.get(item_id, (0.0, "each"))
        unnamed = _add_unnamed(changed, before, lines)
        unanswered.clear()
        _note(held, changed, lines)
        if unnamed:  # the client may have sent the request twice, and the first one put in something else
            raise ClientError("api_error", f"The cart holds more than this run added: {', '.join(unnamed)}")
        totals = store.line_totals() if lines else {}
        for record, item_id in zip(result["items"], wanted_ids):
            now = lines.get(item_id, (0.0,))[0]
            if record["in_stock"]:
                record["quantity_available"] = now
                record["substituted"] = not now and bool(substitutes)
            record["total_cents"] = totals.get(item_id)

    short = [
        record["name"]
        for record in result["items"]
        if record["item_id"] in required and record["quantity_available"] < record["quantity_requested"]
    ]
    if short:
        raise Rejected("required_item_unavailable", f"Not available in full: {', '.join(short)}")
    if not any(record["quantity_available"] for record in result["items"]):
        raise Rejected("no_items_available", "None of the requested items can be ordered right now.")


def _price(client, store, max_total, slot_id, tip_cents, dry_run, result) -> Checkout:
    checkout = Checkout(client, store, dry_run)
    slots = result["slots"] = checkout.slots()
    if not slots:
        raise Rejected("slot_unavailable", "The store offers no delivery slots right now.")
    if slot_id is None:
        slot_id = slots[0]["slot_id"]
    elif slot_id not in [slot["slot_id"] for slot in slots]:
        raise Rejected("slot_unavailable", f"Slot {slot_id} is no longer offered.")
    checkout.choose_slot(slot_id)
    result["slot_id"] = slot_id
    if tip_cents is not None:
        checkout.choose_tip(tip_cents)
    result.update(checkout.charges())
    if result["subtotal_cents"] is None and not dry_run:
        raise Rejected("checkout_blocked", "The checkout lines and the accepted tip do not add up to the total.")
    checkout.check_ready()
    if result["total_cents"] > max_total:
        raise Rejected("over_max_total", f"The total is {result['total_cents']} cents; the limit is {max_total}.")
    return checkout


def _submit(checkout: Checkout, result: Dict[str, Any]) -> None:
    """Send the order once and sort the answer. UNPROVEN: never run against Instacart.

    Only an answer that plainly says so counts as placed or refused. Everything else,
    including a request for one more step, is unknown.
    """
    result["submitted_at"] = datetime.now().astimezone().isoformat(timespec="seconds")
    result["outcome"] = "unknown"
    try:
        answer = checkout.place()
        kind = answer["__typename"]
        if kind == "CheckoutFinalizeCheckoutSuccessResponse":
            if answer.get("orderDeliveryId"):
                result.update(order_id=str(answer["orderDeliveryId"]), outcome="placed")
            else:
                result["reason_detail"] = "Instacart confirmed the order without giving its id."
        elif kind not in REFUSED:
            result["reason_detail"] = f"Instacart answered {kind} instead of confirming the order."
    except BaseException as error:  # even an interrupt: the request may have arrived
        result["reason_detail"] = f"No clear answer to the order request: {error!r}"
        return
    finally:
        signal.signal(signal.SIGINT, signal.SIG_IGN)  # answered or lost: nothing may cut off the report now
    if kind in REFUSED:
        raise Rejected("checkout_blocked", f"Instacart refused the order: {refusal(answer)}")


def _add_unnamed(changed: Dict[str, Quantity], before: Dict[str, Quantity], lines: Dict[str, Quantity]) -> List[str]:
    """Add what went up in the cart without this run asking or Instacart saying so.

    It has no quantity type, so it is listed as left and never taken out: the family may
    have added it just then.
    """
    unnamed = {
        item_id: (before.get(item_id, (0.0,))[0], None)
        for item_id, (amount, _) in lines.items()
        if item_id not in changed and amount > before.get(item_id, (0.0,))[0]
    }
    changed.update(unnamed)
    return list(unnamed)


def _note(held: Dict[str, float], changed: Dict[str, Quantity], lines: Dict[str, Quantity]) -> None:
    held.update({item_id: lines.get(item_id, (0.0,))[0] for item_id in changed})


def _restore(store, changed, held, asked, unanswered, cause: Optional[BaseException] = None) -> None:
    """Undo this run's cart changes within RESTORE_SECONDS, or raise ``cart_not_restored``."""
    if not changed:
        return
    signal.signal(signal.SIGALRM, _out_of_time)
    signal.setitimer(signal.ITIMER_REAL, RESTORE_SECONDS)
    try:
        _put_back(store, changed, held, asked, unanswered, cause)
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)


def _put_back(store, changed, held, asked, unanswered, cause: Optional[BaseException]) -> None:
    """After a block nothing more is sent, and the error says what is left."""
    try:
        if getattr(cause, "code", None) == "bot_blocked":
            raise cause
        lines = store.lines()
        for before in unanswered:
            _add_unnamed(changed, before, lines)
        _note(held, changed, lines)
        undo = {
            item_id: quantity
            for item_id, quantity in changed.items()
            if lines.get(item_id, (0.0,))[0] != quantity[0] and quantity[1]
        }
        if undo:
            lines, _ = store.set_quantities(undo)
            _note(held, changed, lines)
        left = [item_id for item_id, (amount, _) in changed.items() if lines.get(item_id, (0.0,))[0] != amount]
        if left:
            raise ClientError("api_error", "Instacart did not put the cart back.")
    except BaseException as error:  # an unreadable answer too: whatever failed, say what is left in the cart
        if isinstance(error, KeyboardInterrupt) and not isinstance(cause, KeyboardInterrupt):
            _put_back(store, changed, held, asked, unanswered, error)  # the first interrupt waits until the cart is back
            raise
        names = ", ".join(asked[item_id]["name"] if item_id in asked else item_id for item_id in changed)
        added = {item_id: held.get(item_id, have) - have for item_id, (have, _) in changed.items()}
        raise ClientError(
            "cart_not_restored",
            f"{str(error) or 'Interrupted.'} The cart may still hold this run's changes to: {names}",
            left_in_cart=[
                {"item_id": asked[item_id]["item_id"] if item_id in asked else item_id, "quantity": round(amount, 4)}
                for item_id, amount in added.items()
                if amount > 0
            ],
        )
