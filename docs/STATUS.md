# Project Status & Roadmap

**Current stage: Early Beta.** Core ingestion, bank FX extraction, explicit multi-currency consolidation, file connectors (Trade Republic, generic CSV, ISO 20022 CAMT.053, manual assets, market prices, local FX rates), optional read-only Gmail/email receipt context linking, cross-account matching, declarative tagging & merchant-alias rules, PII redaction, MCP prompts, alerts, open-format exporters, and setup wizards are covered by **10 synthetic offline test suites**, while live bank testing so far covers C24, N26, PayPal, and Trade Republic. Feedback and provider reports are welcome.

## What Works Today

| Component | Status | Notes |
|---|---|---|
| **Enable Banking AIS client** (`scripts/bankimport.py`) | Ready | Supports any EU bank in the Enable Banking directory via local `config.json` or CLI; dynamic maximum consent validity (up to 180 days), confirmed expiry persistence, `identification_hash` metadata, strict HTTPS auth-host allowlist |
| **Provider validation** | Tested | Verified in production with C24 (German checking + pockets, `entry_reference`), PayPal (`tilisy.enablebanking.com`, `entry_reference`, `transaction_date`), and N26 (multi-space accounts with `identification_hash`, fallback keying without provider IDs) |
| **Three-layer DuckDB warehouse** (`warehouse/`) | Ready | `raw` → `normalized` → `analytics` with completeness guards, smooth `iban_suffix` → `identification_hash` account migration, transaction historization (`PDNG` → `BOOK`), bank `exchange_rate` extraction, and 100% idempotent ingestion |
| **Explicit multi-currency views** (`connectors/fx_rates.py`, `warehouse/schema.py`) | Ready | Core views stay strictly native per currency; separate `*_eur_approx` views prioritize `native` > `bank_rate` > opt-in local `ecb_reference_approx` and explicitly disclose `has_approximated_fx`, `approx_share_pct`, `unconverted_count`, and `fx_disclosure` |
| **Cross-account matching** (`warehouse/matching.py`) | Ready | Non-destructive, idempotent `normalized.transaction_links` for `internal_transfer`, `paypal_funding`, `depot_funding` (checking ↔ brokerage cash), and `credit_card_settlement` (checking ↔ credit card repayments), preserving manual links |
| **Modular local file connectors** (`connectors/`) | Ready | Trade Republic 23-column CSV, configurable generic CSV (with cutoff date), ISO 20022 CAMT.053 XML (XXE-protected, incl. balances & bank FX), manual assets/liabilities (`assets.json`), local security prices (`analytics.depot_valuation`), and local FX rates |
| **Declarative rules, merchant aliases & analytics views** (`warehouse/rules.py`, `warehouse/schema.py`) | Ready | Non-destructive `rules.json` + `annotations.json` → `normalized.transaction_annotations` (with `merchant_alias` → `display_merchant`), plus deterministic views `analytics.recurring_payments`, `analytics.merchant_summary`, `analytics.unmapped_merchants`, `analytics.spending_by_category`, and `analytics.total_net_worth` |
| **Read-only Gmail, PDF invoices & Drive archival** (`connectors/gmail.py`, `connectors/gdrive_receipts.py`, `scripts/gmail_import.py`) | Ready | Local `.json`/`.jsonl`/`.eml` import (zero extra deps) and opt-in live Gmail API (`gmail.readonly` only, finance-filtered query) + PDF attachment extraction (`pypdf`), local `0600` archival, optional least-privilege `drive.file` Google Drive `<YYYY>/` archival, non-destructive `normalized.transaction_context_links`, and clickable `context_gmail_link` / `context_gdrive_links` across `booked_transactions`, `recurring_payments`, `unmatched_receipts`, and `data_transactions` |
| **LLM-agnostic docking, opt-in annotation write-back & PII redaction** (`warehouse/mcp_server.py`, `warehouse/annotations.py`, `warehouse/redact.py`, `scripts/query.py`) | Ready | Strict `read_only=True` + `enable_external_access=False` by default, zero-dependency local `stdio` MCP server with 8 read-only tools (+ 2 opt-in `--allow-annotations` tools writing strictly to `annotations.json`/`rules.json`), `finance://schema` resource, 7 curated MCP prompts, `moneyvault annotate` CLI, and optional `--redact` / `--redact-strict` privacy modes |
| **Consent alerts & incremental sync** (`warehouse/notify.py`, `scripts/sync.py`) | Ready | Watermark-based `date_from` with overlap buffer, automatic rule application, and consent expiry/health alerts (`stdout`, local desktop, or opt-in HTTPS webhook/ntfy) |
| **Multi-format read-only exporter** (`warehouse/export.py`, `scripts/export.py`) | Ready | Local CSV tabs, opt-in Google Sheets (`data_*` tabs only), **Beancount** (`.beancount`), **hledger** (`.journal`), and **Actual Budget / Firefly III** CSV — all with formula-injection protection and optional PII redaction |
| **Packaging & setup wizards** (`pyproject.toml`, `warehouse/cli.py`, `Dockerfile`, `scripts/ui.py`, `scripts/setup.py`) | Ready | Unified `moneyvault` CLI (`pip install -e .` / `pipx`), non-root `Dockerfile`, local CSRF-protected Web UI (`127.0.0.1`), and interactive terminal wizard |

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
.venv/bin/python tests/fx_and_connectors_offline.py
.venv/bin/python tests/llm_ecosystem_offline.py
.venv/bin/python tests/context_and_gmail_offline.py
```

## Roadmap

1. **Additional brokerage presets** — ready-made parsers/mappings for Portfolio Performance, Scalable Capital, ING, and DKB depot exports under `connectors/`.
2. **More live EU bank reports** — community verification across additional PSD2 providers in Enable Banking's directory.
