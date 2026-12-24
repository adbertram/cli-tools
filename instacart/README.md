# Instacart CLI

## DESCRIPTION

The `instacart` CLI provides a command-line interface for Instacart API.

Use it when you need scriptable, JSON-first access from agents, automation, or terminal workflows.

## Authentication

This CLI uses browser session cookies for authentication (not API keys). This approach works for consumer accounts.

### Where the sign-in lives

The CLI does not sign in by itself yet: `instacart auth login` only prints instructions. It needs the cookies of a signed-in browser saved in `~/.local/share/cli-tools/instacart/authentication_profiles/default/session.json`. `instacart auth login --force` and `instacart auth logout` delete that file, so keep a copy before running either.

`instacart auth status` reports `cookie_days_left`, the whole days until the sign-in cookie expires.

The CLI reads two things from session.json:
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

# Find something at a store, and see that store's cart
instacart products search --retailer 12 "whole milk"
instacart cart list --retailer 12

# Price an order without placing it
instacart orders create --retailer 12 --items items.json --max-total 15000 --dry-run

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

- `subtotal_cents`, `fees_cents`, `tax_cents` and `tip_cents` come from the order's receipt page. All four are `null` when there is no receipt or its rows do not add up to the order's total. Any charge or credit that is not the subtotal, tax or tip counts as a fee.
- `brand`, `size` and `image_url` come from the store's catalog as it is today, so each is `null` for a product the store no longer lists. `image_url` is the primary HTTPS product photo.
- Items sold by weight have the price per pound in `unit_price_cents` and the number put in the cart in `quantity`. `total_cents` is what was charged.
- A `replaced` item is the product that arrived. A `refunded` item has `total_cents` 0. An item's `status` is `null` when Instacart gives the line any state other than found, replaced or to refund.
- `item_id` has the form `items_<location>-<product_id>`, the same one `products search`, `cart` and `orders create` use. The location is the one the order came from. A retailer can deliver from more than one, so commands that take an item id use the product number in it and look that up at the shop that delivers now.
- `item_count` is `null` for some 2018 and 2019 orders, where Instacart returns no items.
- Two stores ordered in one checkout are two orders, but Instacart looks their detail up by an id they share. When it answers with the other store's order, `orders get` reports `not_found` instead of printing the wrong one.

Requests are at least 1.5 seconds apart, so `--all` takes about 3 seconds per 20 orders. `orders get` sends four requests.

### Products

```bash
instacart products search --retailer 12 "whole milk"
instacart products search --retailer 12 limes --limit 5 --table
instacart products images --retailer 12 17770879 24050862
```

`--retailer` is the `retailer_id` that `orders list` prints (12 is ALDI, 216 is Schnucks). Every command that takes it works on the shop that delivers to the address the account last used on Instacart; a store that does not deliver there is `not_found`.

Results are in Instacart's best-match order, without its ads and suggestions; there is no other order to choose. Each has `item_id`, `product_id`, `name`, `brand`, `size`, `image_url`, `price_cents` and `in_stock`. One search returns what Instacart sends for the first page, about 100 products at most.

`products images` reads the current catalog by stable product ID, so it works for prior purchases as well as search results. It returns one `{product_id, image_url}` object for each ID supplied. A product no longer sold at the store, or one without a photo, has `image_url: null`; it never substitutes another product.

### Cart

```bash
# One store's cart, with item ids and prices
instacart cart list --retailer 12

# Change it. Each prints the cart afterwards
instacart cart add --retailer 12 --item ITEM_ID --quantity 2
instacart cart remove --retailer 12 --item ITEM_ID
instacart cart clear --retailer 12

# Every store's cart, without prices
instacart cart list
instacart cart list --store ALDI --table
instacart cart summary
```

`cart list --retailer`, `add`, `remove` and `clear` print `{"retailer_id", "items"}`. Each item has `item_id`, `product_id`, `name`, `quantity` and `unit_price_cents`. `name` and `unit_price_cents` are `null` for a product the store no longer lists.

The cart is the one the household sees on the website and in the app. `cart add` adds to the quantity already there. `cart remove` takes the item out whatever its quantity. `cart clear` empties the cart without asking.

### Ordering

```bash
# Price an order and put the cart back
instacart orders create --retailer 12 --items items.json --max-total 15000 --dry-run

# Place it. THIS SPENDS MONEY
instacart orders create --retailer 12 --items items.json --max-total 15000 --slot SLOT_ID --required ITEM_ID,ITEM_ID
```

`items.json` is `[{"item_id": "...", "quantity": 1.0, "name": "..."}]`. The order is those items plus whatever is already in that store's cart.

**Placing an order is unproven.** The dry run is tested against Instacart. The final order request, and changing the slot or tip, are written from the website's code and have never been sent. Known risks:

- The website sends a reCAPTCHA token with the order. The CLI has none, so Instacart may refuse.
- The website may answer the order with one more step before it counts, such as a short wait to confirm. The CLI sends one request only, so it reports that as `unknown`.

What a run does:

1. Reads the cart and adds the items. An item already there is raised to the quantity asked for, never lowered. Items out of stock are left out.
2. Opens checkout and reads the delivery slots, the charges and the tip. Without `--slot`, a dry run uses the earliest slot. Without `--tip-cents`, the tip is the one Instacart preselects.
3. Stops if a rule below applies. Dry runs follow the same rules.
4. Sends the order once, unless it is a dry run. It never repeats the request.
5. Puts the cart back after a dry run or a stop.

| `outcome` | Meaning | Exit |
|---|---|---|
| `quote` | Dry run finished. Nothing was ordered | 0 |
| `placed` | Instacart confirmed the order; `order_id` is set | 0 |
| `rejected` | Nothing was ordered; `reason` and `reason_detail` say why | 3 |
| `unknown` | The order was sent and the answer was unclear. Look at `orders list` before trying again | 4 |

| `reason` | Meaning |
|---|---|
| `over_max_total` | The total, with fees, tax, tip and everything already in the cart, is more than `--max-total` |
| `required_item_unavailable` | A `--required` item is out of stock, short or replaced |
| `item_not_found` | The store has no item with that id |
| `no_items_available` | None of the requested items can be ordered, even when the cart already holds other items. If one of them is `--required`, the reason is `required_item_unavailable` |
| `slot_unavailable` | The slot is no longer offered, or there are none |
| `checkout_blocked` | Checkout needs a person, for example for the card's security code, or Instacart refused the order |

- `items` has one entry per requested item. `quantity_available` is what the cart holds for it after adding, `quantity_before` what it held before the run, and `total_cents` the price of that whole cart line. An item that is out of stock has `quantity_available` 0.
- `already_in_cart` holds only the cart lines that are not in `items`, so adding up both lists counts no line twice.
- `submitted_at` is when the order request was sent. It is set whatever came of it, also when Instacart refused the order, and `null` when nothing was sent.
- `total_cents` is the total on the checkout page. Instacart holds a larger amount on the card until the order is final, and can add a bag fee after delivery.
- `subtotal_cents`, `fees_cents`, `tax_cents` and `tip_cents` are `null`, and `fees` is empty, when the checkout page's lines do not add up to its total or it shows another tip than the one checkout accepted. A dry run still gives the quote; a real run stops with `checkout_blocked`.
- `fee_cents` on a slot is the full price shown for that slot. For the fastest one it covers both the delivery fee and the priority fee.
- Ctrl+C (SIGINT) before the order is sent puts the cart back, prints an `internal` error and exits 130. While it is being sent, the cart is left alone and the outcome is `unknown` with `submitted_at` set. Once Instacart has answered, or the answer is lost, SIGINT is ignored so the result is always printed.
- If something fails after items were added, the CLI puts the cart back and reports the error. If the cart cannot be put back, whatever the reason, the error is `cart_not_restored`. After `bot_blocked` it sends nothing more, so that is `cart_not_restored` too.
- Instacart may put a substitute in without saying so, for example when the request that adds the items gets no answer and the CLI sends it again. The run then stops before anything is ordered. Whatever else is new in the cart is listed in `left_in_cart` and left there, because it could also be something you added at that moment.
- Putting the cart back has 45 seconds in all, retries included.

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
| `--retailer` | | Retailer id, as `orders list` prints it |
| `--force` | `-F` | Force operation (e.g., clear session) |
| `--version` | `-v` | Show version and exit |

## Errors

A failed or interrupted `cart`, `orders`, `products` or `user` command, or a mistyped command line, prints one value on standard output and exits non-zero:

```json
{"error": {"code": "session_expired", "message": "Session has expired. Run 'instacart auth login' to refresh."}}
```

| Code | Meaning |
|------|---------|
| `session_expired` | Not signed in, or Instacart no longer accepts the session |
| `bot_blocked` | Instacart refused or challenged the request. The CLI stops at once and does not retry |
| `network` | No answer, or server errors, after retrying |
| `cart_not_restored` | `orders create` changed the cart and could not put it back. See below |
| `bad_arguments` | The command line is wrong |
| `not_found` | No such order, store or item |
| `api_error` | Instacart reported any other problem |
| `internal` | The CLI itself failed, or was interrupted |

`cart_not_restored` exits 1, also after Ctrl+C. It adds `left_in_cart`, what may still be in the cart on top of what was there, as far as the CLI knows:

```json
{"error": {"code": "cart_not_restored", "message": "... The cart may still hold this run's changes to: Limes", "left_in_cart": [{"item_id": "items_8801-17498856", "quantity": 2.0}]}}
```

`item_id` is the one in the items file, or Instacart's own for a substitute it put in. `quantity` is in the cart's unit (a count, or pounds for an item sold by weight). The list is empty when the run added nothing on top.

## Exit Codes

| Code | Meaning |
|------|---------|
| 0 | Success |
| 1 | General error |
| 2 | Authentication/credential error, or a mistyped command line |
| 3 | `orders create` stopped and ordered nothing |
| 4 | `orders create` sent the order and got no clear answer |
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

- **Placing orders** is unproven; see Ordering above.
- **Delivery only**: pickup shops are not used.
- **Signing in** is manual: when the session expires, save new cookies in session.json.

## Requirements

- Python 3.11+
- Dependencies (installed automatically):
  - typer
  - requests

## License

MIT

## Additional Commands

### Cache

```bash
instacart cache --help
```
