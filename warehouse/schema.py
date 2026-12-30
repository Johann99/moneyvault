"""DuckDB-Schema für Rohdaten, normalisierte Daten und analytische Modelle."""

SCHEMA_STATEMENTS = [
    # --- Schicht 1: Rohdaten (unveränderte Originalantworten mit Herkunft) ---
    "CREATE SCHEMA IF NOT EXISTS raw",
    """
    CREATE TABLE IF NOT EXISTS raw.import_runs (
        provider VARCHAR NOT NULL,
        run_stamp VARCHAR NOT NULL,
        requested_from DATE,
        run_date DATE,
        index_json VARCHAR NOT NULL,
        ingested_at TIMESTAMPTZ NOT NULL,
        PRIMARY KEY (provider, run_stamp)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS raw.account_runs (
        provider VARCHAR NOT NULL,
        run_stamp VARCHAR NOT NULL,
        account_index INTEGER NOT NULL,
        account_key VARCHAR NOT NULL,
        identity_confidence VARCHAR NOT NULL,
        account_number VARCHAR,
        identification_hash VARCHAR,
        currency VARCHAR,
        cash_account_type VARCHAR,
        product VARCHAR,
        account_id_type VARCHAR,
        expected_pages INTEGER NOT NULL,
        loaded_pages INTEGER NOT NULL,
        is_complete BOOLEAN NOT NULL,
        incomplete_reason VARCHAR,
        ingested_at TIMESTAMPTZ NOT NULL,
        PRIMARY KEY (provider, run_stamp, account_index)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS raw.balance_snapshots (
        provider VARCHAR NOT NULL,
        run_stamp VARCHAR NOT NULL,
        account_index INTEGER NOT NULL,
        payload_json VARCHAR NOT NULL,
        ingested_at TIMESTAMPTZ NOT NULL,
        PRIMARY KEY (provider, run_stamp, account_index)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS raw.transaction_pages (
        provider VARCHAR NOT NULL,
        run_stamp VARCHAR NOT NULL,
        account_index INTEGER NOT NULL,
        page_number INTEGER NOT NULL,
        continuation_key VARCHAR,
        payload_json VARCHAR NOT NULL,
        ingested_at TIMESTAMPTZ NOT NULL,
        PRIMARY KEY (provider, run_stamp, account_index, page_number)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS raw.file_imports (
        provider VARCHAR NOT NULL,
        file_sha256 VARCHAR NOT NULL,
        file_name VARCHAR NOT NULL,
        row_count INTEGER NOT NULL,
        min_date DATE,
        max_date DATE,
        ingested_at TIMESTAMPTZ NOT NULL,
        PRIMARY KEY (provider, file_sha256)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS raw.security_import_rows (
        provider VARCHAR NOT NULL,
        file_sha256 VARCHAR NOT NULL,
        row_num INTEGER NOT NULL,
        raw_json VARCHAR NOT NULL,
        ingested_at TIMESTAMPTZ NOT NULL,
        PRIMARY KEY (provider, file_sha256, row_num)
    )
    """,
    # --- Schicht 2: Normalisierte, historisierte Daten ---
    "CREATE SCHEMA IF NOT EXISTS normalized",
    """
    CREATE TABLE IF NOT EXISTS normalized.accounts (
        account_key VARCHAR PRIMARY KEY,
        provider VARCHAR NOT NULL,
        identity_confidence VARCHAR NOT NULL,
        identification_hash VARCHAR,
        account_number VARCHAR,
        currency VARCHAR,
        cash_account_type VARCHAR,
        product VARCHAR,
        account_id_type VARCHAR,
        first_seen_run VARCHAR NOT NULL,
        last_seen_run VARCHAR NOT NULL,
        last_complete_run VARCHAR,
        watermark_booking_date DATE,
        watermark_run_date DATE
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS normalized.balances (
        account_key VARCHAR NOT NULL,
        provider VARCHAR NOT NULL,
        run_stamp VARCHAR NOT NULL,
        run_date DATE,
        balance_type VARCHAR NOT NULL,
        reference_date DATE,
        currency VARCHAR NOT NULL,
        amount DECIMAL(18, 2) NOT NULL,
        last_change_date_time VARCHAR,
        credit_limit_included BOOLEAN,
        ingested_at TIMESTAMPTZ NOT NULL,
        PRIMARY KEY (account_key, run_stamp, balance_type, currency)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS normalized.transactions (
        tx_key VARCHAR PRIMARY KEY,
        account_key VARCHAR NOT NULL,
        provider VARCHAR NOT NULL,
        key_strategy VARCHAR NOT NULL,
        entry_reference VARCHAR,
        transaction_id VARCHAR,
        status VARCHAR NOT NULL,
        booking_date DATE,
        transaction_date DATE,
        value_date DATE,
        effective_date DATE,
        direction VARCHAR NOT NULL,
        signed_amount DECIMAL(18, 2) NOT NULL,
        currency VARCHAR NOT NULL,
        bank_transaction_code VARCHAR,
        counterparty_name VARCHAR,
        counterparty_iban VARCHAR,
        remittance_text VARCHAR,
        content_hash VARCHAR NOT NULL,
        first_seen_run VARCHAR NOT NULL,
        last_seen_run VARCHAR NOT NULL,
        version_count INTEGER NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS normalized.transaction_history (
        tx_key VARCHAR NOT NULL,
        version_num INTEGER NOT NULL,
        status VARCHAR NOT NULL,
        booking_date DATE,
        transaction_date DATE,
        value_date DATE,
        effective_date DATE,
        direction VARCHAR NOT NULL,
        signed_amount DECIMAL(18, 2) NOT NULL,
        currency VARCHAR NOT NULL,
        bank_transaction_code VARCHAR,
        counterparty_name VARCHAR,
        counterparty_iban VARCHAR,
        remittance_text VARCHAR,
        content_hash VARCHAR NOT NULL,
        observed_in_run VARCHAR NOT NULL,
        observed_at TIMESTAMPTZ NOT NULL,
        PRIMARY KEY (tx_key, version_num)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS normalized.transaction_links (
        link_id VARCHAR NOT NULL,
        tx_key VARCHAR NOT NULL,
        link_type VARCHAR NOT NULL,
        role VARCHAR NOT NULL,
        confidence VARCHAR NOT NULL,
        created_by VARCHAR NOT NULL,
        created_at TIMESTAMPTZ NOT NULL,
        PRIMARY KEY (link_id, tx_key)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS normalized.security_transactions (
        sec_tx_key VARCHAR PRIMARY KEY,
        account_key VARCHAR NOT NULL,
        provider VARCHAR NOT NULL,
        external_tx_id VARCHAR,
        key_strategy VARCHAR NOT NULL,
        event_timestamp VARCHAR,
        event_date DATE NOT NULL,
        category VARCHAR NOT NULL,
        event_type VARCHAR NOT NULL,
        asset_class VARCHAR,
        symbol VARCHAR,
        security_name VARCHAR,
        shares DECIMAL(18, 6),
        position_delta_shares DECIMAL(18, 6) NOT NULL,
        unit_price DECIMAL(18, 6),
        net_amount DECIMAL(18, 2),
        fee_amount DECIMAL(18, 2),
        tax_amount DECIMAL(18, 2),
        currency VARCHAR,
        original_amount DECIMAL(18, 2),
        original_currency VARCHAR,
        fx_rate DECIMAL(18, 6),
        description VARCHAR,
        counterparty_name VARCHAR,
        counterparty_iban VARCHAR,
        payment_reference VARCHAR,
        content_hash VARCHAR NOT NULL,
        first_seen_file VARCHAR NOT NULL,
        last_seen_file VARCHAR NOT NULL,
        version_count INTEGER NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS normalized.security_transaction_history (
        sec_tx_key VARCHAR NOT NULL,
        version_num INTEGER NOT NULL,
        event_date DATE NOT NULL,
        category VARCHAR NOT NULL,
        event_type VARCHAR NOT NULL,
        symbol VARCHAR,
        shares DECIMAL(18, 6),
        position_delta_shares DECIMAL(18, 6) NOT NULL,
        unit_price DECIMAL(18, 6),
        net_amount DECIMAL(18, 2),
        fee_amount DECIMAL(18, 2),
        tax_amount DECIMAL(18, 2),
        currency VARCHAR,
        content_hash VARCHAR NOT NULL,
        observed_in_file VARCHAR NOT NULL,
        observed_at TIMESTAMPTZ NOT NULL,
        PRIMARY KEY (sec_tx_key, version_num)
    )
    """,
    # --- Schicht 3: Analytische Modelle ---
    "CREATE SCHEMA IF NOT EXISTS analytics",
    """
    CREATE OR REPLACE VIEW analytics.latest_balances AS
    WITH ranked AS (
        SELECT
            b.*,
            ROW_NUMBER() OVER (
                PARTITION BY b.account_key, b.balance_type, b.currency
                ORDER BY b.run_stamp DESC
            ) AS rn
        FROM normalized.balances b
    )
    SELECT
        r.account_key,
        r.provider,
        a.product,
        a.cash_account_type,
        r.balance_type,
        r.currency,
        r.amount,
        r.reference_date,
        r.run_date,
        r.run_stamp
    FROM ranked r
    JOIN normalized.accounts a ON a.account_key = r.account_key
    WHERE r.rn = 1
    """,
    """
    CREATE OR REPLACE VIEW analytics.booked_transactions AS
    SELECT
        t.*,
        EXISTS (
            SELECT 1
            FROM normalized.transaction_links l
            WHERE l.tx_key = t.tx_key
              AND l.link_type = 'internal_transfer'
        ) AS is_internal_transfer,
        EXISTS (
            SELECT 1
            FROM normalized.transaction_links l
            WHERE l.tx_key = t.tx_key
              AND l.link_type = 'paypal_funding'
              AND l.role = 'funding_leg'
        ) AS is_excluded_funding_leg
    FROM normalized.transactions t
    WHERE t.status = 'BOOK'
    """,
    """
    CREATE OR REPLACE VIEW analytics.monthly_cashflow AS
    SELECT
        strftime(effective_date, '%Y-%m') AS month,
        currency,
        COUNT(*) AS booked_count,
        COUNT(*) FILTER (WHERE NOT is_internal_transfer AND NOT is_excluded_funding_leg) AS effective_count,
        COALESCE(SUM(CASE WHEN signed_amount > 0 THEN signed_amount ELSE 0 END), 0) AS gross_inflow,
        COALESCE(SUM(CASE WHEN signed_amount < 0 THEN -signed_amount ELSE 0 END), 0) AS gross_outflow,
        COALESCE(
            SUM(CASE WHEN NOT is_internal_transfer AND NOT is_excluded_funding_leg AND signed_amount > 0
                     THEN signed_amount ELSE 0 END),
            0
        ) AS effective_income,
        COALESCE(
            SUM(CASE WHEN NOT is_internal_transfer AND NOT is_excluded_funding_leg AND signed_amount < 0
                     THEN -signed_amount ELSE 0 END),
            0
        ) AS effective_expense,
        COALESCE(
            SUM(CASE WHEN NOT is_internal_transfer AND NOT is_excluded_funding_leg
                     THEN signed_amount ELSE 0 END),
            0
        ) AS effective_net
    FROM analytics.booked_transactions
    WHERE effective_date IS NOT NULL
    GROUP BY 1, 2
    ORDER BY 1, 2
    """,
    """
    CREATE OR REPLACE VIEW analytics.net_worth_by_date AS
    WITH prioritized AS (
        SELECT
            account_key,
            currency,
            COALESCE(reference_date, run_date) AS as_of_date,
            run_stamp,
            amount,
            CASE balance_type
                WHEN 'CLBD' THEN 1
                WHEN 'ITBD' THEN 2
                WHEN 'XPCD' THEN 3
                ELSE 4
            END AS type_rank
        FROM normalized.balances
        WHERE COALESCE(reference_date, run_date) IS NOT NULL
    ),
    per_account_day AS (
        SELECT
            account_key,
            currency,
            as_of_date,
            amount,
            ROW_NUMBER() OVER (
                PARTITION BY account_key, currency, as_of_date
                ORDER BY run_stamp DESC, type_rank ASC
            ) AS rn
        FROM prioritized
    ),
    distinct_days AS (
        SELECT DISTINCT as_of_date, currency FROM per_account_day WHERE rn = 1
    ),
    carried AS (
        SELECT
            d.as_of_date,
            d.currency,
            p.account_key,
            p.amount,
            ROW_NUMBER() OVER (
                PARTITION BY d.as_of_date, d.currency, p.account_key
                ORDER BY p.as_of_date DESC
            ) AS latest_rn
        FROM distinct_days d
        JOIN per_account_day p
          ON p.rn = 1
         AND p.currency = d.currency
         AND p.as_of_date <= d.as_of_date
    )
    SELECT
        as_of_date,
        currency,
        COUNT(*) AS account_count,
        SUM(amount) AS total_balance
    FROM carried
    WHERE latest_rn = 1
    GROUP BY 1, 2
    ORDER BY 1, 2
    """,
    """
    CREATE OR REPLACE VIEW analytics.depot_positions AS
    SELECT
        account_key,
        provider,
        symbol,
        MAX(security_name) AS security_name,
        MAX(asset_class) AS asset_class,
        SUM(position_delta_shares) AS total_shares,
        ABS(SUM(position_delta_shares)) > 0.0000005 AS is_open,
        COUNT(*) FILTER (WHERE event_type = 'BUY') AS buy_count,
        COUNT(*) FILTER (WHERE event_type = 'SELL') AS sell_count,
        COUNT(*) FILTER (WHERE event_type IN ('DIVIDEND', 'DISTRIBUTION', 'EARNINGS')) AS income_event_count,
        COALESCE(SUM(CASE WHEN event_type = 'BUY' AND net_amount IS NOT NULL THEN -net_amount ELSE 0 END), 0) AS total_bought_amount,
        COALESCE(SUM(CASE WHEN event_type = 'SELL' AND net_amount IS NOT NULL THEN net_amount ELSE 0 END), 0) AS total_sold_amount,
        COALESCE(SUM(CASE WHEN event_type IN ('DIVIDEND', 'DISTRIBUTION', 'EARNINGS') AND net_amount IS NOT NULL THEN net_amount ELSE 0 END), 0) AS total_distributions,
        COALESCE(SUM(ABS(COALESCE(fee_amount, 0))), 0) AS total_fees,
        COALESCE(SUM(COALESCE(tax_amount, 0)), 0) AS total_taxes,
        MIN(event_date) AS first_event_date,
        MAX(event_date) AS last_event_date
    FROM normalized.security_transactions
    WHERE symbol IS NOT NULL
    GROUP BY 1, 2, 3
    ORDER BY 1, 3
    """,
    """
    CREATE OR REPLACE VIEW analytics.depot_cash_summary AS
    SELECT
        account_key,
        provider,
        currency,
        COUNT(*) AS cash_event_count,
        COALESCE(SUM(net_amount), 0) AS derived_cash_balance,
        COALESCE(SUM(CASE WHEN event_type IN ('CUSTOMER_INBOUND', 'CUSTOMER_INPAYMENT', 'TRANSFER_INBOUND', 'TRANSFER_INSTANT_INBOUND')
                          THEN net_amount ELSE 0 END), 0) AS total_deposits,
        COALESCE(SUM(CASE WHEN event_type IN ('CUSTOMER_OUTBOUND_REQUEST', 'TRANSFER_INSTANT_OUTBOUND', 'CUSTOMER_INPAYMENT_REVERSAL')
                          THEN -net_amount ELSE 0 END), 0) AS total_withdrawals,
        COALESCE(SUM(CASE WHEN event_type = 'INTEREST_PAYMENT' THEN net_amount ELSE 0 END), 0) AS total_interest,
        COALESCE(SUM(CASE WHEN event_type IN ('DIVIDEND', 'DISTRIBUTION', 'EARNINGS') THEN net_amount ELSE 0 END), 0) AS total_distributions,
        COALESCE(SUM(ABS(COALESCE(fee_amount, 0))), 0) AS total_fees,
        COALESCE(SUM(COALESCE(tax_amount, 0)), 0) AS total_taxes,
        MIN(event_date) AS first_date,
        MAX(event_date) AS last_date
    FROM normalized.security_transactions
    WHERE net_amount IS NOT NULL AND currency IS NOT NULL
    GROUP BY 1, 2, 3
    ORDER BY 1, 3
    """,
    """
    CREATE OR REPLACE VIEW analytics.depot_annual_tax_summary AS
    SELECT
        strftime(event_date, '%Y') AS year,
        provider,
        currency,
        COUNT(*) AS event_count,
        COALESCE(SUM(CASE WHEN event_type = 'INTEREST_PAYMENT' THEN net_amount ELSE 0 END), 0) AS interest_income,
        COALESCE(SUM(CASE WHEN event_type IN ('DIVIDEND', 'DISTRIBUTION', 'EARNINGS') THEN net_amount ELSE 0 END), 0) AS dividend_income,
        COALESCE(SUM(CASE WHEN event_type = 'TAX_OPTIMIZATION' THEN net_amount ELSE 0 END), 0) AS tax_refunds,
        COALESCE(SUM(CASE WHEN event_type = 'BUY' THEN -net_amount ELSE 0 END), 0) AS total_buys,
        COALESCE(SUM(CASE WHEN event_type = 'SELL' THEN net_amount ELSE 0 END), 0) AS total_sells,
        COALESCE(SUM(ABS(COALESCE(fee_amount, 0))), 0) AS total_fees,
        COALESCE(SUM(COALESCE(tax_amount, 0)), 0) AS total_withheld_tax
    FROM normalized.security_transactions
    WHERE net_amount IS NOT NULL AND currency IS NOT NULL
    GROUP BY 1, 2, 3
    ORDER BY 1, 2, 3
    """,
]


def init_schema(con):
    """Initialisiert alle drei Warehouse-Schichten idempotent inkl. Schema-Migration."""
    for stmt in SCHEMA_STATEMENTS:
        con.execute(stmt)
    # Rückwärtskompatible Spalten-Migration für bestehende lokale DuckDB-Dateien
    con.execute(
        "ALTER TABLE normalized.accounts ADD COLUMN IF NOT EXISTS watermark_run_date DATE"
    )
