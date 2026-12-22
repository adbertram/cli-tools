---
name: instacart-cli
description: >-
  Use this skill for service operations only. DO NOT use this skill for CLI implementation lifecycle work such as creating, testing, updating, troubleshooting, validating, removing, or documenting the CLI tool itself; delegate those tasks to cli-tool-expert.
  Execute instacart operations using the `instacart` CLI tool.
  CLI interface for Instacart API -- grocery delivery orders, cart, and account management.
  Triggers: instacart, instacart cli, grocery delivery, instacart orders, instacart cart, shopping cart, grocery orders, track delivery, instacart account
---

<objective>
Execute instacart operations using the `instacart` CLI. All instacart interactions should use this CLI.
</objective>

<quick_start>
The `instacart` CLI follows this pattern:
```bash
instacart <command-group> <action> [arguments] [options]
```

| Task | Command |
|------|---------|
| Check auth status | `instacart auth status` |
| List cart items | `instacart cart list --table` |
| Cart summary by store | `instacart cart summary --table` |
| Find a product at a store | `instacart products search --retailer 12 "whole milk"` |
| One store's cart with prices | `instacart cart list --retailer 12` |
| Add to or remove from a cart | `instacart cart add --retailer 12 --item ITEM_ID --quantity 1`, `instacart cart remove --retailer 12 --item ITEM_ID` |
| Price an order, order nothing | `instacart orders create --retailer 12 --items items.json --max-total 15000 --dry-run` |
| List newest orders | `instacart orders list --table` |
| Whole order history | `instacart orders list --all` |
| Orders since a date | `instacart orders list --since 2026-01-01` |
| Order items and charges | `instacart orders get ORDER_ID` |
| Track delivery | `instacart orders track ORDER_ID` |
| View account info | `instacart user me` |
| List addresses | `instacart user addresses --table` |
</quick_start>

<essential_principles>
<principle name="Usage Reference">
**MANDATORY: Consult the adjacent `usage.json` at `<cli-tools-root>/_repo/skills/<tool>-cli/usage.json` before executing ANY `instacart` command.**
This file contains complete command syntax, all arguments, all options, and usage instructions for every command. Never guess at command syntax.
</principle>

<principle name="Command Groups">
- **auth** -- Manage browser session authentication (login, logout, status)
- **cart** -- View carts; add, remove and clear items in one store's cart
- **orders** -- List, get, and track grocery delivery orders; price or place one (`create`)
- **products** -- Search one store's products
- **user** -- View account info and delivery addresses
</principle>

<principle name="Spending Money">
`instacart orders create` without `--dry-run` places a real order and charges the saved card. Run it only when the user has approved that exact order. Exit code 4 means the order was sent and the answer was unclear: check `instacart orders list` and never run it again before that.
</principle>

<principle name="Shared Cart">
Carts are the household's real carts. `cart clear` empties one without asking.
</principle>
</essential_principles>

<reference_index>
**`usage.json`** -- Complete command tree with arguments, options, defaults, and usage instructions for every command.
</reference_index>

<success_criteria>
- Command executes without error
- Output is displayed in requested format
- Correct command and flags used (verified against usage.json)
</success_criteria>
