"""DuckDB-Schema für Rohdaten, normalisierte Daten und analytische Modelle."""

TABLE_STATEMENTS = [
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
    """
    CREATE TABLE IF NOT EXISTS raw.email_messages (
        provider VARCHAR NOT NULL,
        message_id VARCHAR NOT NULL,
        thread_id VARCHAR,
        received_at VARCHAR,
        sender VARCHAR,
        subject VARCHAR,
        snippet VARCHAR,
        payload_json VARCHAR NOT NULL,
        source_ref VARCHAR NOT NULL,
        ingested_at TIMESTAMPTZ NOT NULL,
        PRIMARY KEY (provider, message_id)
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
        original_amount DECIMAL(18, 2),
        original_currency VARCHAR,
        fx_rate DECIMAL(18, 6),
        fx_unit_currency VARCHAR,
        fx_rate_type VARCHAR,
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
        original_amount DECIMAL(18, 2),
        original_currency VARCHAR,
        fx_rate DECIMAL(18, 6),
        fx_unit_currency VARCHAR,
        fx_rate_type VARCHAR,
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
    """
    CREATE TABLE IF NOT EXISTS normalized.fx_rates (
        rate_date DATE NOT NULL,
        base_currency VARCHAR NOT NULL,
        quote_currency VARCHAR NOT NULL,
        rate DECIMAL(18, 6) NOT NULL,
        source VARCHAR NOT NULL,
        ingested_at TIMESTAMPTZ NOT NULL,
        PRIMARY KEY (rate_date, base_currency, quote_currency, source)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS normalized.manual_assets (
        asset_key VARCHAR PRIMARY KEY,
        name VARCHAR NOT NULL,
        asset_class VARCHAR NOT NULL,
        is_liability BOOLEAN NOT NULL,
        as_of_date DATE NOT NULL,
        currency VARCHAR NOT NULL,
        amount DECIMAL(18, 2) NOT NULL,
        note VARCHAR,
        source_file VARCHAR NOT NULL,
        ingested_at TIMESTAMPTZ NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS normalized.security_prices (
        symbol VARCHAR NOT NULL,
        price_date DATE NOT NULL,
        price DECIMAL(18, 6) NOT NULL,
        currency VARCHAR NOT NULL,
        source VARCHAR NOT NULL,
        ingested_at TIMESTAMPTZ NOT NULL,
        PRIMARY KEY (symbol, price_date, currency, source)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS normalized.transaction_annotations (
        tx_key VARCHAR PRIMARY KEY,
        category VARCHAR,
        merchant_alias VARCHAR,
        tags_json VARCHAR,
        note VARCHAR,
        is_tax_relevant BOOLEAN NOT NULL DEFAULT FALSE,
        matched_rule VARCHAR,
        source VARCHAR NOT NULL,
        updated_at TIMESTAMPTZ NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS normalized.receipt_context (
        context_id VARCHAR PRIMARY KEY,
        provider VARCHAR NOT NULL,
        message_id VARCHAR NOT NULL,
        thread_id VARCHAR,
        event_date DATE,
        received_at VARCHAR,
        sender_name VARCHAR,
        sender_email VARCHAR,
        sender_domain VARCHAR,
        subject VARCHAR,
        doc_type VARCHAR NOT NULL,
        merchant_hint VARCHAR,
        amount DECIMAL(18, 2),
        currency VARCHAR,
        order_id VARCHAR,
        items_summary VARCHAR,
        snippet VARCHAR,
        gmail_link VARCHAR,
        content_hash VARCHAR NOT NULL,
        first_seen_at TIMESTAMPTZ NOT NULL,
        last_seen_at TIMESTAMPTZ NOT NULL,
        version_count INTEGER NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS normalized.receipt_attachments (
        attachment_key VARCHAR PRIMARY KEY,
        context_id VARCHAR NOT NULL,
        filename VARCHAR NOT NULL,
        mime_type VARCHAR,
        size_bytes INTEGER,
        sha256 VARCHAR,
        local_path VARCHAR,
        gdrive_file_id VARCHAR,
        gdrive_url VARCHAR,
        extracted_text_snippet VARCHAR,
        ingested_at TIMESTAMPTZ NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS normalized.transaction_context_links (
        tx_key VARCHAR NOT NULL,
        context_id VARCHAR NOT NULL,
        match_reason VARCHAR NOT NULL,
        confidence VARCHAR NOT NULL,
        created_by VARCHAR NOT NULL,
        created_at TIMESTAMPTZ NOT NULL,
        PRIMARY KEY (tx_key, context_id)
    )
    """,
]

# Rückwärtskompatible Spalten-Migrationen für bestehende lokale DuckDB-Dateien
MIGRATION_STATEMENTS = [
    "ALTER TABLE normalized.accounts ADD COLUMN IF NOT EXISTS watermark_run_date DATE",
    "ALTER TABLE normalized.transactions ADD COLUMN IF NOT EXISTS original_amount DECIMAL(18, 2)",
    "ALTER TABLE normalized.transactions ADD COLUMN IF NOT EXISTS original_currency VARCHAR",
    "ALTER TABLE normalized.transactions ADD COLUMN IF NOT EXISTS fx_rate DECIMAL(18, 6)",
    "ALTER TABLE normalized.transactions ADD COLUMN IF NOT EXISTS fx_unit_currency VARCHAR",
    "ALTER TABLE normalized.transactions ADD COLUMN IF NOT EXISTS fx_rate_type VARCHAR",
    "ALTER TABLE normalized.transaction_history ADD COLUMN IF NOT EXISTS original_amount DECIMAL(18, 2)",
    "ALTER TABLE normalized.transaction_history ADD COLUMN IF NOT EXISTS original_currency VARCHAR",
    "ALTER TABLE normalized.transaction_history ADD COLUMN IF NOT EXISTS fx_rate DECIMAL(18, 6)",
    "ALTER TABLE normalized.transaction_history ADD COLUMN IF NOT EXISTS fx_unit_currency VARCHAR",
    "ALTER TABLE normalized.transaction_history ADD COLUMN IF NOT EXISTS fx_rate_type VARCHAR",
    "ALTER TABLE normalized.transaction_annotations ADD COLUMN IF NOT EXISTS merchant_alias VARCHAR",
    "ALTER TABLE normalized.receipt_context ADD COLUMN IF NOT EXISTS gmail_link VARCHAR",
]

# --- Schicht 3: Analytische Modelle ---
VIEW_STATEMENTS = [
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
    WITH ranked_context AS (
        SELECT
            l.tx_key,
            rc.context_id,
            rc.doc_type,
            rc.merchant_hint,
            rc.order_id,
            rc.gmail_link,
            COALESCE(NULLIF(TRIM(rc.items_summary), ''), NULLIF(TRIM(rc.subject), '')) AS summary_piece,
            l.confidence,
            ROW_NUMBER() OVER (
                PARTITION BY l.tx_key
                ORDER BY
                    CASE l.confidence WHEN 'high' THEN 0 WHEN 'medium' THEN 1 ELSE 2 END ASC,
                    CASE WHEN LOWER(COALESCE(rc.sender_domain, '')) LIKE '%paypal%' THEN 1 ELSE 0 END ASC,
                    CASE rc.doc_type
                        WHEN 'invoice' THEN 0
                        WHEN 'contract' THEN 1
                        WHEN 'order' THEN 2
                        WHEN 'refund' THEN 3
                        WHEN 'return' THEN 4
                        WHEN 'subscription' THEN 5
                        WHEN 'receipt' THEN 6
                        ELSE 7
                    END ASC,
                    rc.event_date DESC NULLS LAST,
                    rc.context_id ASC
            ) AS rn
        FROM normalized.transaction_context_links l
        JOIN normalized.receipt_context rc ON rc.context_id = l.context_id
    ),
    tx_attachments AS (
        SELECT
            l.tx_key,
            STRING_AGG(DISTINCT ra.filename, ', ' ORDER BY ra.filename) AS attachment_names,
            STRING_AGG(DISTINCT ra.local_path, ' | ' ORDER BY ra.local_path) FILTER (WHERE ra.local_path IS NOT NULL) AS receipt_paths,
            STRING_AGG(DISTINCT ra.gdrive_url, ' | ' ORDER BY ra.gdrive_url) FILTER (WHERE ra.gdrive_url IS NOT NULL) AS gdrive_links
        FROM normalized.transaction_context_links l
        JOIN normalized.receipt_attachments ra ON ra.context_id = l.context_id
        GROUP BY l.tx_key
    ),
    tx_context AS (
        SELECT
            tx_key,
            COUNT(*) AS context_count,
            MAX(CASE WHEN rn = 1 THEN doc_type END) AS context_doc_type,
            MAX(CASE WHEN rn = 1 THEN merchant_hint END) AS context_merchant,
            MAX(CASE WHEN rn = 1 THEN order_id END) AS context_order_id,
            MAX(CASE WHEN rn = 1 THEN confidence END) AS context_confidence,
            MAX(CASE WHEN rn = 1 THEN gmail_link END) AS context_gmail_link,
            STRING_AGG(
                DISTINCT CASE
                    WHEN summary_piece IS NOT NULL AND order_id IS NOT NULL
                        THEN '[' || doc_type || '] ' || summary_piece || ' (#' || order_id || ')'
                    WHEN summary_piece IS NOT NULL
                        THEN '[' || doc_type || '] ' || summary_piece
                    WHEN order_id IS NOT NULL
                        THEN '[' || doc_type || '] #' || order_id
                    ELSE '[' || doc_type || ']'
                END,
                ' | '
                ORDER BY CASE
                    WHEN summary_piece IS NOT NULL AND order_id IS NOT NULL
                        THEN '[' || doc_type || '] ' || summary_piece || ' (#' || order_id || ')'
                    WHEN summary_piece IS NOT NULL
                        THEN '[' || doc_type || '] ' || summary_piece
                    WHEN order_id IS NOT NULL
                        THEN '[' || doc_type || '] #' || order_id
                    ELSE '[' || doc_type || ']'
                END
            ) AS context_summary
        FROM ranked_context
        GROUP BY tx_key
    )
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
        ) AS is_excluded_funding_leg,
        EXISTS (
            SELECT 1
            FROM normalized.transaction_links l
            WHERE l.tx_key = t.tx_key
              AND l.link_type = 'depot_funding'
        ) AS is_depot_funding,
        EXISTS (
            SELECT 1
            FROM normalized.transaction_links l
            WHERE l.tx_key = t.tx_key
              AND l.link_type = 'credit_card_settlement'
        ) AS is_credit_card_settlement,
        ann.category,
        ann.merchant_alias,
        COALESCE(NULLIF(TRIM(ann.merchant_alias), ''), t.counterparty_name) AS display_merchant,
        ann.tags_json,
        ann.note AS annotation_note,
        COALESCE(ann.is_tax_relevant, FALSE) AS is_tax_relevant,
        COALESCE(ctx.context_count, 0) AS context_count,
        ctx.context_doc_type,
        ctx.context_merchant,
        ctx.context_order_id,
        ctx.context_confidence,
        ctx.context_summary,
        ctx.context_gmail_link,
        att.attachment_names AS context_attachment_names,
        att.receipt_paths AS context_receipt_paths,
        att.gdrive_links AS context_gdrive_links
    FROM normalized.transactions t
    LEFT JOIN normalized.transaction_annotations ann ON ann.tx_key = t.tx_key
    LEFT JOIN tx_context ctx ON ctx.tx_key = t.tx_key
    LEFT JOIN tx_attachments att ON att.tx_key = t.tx_key
    WHERE t.status = 'BOOK'
    """,
    """
    CREATE OR REPLACE VIEW analytics.monthly_cashflow AS
    SELECT
        strftime(effective_date, '%Y-%m') AS month,
        currency,
        COUNT(*) AS booked_count,
        COUNT(*) FILTER (
            WHERE NOT is_internal_transfer
              AND NOT is_excluded_funding_leg
              AND NOT is_depot_funding
              AND NOT is_credit_card_settlement
        ) AS effective_count,
        COALESCE(SUM(CASE WHEN signed_amount > 0 THEN signed_amount ELSE 0 END), 0) AS gross_inflow,
        COALESCE(SUM(CASE WHEN signed_amount < 0 THEN -signed_amount ELSE 0 END), 0) AS gross_outflow,
        COALESCE(
            SUM(CASE WHEN NOT is_internal_transfer
                      AND NOT is_excluded_funding_leg
                      AND NOT is_depot_funding
                      AND NOT is_credit_card_settlement
                      AND signed_amount > 0
                     THEN signed_amount ELSE 0 END),
            0
        ) AS effective_income,
        COALESCE(
            SUM(CASE WHEN NOT is_internal_transfer
                      AND NOT is_excluded_funding_leg
                      AND NOT is_depot_funding
                      AND NOT is_credit_card_settlement
                      AND signed_amount < 0
                     THEN -signed_amount ELSE 0 END),
            0
        ) AS effective_expense,
        COALESCE(
            SUM(CASE WHEN NOT is_internal_transfer
                      AND NOT is_excluded_funding_leg
                      AND NOT is_depot_funding
                      AND NOT is_credit_card_settlement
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
    # --- Optionale Depot-Marktbewertung auf Basis lokaler Kursdaten ---
    """
    CREATE OR REPLACE VIEW analytics.depot_valuation AS
    WITH latest_prices AS (
        SELECT
            symbol,
            price_date,
            price,
            currency,
            source,
            ROW_NUMBER() OVER (
                PARTITION BY symbol
                ORDER BY price_date DESC, CASE WHEN source = 'manual' THEN 0 ELSE 1 END ASC
            ) AS rn
        FROM normalized.security_prices
    )
    SELECT
        p.account_key,
        p.provider,
        p.symbol,
        p.security_name,
        p.asset_class,
        p.total_shares,
        p.is_open,
        CAST(p.total_bought_amount - p.total_sold_amount AS DECIMAL(18, 2)) AS net_invested_amount,
        lp.price AS latest_price,
        lp.price_date,
        lp.currency AS price_currency,
        lp.source AS price_source,
        (lp.price IS NOT NULL) AS has_market_price,
        CASE
            WHEN lp.price IS NOT NULL
            THEN CAST(ROUND(p.total_shares * lp.price, 2) AS DECIMAL(18, 2))
            ELSE NULL
        END AS market_value,
        CASE
            WHEN lp.price IS NOT NULL
            THEN CAST(ROUND(p.total_shares * lp.price - (p.total_bought_amount - p.total_sold_amount), 2) AS DECIMAL(18, 2))
            ELSE NULL
        END AS unrealized_pnl
    FROM analytics.depot_positions p
    LEFT JOIN latest_prices lp ON lp.symbol = p.symbol AND lp.rn = 1
    WHERE p.is_open = TRUE
    ORDER BY p.account_key, p.symbol
    """,
    # --- Gesamt-Nettovermögen strikt nativ pro Währung (Bank + Depot + Manuelle Assets/Verbindlichkeiten) ---
    """
    CREATE OR REPLACE VIEW analytics.total_net_worth AS
    WITH bank_latest AS (
        SELECT
            account_key,
            provider,
            currency,
            amount,
            ROW_NUMBER() OVER (
                PARTITION BY account_key, currency
                ORDER BY
                    CASE balance_type
                        WHEN 'CLBD' THEN 1
                        WHEN 'ITBD' THEN 2
                        WHEN 'XPCD' THEN 3
                        ELSE 4
                    END ASC
            ) AS rn
        FROM analytics.latest_balances
    ),
    components AS (
        SELECT
            'bank' AS component,
            provider AS source_name,
            currency,
            amount
        FROM bank_latest
        WHERE rn = 1
        UNION ALL
        SELECT
            'depot_cash' AS component,
            provider AS source_name,
            currency,
            derived_cash_balance AS amount
        FROM analytics.depot_cash_summary
        UNION ALL
        SELECT
            'depot_securities' AS component,
            provider AS source_name,
            price_currency AS currency,
            market_value AS amount
        FROM analytics.depot_valuation
        WHERE has_market_price = TRUE AND price_currency IS NOT NULL
        UNION ALL
        SELECT
            CASE WHEN is_liability THEN 'manual_liability' ELSE 'manual_asset' END AS component,
            name AS source_name,
            currency,
            amount
        FROM normalized.manual_assets
    )
    SELECT
        currency,
        component,
        COUNT(*) AS item_count,
        CAST(COALESCE(SUM(amount), 0) AS DECIMAL(18, 2)) AS total_amount
    FROM components
    WHERE currency IS NOT NULL
    GROUP BY 1, 2
    ORDER BY 1, 2
    """,
    # --- Deterministische Analyse-Views für LLMs ---
    """
    CREATE OR REPLACE VIEW analytics.recurring_payments AS
    WITH base AS (
        SELECT
            LOWER(TRIM(COALESCE(NULLIF(TRIM(display_merchant), ''), NULLIF(TRIM(remittance_text), '')))) AS merchant_key,
            COALESCE(NULLIF(TRIM(display_merchant), ''), NULLIF(TRIM(remittance_text), '')) AS display_name,
            currency,
            direction,
            signed_amount,
            effective_date,
            category,
            context_doc_type,
            context_summary,
            context_gmail_link,
            context_gdrive_links
        FROM analytics.booked_transactions
        WHERE effective_date IS NOT NULL
          AND NOT is_internal_transfer
          AND NOT is_excluded_funding_leg
          AND NOT is_depot_funding
          AND NOT is_credit_card_settlement
          AND COALESCE(NULLIF(TRIM(display_merchant), ''), NULLIF(TRIM(remittance_text), '')) IS NOT NULL
    ),
    grouped AS (
        SELECT
            merchant_key,
            MAX(display_name) AS merchant_name,
            currency,
            direction,
            MAX(category) AS category,
            COUNT(*) AS occurrence_count,
            MIN(effective_date) AS first_date,
            MAX(effective_date) AS last_date,
            DATEDIFF('day', MIN(effective_date), MAX(effective_date)) AS span_days,
            ROUND(DATEDIFF('day', MIN(effective_date), MAX(effective_date)) * 1.0 / (COUNT(*) - 1), 1) AS avg_interval_days,
            CAST(ROUND(AVG(signed_amount), 2) AS DECIMAL(18, 2)) AS avg_amount,
            CAST(MIN(ABS(signed_amount)) AS DECIMAL(18, 2)) AS min_abs_amount,
            CAST(MAX(ABS(signed_amount)) AS DECIMAL(18, 2)) AS max_abs_amount,
            CASE
                WHEN AVG(ABS(signed_amount)) > 0
                THEN ROUND((MAX(ABS(signed_amount)) - MIN(ABS(signed_amount))) * 100.0 / AVG(ABS(signed_amount)), 1)
                ELSE 0.0
            END AS amount_spread_pct,
            ARG_MAX(context_doc_type, effective_date) FILTER (WHERE context_doc_type IS NOT NULL) AS latest_context_doc_type,
            ARG_MAX(context_summary, effective_date) FILTER (WHERE context_summary IS NOT NULL) AS latest_context_summary,
            ARG_MAX(context_gmail_link, effective_date) FILTER (WHERE context_gmail_link IS NOT NULL) AS latest_gmail_link,
            ARG_MAX(context_gdrive_links, effective_date) FILTER (WHERE context_gdrive_links IS NOT NULL) AS latest_gdrive_link
        FROM base
        GROUP BY 1, 3, 4
        HAVING COUNT(*) >= 2
           AND DATEDIFF('day', MIN(effective_date), MAX(effective_date)) >= 5
    ),
    classified AS (
        SELECT
            *,
            CASE
                WHEN avg_interval_days BETWEEN 5 AND 9 THEN 'weekly'
                WHEN avg_interval_days BETWEEN 12 AND 16 THEN 'biweekly'
                WHEN avg_interval_days BETWEEN 25 AND 35 THEN 'monthly'
                WHEN avg_interval_days BETWEEN 55 AND 67 THEN 'bimonthly'
                WHEN avg_interval_days BETWEEN 80 AND 100 THEN 'quarterly'
                WHEN avg_interval_days BETWEEN 170 AND 195 THEN 'semiannual'
                WHEN avg_interval_days BETWEEN 350 AND 380 THEN 'yearly'
                ELSE 'irregular'
            END AS cadence
        FROM grouped
    )
    SELECT
        merchant_name,
        currency,
        direction,
        category,
        cadence,
        occurrence_count,
        avg_interval_days,
        avg_amount,
        min_abs_amount,
        max_abs_amount,
        amount_spread_pct,
        CAST(
            ROUND(
                CASE cadence
                    WHEN 'weekly' THEN avg_amount * 52
                    WHEN 'biweekly' THEN avg_amount * 26
                    WHEN 'monthly' THEN avg_amount * 12
                    WHEN 'bimonthly' THEN avg_amount * 6
                    WHEN 'quarterly' THEN avg_amount * 4
                    WHEN 'semiannual' THEN avg_amount * 2
                    WHEN 'yearly' THEN avg_amount
                    ELSE avg_amount * (365.25 / NULLIF(avg_interval_days, 0))
                END,
                2
            ) AS DECIMAL(18, 2)
        ) AS estimated_annual_amount,
        first_date,
        last_date,
        latest_context_doc_type,
        latest_context_summary,
        latest_gmail_link,
        latest_gdrive_link
    FROM classified
    WHERE cadence <> 'irregular' OR occurrence_count >= 3
    ORDER BY ABS(estimated_annual_amount) DESC, merchant_name
    """,
    """
    CREATE OR REPLACE VIEW analytics.merchant_summary AS
    SELECT
        COALESCE(NULLIF(TRIM(display_merchant), ''), '(Unknown)') AS merchant_name,
        currency,
        MAX(category) AS category,
        COUNT(*) AS tx_count,
        CAST(COALESCE(SUM(CASE WHEN signed_amount < 0 THEN -signed_amount ELSE 0 END), 0) AS DECIMAL(18, 2)) AS total_spent,
        CAST(COALESCE(SUM(CASE WHEN signed_amount > 0 THEN signed_amount ELSE 0 END), 0) AS DECIMAL(18, 2)) AS total_received,
        CAST(COALESCE(SUM(signed_amount), 0) AS DECIMAL(18, 2)) AS net_amount,
        CAST(ROUND(AVG(signed_amount), 2) AS DECIMAL(18, 2)) AS avg_amount,
        MIN(effective_date) AS first_date,
        MAX(effective_date) AS last_date
    FROM analytics.booked_transactions
    WHERE effective_date IS NOT NULL
      AND NOT is_internal_transfer
      AND NOT is_excluded_funding_leg
      AND NOT is_depot_funding
      AND NOT is_credit_card_settlement
    GROUP BY 1, 2
    ORDER BY total_spent DESC, merchant_name
    """,
    """
    CREATE OR REPLACE VIEW analytics.unmapped_merchants AS
    SELECT
        counterparty_name,
        currency,
        COUNT(*) AS tx_count,
        CAST(COALESCE(SUM(CASE WHEN signed_amount < 0 THEN -signed_amount ELSE 0 END), 0) AS DECIMAL(18, 2)) AS total_spent,
        CAST(COALESCE(SUM(CASE WHEN signed_amount > 0 THEN signed_amount ELSE 0 END), 0) AS DECIMAL(18, 2)) AS total_received,
        MIN(effective_date) AS first_date,
        MAX(effective_date) AS last_date,
        STRING_AGG(DISTINCT provider, ', ' ORDER BY provider) AS providers,
        MAX(remittance_text) AS sample_remittance
    FROM analytics.booked_transactions
    WHERE effective_date IS NOT NULL
      AND NOT is_internal_transfer
      AND NOT is_excluded_funding_leg
      AND NOT is_depot_funding
      AND NOT is_credit_card_settlement
      AND NULLIF(TRIM(counterparty_name), '') IS NOT NULL
      AND NULLIF(TRIM(category), '') IS NULL
      AND NULLIF(TRIM(merchant_alias), '') IS NULL
    GROUP BY 1, 2
    ORDER BY tx_count DESC, total_spent DESC, counterparty_name
    """,
    """
    CREATE OR REPLACE VIEW analytics.unmatched_receipts AS
    WITH att AS (
        SELECT
            context_id,
            STRING_AGG(DISTINCT filename, ', ' ORDER BY filename) AS attachment_names,
            STRING_AGG(DISTINCT gdrive_url, ' | ' ORDER BY gdrive_url) FILTER (WHERE gdrive_url IS NOT NULL) AS gdrive_links
        FROM normalized.receipt_attachments
        GROUP BY context_id
    )
    SELECT
        rc.context_id,
        rc.provider,
        rc.event_date,
        rc.doc_type,
        rc.merchant_hint,
        rc.sender_name,
        rc.sender_domain,
        rc.amount,
        rc.currency,
        rc.order_id,
        rc.items_summary,
        rc.subject,
        rc.gmail_link,
        att.attachment_names,
        att.gdrive_links
    FROM normalized.receipt_context rc
    LEFT JOIN att ON att.context_id = rc.context_id
    WHERE NOT EXISTS (
        SELECT 1
        FROM normalized.transaction_context_links l
        WHERE l.context_id = rc.context_id
    )
    ORDER BY rc.event_date DESC NULLS LAST, rc.context_id
    """,
    """
    CREATE OR REPLACE VIEW analytics.transaction_context_details AS
    WITH att AS (
        SELECT
            context_id,
            STRING_AGG(DISTINCT filename, ', ' ORDER BY filename) AS attachment_names,
            STRING_AGG(DISTINCT gdrive_url, ' | ' ORDER BY gdrive_url) FILTER (WHERE gdrive_url IS NOT NULL) AS gdrive_links,
            STRING_AGG(DISTINCT extracted_text_snippet, ' | ' ORDER BY extracted_text_snippet) FILTER (WHERE extracted_text_snippet IS NOT NULL) AS pdf_text_snippet
        FROM normalized.receipt_attachments
        GROUP BY context_id
    )
    SELECT
        t.tx_key,
        t.effective_date,
        t.provider,
        COALESCE(NULLIF(TRIM(ann.merchant_alias), ''), t.counterparty_name) AS display_merchant,
        t.signed_amount,
        t.currency,
        rc.context_id,
        rc.provider AS email_provider,
        rc.event_date,
        rc.doc_type,
        rc.merchant_hint,
        rc.sender_name,
        rc.sender_domain,
        rc.subject,
        rc.order_id,
        rc.items_summary,
        rc.snippet,
        rc.gmail_link,
        l.match_reason,
        l.confidence,
        att.attachment_names,
        att.gdrive_links,
        att.pdf_text_snippet
    FROM normalized.transaction_context_links l
    JOIN normalized.transactions t ON t.tx_key = l.tx_key
    JOIN normalized.receipt_context rc ON rc.context_id = l.context_id
    LEFT JOIN normalized.transaction_annotations ann ON ann.tx_key = t.tx_key
    LEFT JOIN att ON att.context_id = rc.context_id
    WHERE t.status = 'BOOK'
    ORDER BY
        t.effective_date DESC NULLS LAST,
        t.tx_key,
        CASE rc.doc_type
            WHEN 'invoice' THEN 0
            WHEN 'contract' THEN 1
            WHEN 'order' THEN 2
            WHEN 'refund' THEN 3
            WHEN 'return' THEN 4
            WHEN 'subscription' THEN 5
            WHEN 'receipt' THEN 6
            ELSE 7
        END ASC,
        rc.event_date DESC NULLS LAST
    """,
    """
    CREATE OR REPLACE VIEW analytics.spending_by_category AS
    SELECT
        strftime(effective_date, '%Y-%m') AS month,
        COALESCE(NULLIF(TRIM(category), ''), 'Uncategorized') AS category,
        currency,
        COUNT(*) AS tx_count,
        CAST(COALESCE(SUM(CASE WHEN signed_amount < 0 THEN -signed_amount ELSE 0 END), 0) AS DECIMAL(18, 2)) AS expense,
        CAST(COALESCE(SUM(CASE WHEN signed_amount > 0 THEN signed_amount ELSE 0 END), 0) AS DECIMAL(18, 2)) AS income,
        CAST(COALESCE(SUM(signed_amount), 0) AS DECIMAL(18, 2)) AS net_amount,
        COUNT(*) FILTER (WHERE is_tax_relevant) AS tax_relevant_count
    FROM analytics.booked_transactions
    WHERE effective_date IS NOT NULL
      AND NOT is_internal_transfer
      AND NOT is_excluded_funding_leg
      AND NOT is_depot_funding
      AND NOT is_credit_card_settlement
    GROUP BY 1, 2, 3
    ORDER BY 1 DESC, expense DESC, category
    """,
    # --- Explizite Multi-Currency-Konsolidierungs-Views (EUR) mit Approximations-Deklaration ---
    """
    CREATE OR REPLACE VIEW analytics.transactions_eur_approx AS
    WITH eur_rates AS (
        SELECT
            quote_currency AS foreign_currency,
            rate_date,
            (1.0 / rate) AS to_eur_factor,
            source,
            CASE WHEN source = 'manual' THEN 0 ELSE 1 END AS source_rank
        FROM normalized.fx_rates
        WHERE base_currency = 'EUR' AND rate > 0
        UNION ALL
        SELECT
            base_currency AS foreign_currency,
            rate_date,
            CAST(rate AS DOUBLE) AS to_eur_factor,
            source,
            CASE WHEN source = 'manual' THEN 0 ELSE 1 END AS source_rank
        FROM normalized.fx_rates
        WHERE quote_currency = 'EUR' AND rate > 0
    ),
    tx_base AS (
        SELECT *
        FROM analytics.booked_transactions
        WHERE effective_date IS NOT NULL
    ),
    matched_rates AS (
        SELECT
            t.tx_key,
            r.to_eur_factor,
            r.rate_date,
            r.source,
            ROW_NUMBER() OVER (
                PARTITION BY t.tx_key
                ORDER BY
                    CASE WHEN r.rate_date <= t.effective_date THEN 0 ELSE 1 END ASC,
                    CASE WHEN r.rate_date <= t.effective_date THEN -DATEDIFF('day', DATE '1970-01-01', r.rate_date)
                         ELSE DATEDIFF('day', DATE '1970-01-01', r.rate_date) END ASC,
                    r.source_rank ASC
            ) AS rn
        FROM tx_base t
        JOIN eur_rates r ON r.foreign_currency = t.currency
        WHERE t.currency <> 'EUR'
    )
    SELECT
        t.tx_key,
        t.account_key,
        t.provider,
        t.entry_reference,
        t.counterparty_name,
        t.effective_date,
        t.signed_amount,
        t.currency,
        t.original_amount,
        t.original_currency,
        t.fx_rate AS bank_fx_rate,
        t.is_internal_transfer,
        t.is_excluded_funding_leg,
        t.is_depot_funding,
        t.is_credit_card_settlement,
        t.category,
        'EUR' AS base_currency,
        CASE
            WHEN t.currency = 'EUR' THEN t.signed_amount
            WHEN t.original_currency = 'EUR' AND t.original_amount IS NOT NULL THEN t.original_amount
            WHEN t.fx_rate IS NOT NULL AND t.fx_rate > 0 AND t.fx_unit_currency = 'EUR'
                THEN CAST(ROUND(t.signed_amount / t.fx_rate, 2) AS DECIMAL(18, 2))
            WHEN mr.to_eur_factor IS NOT NULL
                THEN CAST(ROUND(t.signed_amount * mr.to_eur_factor, 2) AS DECIMAL(18, 2))
            ELSE NULL
        END AS eur_amount,
        CASE
            WHEN t.currency = 'EUR' THEN 'native'
            WHEN t.original_currency = 'EUR' AND t.original_amount IS NOT NULL THEN 'bank_rate'
            WHEN t.fx_rate IS NOT NULL AND t.fx_rate > 0 AND t.fx_unit_currency = 'EUR' THEN 'bank_rate'
            WHEN mr.to_eur_factor IS NOT NULL THEN mr.source
            ELSE 'unconverted_missing_rate'
        END AS fx_source,
        CASE
            WHEN t.currency = 'EUR' THEN FALSE
            WHEN t.original_currency = 'EUR' AND t.original_amount IS NOT NULL THEN FALSE
            WHEN t.fx_rate IS NOT NULL AND t.fx_rate > 0 AND t.fx_unit_currency = 'EUR' THEN FALSE
            WHEN mr.to_eur_factor IS NOT NULL AND mr.source = 'manual' THEN FALSE
            ELSE TRUE
        END AS is_approximated_fx,
        mr.rate_date AS reference_rate_date
    FROM tx_base t
    LEFT JOIN matched_rates mr ON mr.tx_key = t.tx_key AND mr.rn = 1
    """,
    """
    CREATE OR REPLACE VIEW analytics.monthly_cashflow_eur_approx AS
    WITH effective AS (
        SELECT *
        FROM analytics.transactions_eur_approx
        WHERE NOT is_internal_transfer
          AND NOT is_excluded_funding_leg
          AND NOT is_depot_funding
          AND NOT is_credit_card_settlement
    ),
    agg AS (
        SELECT
            strftime(effective_date, '%Y-%m') AS month,
            'EUR' AS base_currency,
            COUNT(*) AS effective_count,
            COUNT(*) FILTER (WHERE fx_source = 'unconverted_missing_rate') AS unconverted_count,
            CAST(COALESCE(SUM(CASE WHEN eur_amount > 0 THEN eur_amount ELSE 0 END), 0) AS DECIMAL(18, 2)) AS effective_income_eur,
            CAST(COALESCE(SUM(CASE WHEN eur_amount < 0 THEN -eur_amount ELSE 0 END), 0) AS DECIMAL(18, 2)) AS effective_expense_eur,
            CAST(COALESCE(SUM(COALESCE(eur_amount, 0)), 0) AS DECIMAL(18, 2)) AS effective_net_eur,
            CAST(COALESCE(SUM(CASE WHEN NOT is_approximated_fx THEN COALESCE(eur_amount, 0) ELSE 0 END), 0) AS DECIMAL(18, 2)) AS exact_net_eur,
            CAST(COALESCE(SUM(CASE WHEN is_approximated_fx AND eur_amount IS NOT NULL THEN eur_amount ELSE 0 END), 0) AS DECIMAL(18, 2)) AS approximated_net_eur,
            COALESCE(SUM(CASE WHEN NOT is_approximated_fx THEN ABS(COALESCE(eur_amount, 0)) ELSE 0 END), 0) AS exact_abs_vol,
            COALESCE(SUM(CASE WHEN is_approximated_fx AND eur_amount IS NOT NULL THEN ABS(eur_amount) ELSE 0 END), 0) AS approx_abs_vol,
            BOOL_OR(is_approximated_fx) AS has_approximated_fx
        FROM effective
        GROUP BY 1, 2
    )
    SELECT
        month,
        base_currency,
        effective_count,
        unconverted_count,
        effective_income_eur,
        effective_expense_eur,
        effective_net_eur,
        exact_net_eur,
        approximated_net_eur,
        has_approximated_fx,
        CAST(
            CASE
                WHEN (exact_abs_vol + approx_abs_vol) > 0
                THEN ROUND(approx_abs_vol * 100.0 / (exact_abs_vol + approx_abs_vol), 2)
                ELSE 0.00
            END AS DECIMAL(6, 2)
        ) AS approx_share_pct,
        CASE
            WHEN unconverted_count > 0
                THEN 'INCOMPLETE: ' || CAST(unconverted_count AS VARCHAR) || ' foreign-currency transactions lack FX rates'
            WHEN has_approximated_fx
                THEN 'APPROXIMATED: ' || CAST(
                    ROUND(approx_abs_vol * 100.0 / NULLIF(exact_abs_vol + approx_abs_vol, 0), 1) AS VARCHAR
                ) || '% of volume converted via reference FX rates (may differ from bank rates)'
            ELSE 'EXACT: native/bank rates only'
        END AS fx_disclosure
    FROM agg
    ORDER BY month
    """,
    """
    CREATE OR REPLACE VIEW analytics.net_worth_eur_approx AS
    WITH eur_rates AS (
        SELECT
            quote_currency AS foreign_currency,
            rate_date,
            (1.0 / rate) AS to_eur_factor,
            source,
            ROW_NUMBER() OVER (
                PARTITION BY quote_currency
                ORDER BY rate_date DESC, CASE WHEN source = 'manual' THEN 0 ELSE 1 END ASC
            ) AS rn
        FROM normalized.fx_rates
        WHERE base_currency = 'EUR' AND rate > 0
        UNION ALL
        SELECT
            base_currency AS foreign_currency,
            rate_date,
            CAST(rate AS DOUBLE) AS to_eur_factor,
            source,
            ROW_NUMBER() OVER (
                PARTITION BY base_currency
                ORDER BY rate_date DESC, CASE WHEN source = 'manual' THEN 0 ELSE 1 END ASC
            ) AS rn
        FROM normalized.fx_rates
        WHERE quote_currency = 'EUR' AND rate > 0
    ),
    best_rates AS (
        SELECT
            foreign_currency,
            to_eur_factor,
            rate_date,
            source,
            ROW_NUMBER() OVER (
                PARTITION BY foreign_currency
                ORDER BY rate_date DESC, CASE WHEN source = 'manual' THEN 0 ELSE 1 END ASC
            ) AS rn
        FROM eur_rates
        WHERE rn = 1
    ),
    converted AS (
        SELECT
            nw.component,
            nw.currency,
            nw.item_count,
            nw.total_amount,
            CASE
                WHEN nw.currency = 'EUR' THEN nw.total_amount
                WHEN br.to_eur_factor IS NOT NULL
                    THEN CAST(ROUND(nw.total_amount * br.to_eur_factor, 2) AS DECIMAL(18, 2))
                ELSE NULL
            END AS eur_amount,
            CASE
                WHEN nw.currency = 'EUR' THEN 'native'
                WHEN br.to_eur_factor IS NOT NULL THEN br.source
                ELSE 'unconverted_missing_rate'
            END AS fx_source,
            CASE
                WHEN nw.currency = 'EUR' THEN FALSE
                WHEN br.to_eur_factor IS NOT NULL AND br.source = 'manual' THEN FALSE
                ELSE TRUE
            END AS is_approximated_fx,
            br.rate_date AS reference_rate_date
        FROM analytics.total_net_worth nw
        LEFT JOIN best_rates br ON br.foreign_currency = nw.currency AND br.rn = 1
    ),
    agg AS (
        SELECT
            'EUR' AS base_currency,
            COALESCE(SUM(item_count), 0) AS total_items,
            COALESCE(SUM(CASE WHEN fx_source = 'unconverted_missing_rate' THEN item_count ELSE 0 END), 0) AS unconverted_items,
            CAST(COALESCE(SUM(COALESCE(eur_amount, 0)), 0) AS DECIMAL(18, 2)) AS total_net_worth_eur,
            CAST(COALESCE(SUM(CASE WHEN NOT is_approximated_fx THEN COALESCE(eur_amount, 0) ELSE 0 END), 0) AS DECIMAL(18, 2)) AS exact_amount_eur,
            CAST(COALESCE(SUM(CASE WHEN is_approximated_fx AND eur_amount IS NOT NULL THEN eur_amount ELSE 0 END), 0) AS DECIMAL(18, 2)) AS approximated_amount_eur,
            COALESCE(SUM(CASE WHEN NOT is_approximated_fx THEN ABS(COALESCE(eur_amount, 0)) ELSE 0 END), 0) AS exact_abs,
            COALESCE(SUM(CASE WHEN is_approximated_fx AND eur_amount IS NOT NULL THEN ABS(eur_amount) ELSE 0 END), 0) AS approx_abs,
            COALESCE(BOOL_OR(is_approximated_fx), FALSE) AS has_approximated_fx,
            MAX(reference_rate_date) AS latest_fx_rate_date
        FROM converted
    )
    SELECT
        base_currency,
        total_items,
        unconverted_items,
        total_net_worth_eur,
        exact_amount_eur,
        approximated_amount_eur,
        has_approximated_fx,
        CAST(
            CASE
                WHEN (exact_abs + approx_abs) > 0
                THEN ROUND(approx_abs * 100.0 / (exact_abs + approx_abs), 2)
                ELSE 0.00
            END AS DECIMAL(6, 2)
        ) AS approx_share_pct,
        latest_fx_rate_date,
        CASE
            WHEN unconverted_items > 0
                THEN 'INCOMPLETE: ' || CAST(unconverted_items AS VARCHAR) || ' foreign-currency items lack FX rates'
            WHEN has_approximated_fx
                THEN 'APPROXIMATED: ' || CAST(
                    ROUND(approx_abs * 100.0 / NULLIF(exact_abs + approx_abs, 0), 1) AS VARCHAR
                ) || '% converted via reference FX rates (may differ from bank rates)'
            ELSE 'EXACT: native/bank rates only'
        END AS fx_disclosure
    FROM agg
    """,
]

SCHEMA_STATEMENTS = TABLE_STATEMENTS + MIGRATION_STATEMENTS + VIEW_STATEMENTS


def init_schema(con):
    """Initialisiert alle drei Warehouse-Schichten idempotent inkl. Schema-Migration."""
    for stmt in TABLE_STATEMENTS:
        con.execute(stmt)
    for stmt in MIGRATION_STATEMENTS:
        con.execute(stmt)
    for stmt in VIEW_STATEMENTS:
        con.execute(stmt)
