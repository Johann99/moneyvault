# MoneyVault 🫰🇪🇺

**Private, local-first EU banking & depot aggregator for any LLM — free, secure, and 100% under your control.**

> [!NOTE]
> **Early Beta:** MoneyVault is an early-stage open-source project and has only been tested with a handful of providers so far (C24, N26, PayPal, Trade Republic). Other EU banks may behave slightly differently (e.g. OAuth domains, date fields, or transaction IDs). Everything is strictly read-only, but please double-check important numbers and feel free to open an issue if your bank behaves unexpectedly.

Pull all your European bank accounts, **PayPal**, brokerage depots (including **Trade Republic**), and optional **read-only Gmail invoices & PDF receipts** into **one local financial context layer you control**, then plug in **any LLM you already use** (Claude, ChatGPT, Gemini, Antigravity, Cursor, or a local model via Ollama) to flag tax-deductible expenses (*Werbungskosten*), optimize electricity/gas/internet contracts, catch subscription traps, spot missing refunds, or track your net worth. See [docs/VISION.md](docs/VISION.md) for the product north star.

---

## Why MoneyVault?

| | Commercial finance apps | **MoneyVault** |
|---|---|---|
| **Cost** | Monthly subscription / upsells | **Free** (uses Enable Banking personal AIS) |
| **Data ownership** | Stored on third-party servers | **100% local** on your own machine (`chmod 600`) |
| **Privacy & tracking** | Ad / partner offers & profiling | **Zero telemetry, zero cloud required** |
| **AI & analytics** | Locked into one rigid app UI | **Bring your own LLM** (MCP, CLI, or opt-in Google Sheets) |
| **Security** | Black-box cloud backend | **Open-source & read-only** (balances & history only) |

### Built for trust and simplicity
- **You keep full control of your data**: Raw responses, private keys, sessions, and your DuckDB database live strictly outside Git in `~/.config/moneyvault/` (`0700` / `0600`). Nothing leaves your machine unless you explicitly opt in.
- **Strictly read-only**: Uses regulated EU Open Banking (AIS) for balances and transaction history only. Your LLM connects through a locked-down `read_only=True` sandbox (`enable_external_access=False`) with zero access to keys or bank sessions.
- **2,500+ EU banks, PayPal, Depots & local files**: Connects directly to European banks **and PayPal** via [Enable Banking](https://enablebanking.com/) alongside **Trade Republic**, **ISO 20022 CAMT.053 XML**, configurable **CSV** (credit cards & history), **manual assets/liabilities**, and optional local **market prices**.
- **Clean numbers & honest FX**: Automatic deduplication, historization, genuine bank exchange-rate capture, and non-destructive matching for internal transfers, PayPal debits, brokerage funding, and credit card settlements — with explicit approximation disclosure if opt-in reference FX rates are ever used.
- **Rich spending context (Merchant Aliases + Gmail PDF Invoices + Optional Google Drive Archive)**: Map cryptic legal/franchisee names to readable `display_merchant` aliases via `rules.json` + `analytics.unmapped_merchants`, link read-only Gmail/email orders, contracts, PDF invoices, and refunds onto booked transactions & recurring utilities (`context_summary`, `context_gmail_link`, optional `<YYYY>/` Google Drive `context_gdrive_links`), and cleanly flag tax-relevant items (`is_tax_relevant`, `tags`) back into the warehouse & exported sheets without ever touching raw bank data.
- **Privacy-first LLM docking**: Built-in `stdio` MCP server with curated prompts, deterministic analytics views (`recurring_payments`, `spending_by_category`, `unmapped_merchants`, `unmatched_receipts`, `total_net_worth`), declarative tagging rules, and optional `--redact` / `--redact-strict` PII masking for cloud LLMs.
- **No coding required**: Click through the **local Web UI** (`scripts/ui.py`), use the **interactive terminal wizard** (`scripts/setup.py`), or install the unified `moneyvault` CLI (`pip install -e .` / Docker) on **Linux, macOS, or Windows (WSL2)**.

---

## What You Can Do With Your LLM

Once your data is consolidated, your favorite AI can handle real financial admin — without rigid dashboards or extra apps:

- **Prepare your tax return**: *"Summarize my dividends, interest, withheld taxes, and potentially deductible work expenses or donations from last year."*
- **Catch subscription traps**: *"Find all recurring charges, memberships, and unused subscriptions — and show what they cost per year."*
- **Audit contracts & bills**: *"Compare my electricity, internet, mobile, and insurance payments over the last 12 months and flag price increases."*
- **Track real spending & net worth**: *"Break down my true monthly income, spending, savings rate, and total net worth across all accounts and depots — without double-counting transfers."*

---

## Quickstart (5 Minutes)

### 1. Install & run the offline self-check

Requires Python 3.9–3.12:

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python tests/import_offline.py
```

### 2. Launch the setup wizard (Web UI or Terminal)

Pick whichever feels easiest — both run 100% locally with zero extra dependencies:

- **Click-through Web UI (recommended):**
  ```sh
  .venv/bin/python scripts/ui.py
  ```
- **Interactive Terminal Wizard:**
  ```sh
  .venv/bin/python scripts/setup.py
  ```

The wizard walks you through a guided, reassuring local setup:
1. Connect your free personal [Enable Banking AIS app](https://enablebanking.com/docs/api/linked-accounts/) (redirect URL `https://localhost:8443/callback`).
2. Search and pick your EU banks & PayPal (`~/.config/moneyvault/config.json`) and authorize read-only access (up to 180 days per consent).
3. *(Optional, 15 sec)* Connect **read-only IMAP email receipts** (Gmail, iCloud, GMX, Web.de, Posteo, etc. via App Password) to automatically link orders, PDF invoices, and clickable Gmail links onto your transactions, plus optional Trade Republic depot CSVs.
4. Copy your pre-filled **MCP config** for your LLM (with optional `--redact` / `--allow-annotations` toggles) — or save **automatic Google Sheets sync** into `config.json` for mobile access.

### 3. Everyday commands

```sh
# Check local status
.venv/bin/python scripts/setup.py --status

# Sync all active bank sessions incrementally (7-day overlap buffer) + match transfers + apply rules
.venv/bin/python scripts/sync.py --check-alerts

# Query directly from the terminal (read-only, optional --redact for cloud LLMs)
.venv/bin/python scripts/query.py overview
.venv/bin/python scripts/query.py cashflow
.venv/bin/python scripts/query.py recurring --direction DBIT
.venv/bin/python scripts/query.py net-worth

# Run the local read-only MCP server (stdio, optional --redact / --redact-strict)
.venv/bin/python -m warehouse.mcp_server --db ~/.config/moneyvault/warehouse.duckdb --redact

# Optional: export to CSV tabs, Google Sheets, Beancount, hledger, or Actual/Firefly CSV
.venv/bin/python scripts/export.py --out-dir ~/.config/moneyvault/exports
.venv/bin/python scripts/export.py --format beancount --out-file ~/.config/moneyvault/exports/ledger.beancount

# Unified CLI (after `pip install -e .` or via `python -m warehouse.cli`)
.venv/bin/python -m warehouse.cli import camt053 statement.xml --provider DKB
.venv/bin/python -m warehouse.cli alerts
```

---

## How It Works Under the Hood

```text
  EU Banks & PayPal (Enable Banking AIS)  +  Brokerage Depots (Trade Republic)
                                      │
                                      ▼
        ┌──────────────────────────────────────────────────────────┐
        │  Local DuckDB Warehouse (~/.config/.../warehouse.duckdb) │
        │  1. raw        Unmodified source payloads & provenance   │
        │  2. normalized Deduplicated, historized accounts,        │
        │                transactions, balances, depot events      │
        │                + non-destructive transfer/PayPal links   │
        │  3. analytics  Clean SQL views (no double-counting)      │
        └──────────────────────────────────────────────────────────┘
                                      │  (read_only=True,
                                      │   enable_external_access=False)
             ┌────────────────────────┼────────────────────────┐
             ▼                        ▼                        ▼
      Local MCP Server          Read-only CLI         Optional Exporter
   (Claude, Antigravity,      (Terminal, Ollama,      (Local CSV bundle or
    Cursor, Windsurf ...)       Python scripts)       opt-in Google Sheets)
```

---

## Documentation

| Guide | What's inside |
|---|---|
| [docs/VISION.md](docs/VISION.md) | Product North Star: MoneyVault as a zero-overhead local LLM financial context layer |
| [docs/VISION.md](docs/VISION.md) | Product north star: MoneyVault as the local financial context layer for your LLM |
| [docs/LLM_GUIDE.md](docs/LLM_GUIDE.md) | Connecting any LLM (MCP, opt-in annotation write-back, CLI, Google Sheets), data contract, and prompts |
| [docs/BANKIMPORT.md](docs/BANKIMPORT.md) | Enable Banking authorization flow, 180-day session reuse, and local CSV checks |
| [docs/WAREHOUSE.md](docs/WAREHOUSE.md) | Three-layer DuckDB schema, deduplication, historization, and transfer matching |
| [docs/TRADE_REPUBLIC.md](docs/TRADE_REPUBLIC.md) | File-based Trade Republic CSV depot connector and tax/position views |
| [docs/GMAIL.md](docs/GMAIL.md) | Optional read-only Gmail / local email receipt ingestion and transaction context linking |
| [docs/AUTOMATION.md](docs/AUTOMATION.md) | Background sync templates for Linux (`systemd`), macOS (`launchd`), Windows (`WSL2`), and Google Sheets |
| [docs/STATUS.md](docs/STATUS.md) | Current capabilities, offline test suite, and roadmap |
| [SECURITY.md](SECURITY.md) | Security architecture and handling of sensitive local data |

---

## Project Layout

| Path | Role |
|---|---|
| `scripts/ui.py` | Local CSRF-protected click-through Web UI (`127.0.0.1`) |
| `scripts/setup.py` | Interactive terminal setup wizard and `--status` check |
| `scripts/bankimport.py` | Enable Banking authorization, pagination, reports, and optional C24 CSV check |
| `scripts/sync.py` | Incremental local sync with overlap buffer, session checks, ingestion, and matching |
| `scripts/query.py` | Strictly read-only query CLI (`overview`, `balances`, `cashflow`, `depot`, `unmapped-merchants`, `unmatched-receipts`, `sql`) |
| `scripts/gmail_import.py` | Optional read-only Gmail API & local `.json`/`.jsonl`/`.eml` receipt importer + context matcher |
| `scripts/export.py` | Optional read-only tab exporter (local CSV bundle or opt-in Google Sheets push) |
| `scripts/discover_banks.py`, `scripts/inspect_banks.py` | On-demand CLI to search and inspect Enable Banking providers |
| `warehouse/` | Core engine: `config`, `schema`, `ingest`, `matching`, `rules`, `redact`, `sync`, `notify`, `query`, `mcp_server`, `export`, `cli`, `setup_wizard`, `web_ui` |
| `connectors/` | Modular read-only connectors: `trade_republic`, `bank_files` (CSV & CAMT.053), `imap_mail` (zero-dep read-only IMAP for Gmail/iCloud/GMX/Web.de/Posteo), `gmail` (Gmail OAuth & local `.eml`/`.json`), `gdrive_receipts` (opt-in Drive PDF archive), `manual_assets`, `market_prices`, `fx_rates` |
| `pyproject.toml`, `Dockerfile` | Standard Python package (`moneyvault` CLI entrypoint) and non-root container image |
| `tests/*_offline.py` | 10 synthetic offline test suites (zero real keys or network calls required) |
