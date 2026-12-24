"""One store as this account sees it: its products and the account's cart there."""
import re
import time
import uuid
from functools import cached_property
from typing import Any, Dict, Iterable, List, Optional, Tuple

from .errors import ClientError
from .order_records import cents, image_url

SEARCH_GRID = "SearchContentManagementSearchItemGrid"  # the results; other placements are ads and suggestions
CART_UPDATED = "CartsCartItemUpdateSuccessResponse"

Quantity = Tuple[float, str]  # (amount, "each" or "weight")


def product_number(item_id: str) -> str:
    """The part of an item id that stays the same at every location of a retailer."""
    return item_id.rpartition("-")[2]


def price_cents(product: Optional[Dict[str, Any]]) -> Optional[int]:
    price = (product or {}).get("price")
    return price and cents(price["viewSection"]["itemCard"]["priceString"])


class Storefront:
    """The shop that delivers for one retailer to the address the account last used."""

    def __init__(self, client, retailer_id: str):
        self._graphql = client.graphql
        self.retailer_id = retailer_id
        location = self._graphql("GetLastUserLocation")["lastUserLocation"]
        self.address_id = location["addressId"]
        self.postal_code = location["postalCode"]
        self._zone_id = location["zoneId"]
        self.coordinates = {axis: location["coordinates"][axis] for axis in ("latitude", "longitude")}
        shops = self._graphql(
            "HomepageShopCollection", {"postalCode": self.postal_code, "coordinates": self.coordinates}
        )["shopCollection"]["shops"]
        shop = next(
            (shop for shop in shops if shop["retailer"]["id"] == retailer_id and shop["serviceType"] == "delivery"),
            None,
        )
        if shop is None:
            raise ClientError("not_found", f"No store with retailer id {retailer_id} delivers to this address.")
        self.shop_id = shop["id"]
        self._item_prefix = f"items_{shop['retailerLocationId']}-"

    def local_id(self, item_id: str) -> str:
        """This shop's id for a product. An order may have come from another location of the same retailer."""
        return re.sub(r"^items_\d+-(?=\d+$)", self._item_prefix, item_id)

    # ==================== Products ====================

    def products(self, item_ids: Iterable[str]) -> Dict[str, Dict[str, Any]]:
        """Catalog entries by item id. Ids this store does not know are left out."""
        # Instacart refuses the whole request when one id belongs to another location.
        ids = [item_id for item_id in dict.fromkeys(item_ids) if item_id.startswith(self._item_prefix)]
        if not ids:
            return {}
        data = self._graphql(
            "Items", {"ids": ids, "shopId": self.shop_id, "zoneId": self._zone_id, "postalCode": self.postal_code}
        )
        return {product["id"]: product for product in data["items"]}

    def images(self, product_ids: Iterable[str]) -> List[Dict[str, Optional[str]]]:
        """Primary image URLs by stable product id, preserving every requested id."""
        ids = list(product_ids)
        products = self.products([f"{self._item_prefix}{product_id}" for product_id in dict.fromkeys(ids)])
        by_product_id = {product["productId"]: image_url(product) for product in products.values()}
        return [{"product_id": product_id, "image_url": by_product_id.get(product_id)} for product_id in ids]

    def search(self, text: str, limit: int) -> List[Dict[str, Any]]:
        """Products matching ``text``, best match first."""
        data = self._graphql(
            "SearchResultsPlacements",
            {
                "query": text,
                "pageViewId": str(uuid.uuid4()),
                "searchSource": "search",
                "orderBy": "bestMatch",
                "contentManagementSearchParams": {"itemGridColumnCount": 3},
                "shopId": self.shop_id,
                "postalCode": self.postal_code,
                "zoneId": self._zone_id,
            },
        )
        grids = (placement["content"] for placement in data["searchResultsPlacements"]["placements"])
        found = dict.fromkeys(
            item_id for grid in grids if grid["__typename"] == SEARCH_GRID for item_id in grid["itemIds"]
        )
        products = self.products(list(found)[:limit])
        return [
            {
                "item_id": product["id"],
                "product_id": product["productId"],
                "name": product["name"],
                "brand": product["brandName"],
                "size": product["size"],
                "image_url": image_url(product),
                "price_cents": price_cents(product),
                "in_stock": product["availability"]["available"],
            }
            for product in (products[item_id] for item_id in found if item_id in products)
        ]

    # ==================== Cart ====================

    @cached_property
    def cart_id(self) -> str:
        return self._graphql("ActiveCartId", {"addressId": self.address_id, "shopId": self.shop_id})["shopBasket"][
            "cartId"
        ]

    def lines(self) -> Dict[str, Quantity]:
        """What is in the cart, by item id."""
        return self._lines(self._graphql("CartData", {"id": self.cart_id})["userCart"])

    def _lines(self, cart: Dict[str, Any]) -> Dict[str, Quantity]:
        lines = cart["cartItemCollection"]["cartItems"]
        self._item_ids = {line["id"]: line["basketProduct"]["id"] for line in lines}
        return {line["basketProduct"]["id"]: (line["quantity"], line["quantityType"]) for line in lines}

    def set_quantities(self, quantities: Dict[str, Quantity]) -> Tuple[Dict[str, Quantity], List[str]]:
        """Set each item to its amount (0 removes it). Returns the cart after, and the ids Instacart changed."""
        answer = self._graphql(
            "UpdateCartItemsMutation",
            {
                "cartItemUpdates": [
                    {"itemId": item_id, "quantity": amount, "quantityType": kind, "trackingParams": {}}
                    for item_id, (amount, kind) in quantities.items()
                ],
                "cartType": "grocery",
                "cartId": self.cart_id,
                "requestTimestamp": int(time.time() * 1000),
            },
        )["updateCartItems"]
        if answer["__typename"] != CART_UPDATED:
            view = answer.get("viewSection") or {}
            raise ClientError(
                "api_error",
                f"Instacart did not change the cart: {view.get('cartUpdateErrorDescriptionString') or answer['__typename']}",
            )
        return self._lines(answer["cart"]), [change["itemId"] for change in answer["updatedItemIds"]]

    def line_totals(self) -> Dict[str, int]:
        """Current price of each line of the cart last read, sales included, by item id."""
        totals = self._graphql("CartTotalsStorefront", {"cartId": self.cart_id, "shopId": self.shop_id})["cartTotals"]
        return {
            self._item_ids[line["cartItemId"]]: cents(line["cartItemPricing"]["viewSection"]["itemsPriceString"])
            for line in totals["cartLineItems"]
        }

    def cart(self) -> Dict[str, Any]:
        lines = self.lines()
        products = self.products(lines)
        return {
            "retailer_id": self.retailer_id,
            "items": [
                {
                    "item_id": item_id,
                    "product_id": product_number(item_id),
                    "name": products.get(item_id, {}).get("name"),
                    "quantity": amount,
                    "unit_price_cents": price_cents(products.get(item_id)),
                }
                for item_id, (amount, _) in lines.items()
            ],
        }

    def add(self, item_id: str, quantity: float) -> None:
        item_id = self.local_id(item_id)
        product = self.products([item_id]).get(item_id)
        if product is None:
            raise ClientError("not_found", f"This store has no item {item_id}.")
        kind = product["quantityAttributes"]["quantityType"]
        amount, kind = self.lines().get(item_id, (0.0, kind))
        self.set_quantities({item_id: (amount + quantity, kind)})

    def remove(self, item_id: str) -> None:
        item_id = self.local_id(item_id)
        lines = self.lines()
        if item_id not in lines:
            raise ClientError("not_found", f"Item {item_id} is not in this store's cart.")
        self.set_quantities({item_id: (0, lines[item_id][1])})

    def clear(self) -> None:
        lines = self.lines()
        if lines:
            self.set_quantities({item_id: (0, kind) for item_id, (_, kind) in lines.items()})
