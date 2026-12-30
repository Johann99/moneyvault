"""Read-only Tab-Exporter (CSV-Bundle oder optionales Google Sheet) auf Basis von DuckDB."""

import csv
from datetime import datetime, timezone
import os
from pathlib import Path
import secrets
from typing import Any, Callable, Dict, List, Optional, Tuple

import duckdb

from warehouse.query import QueryError, open_readonly, run_readonly_sql, warehouse_overview

SUMMARY_TABS = (
    "data_overview",
    "data_balances",
    "data_cashflow",
    "data_depot_positions",
    "data_depot_tax",
)
FULL_EXTRA_TABS = ("data_transactions",)
ALLOWED_TAB_PREFIX = "data_"
FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")
NUMERIC_COLUMNS = {
    "accounts",
    "events",
    "amount",
    "booked_count",
    "effective_count",
    "gross_inflow",
    "gross_outflow",
    "effective_income",
    "effective_expense",
    "effective_net",
    "total_shares",
    "buy_count",
    "sell_count",
    "income_event_count",
    "total_bought_amount",
    "total_sold_amount",
    "total_distributions",
    "total_fees",
    "total_taxes",
    "event_count",
    "interest_income",
    "dividend_income",
    "tax_refunds",
    "total_buys",
    "total_sells",
    "total_withheld_tax",
    "signed_amount",
}


class ExportError(Exception):
    pass


def sanitize_cell(value: Any, column_name: str = "") -> Any:
    """Neutralizes spreadsheet formula injection (CWE-1236) on untrusted text fields."""
    if value is None:
        return ""
    if isinstance(value, (bool, int, float)):
        return value
    text = value.isoformat() if hasattr(value, "isoformat") else str(value)
    if column_name in NUMERIC_COLUMNS:
        return text
    if text and text[0] in FORMULA_PREFIXES:
        return "'" + text
    return text


def _table_from_records(
    columns: List[str], rows: List[Dict[str, Any]]
) -> Tuple[List[str], List[List[Any]]]:
    matrix = [[sanitize_cell(r.get(col), col) for col in columns] for r in rows]
    return columns, matrix


def build_export_tabs(
    con: duckdb.DuckDBPyConnection,
    include_transactions: bool = False,
    max_transaction_rows: int = 5000,
) -> Dict[str, Tuple[List[str], List[List[Any]]]]:
    """Erzeugt flache, Tabellenkalkulations-freundliche Tabs strikt lesend aus analytics.*."""
    tabs: Dict[str, Tuple[List[str], List[List[Any]]]] = {}
    exported_at = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")

    # 1. data_overview
    ov = warehouse_overview(con)
    ov_cols = ["kind", "provider", "accounts", "events", "min_date", "max_date", "latest_run_date", "exported_at"]
    ov_rows: List[List[Any]] = []
    for bp in ov["bank_providers"]:
        ov_rows.append(
            [
                "bank",
                bp["provider"],
                bp["accounts"],
                bp["booked_tx_count"],
                bp["min_date"] or "",
                bp["max_date"] or "",
                bp["latest_run_date"] or "",
                exported_at,
            ]
        )
    for dp in ov["depot_providers"]:
        ov_rows.append(
            [
                "depot",
                dp["provider"],
                1,
                dp["event_count"],
                dp["min_date"] or "",
                dp["max_date"] or "",
                "",
                exported_at,
            ]
        )
    tabs["data_overview"] = (ov_cols, ov_rows)

    # 2. data_balances (ohne rohe Hashes/Keys)
    bal = run_readonly_sql(
        con,
        """
        SELECT provider, product, cash_account_type, balance_type, currency, amount, reference_date, run_date
        FROM analytics.latest_balances
        ORDER BY provider, product, balance_type
        """,
        max_rows=500,
    )
    tabs["data_balances"] = _table_from_records(bal["columns"], bal["rows"])

    # 3. data_cashflow
    cf = run_readonly_sql(
        con,
        """
        SELECT month, currency, booked_count, effective_count,
               gross_inflow, gross_outflow,
               effective_income, effective_expense, effective_net
        FROM analytics.monthly_cashflow
        ORDER BY month DESC, currency
        """,
        max_rows=500,
    )
    tabs["data_cashflow"] = _table_from_records(cf["columns"], cf["rows"])

    # 4. data_depot_positions
    pos = run_readonly_sql(
        con,
        """
        SELECT provider, symbol, security_name, asset_class, total_shares, is_open,
               buy_count, sell_count, income_event_count,
               total_bought_amount, total_sold_amount, total_distributions,
               total_fees, total_taxes, first_event_date, last_event_date
        FROM analytics.depot_positions
        ORDER BY is_open DESC, symbol
        """,
        max_rows=500,
    )
    tabs["data_depot_positions"] = _table_from_records(pos["columns"], pos["rows"])

    # 5. data_depot_tax
    tax = run_readonly_sql(
        con,
        """
        SELECT year, provider, currency, event_count,
               interest_income, dividend_income, tax_refunds,
               total_buys, total_sells, total_fees, total_withheld_tax
        FROM analytics.depot_annual_tax_summary
        ORDER BY year DESC, provider, currency
        """,
        max_rows=200,
    )
    tabs["data_depot_tax"] = _table_from_records(tax["columns"], tax["rows"])

    # 6. Optional: data_transactions (nur bei --full)
    if include_transactions:
        limit = max(1, min(int(max_transaction_rows), 25000))
        cursor = con.execute(
            """
            SELECT
                t.effective_date,
                t.provider,
                a.product,
                t.signed_amount,
                t.currency,
                t.counterparty_name,
                t.remittance_text,
                t.bank_transaction_code,
                t.is_internal_transfer,
                t.is_excluded_funding_leg,
                t.key_strategy
            FROM analytics.booked_transactions t
            LEFT JOIN normalized.accounts a ON a.account_key = t.account_key
            ORDER BY t.effective_date DESC, t.provider, t.tx_key
            LIMIT ?
            """,
            [limit],
        )
        cols = [c[0] for c in (cursor.description or [])]
        raw_rows = cursor.fetchall()
        matrix = [
            [sanitize_cell(val, col) for col, val in zip(cols, row)]
            for row in raw_rows
        ]
        tabs["data_transactions"] = (cols, matrix)

    return tabs


def export_to_csv_dir(
    tabs: Dict[str, Tuple[List[str], List[List[Any]]]], out_dir: Path
) -> Dict[str, int]:
    """Schreibt jeden Export-Tab als eigene UTF-8-CSV-Datei in ein geschütztes Verzeichnis."""
    os.umask(0o077)
    target = out_dir.expanduser()
    target.mkdir(mode=0o700, parents=True, exist_ok=True)
    if target.is_symlink() or (os.name == "posix" and (target.stat().st_mode & 0o077)):
        raise ExportError("Ausgabeordner prüfen: Rechte 700 erforderlich.")

    written: Dict[str, int] = {}
    for tab_name, (headers, rows) in tabs.items():
        if not tab_name.startswith(ALLOWED_TAB_PREFIX):
            raise ExportError(f"Disallowed tab name: {tab_name}")
        csv_file = target / f"{tab_name}.csv"
        if csv_file.is_symlink():
            raise ExportError(f"Refusing to overwrite symlink: {csv_file.name}")
        tmp = target / f".{tab_name}.{secrets.token_hex(8)}.tmp"
        with tmp.open("x", encoding="utf-8", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(headers)
            writer.writerows(rows)
        if os.name == "posix":
            os.chmod(tmp, 0o600)
        tmp.replace(csv_file)
        written[tab_name] = len(rows)
    return written


def _default_gspread_opener(credentials_path: Path, spreadsheet_id: str):
    if not credentials_path.is_file() or credentials_path.is_symlink():
        raise ExportError("Google credentials file missing or symlink.")
    if os.name == "posix" and (credentials_path.stat().st_mode & 0o077):
        raise ExportError("Google credentials file requires mode 600.")
    try:
        import gspread  # type: ignore
    except ImportError as exc:
        raise ExportError(
            "Optional package 'gspread' is not installed. "
            "Install with: .venv/bin/python -m pip install -r requirements-gsheets.txt"
        ) from exc
    client = gspread.service_account(filename=str(credentials_path))
    return client.open_by_key(spreadsheet_id)


def export_to_gsheets(
    tabs: Dict[str, Tuple[List[str], List[List[Any]]]],
    spreadsheet_id: str,
    credentials_path: Optional[Path] = None,
    opener: Optional[Callable[[Path, str], Any]] = None,
) -> Dict[str, int]:
    """Writes only data_* tabs to a Google Sheet using RAW input mode; user tabs stay untouched."""
    if not (spreadsheet_id or "").strip():
        raise ExportError("Spreadsheet ID is missing.")
    open_fn = opener or _default_gspread_opener
    cred = credentials_path.expanduser() if credentials_path else Path()
    spreadsheet = open_fn(cred, spreadsheet_id.strip())

    existing = {ws.title: ws for ws in spreadsheet.worksheets()}
    updated: Dict[str, int] = {}

    for tab_name, (headers, rows) in tabs.items():
        if not tab_name.startswith(ALLOWED_TAB_PREFIX):
            raise ExportError(f"Security abort: only '{ALLOWED_TAB_PREFIX}*' tabs may be written.")
        payload = [headers] + rows
        num_rows = max(len(payload), 2)
        num_cols = max(len(headers), 1)
        ws = existing.get(tab_name)
        if ws is None:
            ws = spreadsheet.add_worksheet(title=tab_name, rows=num_rows, cols=num_cols)
        else:
            ws.clear()
            if getattr(ws, "row_count", 0) < num_rows or getattr(ws, "col_count", 0) < num_cols:
                ws.resize(rows=num_rows, cols=num_cols)
        ws.update(range_name="A1", values=payload, value_input_option="RAW")
        updated[tab_name] = len(rows)

    return updated


def run_export(
    db_path: str,
    out_dir: Optional[Path] = None,
    spreadsheet_id: Optional[str] = None,
    credentials_path: Optional[Path] = None,
    include_transactions: bool = False,
    max_transaction_rows: int = 5000,
    gsheets_opener: Optional[Callable[[Path, str], Any]] = None,
) -> Dict[str, Any]:
    """Liest das Warehouse im Read-only-Modus und exportiert nach CSV und/oder Google Sheets."""
    if out_dir is None and not spreadsheet_id:
        raise ExportError("Mindestens ein Ziel angeben: --out-dir oder --spreadsheet-id.")
    try:
        con = open_readonly(db_path)
    except QueryError as exc:
        raise ExportError(str(exc)) from None
    try:
        tabs = build_export_tabs(
            con,
            include_transactions=include_transactions,
            max_transaction_rows=max_transaction_rows,
        )
    finally:
        con.close()

    result: Dict[str, Any] = {
        "mode": "full" if include_transactions else "summary_only",
        "tabs": {name: len(rows) for name, (_, rows) in tabs.items()},
    }
    if out_dir is not None:
        result["csv_exported"] = export_to_csv_dir(tabs, out_dir)
    if spreadsheet_id:
        result["gsheets_updated"] = export_to_gsheets(
            tabs,
            spreadsheet_id=spreadsheet_id,
            credentials_path=credentials_path,
            opener=gsheets_opener,
        )
    return result
