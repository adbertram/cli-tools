# Instacart CLI

## DESCRIPTION

The `instacart` CLI provides a command-line interface for Instacart API.

Use it when you need scriptable, JSON-first access from agents, automation, or terminal workflows.

## Authentication

This CLI uses browser session cookies for authentication (not API keys). This approach works for consumer accounts.

### How to Authenticate

1. Use Playwright MCP to open https://www.instacart.com
2. Log in to your account
3. Capture cookies using `browser_run_code` to get cookies from the page context
4. Save the session to `~/.local/share/cli-tools/instacart/authentication_profiles/default/session.json`

The session.json file holds the cookies only:
```json
{
  "cookies": [...],
  "graphql_endpoint": "https://www.instacart.com/graphql"
}
```

The request definitions the CLI sends (`instacart_cli/queries.json`) ship with the code, so signing in again never touches them. A `persisted_queries` block in an older session.json is ignored.

## Installation

```bash
cd <cli-tools-root>/instacart
pip install -e .
```

After installation, the `instacart` command will be available in your terminal.

## Quick Start

```bash
# Check authentication status
instacart auth status

# List orders
instacart orders list

# View your carts
instacart cart summary

# Get user info
instacart user me
```

## Commands

### Authentication

```bash
# Show authentication instructions
instacart auth login

# Force re-authentication (clears existing session)
instacart auth login --force

# Check authentication status
instacart auth status
instacart auth status --table

# Clear stored session
instacart auth logout
```

### Orders

```bash
# Newest orders, one page (Instacart returns at most 20)
instacart orders list
instacart orders list --table
instacart orders list --limit 10

# Whole history, or everything placed on or after a date
instacart orders list --all
instacart orders list --since 2026-01-01

# Filter and select fields (applied to the orders that were read)
instacart orders list --all --status delivered
instacart orders list --all --filter "retailer_name:eq:ALDI"
instacart orders list --properties "id,status,total_cents"

# One order with its items and what was charged
instacart orders get ORDER_ID
instacart orders get ORDER_ID --table

# Track order delivery
instacart orders track ORDER_ID
instacart orders track ORDER_ID --table
```

`orders list` prints `id`, `retailer_id`, `retailer_name`, `status` (`delivered`, `in_progress` or `cancelled`), `created_at`, `delivered_at`, `total_cents` and `item_count` for each order. `orders get` drops `item_count` and adds `subtotal_cents`, `fees_cents`, `tax_cents`, `tip_cents` and `items`. Money is whole cents and times carry the offset the order was placed in.

What to know about the values:

- `subtotal_cents`, `fees_cents`, `tax_cents` and `tip_cents` come from the order's receipt page. All four are `null` when there is no receipt or its rows do not add up to its total. Any charge or credit that is not the subtotal, tax or tip counts as a fee.
- `brand` and `size` come from the store's catalog as it is today, so both are `null` for a product the store no longer lists.
- Items sold by weight have the price per pound in `unit_price_cents` and the number put in the cart in `quantity`. `total_cents` is what was charged.
- A `replaced` item is the product that arrived. A `refunded` item has `total_cents` 0.
- `item_id` is Instacart's `item_...` id for the product at that store. Carts and the catalog use `items_<location>-<product_id>` ids and carry this one as `legacyV3Id`.
- `item_count` is `null` for some 2018 and 2019 orders, where Instacart returns no items.
- Two stores ordered in one checkout are two orders, but Instacart looks their detail up by an id they share. When it answers with the other store's order, `orders get` reports `not_found` instead of printing the wrong one.

Requests are at least 1.5 seconds apart, so `--all` takes about 3 seconds per 20 orders. `orders get` sends four requests.

### Cart

```bash
instacart cart list
instacart cart list --store ALDI --table
instacart cart summary
instacart cart summary --table
```

### User Account

```bash
# Get current user info
instacart user me
instacart user me --table

# List delivery addresses
instacart user addresses
instacart user addresses --table
```

## Output Formats

All commands support two output formats:

- **JSON** (default): Machine-readable output for scripting and piping
- **Table** (`--table` or `-t`): Human-readable formatted table

### JSON Output Example

```bash
instacart orders list --limit 2
```

### Table Output Example

```bash
instacart orders list --limit 5 --table
```

## Filtering

The `--filter` option supports the following operators:

| Operator | Description | Example |
|----------|-------------|---------|
| `eq` | Equal | `--filter "status:eq:delivered"` |
| `ne` | Not equal | `--filter "status:ne:cancelled"` |
| `gt` | Greater than | `--filter "total_cents:gt:10000"` |
| `gte` | Greater than or equal | `--filter "created_at:gte:2024-01-01"` |
| `lt` | Less than | `--filter "total_cents:lt:5000"` |
| `lte` | Less than or equal | `--filter "item_count:lte:5"` |
| `like` | SQL LIKE, `%` wildcard, case-insensitive | `--filter "retailer_name:like:%ALDI%"` |
| `contains` | Substring, case-insensitive | `--filter "retailer_name:contains:ALDI"` |
| `in` | In list | `--filter "status:in:in_progress\|delivered"` |

**`like` is SQL LIKE, not a substring search.** The pattern is anchored, and `%` is the only
wildcard. `retailer_name:like:ALDI` matches only a store named exactly `ALDI`; it does not match
`ALDI Express`. `*` is not a wildcard. For substring matching use `contains:ALDI` or
`like:%ALDI%`. A bare `like:<value>` that returns `[]` is an exact-match miss, not proof the
record is absent.

**`in` separates values with `|`, not a comma.** A comma is the filter separator, so
`status:in:in_progress,delivered` fails with
`Invalid format 'delivered'. Expected field:value or field:op:value`.

Multiple filters can be combined:
```bash
instacart orders list --filter "status:eq:delivered" --filter "created_at:gte:2024-01-01"
```

## Options Reference

| Option | Short | Description |
|--------|-------|-------------|
| `--table` | `-t` | Display output as formatted table |
| `--limit` | `-l` | Maximum number of results |
| `--all` | | Read the whole order history |
| `--since` | | Read every order placed on or after a date (YYYY-MM-DD) |
| `--filter` | `-f` | Filter results (field:op:value) |
| `--properties` | `-p` | Comma-separated fields to include |
| `--force` | `-F` | Force operation (e.g., clear session) |
| `--version` | `-v` | Show version and exit |

## Errors

A failed `cart`, `orders` or `user` command, or a mistyped command line, prints one value on standard output and exits non-zero:

```json
{"error": {"code": "session_expired", "message": "Session has expired. Run 'instacart auth login' to refresh."}}
```

| Code | Meaning |
|------|---------|
| `session_expired` | Not signed in, or Instacart no longer accepts the session |
| `bot_blocked` | Instacart refused or challenged the request. The CLI stops at once and does not retry |
| `network` | No answer, or server errors, after retrying |
| `bad_arguments` | The command line is wrong |
| `not_found` | No such order |
| `not_supported` | The command does not work yet |
| `api_error` | Instacart reported any other problem |

## Exit Codes

| Code | Meaning |
|------|---------|
| 0 | Success |
| 1 | General error |
| 2 | Authentication/credential error, or a mistyped command line |
| 130 | User interrupted (Ctrl+C) |

## Examples

### List Orders and Filter with jq

```bash
# Get all order IDs
instacart orders list | jq '.[].id'

# Get delivered orders from a specific store
instacart orders list | jq '.[] | select(.retailer_name == "ALDI") | {id, status}'
```

### Export Orders to JSON File

```bash
instacart orders list --all > orders.json
```

### View Cart Items

```bash
# Get all items in your carts
instacart cart list | jq '.[].name'
```

## Technical Details

### GraphQL API

This CLI uses Instacart's internal GraphQL API with persisted queries. The persisted queries are identified by sha256 hashes rather than full query strings, and are kept in `instacart_cli/queries.json`.

### Session Storage

Session data is stored in `~/.local/share/cli-tools/instacart/authentication_profiles/<profile>/session.json` and includes:
- Browser cookies for authentication
- GraphQL endpoint URL

### Limitations

- **Order creation**: Creating orders requires cart operations and checkout flow which are not yet supported. Use the Instacart website or app to create orders.
- **Session expiration**: Browser sessions may expire. Re-authenticate by capturing new cookies when API calls fail.

## Requirements

- Python 3.11+
- Dependencies (installed automatically):
  - typer
  - python-dotenv
  - requests

## License

MIT

## Additional Commands

### Cache

```bash
instacart cache --help
```
