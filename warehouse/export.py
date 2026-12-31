"""Read-only Exporter (CSV-Tabs, Google Sheets, Beancount, hledger, Actual/Firefly-CSV)."""

from contextlib import contextmanager
import csv
from datetime import datetime, timezone
from decimal import Decimal
import os
from pathlib import Path
import re
import secrets
import socket
from typing import Any, Callable, Dict, List, Optional, Tuple

import duckdb

from warehouse.query import QueryError, open_readonly, run_readonly_sql, warehouse_overview
from warehouse.redact import VALID_REDACT_MODES, redact_value

DEFAULT_GSHEETS_TIMEOUT = 30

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
    "Amount",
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


def _atomic_write_text(target: Path, content: str) -> None:
    os.umask(0o077)
    resolved = target.expanduser()
    resolved.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if resolved.parent.is_symlink() or (os.name == "posix" and (resolved.parent.stat().st_mode & 0o077)):
        raise ExportError("Ausgabeordner prüfen: Rechte 700 erforderlich.")
    if resolved.is_symlink():
        raise ExportError(f"Refusing to overwrite symlink: {resolved.name}")
    tmp = resolved.parent / f".{resolved.name}.{secrets.token_hex(8)}.tmp"
    with tmp.open("x", encoding="utf-8", newline="") as handle:
        handle.write(content)
    if os.name == "posix":
        os.chmod(tmp, 0o600)
    tmp.replace(resolved)


def _acct_segment(raw: Optional[str], fallback: str = "Main") -> str:
    cleaned = re.sub(r"[^A-Za-z0-9]+", " ", (raw or "").strip()).strip()
    if not cleaned:
        return fallback
    parts = [p[:1].upper() + p[1:] for p in cleaned.split() if p]
    joined = "".join(parts)
    if not joined or not joined[0].isalpha():
        return f"{fallback}{joined}"
    return joined


def build_export_tabs(
    con: duckdb.DuckDBPyConnection,
    include_transactions: bool = False,
    max_transaction_rows: int = 5000,
    redact_mode: Optional[str] = None,
) -> Dict[str, Tuple[List[str], List[List[Any]]]]:
    """Erzeugt flache, Tabellenkalkulations-freundliche Tabs strikt lesend aus analytics.*."""
    if redact_mode is not None and redact_mode not in VALID_REDACT_MODES:
        raise ExportError(f"Ungültiger Redaktionsmodus: {redact_mode!r}")

    tabs: Dict[str, Tuple[List[str], List[List[Any]]]] = {}
    exported_at = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")

    # 1. data_overview
    ov = warehouse_overview(con, redact_mode=redact_mode)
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
        redact_mode=redact_mode,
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
        redact_mode=redact_mode,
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
        redact_mode=redact_mode,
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
        redact_mode=redact_mode,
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
                t.display_merchant,
                t.merchant_alias,
                t.counterparty_name,
                t.remittance_text,
                t.category,
                t.is_tax_relevant,
                t.tags_json,
                t.annotation_note,
                t.context_doc_type,
                t.context_order_id,
                t.context_summary,
                t.context_attachment_names,
                t.context_gmail_link,
                t.context_gdrive_links,
                t.bank_transaction_code,
                t.is_internal_transfer,
                t.is_excluded_funding_leg,
                t.is_depot_funding,
                t.is_credit_card_settlement,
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
        matrix = []
        for row in raw_rows:
            out_row = []
            for col, val in zip(cols, row):
                if redact_mode and isinstance(val, str):
                    val = redact_value(col, val, mode=redact_mode)
                out_row.append(sanitize_cell(val, col))
            matrix.append(out_row)
        tabs["data_transactions"] = (cols, matrix)

    return tabs


def _load_ledger_transactions(
    con: duckdb.DuckDBPyConnection,
    redact_mode: Optional[str] = None,
) -> List[Dict[str, Any]]:
    rows = con.execute(
        """
        SELECT
            t.effective_date,
            t.provider,
            a.product,
            a.cash_account_type,
            t.signed_amount,
            t.currency,
            t.original_amount,
            t.original_currency,
            t.fx_rate,
            COALESCE(t.display_merchant, t.counterparty_name) AS counterparty_name,
            t.remittance_text,
            t.category,
            t.tags_json,
            t.is_tax_relevant,
            t.is_internal_transfer,
            t.is_excluded_funding_leg,
            t.is_depot_funding,
            t.is_credit_card_settlement
        FROM analytics.booked_transactions t
        LEFT JOIN normalized.accounts a ON a.account_key = t.account_key
        WHERE t.effective_date IS NOT NULL
          AND NOT t.is_excluded_funding_leg
        ORDER BY t.effective_date ASC, t.provider ASC, t.tx_key ASC
        """
    ).fetchall()
    keys = (
        "effective_date",
        "provider",
        "product",
        "cash_account_type",
        "signed_amount",
        "currency",
        "original_amount",
        "original_currency",
        "fx_rate",
        "counterparty_name",
        "remittance_text",
        "category",
        "tags_json",
        "is_tax_relevant",
        "is_internal_transfer",
        "is_excluded_funding_leg",
        "is_depot_funding",
        "is_credit_card_settlement",
    )
    records = []
    for row in rows:
        rec = dict(zip(keys, row))
        if redact_mode:
            for col in ("counterparty_name", "remittance_text"):
                if isinstance(rec.get(col), str):
                    rec[col] = redact_value(col, rec[col], mode=redact_mode)
        records.append(rec)
    return records


def render_beancount(
    con: duckdb.DuckDBPyConnection, redact_mode: Optional[str] = None
) -> Tuple[str, int]:
    """Erzeugt ein valides Beancount-Journal aus analytics.booked_transactions."""
    txs = _load_ledger_transactions(con, redact_mode=redact_mode)
    lines: List[str] = [
        '; Generated by MoneyVault (read-only export, PayPal funding legs excluded)',
        'option "title" "MoneyVault Export"',
        'option "operating_currency" "EUR"',
        "",
    ]
    opened: Dict[str, str] = {}
    entries: List[str] = []

    for tx in txs:
        dt = tx["effective_date"].isoformat()
        is_card = (tx.get("cash_account_type") or "").upper() == "CARD"
        root_acct = "Liabilities" if is_card else "Assets"
        acct_name = f"{root_acct}:{_acct_segment(tx['provider'], 'Bank')}:{_acct_segment(tx.get('product'), 'Main')}"
        opened.setdefault(acct_name, dt)

        is_transfer = bool(
            tx["is_internal_transfer"] or tx["is_depot_funding"] or tx["is_credit_card_settlement"]
        )
        amt = Decimal(str(tx["signed_amount"])).quantize(Decimal("0.01"))
        cur = tx["currency"]

        if is_transfer:
            contra = "Equity:Transfers"
        elif amt < 0:
            contra = f"Expenses:{_acct_segment(tx.get('category'), 'Uncategorized')}"
        else:
            contra = f"Income:{_acct_segment(tx.get('category'), 'Uncategorized')}"
        opened.setdefault(contra, dt)

        payee = (tx.get("counterparty_name") or "").replace('"', "'").replace("\n", " ").strip()
        narration = (tx.get("remittance_text") or payee or "Transaction").replace('"', "'").replace("\n", " ").strip()
        tags: List[str] = []
        if is_transfer:
            tags.append("#transfer")
        if tx.get("is_tax_relevant"):
            tags.append("#tax")
        tag_str = (" " + " ".join(tags)) if tags else ""

        entry_lines = [f'{dt} * "{payee}" "{narration}"{tag_str}']
        if tx.get("original_currency") and tx.get("original_amount") is not None:
            rate_note = f" @ {tx['fx_rate']}" if tx.get("fx_rate") is not None else ""
            entry_lines.append(
                f"  ; bank-fx: {tx['original_amount']} {tx['original_currency']}{rate_note}"
            )
        entry_lines.append(f"  {acct_name}  {amt:.2f} {cur}")
        entry_lines.append(f"  {contra}  {-amt:.2f} {cur}")
        entries.append("\n".join(entry_lines))

    for acct_name in sorted(opened):
        lines.append(f"{opened[acct_name]} open {acct_name}")
    if opened:
        lines.append("")
    lines.extend(entry + "\n" for entry in entries)
    return "\n".join(lines).rstrip() + "\n", len(txs)


def render_hledger(
    con: duckdb.DuckDBPyConnection, redact_mode: Optional[str] = None
) -> Tuple[str, int]:
    """Erzeugt ein valides hledger-/Ledger-Journal aus analytics.booked_transactions."""
    txs = _load_ledger_transactions(con, redact_mode=redact_mode)
    lines: List[str] = [
        "; Generated by MoneyVault (read-only export, PayPal funding legs excluded)",
        "",
    ]
    for tx in txs:
        dt = tx["effective_date"].isoformat()
        is_card = (tx.get("cash_account_type") or "").upper() == "CARD"
        root_acct = "liabilities" if is_card else "assets"
        acct_name = f"{root_acct}:{_acct_segment(tx['provider'], 'Bank').lower()}:{_acct_segment(tx.get('product'), 'Main').lower()}"

        is_transfer = bool(
            tx["is_internal_transfer"] or tx["is_depot_funding"] or tx["is_credit_card_settlement"]
        )
        amt = Decimal(str(tx["signed_amount"])).quantize(Decimal("0.01"))
        cur = tx["currency"]

        if is_transfer:
            contra = "equity:transfers"
        elif amt < 0:
            contra = f"expenses:{_acct_segment(tx.get('category'), 'Uncategorized').lower()}"
        else:
            contra = f"income:{_acct_segment(tx.get('category'), 'Uncategorized').lower()}"

        payee = (tx.get("counterparty_name") or "").replace("\n", " ").strip()
        note = (tx.get("remittance_text") or "").replace("\n", " ").strip()
        header_desc = f"{payee} | {note}".strip(" |") or "Transaction"

        comment_tags = []
        if is_transfer:
            comment_tags.append("transfer:true")
        if tx.get("is_tax_relevant"):
            comment_tags.append("tax:true")
        if tx.get("original_currency") and tx.get("original_amount") is not None:
            comment_tags.append(f"orig:{tx['original_amount']} {tx['original_currency']}")
        comment = ("  ; " + ", ".join(comment_tags)) if comment_tags else ""

        lines.append(f"{dt} * {header_desc}{comment}")
        lines.append(f"    {acct_name}    {amt:.2f} {cur}")
        lines.append(f"    {contra}    {-amt:.2f} {cur}")
        lines.append("")

    return "\n".join(lines).rstrip() + "\n", len(txs)


def export_budget_csv(
    con: duckdb.DuckDBPyConnection,
    out_file: Path,
    include_transfers: bool = False,
    redact_mode: Optional[str] = None,
) -> Dict[str, Any]:
    """Exportiert eine bereinigte CSV kompatibel mit Actual Budget / Firefly III."""
    txs = _load_ledger_transactions(con, redact_mode=redact_mode)
    headers = ["Date", "Payee", "Notes", "Category", "Amount", "Currency", "Account", "Tags"]
    rows_out: List[List[Any]] = []
    for tx in txs:
        is_transfer = bool(
            tx["is_internal_transfer"] or tx["is_depot_funding"] or tx["is_credit_card_settlement"]
        )
        if is_transfer and not include_transfers:
            continue
        tags = []
        if is_transfer:
            tags.append("transfer")
        if tx.get("is_tax_relevant"):
            tags.append("tax")
        acct_label = f"{tx['provider']} - {tx.get('product') or 'Main'}"
        rows_out.append(
            [
                sanitize_cell(tx["effective_date"].isoformat(), "Date"),
                sanitize_cell(tx.get("counterparty_name") or "", "Payee"),
                sanitize_cell(tx.get("remittance_text") or "", "Notes"),
                sanitize_cell(tx.get("category") or ("Transfer" if is_transfer else ""), "Category"),
                sanitize_cell(f"{Decimal(str(tx['signed_amount'])):.2f}", "Amount"),
                sanitize_cell(tx["currency"], "Currency"),
                sanitize_cell(acct_label, "Account"),
                sanitize_cell(",".join(tags), "Tags"),
            ]
        )

    import io

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(headers)
    writer.writerows(rows_out)
    _atomic_write_text(out_file, buf.getvalue())
    return {"format": "budget_csv", "file": str(out_file), "rows_exported": len(rows_out)}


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


@contextmanager
def _ipv4_only_context():
    """Temporarily forces IPv4 (AF_INET) for Google Sheets HTTP calls on flaky IPv6 hosts."""
    orig_getaddrinfo = socket.getaddrinfo
    urllib3_conn = None
    orig_allowed_gai = None
    try:
        import urllib3.util.connection as urllib3_conn  # type: ignore

        orig_allowed_gai = getattr(urllib3_conn, "allowed_gai_family", None)
        if orig_allowed_gai is not None:
            urllib3_conn.allowed_gai_family = lambda: socket.AF_INET
    except ImportError:
        urllib3_conn = None

    def _ipv4_getaddrinfo(host, port, family=0, type=0, proto=0, flags=0):
        effective_family = socket.AF_INET if family in (0, socket.AF_UNSPEC) else family
        return orig_getaddrinfo(host, port, effective_family, type, proto, flags)

    socket.getaddrinfo = _ipv4_getaddrinfo
    try:
        yield
    finally:
        socket.getaddrinfo = orig_getaddrinfo
        if urllib3_conn is not None and orig_allowed_gai is not None:
            urllib3_conn.allowed_gai_family = orig_allowed_gai


def _validate_timeout(timeout: int) -> int:
    try:
        value = int(timeout)
    except (TypeError, ValueError) as exc:
        raise ExportError("Timeout must be a positive integer (seconds).") from exc
    if value <= 0:
        raise ExportError("Timeout must be a positive integer (seconds).")
    return value


def _default_gspread_opener(
    credentials_path: Path,
    spreadsheet_id: str,
    timeout: int = DEFAULT_GSHEETS_TIMEOUT,
):
    valid_timeout = _validate_timeout(timeout)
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
    if hasattr(client, "set_timeout"):
        client.set_timeout(valid_timeout)
    return client.open_by_key(spreadsheet_id)


def export_to_gsheets(
    tabs: Dict[str, Tuple[List[str], List[List[Any]]]],
    spreadsheet_id: str,
    credentials_path: Optional[Path] = None,
    opener: Optional[Callable[[Path, str], Any]] = None,
    timeout: int = DEFAULT_GSHEETS_TIMEOUT,
    ipv4_only: bool = False,
) -> Dict[str, int]:
    """Writes only data_* tabs to a Google Sheet using RAW input mode; user tabs stay untouched."""
    if not (spreadsheet_id or "").strip():
        raise ExportError("Spreadsheet ID is missing.")
    valid_timeout = _validate_timeout(timeout)
    cred = credentials_path.expanduser() if credentials_path else Path()

    def _run_upload() -> Dict[str, int]:
        if opener is not None:
            spreadsheet = opener(cred, spreadsheet_id.strip())
        else:
            spreadsheet = _default_gspread_opener(cred, spreadsheet_id.strip(), timeout=valid_timeout)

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

    if ipv4_only:
        with _ipv4_only_context():
            return _run_upload()
    return _run_upload()


def run_export(
    db_path: str,
    out_dir: Optional[Path] = None,
    spreadsheet_id: Optional[str] = None,
    credentials_path: Optional[Path] = None,
    include_transactions: bool = False,
    max_transaction_rows: int = 5000,
    gsheets_opener: Optional[Callable[[Path, str], Any]] = None,
    redact_mode: Optional[str] = None,
    export_format: str = "tabs",
    out_file: Optional[Path] = None,
    include_transfers: bool = False,
    timeout: int = DEFAULT_GSHEETS_TIMEOUT,
    ipv4_only: bool = False,
) -> Dict[str, Any]:
    """Liest das Warehouse im Read-only-Modus und exportiert im gewünschten Format."""
    if redact_mode is not None and redact_mode not in VALID_REDACT_MODES:
        raise ExportError(f"Ungültiger Redaktionsmodus: {redact_mode!r}")

    if export_format in ("beancount", "hledger", "budget-csv"):
        if out_file is None:
            raise ExportError(f"Format '{export_format}' erfordert --out-file.")
        try:
            con = open_readonly(db_path)
        except QueryError as exc:
            raise ExportError(str(exc)) from None
        try:
            if export_format == "beancount":
                content, count = render_beancount(con, redact_mode=redact_mode)
                _atomic_write_text(out_file, content)
                return {"format": "beancount", "file": str(out_file), "transactions_exported": count}
            if export_format == "hledger":
                content, count = render_hledger(con, redact_mode=redact_mode)
                _atomic_write_text(out_file, content)
                return {"format": "hledger", "file": str(out_file), "transactions_exported": count}
            return export_budget_csv(
                con, out_file, include_transfers=include_transfers, redact_mode=redact_mode
            )
        finally:
            con.close()

    if export_format != "tabs":
        raise ExportError(f"Unbekanntes Exportformat: {export_format!r}")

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
            redact_mode=redact_mode,
        )
    finally:
        con.close()

    result: Dict[str, Any] = {
        "mode": "full" if include_transactions else "summary_only",
        "tabs": {name: len(rows) for name, (_, rows) in tabs.items()},
    }
    if redact_mode:
        result["redaction_mode"] = redact_mode
    if out_dir is not None:
        result["csv_exported"] = export_to_csv_dir(tabs, out_dir)
    if spreadsheet_id:
        result["gsheets_updated"] = export_to_gsheets(
            tabs,
            spreadsheet_id=spreadsheet_id,
            credentials_path=credentials_path,
            opener=gsheets_opener,
            timeout=timeout,
            ipv4_only=ipv4_only,
        )
    return result
