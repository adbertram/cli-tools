"""Official quote API: normalization, outstanding filter, submit contract.

Response fields are not documented by Brick Owl and the live list was empty
on 2026-12-14, so fixtures use the order API's verified names plus aliases.
"""
import json
from unittest.mock import patch
import pytest
from typer.testing import CliRunner
from brickowl_cli.client import BrickowlClient, ClientError
from brickowl_cli.main import app
from brickowl_cli.quote_api import is_outstanding, normalize_quote_detail, normalize_quote_list_row

runner = CliRunner()

class _Cfg:
    base_url = "https://api.brickowl.com/v1"; api_key = "test"
    def has_api_credentials(self): return True

@pytest.fixture
def client():
    with patch("brickowl_cli.client.get_config", return_value=_Cfg()):
        return BrickowlClient(max_retries=0)

ROW = {"quote_id": "9916975", "iso_quote_time": "2026-12-14T00:00:00+00:00",
       "customer_username": "buyer1", "buyer_name": "Buyer One", "customer_user_id": "7",
       "ship_country": "India", "total_quantity": "12", "total_lots": "3",
       "base_order_total": "21.50", "status": "Quote Requested"}

def test_list_row_shape_consumers_use():
    row = normalize_quote_list_row(ROW)
    assert row["quote_id"] == "9916975"
    assert row["buyer"] == {"name": "Buyer One", "username": "buyer1", "user_id": "7", "country": "India"}
    assert row["items"] == 12 and row["lots"] == 3 and row["total"] == "21.50"

def test_detail_weight_grams_and_us_zip():
    d = normalize_quote_detail({**ROW, "weight": "235.545", "sub_total": "34.12",
        "ship_country": "United States", "ship_city": "Example", "ship_region": "IN",
        "ship_post_code": "47711", "ship_street_1": "1 Main St"}, "9916975")
    assert d["weight"] == "235.545g" and d["subtotal"] == "34.12"
    assert d["shipping_address"]["city_state_zip"] == "Example, IN 47711"

def test_detail_nested_shipping_address_and_bool_guard():
    d = normalize_quote_detail({
        "id": "88",
        "weight": True,
        "items_total": "14.25",
        "shipping_address": {
            "name": "Nested Buyer",
            "street_1": "42 Brick Rd",
            "city": "Portland",
            "state": "OR",
            "zip": "97205",
            "country": "United States",
            "country_code": "US",
        },
    }, "88")
    assert d["subtotal"] == "14.25"
    assert d["buyer"]["country"] == "United States"
    assert d["shipping_address"]["city_state_zip"] == "Portland, OR 97205"
    assert d["shipping_address"]["post_code"] == "97205"
    assert normalize_quote_list_row({"id": "88", "items": False})["items"] is None

@pytest.mark.parametrize("row", [
    {"status": "Quoted"}, {"status": "Expired"}, {"quoted": 1},
    {"shipping_quote": "0.00"}, {"ship_total": "6.00"}, {"quote_amount": "5.99"},
])
def test_already_answered_never_outstanding(row): assert not is_outstanding(row)

@pytest.mark.parametrize("row", [
    {"status": "Quote Requested"}, {"status": "Unquoted"}, {"ship_total": "0.00"}, {},
])
def test_unanswered_is_outstanding(row): assert is_outstanding(row)

def test_list_filters_quoted_and_enriches_country(client):
    bare = {k: v for k, v in ROW.items() if k != "ship_country"}
    def fake_get(endpoint, params=None, retry=True):
        if endpoint == "/quote/list": return [bare, {**ROW, "quote_id": "2", "status": "Quoted"}]
        assert endpoint == "/quote/view" and params == {"quote_id": "9916975"}
        return {**ROW, "weight": "100", "sub_total": "21.50"}
    with patch.object(client, "_get", side_effect=fake_get):
        rows = client.list_quotes()
    assert [r["quote_id"] for r in rows] == ["9916975"]
    assert rows[0]["buyer"]["country"] == "India"

def test_empty_list(client):
    with patch.object(client, "_get", return_value=[]): assert client.list_quotes() == []

def test_submit_posts_documented_fields_no_retry(client):
    with patch.object(client, "_post", return_value={"status": "success"}) as post:
        result = client.submit_quote("9916975", 21.18, note="Ships soon.\n\n- Adam")
    post.assert_called_once_with("/quote/submit",
        {"quote_id": "9916975", "amount": "21.18", "note": "Ships soon.\n\n- Adam"}, retry=False)
    assert result["success"] is True and result["amount"] == "21.18"

@pytest.mark.parametrize("bad_amount", [-1.0, True])
def test_submit_rejects_invalid_amount(client, bad_amount):
    with patch.object(client, "_post") as post:
        with pytest.raises(ClientError):
            client.submit_quote("1", bad_amount)
    post.assert_not_called()

@pytest.mark.parametrize("bad_resp", [{"error": "already submitted"}, {"success": False}])
def test_submit_error_response_raises(client, bad_resp):
    with patch.object(client, "_post", return_value=bad_resp):
        with pytest.raises(ClientError): client.submit_quote("1", 1.0)

def test_commands_need_only_api_key():
    from brickowl_cli.commands.quotes import COMMAND_CREDENTIALS
    assert all(v == ["api_key"] for v in COMMAND_CREDENTIALS.values())

def test_cli_quotes_list_filter_properties_table_and_submit(client):
    from brickowl_cli.config import Config
    sample = [normalize_quote_list_row(ROW), normalize_quote_list_row({**ROW, "quote_id": "2", "status": "Quoted"})]
    with patch.dict("brickowl_cli.config._configs", {}, clear=True), \
         patch.object(Config, "_get", side_effect=lambda k, *a, **kw: "test" if k == "API_KEY" else None), \
         patch("brickowl_cli.client.get_client", return_value=client):
        with patch.object(client, "list_quotes", return_value=sample) as mock_list:
            res = runner.invoke(app, ["quotes", "list", "--properties", "quote_id,buyer.country", "--limit", "1"])
            assert res.exit_code == 0, res.output
            assert json.loads(res.stdout) == [{"quote_id": "9916975", "buyer.country": "India"}]
            mock_list.assert_called_once_with(outstanding_only=True)

            res_tbl = runner.invoke(app, ["quotes", "list", "--all", "--table", "--properties", "quote_id,date"])
            assert res_tbl.exit_code == 0, res_tbl.output
            assert "9916975" in res_tbl.stdout

        with patch.object(client, "get_quote", return_value=normalize_quote_detail(ROW, "9916975")):
            res_get = runner.invoke(app, ["quotes", "get", "9916975"])
            assert res_get.exit_code == 0, res_get.output
            assert json.loads(res_get.stdout)["quote_id"] == "9916975"

        with patch.object(client, "submit_quote", return_value={"success": True, "quote_id": "9916975", "amount": "5.99"}) as mock_sub:
            res_sub = runner.invoke(app, ["quotes", "submit", "9916975", "5.99", "--note", "Thanks"])
            assert res_sub.exit_code == 0, res_sub.output
            assert json.loads(res_sub.stdout)["quote_id"] == "9916975"
            mock_sub.assert_called_once_with("9916975", 5.99, note="Thanks")
