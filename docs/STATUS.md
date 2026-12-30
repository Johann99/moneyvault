# Project Status & Roadmap

**Current stage: Early Beta.** Core ingestion, deduplication, matching, MCP server, exporter, and setup wizards are covered by 7 synthetic offline test suites, while live bank testing so far covers C24, N26, PayPal, and Trade Republic. Feedback and provider reports are welcome.

## What Works Today

| Component | Status | Notes |
|---|---|---|
| **Enable Banking AIS client** (`scripts/bankimport.py`) | Ready | Supports any EU bank in the Enable Banking directory via local `config.json` or CLI; dynamic maximum consent validity (up to 180 days), confirmed expiry persistence, `identification_hash` metadata, strict HTTPS auth-host allowlist |
| **Provider validation** | Tested | Verified in production with C24 (German checking + pockets, `entry_reference`), PayPal (`tilisy.enablebanking.com`, `entry_reference`, `transaction_date`), and N26 (multi-space accounts with `identification_hash`, fallback keying without provider IDs) |
| **Three-layer DuckDB warehouse** (`warehouse/`) | Ready | `raw` → `normalized` → `analytics` with completeness guards, smooth `iban_suffix` → `identification_hash` account migration, transaction historization (`PDNG` → `BOOK`), and 100% idempotent ingestion |
| **Transfer & PayPal matching** (`warehouse/matching.py`) | Ready | Non-destructive, idempotent `normalized.transaction_links` for internal transfers and PayPal-to-bank funding legs (preserves manual links) |
| **Incremental sync** (`scripts/sync.py`) | Ready | Watermark-based `date_from` with configurable overlap buffer (default 7 days), session health checks, non-interactive exit code `2` on expired consent |
| **Trade Republic CSV connector** (`connectors/trade_republic.py`) | Ready | File-based read-only importer for 23-column Trade Republic CSV exports + depot position, cash, and annual tax DuckDB views |
| **LLM-agnostic read-only docking** (`warehouse/mcp_server.py`, `scripts/query.py`) | Ready | Strict `read_only=True` + `enable_external_access=False`, zero-dependency local `stdio` MCP server, query CLI, and [LLM_GUIDE.md](LLM_GUIDE.md) |
| **Optional tab exporter** (`scripts/export.py`) | Ready | Local CSV bundle or explicit opt-in Google Sheets push (`--summary-only` default, `--full` optional, only writes `data_*` tabs) |
| **Setup wizards** (`scripts/ui.py`, `scripts/setup.py`) | Ready | Local CSRF-protected click-through Web UI (`127.0.0.1`) and interactive terminal wizard, OS-agnostic (Linux, macOS, WSL2) |

## Offline Test Suite

All tests use purely synthetic data (no keys, sessions, or network required):

```sh
.venv/bin/python tests/import_offline.py
.venv/bin/python tests/warehouse_offline.py
.venv/bin/python tests/sync_offline.py
.venv/bin/python tests/trade_republic_offline.py
.venv/bin/python tests/llm_docking_offline.py
.venv/bin/python tests/export_offline.py
.venv/bin/python tests/setup_ui_offline.py
```

## Roadmap

1. **Historical bank CSV connectors** — optional local CSV ingestion for closed sub-accounts and pre-API history without duplicating live API rows.
2. **Additional brokerage & credit card connectors** — modular file-based parsers under `connectors/` (e.g. Portfolio Performance CSVs, standalone credit cards, optional local security price history for market-value net worth).
3. **Cross-account depot cash matching** — link checking-account deposits/withdrawals to brokerage cash events via `normalized.transaction_links`.
4. **Optional receipt / email connector** — match invoices and return confirmations to booked transactions while keeping all processing local and opt-in.
