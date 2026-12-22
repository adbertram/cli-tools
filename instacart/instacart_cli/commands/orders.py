"""Orders commands for Instacart CLI."""
import json
from datetime import datetime
from typing import List, Optional

import typer

from ..client import get_client
from ..errors import ClientError, json_errors
from cli_tools_shared.filters import apply_filters, apply_properties_filter, validate_filters
from cli_tools_shared.output import command, print_json, print_table


app = typer.Typer(help="Manage Instacart orders", no_args_is_help=True)

LIST_FIELDS = [
    "id",
    "retailer_id",
    "retailer_name",
    "status",
    "created_at",
    "delivered_at",
    "total_cents",
    "item_count",
]


def print_fields(record: dict) -> None:
    rows = [{"field": name, "value": str(value)} for name, value in record.items() if value is not None]
    print_table(rows, ["field", "value"], ["Field", "Value"])


@app.command("list")
@command
@json_errors
def orders_list(
    table: bool = typer.Option(False, "--table", "-t", help="Display as table"),
    limit: Optional[int] = typer.Option(
        None, "--limit", "-l", min=1, help="Maximum number of orders to return"
    ),
    all_pages: bool = typer.Option(
        False, "--all", help="Read the whole order history (without this or --since: the newest 20 at most)"
    ),
    since: Optional[datetime] = typer.Option(
        None, "--since", formats=["%Y-%m-%d"], help="Read every order placed on or after this date"
    ),
    filter: Optional[List[str]] = typer.Option(
        None, "--filter", "-f", help="Filter: field:op:value (e.g., status:eq:delivered), applied to the orders read"
    ),
    properties: Optional[str] = typer.Option(
        None, "--properties", "-p", help="Comma-separated fields to include"
    ),
    status: Optional[str] = typer.Option(
        None, "--status", help="Filter by order status: delivered, in_progress or cancelled"
    ),
):
    """
    List orders, newest first.

    Examples:
        instacart orders list
        instacart orders list --all
        instacart orders list --since 2026-01-01 --table
        instacart orders list --status delivered
        instacart orders list --filter "retailer_name:eq:ALDI"
        instacart orders list --properties "id,status,total_cents"
    """
    filters = [*(filter or []), *([f"status:eq:{status}"] if status else [])]
    validate_filters(filters, LIST_FIELDS)
    orders = get_client().list_orders(limit=limit, all_pages=all_pages, since=since and since.date())
    orders = apply_filters(orders, filters)
    orders = apply_properties_filter(orders, properties)

    if table:
        columns = [name.strip() for name in properties.split(",")] if properties else LIST_FIELDS
        print_table(orders, columns, columns)
    else:
        print_json(orders)


@app.command("get")
@command
@json_errors
def orders_get(
    order_id: str = typer.Argument(..., help="The order ID, as listed by 'orders list'"),
    table: bool = typer.Option(False, "--table", "-t", help="Display summary as table"),
    properties: Optional[str] = typer.Option(
        None, "--properties", "-p", help="Comma-separated fields to include (supports dot-notation)"
    ),
):
    """
    Get an order with its items and what was charged.

    Examples:
        instacart orders get ORDER_ID
        instacart orders get ORDER_ID --table
        instacart orders get ORDER_ID --properties "id,status,items"
    """
    order = apply_properties_filter([get_client().get_order(order_id)], properties)[0]
    if table:
        print_fields(order)
    else:
        print_json(order)


def parse_json_option(name: str, text: str):
    try:
        return json.loads(text)
    except json.JSONDecodeError as error:
        raise ClientError("bad_arguments", f"Invalid JSON for {name}: {error}")


@app.command("create")
@command
@json_errors
def orders_create(
    items: str = typer.Option(
        ...,
        "--items",
        help='JSON array of line items: [{"productId":"123","quantity":2}]',
    ),
    address: Optional[str] = typer.Option(
        None,
        "--address",
        help='JSON delivery address: {"street":"123 Main","city":"NYC","state":"NY","zipCode":"10001"}',
    ),
    instructions: Optional[str] = typer.Option(
        None, "--instructions", help="Delivery instructions"
    ),
):
    """
    Create a new order. Not supported yet: always reports an error and orders nothing.

    Examples:
        instacart orders create --items '[{"productId":"p123","quantity":2}]'
    """
    order_data = {"lineItems": parse_json_option("--items", items)}
    if address:
        order_data["deliveryAddress"] = parse_json_option("--address", address)
    if instructions:
        order_data["deliveryInstructions"] = instructions
    get_client().create_order(order_data)


@app.command("track")
@command
@json_errors
def orders_track(
    order_id: str = typer.Argument(..., help="The order ID, as listed by 'orders list'"),
    table: bool = typer.Option(False, "--table", "-t", help="Display as table"),
):
    """
    Track order delivery status.

    Examples:
        instacart orders track ORDER_ID
        instacart orders track ORDER_ID --table
    """
    tracking = get_client().track_order(order_id)
    if table:
        print_fields(tracking)
    else:
        print_json(tracking)


COMMAND_CREDENTIALS = {
    "create": [
        "custom"
    ],
    "get": [
        "custom"
    ],
    "list": [
        "custom"
    ],
    "track": [
        "custom"
    ]
}
