"""Strikt lesende Abfrageschicht (read_only=True, ohne Dateisystemzugriff) für beliebige LLMs und CLIs."""

from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
import re
from typing import Any, Dict, List, Optional

import duckdb

from warehouse.redact import VALID_REDACT_MODES, redact_payload

ALLOWED_FIRST_TOKENS = {"SELECT", "WITH", "DESCRIBE", "SHOW", "EXPLAIN"}
FORBIDDEN_TOKENS = {
    "INSERT",
    "UPDATE",
    "DELETE",
    "MERGE",
    "DROP",
    "CREATE",
    "ALTER",
    "TRUNCATE",
    "COPY",
    "ATTACH",
    "DETACH",
    "INSTALL",
    "LOAD",
    "PRAGMA",
    "CALL",
    "EXPORT",
    "IMPORT",
    "SET",
    "RESET",
    "CHECKPOINT",
    "VACUUM",
}
DEFAULT_MAX_ROWS = 200
ABSOLUTE_MAX_ROWS = 1000


class QueryError(Exception):
    pass


def _validate_redact_mode(redact_mode: Optional[str]) -> Optional[str]:
    if redact_mode is None:
        return None
    cleaned = redact_mode.strip().lower()
    if cleaned not in VALID_REDACT_MODES:
        raise QueryError(f"Ungültiger Redaktionsmodus: {redact_mode!r} (erlaubt: standard, strict).")
    return cleaned


def open_readonly(db_path: str) -> duckdb.DuckDBPyConnection:
    """Öffnet DuckDB strikt im Read-only-Modus ohne externen Dateisystem-/Netzwerkzugriff."""
    if db_path != ":memory:":
        target = Path(db_path).expanduser()
        if not target.is_file():
            raise QueryError(f"Warehouse-Datei nicht gefunden: {target.name}")
        db_path = str(target)
    return duckdb.connect(db_path, read_only=(db_path != ":memory:"), config={"enable_external_access": False})


def _strip_literals_and_comments(sql: str) -> str:
    """Entfernt SQL-Kommentare und ersetzt String-Literale durch Platzhalter für Token-Checks."""
    out: List[str] = []
    i = 0
    n = len(sql)
    while i < n:
        ch = sql[i]
        nxt = sql[i + 1] if i + 1 < n else ""
        if ch == "-" and nxt == "-":
            i += 2
            while i < n and sql[i] != "\n":
                i += 1
            out.append(" ")
        elif ch == "/" and nxt == "*":
            i += 2
            while i + 1 < n and not (sql[i] == "*" and sql[i + 1] == "/"):
                i += 1
            if i + 1 >= n:
                raise QueryError("Unvollständiger SQL-Kommentar.")
            i += 2
            out.append(" ")
        elif ch in ("'", '"'):
            quote = ch
            i += 1
            while i < n:
                if sql[i] == quote:
                    if i + 1 < n and sql[i + 1] == quote:
                        i += 2
                        continue
                    i += 1
                    break
                i += 1
            else:
                raise QueryError("Unvollständiges SQL-Literal.")
            out.append(" '' ")
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def validate_readonly_sql(sql: str) -> str:
    """Prüft, dass genau eine reine Leseabfrage (SELECT/WITH/DESCRIBE/SHOW/EXPLAIN) vorliegt."""
    if not isinstance(sql, str) or not sql.strip():
        raise QueryError("SQL-Abfrage ist leer.")
    cleaned = sql.strip()
    if cleaned.endswith(";"):
        cleaned = cleaned[:-1].strip()
    if not cleaned:
        raise QueryError("SQL-Abfrage ist leer.")

    scrubbed = _strip_literals_and_comments(cleaned)
    if ";" in scrubbed:
        raise QueryError("Nur eine einzelne SQL-Anweisung erlaubt.")

    tokens = re.findall(r"[A-Za-z_][A-Za-z0-9_]*", scrubbed)
    if not tokens:
        raise QueryError("Ungültige SQL-Abfrage.")

    first = tokens[0].upper()
    if first not in ALLOWED_FIRST_TOKENS:
        raise QueryError(f"Nur Leseabfragen ({', '.join(sorted(ALLOWED_FIRST_TOKENS))}) erlaubt.")

    upper_tokens = {t.upper() for t in tokens}
    blocked = sorted(upper_tokens & FORBIDDEN_TOKENS)
    if blocked:
        raise QueryError(f"Schreib- oder Verwaltungsbefehle sind nicht erlaubt: {', '.join(blocked)}.")

    return cleaned


def _serialize_value(value: Any) -> Any:
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return str(value)


def run_readonly_sql(
    con: duckdb.DuckDBPyConnection,
    sql: str,
    max_rows: int = DEFAULT_MAX_ROWS,
    redact_mode: Optional[str] = None,
) -> Dict[str, Any]:
    """Executes a validated read-only SQL query with a hard row limit."""
    mode = _validate_redact_mode(redact_mode)
    validated = validate_readonly_sql(sql)
    try:
        limit = max(1, min(int(max_rows), ABSOLUTE_MAX_ROWS))
    except (TypeError, ValueError) as exc:
        raise QueryError("max_rows must be an integer between 1 and 1000.") from exc
    try:
        cursor = con.execute(validated)
        desc = cursor.description or []
        columns = [col[0] for col in desc]
        fetched = cursor.fetchmany(limit + 1)
    except duckdb.Error as exc:
        raise QueryError(f"SQL-Fehler: {exc}") from None

    truncated = len(fetched) > limit
    rows = fetched[:limit]
    records = [
        {col: _serialize_value(val) for col, val in zip(columns, row)}
        for row in rows
    ]
    result: Dict[str, Any] = {
        "columns": columns,
        "rows": records,
        "row_count": len(records),
        "truncated": truncated,
    }
    return redact_payload(result, mode=mode)


def _schema_catalog(con: duckdb.DuckDBPyConnection) -> Dict[str, Dict[str, List[Dict[str, str]]]]:
    rows = con.execute(
        """
        SELECT table_schema, table_name, column_name, data_type
        FROM information_schema.columns
        WHERE table_schema IN ('analytics', 'normalized', 'raw')
        ORDER BY
            CASE table_schema WHEN 'analytics' THEN 1 WHEN 'normalized' THEN 2 ELSE 3 END,
            table_name,
            ordinal_position
        """
    ).fetchall()
    catalog: Dict[str, Dict[str, List[Dict[str, str]]]] = {}
    for schema, table, col, dtype in rows:
        catalog.setdefault(schema, {}).setdefault(table, []).append(
            {"column": col, "type": dtype}
        )
    return catalog


def warehouse_overview(
    con: duckdb.DuckDBPyConnection, redact_mode: Optional[str] = None
) -> Dict[str, Any]:
    """Liefert eine kompakte, selbstbeschreibende Übersicht über Datenbestand und Schema."""
    mode = _validate_redact_mode(redact_mode)
    bank_rows = con.execute(
        """
        SELECT
            a.provider,
            COUNT(DISTINCT a.account_key) AS accounts,
            COUNT(DISTINCT CASE WHEN a.last_complete_run IS NOT NULL THEN a.account_key END) AS complete_accounts,
            MAX(a.watermark_run_date) AS latest_run_date,
            COUNT(t.tx_key) FILTER (WHERE t.status = 'BOOK') AS booked_tx_count,
            MIN(t.effective_date) FILTER (WHERE t.status = 'BOOK') AS min_date,
            MAX(t.effective_date) FILTER (WHERE t.status = 'BOOK') AS max_date
        FROM normalized.accounts a
        LEFT JOIN normalized.transactions t ON t.account_key = a.account_key
        GROUP BY 1
        ORDER BY 1
        """
    ).fetchall()
    bank_providers = [
        {
            "provider": r[0],
            "accounts": r[1],
            "complete_accounts": r[2],
            "latest_run_date": _serialize_value(r[3]),
            "booked_tx_count": r[4],
            "min_date": _serialize_value(r[5]),
            "max_date": _serialize_value(r[6]),
        }
        for r in bank_rows
    ]

    depot_rows = con.execute(
        """
        SELECT
            provider,
            COUNT(*) AS event_count,
            MIN(event_date) AS min_date,
            MAX(event_date) AS max_date
        FROM normalized.security_transactions
        GROUP BY 1
        ORDER BY 1
        """
    ).fetchall()
    depot_providers = [
        {
            "provider": r[0],
            "event_count": r[1],
            "min_date": _serialize_value(r[2]),
            "max_date": _serialize_value(r[3]),
        }
        for r in depot_rows
    ]

    link_rows = con.execute(
        """
        SELECT link_type, confidence, COUNT(DISTINCT link_id) AS pair_count
        FROM normalized.transaction_links
        GROUP BY 1, 2
        ORDER BY 1, 2
        """
    ).fetchall()
    links = [{"link_type": r[0], "confidence": r[1], "pair_count": r[2]} for r in link_rows]

    ctx_rows = con.execute(
        """
        SELECT
            rc.doc_type,
            COUNT(*) AS total_count,
            COUNT(DISTINCT l.context_id) AS linked_count
        FROM normalized.receipt_context rc
        LEFT JOIN normalized.transaction_context_links l ON l.context_id = rc.context_id
        GROUP BY 1
        ORDER BY 1
        """
    ).fetchall()
    receipt_context = [
        {"doc_type": r[0], "total_count": r[1], "linked_count": r[2]} for r in ctx_rows
    ]
    unmapped_merchants_count = con.execute(
        "SELECT COUNT(*) FROM analytics.unmapped_merchants"
    ).fetchone()[0]

    result: Dict[str, Any] = {
        "bank_providers": bank_providers,
        "depot_providers": depot_providers,
        "transaction_links": links,
        "receipt_context": receipt_context,
        "unmapped_merchants_count": unmapped_merchants_count,
        "schema": _schema_catalog(con),
        "guidance": [
            "For spending and income analysis, prefer analytics.booked_transactions with WHERE NOT is_internal_transfer AND NOT is_excluded_funding_leg AND NOT is_depot_funding AND NOT is_credit_card_settlement.",
            "Always use effective_date (not booking_date), as some providers like PayPal only supply transaction_date.",
            "Prefer display_merchant (uses merchant_alias from rules.json/annotations.json when set, falling back to counterparty_name) and check context_summary, context_order_id, context_attachment_names, context_gmail_link, and context_gdrive_links for linked email receipts, invoices, PDFs, or refunds. Use analytics.transaction_context_details to inspect all N linked emails and PDF text snippets per transaction individually.",
            "Use analytics.unmapped_merchants to spot cryptic legal/franchisee counterparties missing a merchant_alias or category, and analytics.unmatched_receipts to catch missing refunds or unmatched orders.",
            "Use analytics.monthly_cashflow for native per-currency totals, analytics.recurring_payments (enriched with latest_context_summary / latest_gdrive_link) for utility/contract/subscription audits, analytics.spending_by_category for rule-tagged categories, and analytics.total_net_worth for combined bank/depot/manual net worth.",
            "Consolidated EUR views (analytics.monthly_cashflow_eur_approx, analytics.net_worth_eur_approx) always report has_approximated_fx, approx_share_pct, and fx_disclosure; always communicate any ECB reference-rate approximation clearly to the user.",
            "Amounts are signed DECIMAL values (negative = outflow/expense, positive = inflow/income).",
        ],
    }
    return redact_payload(result, mode=mode)


def get_balances(
    con: duckdb.DuckDBPyConnection,
    provider: Optional[str] = None,
    redact_mode: Optional[str] = None,
) -> Dict[str, Any]:
    mode = _validate_redact_mode(redact_mode)
    if provider:
        rows = con.execute(
            """
            SELECT account_key, provider, product, cash_account_type, balance_type,
                   currency, amount, reference_date, run_date
            FROM analytics.latest_balances
            WHERE provider = ?
            ORDER BY provider, account_key, balance_type
            """,
            [provider],
        ).fetchall()
    else:
        rows = con.execute(
            """
            SELECT account_key, provider, product, cash_account_type, balance_type,
                   currency, amount, reference_date, run_date
            FROM analytics.latest_balances
            ORDER BY provider, account_key, balance_type
            """
        ).fetchall()
    cols = [
        "account_key",
        "provider",
        "product",
        "cash_account_type",
        "balance_type",
        "currency",
        "amount",
        "reference_date",
        "run_date",
    ]
    result = {
        "rows": [{c: _serialize_value(v) for c, v in zip(cols, r)} for r in rows],
        "row_count": len(rows),
    }
    return redact_payload(result, mode=mode)


def get_monthly_cashflow(
    con: duckdb.DuckDBPyConnection,
    from_month: Optional[str] = None,
    to_month: Optional[str] = None,
    include_eur_approx: bool = False,
    redact_mode: Optional[str] = None,
) -> Dict[str, Any]:
    mode = _validate_redact_mode(redact_mode)
    clauses = []
    params: List[Any] = []
    if from_month:
        clauses.append("month >= ?")
        params.append(from_month)
    if to_month:
        clauses.append("month <= ?")
        params.append(to_month)
    where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    sql = f"""
        SELECT month, currency, booked_count, effective_count,
               gross_inflow, gross_outflow,
               effective_income, effective_expense, effective_net
        FROM analytics.monthly_cashflow
        {where}
        ORDER BY month, currency
    """
    rows = con.execute(sql, params).fetchall()
    cols = [
        "month",
        "currency",
        "booked_count",
        "effective_count",
        "gross_inflow",
        "gross_outflow",
        "effective_income",
        "effective_expense",
        "effective_net",
    ]
    result: Dict[str, Any] = {
        "rows": [{c: _serialize_value(v) for c, v in zip(cols, r)} for r in rows],
        "row_count": len(rows),
    }
    if include_eur_approx:
        approx_sql = f"""
            SELECT month, base_currency, effective_count, unconverted_count,
                   effective_income_eur, effective_expense_eur, effective_net_eur,
                   exact_net_eur, approximated_net_eur, has_approximated_fx,
                   approx_share_pct, fx_disclosure
            FROM analytics.monthly_cashflow_eur_approx
            {where}
            ORDER BY month
        """
        a_rows = con.execute(approx_sql, params).fetchall()
        a_cols = [
            "month",
            "base_currency",
            "effective_count",
            "unconverted_count",
            "effective_income_eur",
            "effective_expense_eur",
            "effective_net_eur",
            "exact_net_eur",
            "approximated_net_eur",
            "has_approximated_fx",
            "approx_share_pct",
            "fx_disclosure",
        ]
        result["consolidated_eur_approx"] = [
            {c: _serialize_value(v) for c, v in zip(a_cols, r)} for r in a_rows
        ]
    return redact_payload(result, mode=mode)


def get_depot_summary(
    con: duckdb.DuckDBPyConnection, redact_mode: Optional[str] = None
) -> Dict[str, Any]:
    mode = _validate_redact_mode(redact_mode)
    pos = run_readonly_sql(con, "SELECT * FROM analytics.depot_positions", max_rows=500)
    val = run_readonly_sql(con, "SELECT * FROM analytics.depot_valuation", max_rows=500)
    cash = run_readonly_sql(con, "SELECT * FROM analytics.depot_cash_summary", max_rows=100)
    tax = run_readonly_sql(con, "SELECT * FROM analytics.depot_annual_tax_summary", max_rows=100)
    result = {
        "positions": pos["rows"],
        "valuation": val["rows"],
        "cash_summary": cash["rows"],
        "annual_tax_summary": tax["rows"],
    }
    return redact_payload(result, mode=mode)


def get_recurring_payments(
    con: duckdb.DuckDBPyConnection,
    cadence: Optional[str] = None,
    direction: Optional[str] = None,
    redact_mode: Optional[str] = None,
) -> Dict[str, Any]:
    mode = _validate_redact_mode(redact_mode)
    clauses = []
    params: List[Any] = []
    if cadence:
        clauses.append("cadence = ?")
        params.append(cadence.strip().lower())
    if direction:
        clauses.append("direction = ?")
        params.append(direction.strip().upper())
    where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    sql = f"SELECT * FROM analytics.recurring_payments {where}"
    cursor = con.execute(sql, params)
    cols = [c[0] for c in (cursor.description or [])]
    rows = cursor.fetchall()
    result = {
        "rows": [{c: _serialize_value(v) for c, v in zip(cols, r)} for r in rows],
        "row_count": len(rows),
    }
    return redact_payload(result, mode=mode)


def get_spending_by_category(
    con: duckdb.DuckDBPyConnection,
    from_month: Optional[str] = None,
    to_month: Optional[str] = None,
    redact_mode: Optional[str] = None,
) -> Dict[str, Any]:
    mode = _validate_redact_mode(redact_mode)
    clauses = []
    params: List[Any] = []
    if from_month:
        clauses.append("month >= ?")
        params.append(from_month)
    if to_month:
        clauses.append("month <= ?")
        params.append(to_month)
    where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    sql = f"SELECT * FROM analytics.spending_by_category {where}"
    cursor = con.execute(sql, params)
    cols = [c[0] for c in (cursor.description or [])]
    rows = cursor.fetchall()
    result = {
        "rows": [{c: _serialize_value(v) for c, v in zip(cols, r)} for r in rows],
        "row_count": len(rows),
    }
    return redact_payload(result, mode=mode)


def get_total_net_worth(
    con: duckdb.DuckDBPyConnection,
    include_eur_approx: bool = False,
    redact_mode: Optional[str] = None,
) -> Dict[str, Any]:
    mode = _validate_redact_mode(redact_mode)
    native = run_readonly_sql(con, "SELECT * FROM analytics.total_net_worth", max_rows=500)
    result: Dict[str, Any] = {
        "by_currency_and_component": native["rows"],
        "row_count": native["row_count"],
    }
    if include_eur_approx:
        approx = run_readonly_sql(con, "SELECT * FROM analytics.net_worth_eur_approx", max_rows=10)
        result["consolidated_eur_approx"] = approx["rows"][0] if approx["rows"] else None
    return redact_payload(result, mode=mode)


def get_unmapped_merchants(
    con: duckdb.DuckDBPyConnection,
    limit: int = 50,
    redact_mode: Optional[str] = None,
) -> Dict[str, Any]:
    mode = _validate_redact_mode(redact_mode)
    cap = max(1, min(int(limit), ABSOLUTE_MAX_ROWS))
    cursor = con.execute("SELECT * FROM analytics.unmapped_merchants LIMIT ?", [cap])
    cols = [c[0] for c in (cursor.description or [])]
    rows = cursor.fetchall()
    result = {
        "rows": [{c: _serialize_value(v) for c, v in zip(cols, r)} for r in rows],
        "row_count": len(rows),
    }
    return redact_payload(result, mode=mode)


def get_unmatched_receipts(
    con: duckdb.DuckDBPyConnection,
    doc_type: Optional[str] = None,
    limit: int = 100,
    redact_mode: Optional[str] = None,
) -> Dict[str, Any]:
    mode = _validate_redact_mode(redact_mode)
    cap = max(1, min(int(limit), ABSOLUTE_MAX_ROWS))
    params: List[Any] = []
    where = ""
    if doc_type:
        where = "WHERE doc_type = ?"
        params.append(doc_type.strip().lower())
    params.append(cap)
    cursor = con.execute(f"SELECT * FROM analytics.unmatched_receipts {where} LIMIT ?", params)
    cols = [c[0] for c in (cursor.description or [])]
    rows = cursor.fetchall()
    result = {
        "rows": [{c: _serialize_value(v) for c, v in zip(cols, r)} for r in rows],
        "row_count": len(rows),
    }
    return redact_payload(result, mode=mode)
