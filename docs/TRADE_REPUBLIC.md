# Trade Republic Depot Connector (File-Based CSV)

Securities-only broker depots (without a PSD2 checking account) are not exposed via Enable Banking AIS, and Trade Republic does not offer an official public brokerage API. To stay 100% local, zero-cost, and free of stored brokerage PINs or fragile login scraping, this project uses a **file-based read-only connector**.

## How It Works

Implemented in [connectors/trade_republic.py](../connectors/trade_republic.py) and tested with synthetic fixtures in [tests/trade_republic_offline.py](../tests/trade_republic_offline.py):

- **Input**: Standard 23-column Trade Republic transaction export CSV (`date`, `category`, `type`, `amount`, `shares`, `price`, `fee`, `tax`, `currency`, `original_amount`, `original_currency`, `fx_rate`, `transaction_id`, `counterparty_iban`, etc.).
- **Three-layer DuckDB integration ([warehouse/schema.py](../warehouse/schema.py))**:
  - `raw.file_imports` & `raw.security_import_rows`: verbatim CSV rows tracked by file SHA-256.
  - `normalized.security_transactions` & `normalized.security_transaction_history`: idempotent, historized events keyed by unique `transaction_id` (with `fingerprint_fallback`).
  - **Accurate share math (`position_delta_shares`)**: Only position-changing categories (`TRADING`, `DELIVERY`, `CORPORATE_ACTION`) change held shares. Cash events like `DIVIDEND` and `DISTRIBUTION` keep their ex-date share count in `shares` without inflating positions (`position_delta_shares = 0`).
  - **Analytics views**:
    - `analytics.depot_positions` — open (`is_open = TRUE`) and closed holdings, total invested/sold, distributions, fees, and taxes
    - `analytics.depot_cash_summary` — derived cash balance, deposits, withdrawals, interest, and dividends
    - `analytics.depot_annual_tax_summary` — yearly totals for interest, dividends, tax refunds, fees, and withheld tax

## Usage & Test

```sh
# Run synthetic offline test
.venv/bin/python tests/trade_republic_offline.py

# Import a local CSV export (idempotent on repeated runs)
.venv/bin/python -m connectors.trade_republic \
  --db ~/.config/personal-finance/warehouse.duckdb \
  --csv "/path/to/trade_republic_export.csv"
```

You can also import the CSV with one click in the local Web UI (`scripts/ui.py` → Step 5).
