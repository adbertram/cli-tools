"""Orders commands for Instacart CLI."""
import json
from datetime import datetime
from pathlib import Path
from typing import List, Optional

import typer

from ..client import get_client
from ..errors import ClientError, json_errors
from ..ordering import create_order
from cli_tools_shared.filters import apply_filters, apply_properties_filter, validate_filters
from cli_tools_shared.output import command, print_json, print_table


app = typer.Typer(help="Manage Instacart orders", no_args_is_help=True)

EXIT_CODES = {"rejected": 3, "unknown": 4}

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


def read_order_items(path: Path) -> List[dict]:
    """Items file: [{"item_id": "...", "quantity": 1.0, "name": "..."}]."""
    try:
        items = [
            {"item_id": item["item_id"], "quantity": float(item["quantity"]), "name": item["name"]}
            for item in json.loads(path.read_text())
        ]
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise ClientError("bad_arguments", f"Cannot read items from {path}: {error!r}")
    if not items or any(item["quantity"] <= 0 for item in items):
        raise ClientError("bad_arguments", "The items file needs at least one item, each with a quantity above 0.")
    if len({item["item_id"] for item in items}) < len(items):
        raise ClientError("bad_arguments", "The items file lists an item twice.")
    return items


@app.command("create")
@command
@json_errors
def orders_create(
    retailer: str = typer.Option(..., "--retailer", help="Retailer id, as listed by 'orders list'"),
    items: Path = typer.Option(
        ..., "--items", help='JSON file of items to order: [{"item_id": "...", "quantity": 1.0, "name": "..."}]'
    ),
    max_total: int = typer.Option(..., "--max-total", min=0, help="Stop if the whole order costs more, in cents"),
    slot: Optional[str] = typer.Option(
        None, "--slot", help="Delivery slot id from a dry run. Required to order; a dry run defaults to the earliest"
    ),
    required: str = typer.Option("", "--required", help="Comma-separated item ids that must be available in full"),
    tip_cents: Optional[int] = typer.Option(
        None, "--tip-cents", min=0, help="Tip in cents (default: the one Instacart preselects)"
    ),
    dry_run: bool = typer.Option(False, "--dry-run", help="Price the order, put the cart back and order nothing"),
):
    """
    Order items for delivery, together with anything already in that store's cart.

    WITHOUT --dry-run THIS PLACES A REAL ORDER AND SPENDS MONEY. That last step has never been
    tried against Instacart. Exits 0 for a quote or a placed order, 3 when it stopped and ordered
    nothing, 4 when the order was sent and the answer was unclear: check 'orders list' before
    trying again.

    Examples:
        instacart orders create --retailer 12 --items items.json --max-total 15000 --dry-run
        instacart orders create --retailer 12 --items items.json --max-total 15000 --slot SLOT_ID
    """
    order_items = read_order_items(items)
    must_have = [item_id.strip() for item_id in required.split(",") if item_id.strip()]
    if set(must_have) - {item["item_id"] for item in order_items}:
        raise ClientError("bad_arguments", "--required names an item that is not in the items file.")
    if not (slot or dry_run):
        raise ClientError("bad_arguments", "--slot is required to place an order. Use --dry-run to list the slots.")
    result = create_order(
        get_client(), retailer, order_items, max_total, slot, must_have, tip_cents, dry_run=dry_run
    )
    print_json(result)
    if result["outcome"] in EXIT_CODES:
        raise typer.Exit(EXIT_CODES[result["outcome"]])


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
