"""Quotes commands for Brickowl CLI (official quote API, no browser)."""
COMMAND_CREDENTIALS = {
    "list": ["api_key"],
    "get": ["api_key"],
    "submit": ["api_key"],
}

import typer
from typing import Optional, List

from cli_tools_shared.output import command, print_json, print_table, print_success
from cli_tools_shared.filters import apply_filters, apply_limit
from ..parsers import format_local_time

app = typer.Typer(help="Manage Brick Owl quotes", no_args_is_help=True)


def _extract_field(item: dict, field: str):
    """Extract a nested field using dot notation."""
    value = item
    for part in field.split("."):
        if isinstance(value, dict):
            value = value.get(part)
        else:
            return None
    return value


def _apply_properties(data, properties_str: Optional[str]):
    """Apply comma-separated field selection (supporting dot notation)."""
    if not properties_str:
        return data
    fields = [f.strip() for f in properties_str.split(",") if f.strip()]
    if not fields:
        return data
    return [{f: _extract_field(row, f) for f in fields} for row in data]


@app.command("list")
@command
def quotes_list(
    table: bool = typer.Option(False, "--table", "-t", help="Display as table"),
    limit: Optional[int] = typer.Option(None, "--limit", "-l", help="Maximum number of quotes to return"),
    all_quotes: bool = typer.Option(False, "--all", help="Include already-quoted quotes (default: outstanding only)"),
    filter: Optional[List[str]] = typer.Option(None, "--filter", "-f", help="Filter: field:op:value (e.g., status:eq:Outstanding, buyer.country:contains:US)"),
    properties: Optional[str] = typer.Option(None, "--properties", "-p", help="Comma-separated fields to include"),
):
    """List outstanding quote requests via the official API."""
    from ..client import get_client
    data = get_client().list_quotes(outstanding_only=not all_quotes)
    if filter:
        data = apply_filters(data, filter)
    if limit:
        data = apply_limit(data, limit)
    if properties:
        data = _apply_properties(data, properties)
    if table:
        rows = []
        for item in data:
            row = dict(item)
            if "date" in row and row["date"] is not None:
                row["date"] = format_local_time(row["date"])
            rows.append(row)
        if properties:
            fields = [f.strip() for f in properties.split(",") if f.strip()]
            print_table(rows, fields, fields)
        else:
            print_table(rows, ["quote_id", "date", "status", "total"], ["ID", "Date", "Status", "Total"])
    else:
        print_json(data)


@app.command("get")
@command
def quotes_get(
    quote_id: str = typer.Argument(..., help="The quote ID"),
    table: bool = typer.Option(False, "--table", "-t", help="Display as table"),
):
    """Get details for a specific quote via the official API."""
    from ..client import get_client
    data = get_client().get_quote(quote_id)
    if table:
        rows = []
        for k, v in data.items():
            if k == "api_raw":
                continue
            val = format_local_time(v) if k == "date" and v is not None else v
            rows.append({"field": k, "value": val})
        print_table(rows, ["field", "value"], ["Field", "Value"])
    else:
        print_json(data)


@app.command("submit")
@command
def quotes_submit(
    quote_id: str = typer.Argument(..., help="The quote ID to submit shipping amount for"),
    amount: float = typer.Argument(..., help="Shipping amount to quote"),
    note: Optional[str] = typer.Option(None, "--note", "-n", help="Note for the buyer"),
):
    """Submit a shipping quote via the official API (already-submitted quotes are refused by Brick Owl)."""
    from ..client import get_client
    result = get_client().submit_quote(quote_id, amount, note=note)
    print_success(f"Quote {quote_id} submitted successfully.")
    print_json(result)
