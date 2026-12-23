"""Dollar amounts as Instacart writes them."""
import pytest

from instacart_cli.checkout import _amount, _slot_record
from instacart_cli.order_records import cents


@pytest.mark.parametrize(
    "text, expected",
    [
        ("$0", 0),
        ("$5", 500),
        ("$1,200", 120000),
        ("-$5", -500),
        ("$5, then more", 500),
        ("$5.", 500),
        ("$1.99", 199),
        ("-$3.50", -350),
        ("$1,234.50", 123450),
        ("$3.29/lb • 2.33 lb", 329),
        ("$4.48 /pkg (est.)", 448),
        ("$5 off $35", 500),
        ("2 for $5", 500),
        ("$1.5", None),
        ("$12.5", None),
        ("Free", None),
        ("$,", None),
        (None, None),
    ],
)
def test_cents(text, expected):
    assert cents(text) == expected


@pytest.mark.parametrize("text, expected", [("$0", 0), ("Free", 0), ("$1.99", 199), ("", None)])
def test_slot_price_text(text, expected):
    assert _amount(text) == expected


def test_slot_record_with_a_free_delivery_price():
    # A token holding slot id 1 and a window of epoch seconds 1 to 2.
    token = "v1.CAGCAQgKAggBEgIIAg.sig"
    option = {
        "serviceOptionId": "1",
        "serviceOptionToken": token,
        "viewSection": {"priceFormattedAttributesString": {"sections": [{"text": "$0"}]}},
    }
    record = _slot_record(option)
    assert (record["slot_id"], record["fee_cents"]) == ("1", 0)
