"""Order history and order detail, in the shapes Grocery Helper relies on."""
import pytest

from conftest import answer, recorded

NEWEST = {
    "id": "90000000000000040",
    "retailer_id": "901",
    "retailer_name": "Test Market",
    "status": "delivered",
    "created_at": "2026-01-20T15:33:42-06:00",
    "delivered_at": "2026-01-20T16:25:00-06:00",
    "total_cents": 5541,
    "item_count": 5,
}


def two_pages(instacart):
    instacart.queue(
        "PersonalOrderHistory",
        answer(recorded("history_page_1.json")),
        answer(recorded("history_page_2.json")),
    )


def test_all_follows_every_page(instacart, run):
    two_pages(instacart)
    code, orders = run("orders", "list", "--all")
    assert code == 0
    assert orders[0] == NEWEST
    assert [order["id"] for order in orders] == [f"900000000000000{n}" for n in (40, 30, 20, 10)]
    assert [v.get("after") for v in instacart.variables("PersonalOrderHistory")] == [None, "90000000000000030"]


def test_statuses_money_and_missing_values(instacart, run):
    two_pages(instacart)
    _, orders = run("orders", "list", "--all")
    assert [order["status"] for order in orders] == ["delivered", "in_progress", "cancelled", "delivered"]
    assert orders[1]["total_cents"] == 123450
    assert orders[1]["delivered_at"] is None
    assert orders[1]["created_at"] == "2025-07-04T09:00:10-05:00"
    # Instacart returns no item lines at all for some old orders that did have items.
    assert orders[3]["item_count"] is None


def test_default_reads_one_page(instacart, run):
    two_pages(instacart)
    _, orders = run("orders", "list")
    assert len(orders) == 2
    assert instacart.variables("PersonalOrderHistory") == [{"first": 100}]


def test_since_keeps_that_day_and_stops_paging(instacart, run):
    two_pages(instacart)
    _, orders = run("orders", "list", "--since", "2025-07-05")
    assert [order["id"] for order in orders] == ["90000000000000040"]
    assert len(instacart.sent) == 1

    two_pages(instacart)
    _, orders = run("orders", "list", "--since", "2024-03-02")
    assert [order["id"] for order in orders][-1] == "90000000000000020"


@pytest.mark.parametrize("options", [("--all",), ("--since", "2020-01-01")])
@pytest.mark.parametrize("cursor, pages_read", [("90000000000000030", 2), (None, 1)])
def test_a_cursor_that_does_not_advance_is_an_error(instacart, run, options, cursor, pages_read):
    page = recorded("history_page_1.json")
    page["data"]["orderDeliveriesConnection"]["pageInfo"]["endCursor"] = cursor
    instacart.queue("PersonalOrderHistory", answer(page), answer(page))
    code, output = run("orders", "list", *options)
    assert (code, output["error"]["code"]) == (1, "api_error")
    assert len(instacart.sent) == pages_read


@pytest.mark.parametrize("cursors", [("A", None), ("A", "B", "A", "B")])
def test_a_missing_or_repeated_cursor_on_a_later_page_is_an_error(instacart, run, cursors):
    for cursor in cursors:
        page = recorded("history_page_1.json")
        page["data"]["orderDeliveriesConnection"]["pageInfo"]["endCursor"] = cursor
        instacart.queue("PersonalOrderHistory", answer(page))
    code, output = run("orders", "list", "--all")
    assert (code, output["error"]["code"]) == (1, "api_error")
    assert len(instacart.sent) == min(len(cursors), 3)


def test_limit_filter_and_properties(instacart, run):
    two_pages(instacart)
    _, orders = run("orders", "list", "--all", "--limit", "3")
    assert len(orders) == 3

    two_pages(instacart)
    _, orders = run("orders", "list", "--filter", "retailer_name:eq:Sample Foods", "--properties", "id")
    assert orders == [{"id": "90000000000000030"}]


def queue_detail(instacart, receipt=None, delivery=None, catalog_image=True, receipt_image=True):
    page = recorded("history_page_1.json")
    instacart.queue("PersonalOrderHistory", answer(page))
    delivery = delivery or recorded("order_delivery.json")
    if receipt_image:
        delivery["data"]["orderDelivery"]["orderItems"][0]["currentItem"]["viewSection"]["primaryImage"] = {
            "resizedUrl": "https://images.example/delivered-cereal.jpg"
        }
    instacart.queue("PostCheckoutOrderDelivery", answer(delivery))
    catalog = recorded("items.json")
    if catalog_image:
        catalog["data"]["items"][0]["viewSection"] = {"itemImage": {"url": "https://images.example/cereal.jpg"}}
    instacart.queue("Items", answer(catalog))
    instacart.queue("receipt", answer(recorded("receipt.html")) if receipt is None else receipt)


def test_order_detail(instacart, run):
    queue_detail(instacart)
    code, order = run("orders", "get", "90000000000000040")
    assert code == 0
    items = order.pop("items")
    assert order == {
        "id": "90000000000000040",
        "retailer_id": "901",
        "retailer_name": "Test Market",
        "status": "delivered",
        "created_at": "2026-01-20T15:33:42-06:00",
        "delivered_at": "2026-01-20T16:25:31-06:00",
        "subtotal_cents": 3800,
        "fees_cents": 1098,
        "tax_cents": 66,
        "tip_cents": 577,
        "total_cents": 5541,
    }
    assert items[0] == {
        "item_id": "items_8801-501",
        "product_id": "501",
        "name": "Test Cereal",
        "brand": "test brand",
        "size": "18 oz",
        "image_url": "https://images.example/cereal.jpg",
        "quantity": 2.0,
        "unit_price_cents": 245,
        "total_cents": 490,
        "status": "ok",
    }


def test_order_detail_falls_back_to_the_delivered_image_for_the_same_product(instacart, run):
    queue_detail(instacart, catalog_image=False)
    _, order = run("orders", "get", "90000000000000040")
    assert order["items"][0]["image_url"] == "https://images.example/delivered-cereal.jpg"


def test_weighed_replaced_refunded_and_unknown_items(instacart, run):
    queue_detail(instacart)
    _, order = run("orders", "get", "90000000000000040")
    weighed, replaced, refunded, unknown = order["items"][1:]
    # Sold by weight: the price shown is per pound, the quantity is what was put in the cart.
    assert (weighed["quantity"], weighed["unit_price_cents"], weighed["total_cents"]) == (1.0, 329, 767)
    assert (weighed["brand"], weighed["size"]) == (None, "per lb")
    assert weighed["image_url"] is None
    # A replaced line reports the product that arrived, not the one that was asked for.
    assert (replaced["name"], replaced["item_id"], replaced["status"]) == ("Test Dark Pretzels", "items_8801-503", "replaced")
    assert (refunded["status"], refunded["unit_price_cents"], refunded["total_cents"]) == ("refunded", 4319, 0)
    # No longer in the store's catalog, so its brand and size are not known.
    assert (refunded["brand"], refunded["size"]) == (None, None)
    assert unknown["status"] is None


def test_detail_asks_for_the_right_records(instacart, run):
    queue_detail(instacart)
    run("orders", "get", "90000000000000040")
    assert instacart.variables("PersonalOrderHistory") == [{"first": 1, "after": "90000000000000041"}]
    assert instacart.variables("PostCheckoutOrderDelivery")[0]["orderId"] == "90000000000000041"
    assert instacart.variables("Items")[0]["ids"][0] == "items_8801-501"


def test_missing_unbalanced_or_other_receipt_leaves_the_breakdown_empty(instacart, run):
    unbalanced = recorded("receipt.html").replace("$9.90", "$9.91")
    # Adds up, but to a different amount than this order was charged.
    another_order = unbalanced.replace("$55.41", "$55.42")
    for receipt in (answer("not found", status=404), answer(unbalanced), answer(another_order)):
        queue_detail(instacart, receipt=receipt)
        code, order = run("orders", "get", "90000000000000040")
        assert code == 0
        assert [order[f"{part}_cents"] for part in ("subtotal", "fees", "tax", "tip")] == [None] * 4
        assert order["total_cents"] == 5541


def test_unknown_order_id(instacart, run):
    instacart.queue("PersonalOrderHistory", answer(recorded("history_page_1.json")))
    code, output = run("orders", "get", "12345")
    assert code != 0
    assert output["error"]["code"] == "not_found"


def test_another_stores_half_of_a_shared_checkout_is_never_passed_off_as_this_order(instacart, run):
    delivery = recorded("order_delivery.json")
    delivery["data"]["orderDelivery"]["id"] = "90000000000000099"
    queue_detail(instacart, delivery=delivery)
    code, output = run("orders", "get", "90000000000000040")
    assert code != 0
    assert output["error"]["code"] == "not_found"


def test_track(instacart, run):
    queue_detail(instacart)
    _, tracking = run("orders", "track", "90000000000000040")
    assert tracking == {
        "order_id": "90000000000000040",
        "status": "delivered",
        "scheduled_delivery": "2026-01-20T16:25:31.774-06:00",
        "updated_at": "2026-01-20T16:25:31-06:00",
        "shopper_name": "Shopper",
        "store_name": "Test Market",
    }
