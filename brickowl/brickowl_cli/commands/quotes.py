"""Quotes commands for Brickowl CLI (official quote API, no browser)."""
COMMAND_CREDENTIALS = {
    "list": ["api_key"],
    "get": ["api_key"],
    "submit": ["api_key"],
}

import typer
from typing import Optional, List

from cli_tools_shared.output import print_error, print_json, print_table, print_success
from cli_tools_shared.filters import apply_filters, apply_properties_filter, apply_limit

app = typer.Typer(help="Manage Brick Owl quotes", no_args_is_help=True)


@app.command("list")
def quotes_list(
    table: bool = typer.Option(False, "--table", "-t", help="Display as table"),
    limit: Optional[int] = typer.Option(None, "--limit", "-l", help="Maximum number of quotes to return"),
    all_quotes: bool = typer.Option(False, "--all", help="Include already-quoted quotes (default: outstanding only)"),
    filter: Optional[List[str]] = typer.Option(None, "--filter", "-f", help="Filter: field:op:value"),
    properties: Optional[str] = typer.Option(None, "--properties", "-p", help="Comma-separated fields to include"),
):
    """List outstanding quote requests via the official API."""
    from ..client import get_client
    try:
        data = get_client().list_quotes(outstanding_only=not all_quotes)
        data = apply_limit(apply_properties_filter(apply_filters(data, filter), properties), limit)
        if table:
            print_table(data, ["quote_id", "date", "status", "total"], ["ID", "Date", "Status", "Total"])
        else:
            print_json(data)
    except Exception as e:
        print_error(f"Failed to list quotes: {e}")
        raise typer.Exit(1)


@app.command("get")
def quotes_get(
    quote_id: str = typer.Argument(..., help="The quote ID"),
    table: bool = typer.Option(False, "--table", "-t", help="Display as table"),
):
    """Get details for a specific quote via the official API."""
    from ..client import get_client
    try:
        data = get_client().get_quote(quote_id)
        if table:
            print_table([{"field": k, "value": v} for k, v in data.items()], ["field", "value"], ["Field", "Value"])
        else:
            print_json(data)
    except Exception as e:
        print_error(f"Failed to get quote: {e}")
        raise typer.Exit(1)


@app.command("submit")
def quotes_submit(
    quote_id: str = typer.Argument(..., help="The quote ID to submit shipping amount for"),
    amount: float = typer.Argument(..., help="Shipping amount to quote"),
    note: Optional[str] = typer.Option(None, "--note", "-n", help="Note for the buyer"),
):
    """Submit a shipping quote via the official API (already-submitted quotes are refused by Brick Owl)."""
    from ..client import get_client
    try:
        result = get_client().submit_quote(quote_id, amount, note=note)
        print_json(result)
        print_success(f"Quote {quote_id} submitted successfully.")
    except Exception as e:
        print_error(f"Failed to submit quote: {e}")
        raise typer.Exit(1)
