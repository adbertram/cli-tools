"""Map Brick Owl's official quote API to the CLI's established quote shape.

Brick Owl documents GET /quote/list, GET /quote/view and POST /quote/submit
but does not document response fields. The live store list was empty when this
was written (2026-12-14), so response field names below are defensive: the
order API's verified names first (sub_total, ship_total, total_quantity,
total_lots, ship_country, ship_post_code, customer_username, weight in
grams), then obvious aliases. Raw API data is kept under ``api_raw`` so the
first real quote can be diagnosed without guessing, and callers only ever
consume the normalized fields.
"""
import re
from typing import Any, Dict, Optional


def _present(value: Any) -> bool:
    return value is not None and value != "" and value != [] and value != {}


def _first(data: Dict[str, Any], *keys: str) -> Any:
    for key in keys:
        if _present(data.get(key)):
            return data[key]
    return None


def _truthy(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in {"1", "true", "yes", "y"}


def _number(value: Any) -> Optional[float]:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    match = re.search(r"-?\d+(?:\.\d+)?", str(value or ""))
    return float(match.group(0)) if match else None


def quote_id_of(data: Dict[str, Any]) -> Optional[str]:
    value = _first(data, "quote_id", "id", "cart_id")
    return str(value) if _present(value) else None


def is_outstanding(data: Dict[str, Any]) -> bool:
    """True only when nothing says this quote was already answered.

    The web Outstanding page excluded quoted quotes; the API list may retain
    them until expiry, so the CLI applies the same exclusion itself. A
    specific quoted-amount field counts even at 0.00 (free shipping); a
    generic ship_total only counts when positive, since an unanswered cart
    may carry 0/blank shipping.
    """
    for key in ("is_quoted", "quoted", "submitted", "quote_submitted", "is_submitted"):
        if key in data and _truthy(data[key]):
            return False
    status = str(_first(data, "status", "status_name", "state") or "").strip().lower()
    if status:
        if any(word in status for word in ("unquoted", "outstanding", "requested", "pending", "awaiting")):
            return True
        if any(word in status for word in ("quoted", "submitted", "expired", "ordered", "converted", "complete", "cancel", "accepted", "paid")):
            return False
    for key in ("shipping_quote", "quote_amount", "quoted_amount", "submitted_amount", "quote_total"):
        if _present(data.get(key)):
            return False
    ship_total = _number(_first(data, "ship_total", "shipping_total"))
    if ship_total is not None and ship_total > 0:
        return False
    return True


def _buyer(data: Dict[str, Any]) -> Dict[str, Any]:
    nested = data.get("buyer") if isinstance(data.get("buyer"), dict) else {}
    customer = data.get("customer") if isinstance(data.get("customer"), dict) else {}
    shipping_addr = data.get("shipping_address") if isinstance(data.get("shipping_address"), dict) else {}
    address_dict = data.get("address") if isinstance(data.get("address"), dict) else {}
    first = _first(data, "ship_first_name", "first_name")
    last = _first(data, "ship_last_name", "last_name")
    joined = " ".join(str(x) for x in (first, last) if _present(x)) or None
    return {
        "name": _first(nested, "name")
        or _first(customer, "name")
        or _first(shipping_addr, "name")
        or _first(address_dict, "name")
        or _first(data, "buyer_name", "customer_name", "name")
        or joined,
        "username": _first(nested, "username")
        or _first(customer, "username")
        or _first(data, "customer_username", "buyer_username", "username"),
        "user_id": _first(nested, "user_id")
        or _first(customer, "user_id")
        or _first(data, "customer_user_id", "buyer_user_id", "user_id"),
        "country": _first(nested, "country", "country_name", "country_code")
        or _first(customer, "country", "country_name", "country_code")
        or _first(shipping_addr, "country", "country_name", "country_code")
        or _first(address_dict, "country", "country_name", "country_code")
        or _first(
            data,
            "ship_country",
            "ship_country_code",
            "country",
            "country_name",
            "destination_country",
            "country_code",
        ),
    }


def _date(data: Dict[str, Any]) -> Any:
    return _first(data, "iso_quote_time", "iso_order_time", "iso_created_time", "date",
                  "quote_date", "created_at", "created", "quote_time", "order_time",
                  "order_date", "time")


def _int_or_none(value: Any) -> Optional[int]:
    number = _number(value)
    return int(number) if number is not None else None


def normalize_quote_list_row(data: Dict[str, Any]) -> Dict[str, Any]:
    quote_id = quote_id_of(data)
    items = data.get("items")
    return {
        "quote_id": quote_id,
        "date": _date(data),
        "buyer": _buyer(data),
        "items": _int_or_none(_first(data, "total_quantity", "item_count", "quantity")
                              if not isinstance(items, list) else len(items))
        if _present(_first(data, "total_quantity", "item_count", "quantity")) or isinstance(items, list)
        else _int_or_none(items),
        "lots": _int_or_none(_first(data, "total_lots", "lots", "lot_count")),
        "total": _first(data, "base_order_total", "total", "order_total", "cart_total",
                        "sub_total", "subtotal"),
        "status": _first(data, "status", "status_name", "state") or "Outstanding",
        "url": _first(data, "url") or (f"https://www.brickowl.com/mystore/quotes/outstanding/{quote_id}" if quote_id else None),
        "api_raw": data,
    }


def _weight(data: Dict[str, Any]) -> Optional[str]:
    ounces = _first(data, "weight_oz", "weight_ounces")
    if _present(ounces):
        return f"{ounces}oz"
    grams = _first(data, "weight_grams", "weight_g")
    if _present(grams):
        return f"{grams}g"
    value = data.get("weight")
    if not _present(value):
        return None
    text = str(value).strip()
    if re.search(r"(oz|lbs?|g|kg)$", text, re.I):
        return text
    # Verified on /order/view: Brick Owl API weight is a plain gram number.
    return f"{text}g" if _number(text) is not None else text


def normalize_quote_detail(data: Dict[str, Any], quote_id: Optional[str] = None) -> Dict[str, Any]:
    quote_id = quote_id_of(data) or (str(quote_id) if quote_id else None)
    buyer = _buyer(data)
    shipping_addr = data.get("shipping_address") if isinstance(data.get("shipping_address"), dict) else {}
    address_dict = data.get("address") if isinstance(data.get("address"), dict) else {}
    city = _first(shipping_addr, "city") or _first(address_dict, "city") or _first(data, "ship_city", "city")
    region = _first(shipping_addr, "region", "state") or _first(address_dict, "region", "state") or _first(data, "ship_region", "region", "state")
    postcode = (
        _first(shipping_addr, "post_code", "postcode", "zip", "zip_code")
        or _first(address_dict, "post_code", "postcode", "zip", "zip_code")
        or _first(data, "ship_post_code", "post_code", "postcode", "zip", "zip_code")
    )
    city_state_zip = (
        _first(shipping_addr, "city_state_zip")
        or _first(address_dict, "city_state_zip")
        or (
            ", ".join(
                str(x)
                for x in (city, " ".join(str(x) for x in (region, postcode) if _present(x)) or None)
                if _present(x)
            )
            or None
        )
    )
    street = (
        _first(shipping_addr, "street")
        or _first(address_dict, "street")
        or (
            " ".join(
                str(x)
                for x in (
                    _first(shipping_addr, "street_1") or _first(address_dict, "street_1") or _first(data, "ship_street_1", "street_1", "street"),
                    _first(shipping_addr, "street_2") or _first(address_dict, "street_2") or _first(data, "ship_street_2", "street_2"),
                )
                if _present(x)
            )
            or None
        )
    )
    address = None
    if any(_present(x) for x in (street, city_state_zip, postcode, buyer["country"])):
        address = {
            "name": buyer["name"],
            "street": street,
            "city_state_zip": city_state_zip,
            "country": buyer["country"],
            "phone": _first(shipping_addr, "phone") or _first(address_dict, "phone") or _first(data, "ship_phone", "phone"),
            "post_code": postcode,
            "country_code": _first(shipping_addr, "country_code") or _first(address_dict, "country_code") or _first(data, "ship_country_code", "country_code"),
        }
    items = data.get("items")
    line_items = _first(data, "line_items", "lots_detail") or (items if isinstance(items, list) else [])
    return {
        "quote_id": quote_id,
        "date": _date(data),
        "buyer": buyer,
        "items": _first(data, "total_quantity", "item_count", "quantity")
        if _present(_first(data, "total_quantity", "item_count", "quantity"))
        else (items if not isinstance(items, list) else str(len(items))),
        "weight": _weight(data),
        "subtotal": _first(data, "sub_total", "subtotal", "items_total", "item_total", "cart_total", "base_sub_total"),
        "shipping": _first(data, "shipping_quote", "quote_amount", "ship_total", "shipping"),
        "tax": _first(data, "tax_amount", "tax"),
        "total": _first(data, "base_order_total", "total", "order_total"),
        "status": _first(data, "status", "status_name", "state"),
        "customer_info": data.get("customer_info"),
        "shipping_address": address,
        "line_items": line_items if isinstance(line_items, list) else [],
        "url": _first(data, "url") or (f"https://www.brickowl.com/mystore/quotes/outstanding/{quote_id}" if quote_id else None),
        "api_raw": data,
    }
