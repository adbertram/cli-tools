"""Product search and one store's cart."""
import time

import pytest

from conftest import answer

CILANTRO = "items_8801-3177720"
LIMES = "items_8801-17498856"


def test_search(store, instacart, run):
    store.product(LIMES)["viewSection"] = {"itemImage": {"url": "https://images.example/limes.jpg"}}
    code, products = run("products", "search", "--retailer", "12", "limes", "--limit", "7")
    assert code == 0
    assert len(products) == 7
    assert products[0] == {
        "item_id": LIMES,
        "product_id": "17498856",
        "name": "Limes",
        "brand": None,
        "size": "1 lb",
        "image_url": "https://images.example/limes.jpg",
        "price_cents": 275,
        "in_stock": True,
    }
    sent = instacart.variables("SearchResultsPlacements")[0]
    # The delivery shop, not the pickup shop, at the account's own address.
    assert (sent["query"], sent["shopId"], sent["postalCode"]) == ("limes", "6601", "00000")
    assert len(instacart.variables("Items")[0]["ids"]) == 7


def test_images_uses_stable_product_ids_and_never_substitutes(store, instacart, run):
    store.product(LIMES)["viewSection"] = {"itemImage": {"url": "https://images.example/limes.jpg"}}
    code, images = run("products", "images", "--retailer", "12", "17498856", "missing", "17498856")
    assert code == 0
    assert images == [
        {"product_id": "17498856", "image_url": "https://images.example/limes.jpg"},
        {"product_id": "missing", "image_url": None},
        {"product_id": "17498856", "image_url": "https://images.example/limes.jpg"},
    ]
    assert instacart.variables("Items")[0]["ids"] == [LIMES, "items_8801-missing"]


def test_images_rejects_non_https_urls(store, run):
    store.product(LIMES)["viewSection"] = {"itemImage": {"url": "http://images.example/limes.jpg"}}
    assert run("products", "images", "--retailer", "12", "17498856") == (
        0,
        [{"product_id": "17498856", "image_url": None}],
    )


def test_images_rejects_instacarts_missing_item_placeholder(store, run):
    store.product(LIMES)["viewSection"] = {
        "itemImage": {"url": "https://d1s8987jlndkbs.cloudfront.net/assets/missing-item-4bbe82.png"}
    }
    assert run("products", "images", "--retailer", "12", "17498856") == (
        0,
        [{"product_id": "17498856", "image_url": None}],
    )


def test_search_keeps_the_best_match_first(store, run):
    store.products.reverse()  # Instacart does not promise the catalog answer in the order asked
    _, products = run("products", "search", "--retailer", "12", "limes", "--limit", "3")
    assert products[0]["item_id"] == LIMES


def test_search_leaves_out_suggestions(store, instacart, run):
    run("products", "search", "--retailer", "12", "limes", "--limit", "100")
    asked = instacart.variables("Items")[0]["ids"]
    content = [
        placement["content"]
        for placement in store.site.live["SearchResultsPlacements"]({}).json()["data"]["searchResultsPlacements"][
            "placements"
        ]
    ]
    suggested = {i for c in content if c["__typename"].endswith("Carousel") for i in c.get("itemIds", [])}
    results = [i for c in content if c["__typename"].endswith("ItemGrid") for i in c["itemIds"]]
    assert asked == list(dict.fromkeys(results))
    assert suggested - set(asked)


def test_a_store_that_does_not_deliver_here(store, run):
    code, value = run("products", "search", "--retailer", "999", "limes")
    assert (code, value["error"]["code"]) == (1, "not_found")


def test_cart_list_for_one_store(store, run):
    store.cart = {CILANTRO: 2.0}
    code, cart = run("cart", "list", "--retailer", "12")
    assert code == 0
    assert cart == {
        "retailer_id": "12",
        "items": [
            {
                "item_id": CILANTRO,
                "product_id": "3177720",
                "name": "Cilantro Bunch, each",
                "quantity": 2.0,
                "unit_price_cents": 99,
            }
        ],
    }


def test_empty_cart(store, run):
    assert run("cart", "list", "--retailer", "12") == (0, {"retailer_id": "12", "items": []})


def test_cart_add_adds_to_what_is_there(store, instacart, run):
    store.cart = {CILANTRO: 2.0, LIMES: 1.0}
    code, cart = run("cart", "add", "--retailer", "12", "--item", CILANTRO, "--quantity", "3")
    assert code == 0
    assert {item["item_id"]: item["quantity"] for item in cart["items"]} == {CILANTRO: 5.0, LIMES: 1.0}
    # Instacart takes the final quantity.
    assert [c["quantity"] for c in instacart.variables("UpdateCartItemsMutation")[0]["cartItemUpdates"]] == [5.0]


def test_item_id_from_another_location_of_the_retailer(store, run):
    code, cart = run("cart", "add", "--retailer", "12", "--item", "items_7777-3177720", "--quantity", "1")
    assert (code, [item["item_id"] for item in cart["items"]]) == (0, [CILANTRO])
    assert run("cart", "remove", "--retailer", "12", "--item", "items_7777-3177720")[1]["items"] == []


def test_cart_remove_and_clear(store, run):
    store.cart = {CILANTRO: 2.0, LIMES: 1.0}
    _, cart = run("cart", "remove", "--retailer", "12", "--item", CILANTRO)
    assert [item["item_id"] for item in cart["items"]] == [LIMES]
    store.cart = {CILANTRO: 2.0, LIMES: 1.0}
    assert run("cart", "clear", "--retailer", "12") == (0, {"retailer_id": "12", "items": []})


@pytest.mark.parametrize(
    "arguments, expected",
    [
        (("add", "--item", "items_8801-1", "--quantity", "1"), "not_found"),
        (("add", "--item", "item_3857956945", "--quantity", "1"), "not_found"),  # Instacart's older id form
        (("add", "--item", CILANTRO, "--quantity", "0"), "bad_arguments"),
        (("remove", "--item", CILANTRO), "not_found"),
        (("list", "--store", "ALDI"), "bad_arguments"),
    ],
)
def test_cart_mistakes_change_nothing(store, instacart, run, arguments, expected):
    code, value = run("cart", arguments[0], "--retailer", "12", *arguments[1:])
    assert (code, value["error"]["code"]) == (1, expected)
    assert not instacart.variables("UpdateCartItemsMutation")


def test_refused_cart_change_is_an_error(store, instacart, run):
    refused = {
        "__typename": "CartsCartItemUpdateErrorResponse",
        "viewSection": {"cartUpdateErrorDescriptionString": "Too many"},
    }
    instacart.queue("UpdateCartItemsMutation", answer({"data": {"updateCartItems": refused}}))
    code, value = run("cart", "add", "--retailer", "12", "--item", CILANTRO, "--quantity", "1")
    assert (code, value["error"]["code"]) == (1, "api_error")
    assert "Too many" in value["error"]["message"]


@pytest.mark.parametrize("expires_in, days", [(27.5 * 86400, 27), (3600, 0), (-3600, -1)])
def test_auth_status_counts_the_days_left(instacart, save_session, run, expires_in, days):
    save_session(expires=time.time() + expires_in)
    instacart.queue("CurrentUserFields", answer({"data": {"currentUser": {"id": "1"}}}))
    _, status = run("auth", "status")
    assert status["profiles"][0]["credential_types"]["custom"]["cookie_days_left"] == days
