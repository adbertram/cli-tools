"""Turn Instacart's order answers into the records the orders commands print."""
import re
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from html.parser import HTMLParser
from typing import Any, Dict, List, Optional

ORDER_STATUS = {"delivered": "delivered", "canceled": "cancelled"}
ITEM_STATUS = {"found": "ok", "replaced": "replaced", "toRefund": "refunded"}

LOCAL_TIME = "%b %d, %Y, %I:%M%p"  # "Dec 20, 2026, 3:33pm"
# Cents may be left off ("$0", "$1,200"), but "$1.5" is not read as a dollar.
MONEY = re.compile(r"(-?)\$(\d[\d,]*(?:\.\d\d|(?!\.?\d)))")


def cents(text: Optional[str]) -> Optional[int]:
    """Whole cents of the first dollar amount in ``text``."""
    match = MONEY.search(text or "")
    if not match:
        return None
    amount = int(Decimal(match[2].replace(",", "")) * 100)
    return -amount if match[1] else amount


def image_url(product: Optional[Dict[str, Any]]) -> Optional[str]:
    """The primary HTTPS image URL in a current catalog or delivered-order item."""
    section = (product or {}).get("viewSection") or {}
    for image_name in ("itemImage", "primaryImage"):
        image = section.get(image_name) or {}
        for field in ("url", "resizedUrl"):
            url = image.get(field)
            if (
                isinstance(url, str)
                and url.startswith("https://")
                and "/assets/missing-item-" not in url
            ):
                return url
    return None


def _utc(text: str) -> datetime:
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


def _local_zone(node: Dict[str, Any]) -> timezone:
    """UTC offset Instacart used for this order: its created time comes in UTC and in local time."""
    created = _utc(node["createdAt"]).replace(second=0, microsecond=0, tzinfo=None)
    return timezone(datetime.strptime(node["viewSection"]["createdAtFullString"], LOCAL_TIME) - created)


def order_record(node: Dict[str, Any]) -> Dict[str, Any]:
    """Record for one order in the history list."""
    zone = _local_zone(node)
    delivered = node["viewSection"]["deliveredAtFullString"]
    return {
        "id": node["id"],
        "retailer_id": node["retailer"]["id"],
        "retailer_name": node["retailer"]["name"],
        "status": ORDER_STATUS.get(node["workflowState"], "in_progress"),
        "created_at": _utc(node["createdAt"]).astimezone(zone).isoformat(),
        "delivered_at": delivered and datetime.strptime(delivered, LOCAL_TIME).replace(tzinfo=zone).isoformat(),
        "total_cents": cents(node["amounts"]["viewSection"]["totalLine"]["amountString"]),
        # Instacart returns no lines for some 2018-2019 orders that did have items.
        "item_count": len(node["orderItems"]) or None,
    }


def order_detail_record(
    node: Dict[str, Any],
    delivery: Dict[str, Any],
    catalog: Dict[str, Dict[str, Any]],
    receipt: Optional[str],
) -> Dict[str, Any]:
    """Record for one order with its items and what was charged.

    ``catalog`` maps product id to the store's current catalog entry, the only place
    Instacart gives brand and size.
    """
    order = order_record(node)
    del order["item_count"]
    if delivery["deliveredAt"]:
        order["delivered_at"] = (
            _utc(delivery["deliveredAt"]).astimezone(_local_zone(node)).isoformat(timespec="seconds")
        )
    total = order.pop("total_cents")
    return {
        **order,
        **receipt_breakdown(receipt, total),
        "total_cents": total,
        "items": [_item_record(item, catalog, delivery["shop"]["retailerLocationId"]) for item in delivery["orderItems"]],
    }


def _item_record(order_item: Dict[str, Any], catalog: Dict[str, Dict[str, Any]], location_id: str) -> Dict[str, Any]:
    # currentItem is what arrived: for a replacement, the substitute.
    item = order_item["currentItem"]
    ids = item["basketProduct"]["item"]
    prices = item["viewSection"]
    entry = catalog.get(ids["productId"], {})
    return {
        "item_id": f"items_{location_id}-{ids['productId']}",  # the form carts and the catalog use
        "product_id": ids["productId"],
        "name": item["name"],
        "brand": entry.get("brandName"),
        "size": entry.get("size"),
        # The delivered item has the same product id as this record. Its
        # receipt-era photo is a fallback when today's catalog has none.
        "image_url": image_url(entry) or image_url(item),
        "quantity": order_item["selectedQuantityValue"],
        "unit_price_cents": cents(prices["priceDescriptionString"]),  # "$2.45 each", "$3.29/lb"
        "total_cents": cents(prices["customerPriceString"]),
        "status": ITEM_STATUS.get(order_item["status"]),
    }


class _ReceiptRows(HTMLParser):
    """Collects [section heading, label, amount] for every charge row on a receipt page."""

    def __init__(self):
        super().__init__()
        self.rows: List[List[str]] = []
        self._section = ""
        self._field: Optional[str] = None

    def handle_starttag(self, tag, attrs):
        css = dict(attrs).get("class")
        if tag == "h2":
            self._section, self._field = "", "section"
        elif tag == "span" and css in ("charge-type", "amount"):
            self._field = css
            if css == "charge-type":
                self.rows.append([self._section.strip(), "", ""])

    def handle_endtag(self, tag):
        if tag in ("h2", "span"):
            self._field = None

    def handle_data(self, data):
        if self._field == "section":
            self._section += data
        elif self._field:
            self.rows[-1][1 if self._field == "charge-type" else 2] += data


def receipt_breakdown(receipt: Optional[str], order_total: Optional[int]) -> Dict[str, Optional[int]]:
    """Subtotal, fees, tax and tip from the receipt page.

    All four are None unless the rows add up to the receipt's total and that is the order's
    total. Any charge or credit that is not the subtotal, tax or tip counts as a fee.
    """
    parts = {"subtotal_cents": 0, "fees_cents": 0, "tax_cents": 0, "tip_cents": 0}
    parser = _ReceiptRows()
    parser.feed(receipt or "")
    for section, label, text in parser.rows:
        amount = cents(text)
        if section != "Order Totals" or amount is None:
            continue
        if label == "Total":
            if amount == sum(parts.values()) == order_total:
                return parts
            break
        if label == "Items Subtotal":
            parts["subtotal_cents"] += amount
        elif label.endswith("Tax"):
            parts["tax_cents"] += amount
        elif label == "Tip":
            parts["tip_cents"] += amount
        else:
            parts["fees_cents"] += amount
    return dict.fromkeys(parts)


def tracking_record(node: Dict[str, Any], delivery: Dict[str, Any]) -> Dict[str, Any]:
    order = order_detail_record(node, delivery, {}, None)
    return {
        "order_id": order["id"],
        "status": order["status"],
        "scheduled_delivery": delivery["viewSection"]["trackingProperties"]["eta_end_at"],
        "updated_at": order["delivered_at"] or order["created_at"],
        "shopper_name": ((delivery["shopperDetails"] or {}).get("currentShopperProfile") or {}).get("firstName"),
        "store_name": order["retailer_name"],
    }
