"""Product commands for Instacart CLI."""
from typing import Optional

import typer

from ..client import get_client
from ..errors import json_errors
from ..storefront import Storefront
from cli_tools_shared.filters import apply_properties_filter
from cli_tools_shared.output import command, print_json, print_table

app = typer.Typer(help="Find products at a store", no_args_is_help=True)

SEARCH_FIELDS = ["item_id", "product_id", "name", "brand", "size", "image_url", "price_cents", "in_stock"]


@app.command("search")
@command
@json_errors
def products_search(
    text: str = typer.Argument(..., help="What to look for"),
    retailer: str = typer.Option(..., "--retailer", help="Retailer id, as listed by 'orders list'"),
    limit: int = typer.Option(20, "--limit", "-l", min=1, help="Maximum number of products to return"),
    table: bool = typer.Option(False, "--table", "-t", help="Display as table"),
    properties: Optional[str] = typer.Option(None, "--properties", "-p", help="Comma-separated fields to include"),
):
    """
    Search one store's products, best match first.

    Examples:
        instacart products search --retailer 12 "whole milk"
        instacart products search --retailer 12 limes --limit 5 --table
    """
    products = apply_properties_filter(Storefront(get_client(), retailer).search(text, limit), properties)
    if table:
        columns = [name.strip() for name in properties.split(",")] if properties else SEARCH_FIELDS
        print_table(products, columns, columns)
    else:
        print_json(products)


@app.command("images")
@command
@json_errors
def products_images(
    product_ids: list[str] = typer.Argument(..., help="Stable product ids from orders or products search"),
    retailer: str = typer.Option(..., "--retailer", help="Retailer id, as listed by 'orders list'"),
):
    """Get primary product image URLs by stable product id.

    Missing or unavailable products return a null image URL and are never substituted.

    Example:
        instacart products images --retailer 12 17770879 24050862
    """
    print_json(Storefront(get_client(), retailer).images(product_ids))


COMMAND_CREDENTIALS = {
    "images": [
        "custom"
    ],
    "search": [
        "custom"
    ]
}
