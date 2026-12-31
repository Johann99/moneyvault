# LLM Docking Guide (Model-Agnostic & Read-Only)

Connect **any LLM or AI client** (Antigravity, Claude Desktop, Cursor, Windsurf, ChatGPT, Ollama, or custom scripts) to your consolidated local DuckDB warehouse.

## Security & Privacy Model

The query layer ([warehouse/query.py](../warehouse/query.py), [warehouse/mcp_server.py](../warehouse/mcp_server.py), [warehouse/redact.py](../warehouse/redact.py), [scripts/query.py](../scripts/query.py)) is strictly isolated from bank credentials:

- Opens `warehouse.duckdb` with **`read_only=True`** and **`enable_external_access=False`** — no writes, no filesystem reads, no access to `.env`, PEM keys, or bank sessions.
- Allows single read-only SQL statements only (`SELECT`, `WITH`, `DESCRIBE`, `SHOW`, `EXPLAIN`) with a hard row cap (default 200, max 1000).
- **Optional PII redaction for cloud LLMs**:
  - Pass **`--redact`** (`standard` mode) to deterministically mask IBANs, account hashes, account numbers, email addresses, card PANs, and long numeric references while keeping merchants, categories, amounts, and dates intact.
  - Pass **`--redact-strict`** (`strict` mode) to additionally pseudonymize counterparty names (`PARTY_xxxxxx`) and strip free-text remittance descriptions (`[REDACTED]`).

---

## Option 1: Local Read-Only MCP Server (Recommended for AI Clients)

Zero extra packages required (pure Python 3.9+ `stdio` JSON-RPC 2.0). Opens the DuckDB file per request so background `scripts/sync.py` runs never hit a file lock.

```json
{
  "mcpServers": {
    "moneyvault": {
      "command": "/PATH/TO/REPO/.venv/bin/python",
      "args": [
        "-m",
        "warehouse.mcp_server",
        "--db",
        "/PATH/TO/HOME/.config/moneyvault/warehouse.duckdb",
        "--redact"
      ],
      "cwd": "/PATH/TO/REPO"
    }
  }
}
```
*(Omit `"--redact"` if you run a local model or want unredacted text, or use `"--redact-strict"` for maximum cloud privacy. Add `"--allow-annotations"` if you want your LLM to directly flag tax-relevant transactions or save merchant rules into local `annotations.json` / `rules.json` — raw bank data remains 100% immutable.)*

### Exposed MCP Tools, Resource & Prompts

| Kind | Name | Purpose |
|---|---|---|
| Tool | `warehouse_overview` | Connected providers, date coverage, link summary, and full DuckDB schema |
| Tool | `run_sql` | Run any single read-only SQL query (`SELECT` / `WITH`) with `max_rows` |
| Tool | `get_balances` | Latest balances from `analytics.latest_balances` (optional `provider` filter) |
| Tool | `get_monthly_cashflow` | Native per-currency monthly cashflow (optional `include_eur_approx=true` with explicit FX disclosure) |
| Tool | `get_depot_summary` | Depot positions, optional market valuation, derived cash summary, and annual tax summary |
| Tool | `get_recurring_payments` | Deterministically detected recurring charges/subscriptions with cadence & annual cost |
| Tool | `get_spending_by_category` | Monthly income/expenses grouped by rule-assigned or manual category |
| Tool | `get_total_net_worth` | Combined bank + depot + manual assets/liabilities (native per currency + optional `include_eur_approx=true`) |
| Tool (opt-in) | `annotate_transaction` | Requires `--allow-annotations`: flags a booked `tx_key` (`is_tax_relevant`, `category`, `merchant_alias`, `tags`, `note`) in local `annotations.json` and refreshes DuckDB views |
| Tool (opt-in) | `upsert_merchant_rule` | Requires `--allow-annotations`: saves a reusable rule into local `rules.json` and refreshes DuckDB views |
| Resource | `finance://schema` | Self-describing schema and query guidance JSON |
| Prompts | `monthly-review`, `subscription-audit`, `tax-prep-de`, `net-worth-check`, `refund-check`, `fx-fee-audit`, `resolve-merchants` | Curated MCP prompt templates enforcing the MoneyVault data contract |

---

## Option 2: Read-Only CLI (Terminal, Scripts & Local Models)

```sh
.venv/bin/python scripts/query.py overview
.venv/bin/python scripts/query.py --redact balances
.venv/bin/python scripts/query.py cashflow --from 2026-01 --to 2026-12 --eur-approx
.venv/bin/python scripts/query.py recurring --direction DBIT
.venv/bin/python scripts/query.py categories --from 2026-01
.venv/bin/python scripts/query.py net-worth --eur-approx
.venv/bin/python scripts/query.py unmapped-merchants --limit 30
.venv/bin/python scripts/query.py unmatched-receipts --doc-type refund
.venv/bin/python scripts/query.py depot
.venv/bin/python scripts/query.py sql "SELECT month, effective_income, effective_expense, effective_net FROM analytics.monthly_cashflow"
```

---

## Option 3: Mobile & Web LLMs or Open Accounting Tools

Use [scripts/export.py](../scripts/export.py) (or `moneyvault export`) to mirror clean `analytics.*` tabs into CSV or Google Sheets, or export directly to **Beancount**, **hledger**, or **Actual Budget / Firefly III CSV**:

```sh
# Beancount / hledger / Budget CSV (optional --redact)
.venv/bin/python scripts/export.py --format beancount --out-file ~/.config/moneyvault/exports/ledger.beancount
.venv/bin/python scripts/export.py --format hledger --out-file ~/.config/moneyvault/exports/ledger.journal
.venv/bin/python scripts/export.py --format budget-csv --out-file ~/.config/moneyvault/exports/budget.csv
```

---

## Data Contract for LLMs

1. **Real income & expenses (no double-counting)**:  
   Query `analytics.booked_transactions` with `WHERE NOT is_internal_transfer AND NOT is_excluded_funding_leg AND NOT is_depot_funding AND NOT is_credit_card_settlement`. Original rows in `normalized.transactions` are untouched.
2. **Date column**:  
   Always use **`effective_date`** (not `booking_date`), because some providers (e.g. PayPal) only supply `transaction_date`.
3. **Merchant clarity & email receipt context**:
   - Always prefer **`display_merchant`** over raw `counterparty_name` — it automatically uses your `merchant_alias` from `~/.config/moneyvault/rules.json` / `annotations.json` when present (e.g. mapping a cryptic franchisee legal name to `"REWE Kaufpark"`).
   - Check **`context_summary`**, **`context_doc_type`**, and **`context_order_id`** on `analytics.booked_transactions` for linked email receipts, order details, invoices, or refunds.
   - Query **`analytics.unmapped_merchants`** to find cryptic counterparties still missing a `merchant_alias` or `category`, and **`analytics.unmatched_receipts`** to spot expected refunds not yet booked.
4. **Amounts & FX honesty**:  
   `signed_amount` is `DECIMAL(18, 2)` (`< 0` expense, `> 0` income). Core views are strictly native per currency. When querying `*_eur_approx` views, always check and report `has_approximated_fx`, `approx_share_pct`, `unconverted_count`, and `fx_disclosure`.
5. **Depot data**:  
   Use `analytics.depot_positions`, `analytics.depot_valuation` (check `has_market_price`), and `analytics.depot_annual_tax_summary`.

---

## Prompt Recipe: Resolve Cryptic Merchants into `rules.json`

German/EU bank statements frequently list local franchisees or payment processors instead of brand names (e.g. `"Nordstadt Handel KG"` instead of `"REWE Kaufpark"`). Run the built-in MCP prompt **`resolve-merchants`** — or paste this prompt into any LLM connected via CLI/Sheets:

> Inspect `analytics.unmapped_merchants` (top 30 by frequency and spend). For each cryptic legal or franchisee counterparty name, suggest a human-readable `merchant_alias` and `category` based on `counterparty_name`, `sample_remittance`, and typical amounts. Flag any uncertain guesses so I can confirm them, and output a valid JSON array ready to paste into `~/.config/moneyvault/rules.json`.

Example entry in `~/.config/moneyvault/rules.json`:

```json
{
  "rules": [
    {
      "name": "rewe_local_franchisee",
      "match": { "counterparty_contains": ["nordstadt handel"] },
      "set": {
        "merchant_alias": "REWE Kaufpark",
        "category": "Groceries"
      }
    }
  ]
}
```

Apply once with `.venv/bin/python -m warehouse.cli rules` (or automatically on every `scripts/sync.py`), or apply any LLM-generated batch directly via:

```sh
.venv/bin/python -m warehouse.cli annotate batch proposed-flags.json
# Or flag a single transaction directly (e.g. Werbungskosten):
.venv/bin/python -m warehouse.cli annotate tx <TX_KEY> --category "Work Expenses" --tag werbungskosten --tax-relevant --note "Linked invoice PDF"
```

`display_merchant`, `is_tax_relevant`, `tags_json`, `analytics.merchant_summary`, `analytics.recurring_payments`, and `data_transactions` exports (including `context_gmail_link` & `context_gdrive_links`) immediately reflect your flags.
