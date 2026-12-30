# DuckDB Warehouse Architecture

DuckDB runs embedded as a single local file (`~/.config/personal-finance/warehouse.duckdb`, mode `0600`) with zero background services and full SQL analytics (`DECIMAL(18, 2)` precision, window functions, JSON support).

## Three-Layer Schema

Defined in [warehouse/schema.py](../warehouse/schema.py) and populated by [warehouse/ingest.py](../warehouse/ingest.py) and [connectors/trade_republic.py](../connectors/trade_republic.py):

| Layer | Tables / Views | Purpose |
|---|---|---|
| `raw` | `import_runs`, `account_runs`, `balance_snapshots`, `transaction_pages`, `file_imports`, `security_import_rows` | Verbatim source payloads with full provenance and completeness status |
| `normalized` | `accounts`, `balances`, `transactions`, `transaction_history`, `transaction_links`, `security_transactions`, `security_transaction_history` | Unified, historized accounts, balances, bank transactions, depot events, and non-destructive links |
| `analytics` | `latest_balances`, `booked_transactions`, `monthly_cashflow`, `net_worth_by_date`, `depot_positions`, `depot_cash_summary`, `depot_annual_tax_summary` | Ready-to-query views excluding internal transfers and PayPal double-counting |

## Key Design Rules

1. **Completeness protection**: Every account fetch is validated for `pages > 0`, contiguous `page-0001.json..page-NNNN.json`, and an unbroken `continuation_key` chain. Incomplete account runs are archived in `raw.account_runs` (`is_complete = FALSE`) but never modify `normalized.transactions` or advance `watermark_run_date` / `watermark_booking_date`.
2. **Stable account identity & smooth migration**: Primary key prefers Enable Banking's `identification_hash` (`identity_confidence = 'identification_hash'`), falling back to German IBAN suffix (`iban_suffix`) or run index (`unstable_index`). If a legacy `iban_suffix` account later receives an `identification_hash` after re-authorization, its existing `account_key` is preserved and upgraded without creating duplicate accounts or transactions.
3. **Multi-provider transaction key (`tx_key`)**:
   - `entry_reference` when unique within the account run (e.g. C24, PayPal)
   - else `transaction_id` when unique within the account run
   - else deterministic `fingerprint_fallback` over normalized booking attributes (including `bank_transaction_code`) + occurrence ordinal (e.g. N26, where banks omit IDs).
4. **Effective dates & historization**: Captures `booking_date`, `transaction_date`, and `value_date`, exposing `effective_date = COALESCE(booking_date, transaction_date, value_date)` so providers that only emit `transaction_date` (like PayPal) work seamlessly. Re-ingesting identical runs is 100% idempotent; field changes (e.g. `PDNG` → `BOOK`) append a new version to `normalized.transaction_history`.
5. **Non-destructive transfer & PayPal matching ([warehouse/matching.py](../warehouse/matching.py))**: `run_matching()` idempotently populates `normalized.transaction_links` (`created_by = 'auto_matcher'`, leaving manual user links untouched) for `internal_transfer` pairs and `paypal_funding` pairs (`funding_leg` vs. `merchant_leg`). Original rows in `normalized.transactions` are never altered.
6. **Incremental sync with overlap buffer ([warehouse/sync.py](../warehouse/sync.py), [scripts/sync.py](../scripts/sync.py))**: Computes each provider's `date_from` from the most conservative completed account watermark minus an overlap buffer (default: 7 days) to safely catch boundary-date and settlement shifts.

## Commands & Tests

```sh
# Synthetic offline tests
.venv/bin/python tests/warehouse_offline.py
.venv/bin/python tests/sync_offline.py

# Preview sync plan (offline, zero network calls)
.venv/bin/python scripts/sync.py --dry-run

# Re-ingest local files & recompute matching (offline)
.venv/bin/python scripts/sync.py --skip-fetch

# Incremental live sync for active sessions (exit code 2 if any bank needs re-auth)
.venv/bin/python scripts/sync.py
```
