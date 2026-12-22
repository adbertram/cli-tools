"""Cart commands for Instacart CLI."""
from typing import Optional

import typer

from ..client import get_client
from ..errors import ClientError, json_errors
from ..storefront import Storefront
from cli_tools_shared.output import command, print_json, print_table

app = typer.Typer(help="Manage Instacart shopping cart", no_args_is_help=False)

RETAILER_HELP = "Retailer id, as listed by 'orders list'"
RETAILER = typer.Option(..., "--retailer", help=RETAILER_HELP)
ITEM = typer.Option(..., "--item", help="Item id, as listed by 'products search'")
TABLE = typer.Option(False, "--table", "-t", help="Display as table")


def print_cart(storefront: Storefront, table: bool) -> None:
    cart = storefront.cart()
    if table:
        columns = ["item_id", "name", "quantity", "unit_price_cents"]
        print_table(cart["items"], columns, columns)
    else:
        print_json(cart)


@app.callback(invoke_without_command=True)
@command
@json_errors
def cart_default(
    ctx: typer.Context,
    table: bool = typer.Option(False, "--table", "-t", help="Display as table"),
    store: Optional[str] = typer.Option(
        None, "--store", "-s", help="Filter by store name"
    ),
):
    """
    Show cart items across all stores.

    Examples:
        instacart cart
        instacart cart --table
        instacart cart --store ALDI
    """
    if ctx.invoked_subcommand is not None:
        return

    client = get_client()
    cart_data = client.get_cart_items(store_filter=store)

    if table:
        if not cart_data:
            typer.echo("No items in cart")
            return

        print_table(
            cart_data,
            ["store", "name", "qty", "price"],
            ["Store", "Item", "Qty", "Price"],
        )
    else:
        print_json(cart_data)


@app.command("list")
@command
@json_errors
def cart_list(
    table: bool = typer.Option(False, "--table", "-t", help="Display as table"),
    store: Optional[str] = typer.Option(
        None, "--store", "-s", help="Filter by store name"
    ),
    retailer: Optional[str] = typer.Option(None, "--retailer", help=f"{RETAILER_HELP}: show only that store's cart"),
):
    """
    List all cart items, or one store's cart with item ids and prices.

    Examples:
        instacart cart list --retailer 12
        instacart cart list
        instacart cart list --table
        instacart cart list --store ALDI
    """
    if retailer:
        if store:
            raise ClientError("bad_arguments", "Use --retailer or --store, not both.")
        print_cart(Storefront(get_client(), retailer), table)
        return
    client = get_client()
    cart_data = client.get_cart_items(store_filter=store)

    if table:
        if not cart_data:
            typer.echo("No items in cart")
            return

        print_table(
            cart_data,
            ["store", "name", "qty", "price"],
            ["Store", "Item", "Qty", "Price"],
        )
    else:
        print_json(cart_data)


@app.command("summary")
@command
@json_errors
def cart_summary(
    table: bool = typer.Option(False, "--table", "-t", help="Display as table"),
):
    """
    Show cart summary by store.

    Examples:
        instacart cart summary
        instacart cart summary --table
    """
    client = get_client()
    carts = client.get_carts()

    summary = []
    for cart in carts:
        summary.append({
            "store": cart.get("retailer", "-"),
            "item_count": cart.get("item_count", 0),
            "cart_id": cart.get("id"),
        })

    if table:
        if not summary:
            typer.echo("No active carts")
            return

        print_table(
            summary,
            ["store", "item_count"],
            ["Store", "Items"],
        )
    else:
        print_json(summary)


@app.command("add")
@command
@json_errors
def cart_add(
    retailer: str = RETAILER,
    item: str = ITEM,
    quantity: float = typer.Option(..., "--quantity", "-q", help="How many to add to what is already there"),
    table: bool = TABLE,
):
    """
    Add an item to a store's cart and show the cart.

    Examples:
        instacart cart add --retailer 12 --item ITEM_ID --quantity 2
    """
    if quantity <= 0:
        raise ClientError("bad_arguments", "--quantity must be above 0.")
    storefront = Storefront(get_client(), retailer)
    storefront.add(item, quantity)
    print_cart(storefront, table)


@app.command("remove")
@command
@json_errors
def cart_remove(retailer: str = RETAILER, item: str = ITEM, table: bool = TABLE):
    """
    Take an item out of a store's cart, whatever its quantity, and show the cart.

    Examples:
        instacart cart remove --retailer 12 --item ITEM_ID
    """
    storefront = Storefront(get_client(), retailer)
    storefront.remove(item)
    print_cart(storefront, table)


@app.command("clear")
@command
@json_errors
def cart_clear(retailer: str = RETAILER, table: bool = TABLE):
    """
    Take everything out of a store's cart, at once and without asking, and show the cart.

    Examples:
        instacart cart clear --retailer 12
    """
    storefront = Storefront(get_client(), retailer)
    storefront.clear()
    print_cart(storefront, table)


COMMAND_CREDENTIALS = {
    "add": [
        "custom"
    ],
    "clear": [
        "custom"
    ],
    "list": [
        "custom"
    ],
    "remove": [
        "custom"
    ],
    "summary": [
        "custom"
    ]
}
