"""Instacart GraphQL API client using browser session cookies."""
import json
import random
import time
from datetime import date, datetime
from pathlib import Path
from typing import Any, Dict, List, NoReturn, Optional

import requests

from .config import get_config
from .errors import ClientError, SessionExpired
from .order_records import order_detail_record, order_record, tracking_record

# Hashes of the web app's own queries, with the variables each one takes. None hold account data.
QUERIES: Dict[str, Dict[str, Any]] = json.loads(Path(__file__).with_name("queries.json").read_text())

DEFAULT_MAX_RETRIES = 3
DEFAULT_BASE_DELAY = 1.0  # seconds
DEFAULT_MAX_DELAY = 30.0  # seconds
DEFAULT_JITTER = 0.1  # 10% jitter
REQUEST_GAP = 1.5  # seconds between requests, so a long read stays polite
REQUEST_TIMEOUT = 30  # seconds
DEFAULT_LIST_LIMIT = 100  # asked for on one page; Instacart returns at most 20

# 429 is absent on purpose: it is a block, and retrying a block makes it worse.
RETRYABLE_STATUS_CODES = {500, 502, 503, 504}
RETRYABLE_EXCEPTIONS = (
    requests.exceptions.ConnectionError,
    requests.exceptions.Timeout,
    requests.exceptions.ChunkedEncodingError,
)
BLOCK_STATUS_CODES = {403, 429}

USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)


class InstacartClient:
    """Client for interacting with Instacart GraphQL API using browser session."""

    def __init__(self, max_retries: int = DEFAULT_MAX_RETRIES, config=None):
        self.config = config or get_config()

        if not self.config.has_credentials():
            missing = self.config.get_missing_credentials()
            raise SessionExpired(
                f"Missing credentials: {', '.join(missing)}. "
                "Run 'instacart auth login' to capture browser session."
            )

        if self.config.is_session_expired():
            raise SessionExpired("Session has expired. Run 'instacart auth login' to refresh.")

        self.max_retries = max_retries
        self._last_request = float("-inf")
        self._browser_headers = {
            "Cookie": self.config.get_cookie_header(),
            "User-Agent": USER_AGENT,
            "Accept-Language": "en-US,en;q=0.9",
        }

    def _send(self, method: str, url: str, headers: Dict[str, str], retry: bool = True, **kwargs) -> requests.Response:
        """Send one request, spaced from the last one. Only connection trouble and 5xx are retried."""
        attempts = self.max_retries + 1 if retry else 1
        for attempt in range(attempts):
            if attempt:
                delay = DEFAULT_BASE_DELAY * 2 ** (attempt - 1)
                time.sleep(min(delay * random.uniform(1 - DEFAULT_JITTER, 1 + DEFAULT_JITTER), DEFAULT_MAX_DELAY))
            time.sleep(max(0.0, self._last_request + REQUEST_GAP - time.monotonic()))
            last_attempt = attempt == attempts - 1
            try:
                response = requests.request(
                    method,
                    url,
                    headers={**self._browser_headers, **headers},
                    timeout=REQUEST_TIMEOUT,
                    allow_redirects=False,
                    **kwargs,
                )
            except RETRYABLE_EXCEPTIONS as error:
                if last_attempt:
                    raise ClientError("network", f"Request failed after {attempts} attempts: {error}")
                continue
            except requests.exceptions.RequestException as error:
                raise ClientError("network", f"Request failed: {error}")
            finally:
                self._last_request = time.monotonic()

            if response.status_code in BLOCK_STATUS_CODES or "x-amzn-waf-action" in response.headers:
                raise ClientError("bot_blocked", f"Instacart blocked the request (HTTP {response.status_code}).")
            if response.status_code not in RETRYABLE_STATUS_CODES:
                return response
        raise ClientError("network", f"Instacart answered HTTP {response.status_code} {attempts} times.")

    def _graphql_request(
        self,
        operation_name: str,
        variables: Optional[Dict[str, Any]] = None,
        retry: bool = True,
    ) -> Dict[str, Any]:
        """
        Make a GraphQL request using persisted queries.

        Args:
            operation_name: Name of the operation in queries.json (e.g., "CartData")
            variables: Variables to pass to the query, over the defaults in queries.json
            retry: Whether to retry on transient errors

        Returns:
            GraphQL response data

        Raises:
            ClientError: with code session_expired, bot_blocked, network, not_found or api_error
        """
        query = QUERIES[operation_name]
        response = self._send(
            "POST",
            self.config.graphql_endpoint,
            headers={
                "Accept": "application/json, text/plain, */*",
                "Origin": "https://www.instacart.com",
                "Referer": "https://www.instacart.com/",
            },
            retry=retry,
            json={
                "operationName": operation_name,
                "variables": {**query["variables"], **(variables or {})},
                "extensions": {"persistedQuery": {"version": 1, "sha256Hash": query["sha256Hash"]}},
            },
        )

        if response.status_code == 401:
            raise SessionExpired("Instacart no longer accepts the saved session.")
        if "json" not in response.headers.get("Content-Type", ""):
            raise ClientError("bot_blocked", f"Instacart sent a web page instead of data (HTTP {response.status_code}).")

        result = response.json()
        messages = [error.get("message", str(error)) for error in result.get("errors") or []]
        if "Not Authenticated" in messages:
            raise SessionExpired("Instacart no longer accepts the saved session.")
        if messages or not response.ok:
            code = "not_found" if response.status_code == 404 else "api_error"
            raise ClientError(code, f"{operation_name} failed (HTTP {response.status_code}): {'; '.join(messages)}")
        return result["data"]

    # ==================== Order API Methods ====================

    def _order_page(self, first: int, after: Optional[str] = None) -> Dict[str, Any]:
        variables = {"first": first, **({"after": after} if after else {})}
        return self._graphql_request("PersonalOrderHistory", variables)["orderDeliveriesConnection"]

    def list_orders(
        self,
        limit: Optional[int] = None,
        all_pages: bool = False,
        since: Optional[date] = None,
    ) -> List[Dict[str, Any]]:
        """
        List orders, newest first.

        Args:
            limit: Maximum number of orders to return
            all_pages: Follow the next-page cursor to the end instead of reading one page
            since: Read pages back to this local date and drop older orders
        """
        orders: List[Dict[str, Any]] = []
        cursor = None
        while True:
            page = self._order_page(limit or DEFAULT_LIST_LIMIT, cursor)
            for order in map(order_record, page["nodes"]):
                if since and datetime.fromisoformat(order["created_at"]).date() < since:
                    return orders
                orders.append(order)
                if len(orders) == limit:
                    return orders
            if not (all_pages or since) or not page["pageInfo"]["hasNextPage"]:
                return orders
            cursor = page["pageInfo"]["endCursor"]

    def _order_with_delivery(self, order_id: str) -> tuple[Dict[str, Any], Dict[str, Any]]:
        """The order's entry in the history list, and its delivery with the items."""
        if not order_id.isdigit():
            raise ClientError("bad_arguments", f"Not an order id: {order_id}")
        # The history cursor is an order id and a page starts just below it.
        nodes = self._order_page(1, str(int(order_id) + 1))["nodes"]
        if not nodes or nodes[0]["id"] != order_id:
            raise ClientError("not_found", f"No order with id {order_id}.")

        delivery = self._graphql_request("PostCheckoutOrderDelivery", {"orderId": nodes[0]["legacyOrderId"]})[
            "orderDelivery"
        ]
        # Orders placed at two stores in one checkout share a legacyOrderId.
        if delivery["id"] != order_id:
            raise ClientError(
                "not_found",
                f"Instacart returned order {delivery['id']} for {order_id}: both came from one checkout.",
            )
        return nodes[0], delivery

    def get_order(self, order_id: str) -> Dict[str, Any]:
        """Get one order with its items and what was charged."""
        node, delivery = self._order_with_delivery(order_id)
        return order_detail_record(node, delivery, self._catalog_entries(delivery), self._receipt(node["receiptUrl"]))

    def _catalog_entries(self, delivery: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
        """Current catalog entry of each product in an order, by product id."""
        product_ids = [item["currentItem"]["basketProduct"]["item"]["productId"] for item in delivery["orderItems"]]
        if not product_ids:
            return {}
        shop, address = delivery["shop"], delivery["deliveryAddress"]
        data = self._graphql_request(
            "Items",
            {
                "ids": [f"items_{shop['retailerLocationId']}-{product_id}" for product_id in product_ids],
                "shopId": shop["id"],
                "zoneId": address["zoneId"],
                "postalCode": address["postalCode"],
            },
        )
        return {item["productId"]: item for item in data["items"]}

    def _receipt(self, url: str) -> Optional[str]:
        """The order's receipt page, or None when Instacart has none for it."""
        # Instacart answers 404 for a real receipt unless the request looks like a page visit.
        response = self._send(
            "GET", url, headers={"Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"}
        )
        if response.status_code == 404:
            return None
        if not response.ok or response.is_redirect:
            raise ClientError("api_error", f"The receipt page answered HTTP {response.status_code}.")
        return response.text

    def create_order(self, order_data: Dict[str, Any]) -> NoReturn:
        """Order creation is not supported yet."""
        raise ClientError(
            "not_supported",
            "Order creation requires cart operations. "
            "Use the Instacart website or app to create orders, "
            "then use 'instacart orders list' to view them.",
        )

    def track_order(self, order_id: str) -> Dict[str, Any]:
        """Get tracking information for an order."""
        return tracking_record(*self._order_with_delivery(order_id))

    # ==================== Account and Cart Methods ====================

    def get_user(self) -> Dict[str, Any]:
        """
        Get current user information.

        Note: The persisted query only returns limited user fields.
        Additional info is extracted from session cookies.

        Returns:
            User data dict
        """
        data = self._graphql_request("CurrentUserFields")

        # Extract user from response
        user = data.get("currentUser", data)

        # Try to get email from known_visitor cookie
        email = None
        for cookie in self.config.cookies:
            if cookie.get("name") == "known_visitor":
                import urllib.parse
                value = urllib.parse.unquote(cookie.get("value", ""))
                parts = value.split("|")
                if len(parts) >= 2:
                    email = parts[1]
                break

        return {
            "user_id": user.get("id"),
            "email": email,
            "is_guest": user.get("guest", False),
            "is_admin": user.get("admin", False),
        }

    def get_addresses(self) -> List[Dict[str, Any]]:
        """
        Get user delivery addresses.

        Returns:
            List of address dicts
        """
        data = self._graphql_request("UserAddresses")

        # Extract from userAddresses (not currentUser.addresses)
        addresses = data.get("userAddresses", [])
        result = []
        for addr in addresses:
            # Parse city/state from viewSection
            view = addr.get("viewSection", {})
            city_state = view.get("cityStateString", "")
            city, state = "", ""
            if ", " in city_state:
                parts = city_state.rsplit(", ", 1)
                city, state = parts[0], parts[1]

            result.append({
                "id": addr.get("id"),
                "street": addr.get("streetAddress"),
                "apartment": addr.get("apartmentNumber"),
                "city": city,
                "state": state,
                "zip_code": addr.get("postalCode"),
                "instructions": addr.get("instructions"),
                "business_name": addr.get("businessName"),
            })
        return result

    def get_carts(self) -> List[Dict[str, Any]]:
        """
        Get active shopping carts.

        Returns:
            List of cart dicts
        """
        data = self._graphql_request("PersonalActiveCarts")

        # Response structure: { userCarts: { carts: [...] } }
        user_carts = data.get("userCarts", {})
        carts = user_carts.get("carts", [])

        result = []
        for cart in carts:
            retailer = cart.get("retailer", {})
            items = cart.get("cartItemCollection", {}).get("cartItems", [])

            result.append({
                "id": cart.get("id"),
                "retailer": retailer.get("name"),
                "item_count": cart.get("itemCount", 0),
                "items": [
                    {
                        "name": item.get("basketProduct", {}).get("name"),
                        "id": item.get("id"),
                    }
                    for item in items
                ],
            })
        return result

    def get_cart_details(self, cart_id: str) -> Dict[str, Any]:
        """
        Get detailed cart data including quantities.

        Args:
            cart_id: The cart ID

        Returns:
            Cart details with item quantities
        """
        data = self._graphql_request("CartData", {"id": cart_id})
        return data.get("userCart", {})

    def get_cart_with_prices(self, cart_id: str) -> Dict[str, Any]:
        """
        Get cart data including item prices using UserCart query.

        Args:
            cart_id: The cart ID

        Returns:
            Cart data with pricing info
        """
        data = self._graphql_request("UserCart", {"id": cart_id})
        return data.get("userCart", {})

    def get_cart_items(self, store_filter: Optional[str] = None) -> List[Dict[str, Any]]:
        """
        Get all cart items with details across all stores.

        Args:
            store_filter: Optional store name to filter by

        Returns:
            List of cart items with store, name, quantity, price
        """
        # Get carts with item names from PersonalActiveCarts
        data = self._graphql_request("PersonalActiveCarts")
        user_carts = data.get("userCarts", {})
        carts = user_carts.get("carts", [])

        result = []
        for cart in carts:
            retailer = cart.get("retailer", {})
            store_name = retailer.get("name", "Unknown")

            # Apply store filter if specified
            if store_filter and store_filter.lower() not in store_name.lower():
                continue

            cart_id = cart.get("id")

            # Get cart with pricing using UserCart query
            cart_data = self.get_cart_with_prices(cart_id)
            cart_items = cart_data.get("cartItemCollection", {}).get("cartItems", [])

            for item in cart_items:
                basket = item.get("basketProduct", {}) or {}
                item_name = basket.get("name", "Unknown Item")

                # Get quantity and format it
                quantity = item.get("quantity", 1)
                quantity_type = item.get("quantityType", "each")
                if quantity == int(quantity):
                    qty_str = str(int(quantity))
                else:
                    qty_str = f"{quantity:.1f}"
                if quantity_type and quantity_type != "each":
                    qty_str = f"{qty_str} {quantity_type}"

                # Extract price from viewSection or item pricing data
                price_str = "-"
                view_section = item.get("viewSection", {})
                price_data = view_section.get("price", {})
                if price_data:
                    # Try to get formatted price string
                    price_str = price_data.get("string") or price_data.get("displayPrice")
                    if not price_str and price_data.get("amount"):
                        price_str = f"${price_data.get('amount', 0):.2f}"

                # Fallback to lineTotal
                if price_str == "-":
                    line_total = view_section.get("lineTotal", {})
                    price_str = line_total.get("string") or line_total.get("displayPrice")
                    if not price_str and line_total.get("amount"):
                        price_str = f"${line_total.get('amount', 0):.2f}"

                result.append({
                    "store": store_name,
                    "name": item_name,
                    "qty": qty_str,
                    "price": price_str or "-",
                    "item_id": item.get("id"),
                    "product_id": basket.get("productId"),
                })

        return result


# Module-level client instance - singleton pattern
_client: Optional[InstacartClient] = None


def get_client() -> InstacartClient:
    """Get or create the global Instacart client instance."""
    global _client
    if _client is None:
        _client = InstacartClient()
    return _client
