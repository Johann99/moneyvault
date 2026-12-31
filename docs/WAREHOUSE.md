# DuckDB Warehouse Architecture

DuckDB runs embedded as a single local file (`~/.config/moneyvault/warehouse.duckdb`, mode `0600`) with zero background services and full SQL analytics (`DECIMAL(18, 2)` precision, window functions, JSON support).

## Three-Layer Schema

Defined in [warehouse/schema.py](../warehouse/schema.py) and populated by [warehouse/ingest.py](../warehouse/ingest.py), [connectors/](../connectors/), [warehouse/matching.py](../warehouse/matching.py), and [warehouse/rules.py](../warehouse/rules.py):

| Layer | Tables / Views | Purpose |
|---|---|---|
| `raw` | `import_runs`, `account_runs`, `balance_snapshots`, `transaction_pages`, `file_imports`, `security_import_rows`, `email_messages` | Verbatim source payloads with full provenance and completeness status |
| `normalized` | `accounts`, `balances`, `transactions`, `transaction_history`, `transaction_links`, `security_transactions`, `security_transaction_history`, `fx_rates`, `manual_assets`, `security_prices`, `transaction_annotations`, `receipt_context`, `receipt_attachments`, `transaction_context_links` | Unified, historized accounts, balances, bank transactions (incl. bank FX metadata), depot events, non-destructive links, rules/aliases/annotations, email receipt context, PDF attachments (+ optional Drive links), manual assets, prices, and opt-in FX rates |
| `analytics` | `latest_balances`, `booked_transactions`, `monthly_cashflow`, `net_worth_by_date`, `depot_positions`, `depot_valuation`, `depot_cash_summary`, `depot_annual_tax_summary`, `total_net_worth`, `recurring_payments`, `merchant_summary`, `unmapped_merchants`, `unmatched_receipts`, `transaction_context_details`, `spending_by_category`, `transactions_eur_approx`, `monthly_cashflow_eur_approx`, `net_worth_eur_approx` | Ready-to-query views excluding internal transfers, PayPal funding legs, depot funding transfers, and credit card settlements, enriched with `display_merchant` and 1:N linked receipt context |

## Key Design Rules

1. **Completeness protection**: Every account fetch is validated for `pages > 0`, contiguous `page-0001.json..page-NNNN.json`, and an unbroken `continuation_key` chain. Incomplete account runs are archived in `raw.account_runs` (`is_complete = FALSE`) but never modify `normalized.transactions` or advance `watermark_run_date` / `watermark_booking_date`.
2. **Stable account identity & smooth migration**: Primary key prefers Enable Banking's `identification_hash` (`identity_confidence = 'identification_hash'`), falling back to German IBAN suffix (`iban_suffix`) or run index (`unstable_index`). Existing local DuckDB files upgrade automatically via backward-compatible `ALTER TABLE ... ADD COLUMN IF NOT EXISTS` migrations.
3. **Multi-provider transaction key (`tx_key`)**:
   - `entry_reference` when unique within the account run (e.g. C24, PayPal)
   - else `transaction_id` when unique within the account run
   - else deterministic `fingerprint_fallback` over normalized booking attributes (including `bank_transaction_code`) + occurrence ordinal (e.g. N26, where banks omit IDs).
4. **Bank FX first, explicit approximation only in opt-in views**:
   - `normalized.transactions` captures genuine bank FX fields (`original_amount`, `original_currency`, `fx_rate`, `fx_unit_currency`, `fx_rate_type`) from Enable Banking `exchange_rate` and CAMT.053 `<InstdAmt>/<CcyXchg>`.
   - All core `analytics.*` views remain **strictly native per currency** — zero silent conversion.
   - Consolidated EUR views (`analytics.transactions_eur_approx`, `analytics.monthly_cashflow_eur_approx`, `analytics.net_worth_eur_approx`) strictly prioritize `native` > `bank_rate` > opt-in local `ecb_reference_approx`, and expose `has_approximated_fx`, `exact_*`, `approximated_*`, `approx_share_pct`, `unconverted_count`, and `fx_disclosure` on every row.
5. **Non-destructive cross-account matching ([warehouse/matching.py](../warehouse/matching.py))**: `run_matching()` idempotently populates `normalized.transaction_links` (`created_by = 'auto_matcher'`, leaving manual user links untouched) for:
   - `internal_transfer` (checking/pocket transfers)
   - `paypal_funding` (`funding_leg` vs. `merchant_leg`)
   - `depot_funding` (checking account ↔ brokerage cash deposits/withdrawals)
   - `credit_card_settlement` (checking account ↔ monthly credit card statement repayment)
6. **Declarative rules, merchant aliases & annotations ([warehouse/rules.py](../warehouse/rules.py))**: Local `rules.json` and `annotations.json` populate `normalized.transaction_annotations` (including `merchant_alias` → `display_merchant`) without altering raw or normalized bookings; manual annotations always win over automatic rules, and `analytics.unmapped_merchants` highlights cryptic counterparties still awaiting aliases/categories.
7. **Optional read-only email/Gmail receipt context & PDF archival ([connectors/gmail.py](../connectors/gmail.py), [connectors/gdrive_receipts.py](../connectors/gdrive_receipts.py), [docs/GMAIL.md](GMAIL.md))**: Ingests local `.json`/`.jsonl`/`.eml` receipts or opt-in read-only Gmail API messages (including PDF invoice attachments + local `pypdf` text extraction, local `0600` archival, and optional `drive.file` Google Drive `<YYYY>/` upload) into `raw.email_messages` → `normalized.receipt_context` + `normalized.receipt_attachments`, and non-destructively links them to booked transactions via `normalized.transaction_context_links`, enriching `analytics.booked_transactions`, `analytics.recurring_payments`, and `data_transactions` exports (`context_summary`, `context_attachment_names`, `context_gmail_link`, `context_gdrive_links`).
8. **Incremental sync with overlap buffer ([warehouse/sync.py](../warehouse/sync.py), [scripts/sync.py](../scripts/sync.py))**: Computes each provider's `date_from` from the most conservative completed account watermark minus an overlap buffer (default: 7 days), applies local rules if present, refreshes local receipt-context links if receipts exist, and optionally checks expiring/expired bank consents.

## Commands & Tests

```sh
# Synthetic offline tests
.venv/bin/python tests/warehouse_offline.py
.venv/bin/python tests/sync_offline.py
.venv/bin/python tests/fx_and_connectors_offline.py
.venv/bin/python tests/llm_ecosystem_offline.py

# Preview sync plan (offline, zero network calls)
.venv/bin/python scripts/sync.py --dry-run

# Re-ingest local files, recompute matching & rules (offline)
.venv/bin/python scripts/sync.py --skip-fetch

# Import local bank/asset/price/FX files via unified CLI
.venv/bin/python -m warehouse.cli import camt053 statement.xml --provider DKB
.venv/bin/python -m warehouse.cli import csv card.csv --mapping card-mapping.json
.venv/bin/python -m warehouse.cli import assets ~/.config/moneyvault/assets.json
.venv/bin/python -m warehouse.cli import prices prices.csv
.venv/bin/python -m warehouse.cli import fx-rates ecb.csv
.venv/bin/python -m warehouse.cli rules
```
