# LLM Docking Guide (Model-Agnostic & Read-Only)

Connect **any LLM or AI client** (Antigravity, Claude Desktop, Cursor, Windsurf, ChatGPT, Ollama, or custom scripts) to your consolidated local DuckDB warehouse.

## Security Model

The query layer ([warehouse/query.py](../warehouse/query.py), [warehouse/mcp_server.py](../warehouse/mcp_server.py), [scripts/query.py](../scripts/query.py)) is strictly isolated from bank credentials:

- Opens `warehouse.duckdb` with **`read_only=True`** and **`enable_external_access=False`** — no writes, no filesystem reads, no access to `.env`, PEM keys, or bank sessions.
- Allows single read-only SQL statements only (`SELECT`, `WITH`, `DESCRIBE`, `SHOW`, `EXPLAIN`) with a hard row cap (default 200, max 1000).
- **Privacy note**: Any cloud LLM you connect will see the results of queries you run. For maximum privacy, stick to aggregated views (`analytics.monthly_cashflow`, `analytics.depot_annual_tax_summary`) or run a local model.

---

## Option 1: Local Read-Only MCP Server (Recommended for AI Clients)

Zero extra packages required (pure Python 3.9+ `stdio` JSON-RPC 2.0). Opens the DuckDB file per request so background `scripts/sync.py` runs never hit a file lock.

Run `scripts/ui.py` (Step 6a) or `scripts/setup.py` to copy this snippet with your exact paths already filled in:

```json
{
  "mcpServers": {
    "personal-finance": {
      "command": "/PATH/TO/REPO/.venv/bin/python",
      "args": [
        "-m",
        "warehouse.mcp_server",
        "--db",
        "/PATH/TO/HOME/.config/personal-finance/warehouse.duckdb"
      ],
      "cwd": "/PATH/TO/REPO"
    }
  }
}
```

### Exposed MCP Tools & Resource

| Name | Purpose |
|---|---|
| `warehouse_overview` | Connected providers, date coverage, link summary, and full DuckDB schema |
| `run_sql` | Run any single read-only SQL query (`SELECT` / `WITH`) with `max_rows` |
| `get_balances` | Latest balances from `analytics.latest_balances` (optional `provider` filter) |
| `get_monthly_cashflow` | Cleaned monthly income, expenses, and net cashflow from `analytics.monthly_cashflow` |
| `get_depot_summary` | Depot positions, derived cash summary, and annual tax summary |
| `finance://schema` | MCP resource containing the full schema and query guidance JSON |

---

## Option 2: Read-Only CLI (Terminal, Scripts & Local Models)

```sh
.venv/bin/python scripts/query.py overview
.venv/bin/python scripts/query.py balances
.venv/bin/python scripts/query.py cashflow --from 2026-01 --to 2026-12
.venv/bin/python scripts/query.py depot
.venv/bin/python scripts/query.py sql "SELECT month, effective_income, effective_expense, effective_net FROM analytics.monthly_cashflow"
```

---

## Option 3: Mobile & Web LLMs via Optional Google Sheets

Want to query your finances from your phone using Gemini, ChatGPT, or Claude's Google Drive integration? Use the opt-in exporter in [scripts/export.py](../scripts/export.py) to mirror clean `analytics.*` tabs into a private Google Sheet (defaults to aggregated summaries; optional `--full` adds cleaned transactions). See [AUTOMATION.md](AUTOMATION.md).

---

## Data Contract for LLMs

1. **Real income & expenses (no double-counting)**:  
   Query `analytics.booked_transactions` with `WHERE NOT is_internal_transfer AND NOT is_excluded_funding_leg`. Original rows in `normalized.transactions` are untouched; internal transfers and PayPal funding legs are flagged via `normalized.transaction_links`.
2. **Date column**:  
   Always use **`effective_date`** (not `booking_date`), because some providers (e.g. PayPal) only supply `transaction_date`.
3. **Amounts**:  
   `signed_amount` is `DECIMAL(18, 2)` (`< 0` expense, `> 0` income).
4. **Depot data**:  
   Use `analytics.depot_positions` for open (`is_open = TRUE`) and closed holdings, and `analytics.depot_annual_tax_summary` for yearly interest, dividends, fees, and withheld tax.

---

## Example Prompts

- **Monthly recap**: *"Call `warehouse_overview` and `get_monthly_cashflow`. Summarize my cleaned monthly income, expenses, and savings rate, and highlight unusual spikes."*
- **Subscription & contract audit**: *"Use `run_sql` on `analytics.booked_transactions` (excluding internal transfers and funding legs) to detect recurring charges and estimate my annual fixed costs."*
- **Tax prep**: *"Check `get_depot_summary` (`annual_tax_summary`) for last year and search `analytics.booked_transactions` for potential tax-deductible expenses or donations."*
- **Refund check**: *"List my online shopping purchases from the last 60 days and check whether any matching refunds have arrived."*
