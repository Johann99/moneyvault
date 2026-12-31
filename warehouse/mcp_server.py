"""Lokaler, strikt lesender MCP-Server (JSON-RPC 2.0 über stdio) für beliebige LLM-Clients.

Öffnet warehouse.duckdb je Abfrage mit read_only=True und enable_external_access=False,
sodass weder Schreibzugriffe noch Zugriffe auf lokale Schlüssel oder Sitzungsdateien möglich sind.
Unterstützt Tools, Resources, kuratierte Prompts und optionalen PII-Redaktionsmodus (--redact).
"""

import argparse
import json
from pathlib import Path
import sys
from typing import Any, Dict, List, Optional

from warehouse.annotations import save_transaction_annotation, upsert_merchant_rule
from warehouse.config import default_base_dir
from warehouse.ingest import WarehouseError
from warehouse.query import (
    DEFAULT_MAX_ROWS,
    QueryError,
    get_balances,
    get_depot_summary,
    get_monthly_cashflow,
    get_recurring_payments,
    get_spending_by_category,
    get_total_net_worth,
    open_readonly,
    run_readonly_sql,
    warehouse_overview,
)

SERVER_INFO = {"name": "moneyvault", "version": "0.2.0"}
DEFAULT_PROTOCOL_VERSION = "2024-11-05"

TOOLS = [
    {
        "name": "warehouse_overview",
        "description": (
            "Returns connected providers, date ranges, link counts, and the complete DuckDB schema "
            "(analytics, normalized, raw). Call this first before writing custom SQL."
        ),
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "run_sql",
        "description": (
            "Executes a single strictly read-only SQL query (SELECT/WITH/DESCRIBE/SHOW/EXPLAIN) "
            "against the local finance warehouse."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "sql": {"type": "string", "description": "Single read-only SQL query"},
                "max_rows": {
                    "type": "integer",
                    "description": "Maximum rows to return (default 200, max 1000)",
                    "minimum": 1,
                    "maximum": 1000,
                },
            },
            "required": ["sql"],
            "additionalProperties": False,
        },
    },
    {
        "name": "get_balances",
        "description": "Returns latest account balances from analytics.latest_balances.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "provider": {"type": "string", "description": "Optional provider name filter"}
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "get_monthly_cashflow",
        "description": (
            "Returns monthly income, expenses, and net cashflow from analytics.monthly_cashflow "
            "(strictly native per currency, excluding internal transfers, PayPal funding legs, "
            "depot transfers, and credit card settlements). Set include_eur_approx=true to also "
            "retrieve consolidated EUR figures with explicit FX approximation disclosure."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "from_month": {"type": "string", "description": "Start month (YYYY-MM)"},
                "to_month": {"type": "string", "description": "End month (YYYY-MM)"},
                "include_eur_approx": {
                    "type": "boolean",
                    "description": "Include consolidated EUR view with explicit ECB approximation disclosure",
                },
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "get_depot_summary",
        "description": (
            "Returns brokerage positions, optional market valuation, derived cash summary, and "
            "annual tax summary from analytics.depot_* views."
        ),
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "get_recurring_payments",
        "description": (
            "Returns deterministically detected recurring payments/subscriptions with cadence, "
            "average amount, spread, and estimated annual cost from analytics.recurring_payments."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "cadence": {
                    "type": "string",
                    "description": "Optional filter: weekly, biweekly, monthly, bimonthly, quarterly, semiannual, yearly, irregular",
                },
                "direction": {
                    "type": "string",
                    "description": "Optional filter: DBIT (outflows) or CRDT (inflows)",
                },
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "get_spending_by_category",
        "description": (
            "Returns monthly income/expense breakdown by rule-assigned or manual category from "
            "analytics.spending_by_category."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "from_month": {"type": "string", "description": "Start month (YYYY-MM)"},
                "to_month": {"type": "string", "description": "End month (YYYY-MM)"},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "get_total_net_worth",
        "description": (
            "Returns total net worth broken down natively by currency and component (bank, depot_cash, "
            "depot_securities, manual_asset, manual_liability). Set include_eur_approx=true to also "
            "include consolidated EUR summary with explicit FX disclosure."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "include_eur_approx": {
                    "type": "boolean",
                    "description": "Include consolidated EUR total with explicit FX approximation disclosure",
                }
            },
            "additionalProperties": False,
        },
    },
]

ANNOTATION_TOOLS = [
    {
        "name": "annotate_transaction",
        "description": (
            "Opt-in non-destructive write-back: flags a booked transaction in local annotations.json "
            "(e.g. is_tax_relevant=true for Werbungskosten, category, merchant_alias, tags, note) "
            "and refreshes analytics.booked_transactions. Never modifies raw or normalized bank records."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "tx_key": {"type": "string", "description": "Target transaction tx_key from analytics.booked_transactions"},
                "category": {"type": "string", "description": "Spending/income category (e.g. 'Work Expenses', 'Groceries')"},
                "merchant_alias": {"type": "string", "description": "Human-readable merchant name override"},
                "tags": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "List of tags (e.g. ['werbungskosten', 'homeoffice'])",
                },
                "note": {"type": "string", "description": "Short rationale or admin note"},
                "is_tax_relevant": {"type": "boolean", "description": "Mark transaction as tax-relevant"},
            },
            "required": ["tx_key"],
            "additionalProperties": False,
        },
    },
    {
        "name": "upsert_merchant_rule",
        "description": (
            "Opt-in non-destructive write-back: creates or updates a reusable rule in local rules.json "
            "(e.g. mapping cryptic counterparty names to merchant_alias + category + tax flags) "
            "and refreshes analytics views immediately."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "Unique rule name (e.g. 'rewe_local_franchisee')"},
                "match": {
                    "type": "object",
                    "description": "Match criteria (counterparty_contains, remittance_contains, text_contains, regex, provider, direction, min_amount, max_amount)",
                },
                "set": {
                    "type": "object",
                    "description": "Target fields (merchant_alias, category, tags, note, is_tax_relevant)",
                },
                "continue_matching": {"type": "boolean", "description": "Allow subsequent rules to also apply"},
            },
            "required": ["name", "match", "set"],
            "additionalProperties": False,
        },
    },
]

RESOURCES = [
    {
        "uri": "finance://schema",
        "name": "MoneyVault DuckDB Schema & Overview",
        "description": "Self-describing data contract for all analytics, normalized, and raw tables.",
        "mimeType": "application/json",
    }
]

PROMPTS: List[Dict[str, Any]] = [
    {
        "name": "monthly-review",
        "description": "Summarize cleaned monthly income, spending, savings rate, categories, and anomalies.",
        "arguments": [
            {"name": "month", "description": "Optional target month (YYYY-MM)", "required": False}
        ],
    },
    {
        "name": "subscription-audit",
        "description": "Find all recurring subscriptions, memberships, and fixed contracts with annual cost.",
        "arguments": [],
    },
    {
        "name": "tax-prep-de",
        "description": "Prepare German tax summary: dividends, interest, withheld tax, and tax-relevant expenses.",
        "arguments": [
            {"name": "year", "description": "Tax year (YYYY), e.g. 2026", "required": False}
        ],
    },
    {
        "name": "net-worth-check",
        "description": "Summarize total net worth across banks, depots (with valuation), and manual assets/liabilities.",
        "arguments": [],
    },
    {
        "name": "refund-check",
        "description": "List recent online purchases and check whether expected refunds have arrived.",
        "arguments": [
            {"name": "days", "description": "Lookback window in days (default 60)", "required": False}
        ],
    },
    {
        "name": "fx-fee-audit",
        "description": "Inspect foreign-currency card/bank transactions and recorded bank exchange rates.",
        "arguments": [],
    },
    {
        "name": "resolve-merchants",
        "description": "Identify cryptic bank counterparties (e.g. franchisee names) and draft rules.json entries with merchant_alias and category.",
        "arguments": [
            {"name": "limit", "description": "Max unmapped merchants to inspect (default 30)", "required": False}
        ],
    },
]


def _render_prompt(name: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
    if name == "monthly-review":
        month = arguments.get("month")
        scope = f"for {month}" if month else "for the most recent complete months"
        text = (
            f"Call warehouse_overview, get_monthly_cashflow, and get_spending_by_category {scope}. "
            "Summarize true income, true expenses, savings rate, top spending categories, and highlight "
            "unusual spikes. Exclude internal transfers, PayPal funding legs, depot transfers, and "
            "credit card settlements. Keep currencies separate unless explicitly disclosing FX approximations."
        )
    elif name == "subscription-audit":
        text = (
            "Call get_recurring_payments with direction='DBIT'. Group recurring charges into utilities "
            "(electricity, gas, internet, mobile), insurance, and subscriptions/memberships. Show cadence, "
            "average charge, estimated annual cost, any linked contract/invoice context "
            "(latest_context_summary, latest_gmail_link, latest_gdrive_link), and flag price increases "
            "(high amount_spread_pct) or overpriced contracts worth switching."
        )
    elif name == "tax-prep-de":
        year = arguments.get("year") or "the last full calendar year"
        text = (
            f"Prepare a structured tax checklist for {year}. Call get_depot_summary (annual_tax_summary) "
            "for interest, dividends, fees, and withheld taxes. Then run_sql on analytics.booked_transactions "
            "(including display_merchant, context_summary, context_attachment_names, context_gmail_link, "
            "and context_gdrive_links) for bookings marked is_tax_relevant=TRUE as well as potential "
            "work expenses (Werbungskosten), donations (Spenden), and deductible insurance, excluding "
            "internal transfers and funding legs. If annotate_transaction is enabled, offer to flag confirmed items."
        )
    elif name == "net-worth-check":
        text = (
            "Call get_total_net_worth (with include_eur_approx=true) and get_depot_summary. Present assets "
            "and liabilities grouped by component (bank, depot_cash, depot_securities, manual_asset, "
            "manual_liability). Explicitly note any open depot positions missing a market price and always "
            "state the fx_disclosure if reference FX rates were used."
        )
    elif name == "refund-check":
        try:
            days = max(1, min(int(arguments.get("days") or 60), 3650))
        except (TypeError, ValueError):
            days = 60
        text = (
            f"Use run_sql on analytics.booked_transactions for the last {days} days (excluding internal "
            "transfers, PayPal funding legs, depot transfers, and credit card settlements) to list online "
            "shopping outflows (including display_merchant and context_summary) and match them against "
            "incoming refunds from the same merchants. Also query analytics.unmatched_receipts "
            "WHERE doc_type IN ('refund', 'return') to highlight expected refunds not yet booked on any bank account."
        )
    elif name == "fx-fee-audit":
        text = (
            "Use run_sql on analytics.booked_transactions WHERE original_currency IS NOT NULL OR "
            "currency <> 'EUR' to review foreign-currency transactions, compare recorded bank fx_rate "
            "and original_amount against booked signed_amount, and summarize total foreign-currency spend."
        )
    elif name == "resolve-merchants":
        try:
            limit = max(1, min(int(arguments.get("limit") or 30), 200))
        except (TypeError, ValueError):
            limit = 30
        text = (
            f"Use run_sql to query `SELECT * FROM analytics.unmapped_merchants LIMIT {limit}`. "
            "For each cryptic legal or franchisee counterparty name (for example local grocery franchisees, "
            "payment processors, or abbreviated POS terminals), infer the likely human-readable brand name "
            "(merchant_alias) and spending category based on the counterparty_name, sample_remittance, and amounts. "
            "Mark uncertain guesses clearly and ask the user to confirm them. Output a clean JSON snippet compatible "
            "with ~/.config/moneyvault/rules.json using `match.counterparty_contains` and `set.merchant_alias` + `set.category`."
        )
    else:
        raise QueryError(f"Unbekannter Prompt: {name}")

    return {
        "description": next(p["description"] for p in PROMPTS if p["name"] == name),
        "messages": [{"role": "user", "content": {"type": "text", "text": text}}],
    }


def _call_tool(
    db_path: str,
    name: str,
    arguments: Dict[str, Any],
    redact_mode: Optional[str] = None,
    allow_annotations: bool = False,
    rules_path: Optional[Path] = None,
    annotations_path: Optional[Path] = None,
) -> Dict[str, Any]:
    if name in ("annotate_transaction", "upsert_merchant_rule"):
        if not allow_annotations:
            raise QueryError(
                "Annotation write-back is disabled (read-only mode). Start MCP server with --allow-annotations to opt in."
            )
        db_dir = Path(db_path).expanduser().parent
        eff_rules = rules_path or (db_dir / "rules.json")
        eff_ann = annotations_path or (db_dir / "annotations.json")
        try:
            if name == "annotate_transaction":
                res = save_transaction_annotation(
                    db_path=db_path,
                    annotations_path=eff_ann,
                    tx_key=arguments.get("tx_key"),
                    category=arguments.get("category"),
                    merchant_alias=arguments.get("merchant_alias"),
                    tags=arguments.get("tags"),
                    note=arguments.get("note"),
                    is_tax_relevant=arguments.get("is_tax_relevant"),
                    rules_path=eff_rules,
                )
            else:
                res = upsert_merchant_rule(
                    db_path=db_path,
                    rules_path=eff_rules,
                    name=arguments.get("name"),
                    match=arguments.get("match"),
                    set_values=arguments.get("set"),
                    continue_matching=bool(arguments.get("continue_matching", False)),
                    annotations_path=eff_ann,
                )
            if redact_mode:
                if "annotations_file" in res:
                    res["annotations_file"] = Path(res["annotations_file"]).name
                if "rules_file" in res:
                    res["rules_file"] = Path(res["rules_file"]).name
                res["redaction_mode"] = redact_mode
            return res
        except WarehouseError as exc:
            raise QueryError(str(exc)) from None

    con = open_readonly(db_path)
    try:
        if name == "warehouse_overview":
            return warehouse_overview(con, redact_mode=redact_mode)
        if name == "run_sql":
            sql = arguments.get("sql")
            max_rows = arguments.get("max_rows", DEFAULT_MAX_ROWS)
            return run_readonly_sql(con, sql, max_rows=max_rows, redact_mode=redact_mode)
        if name == "get_balances":
            return get_balances(con, provider=arguments.get("provider"), redact_mode=redact_mode)
        if name == "get_monthly_cashflow":
            return get_monthly_cashflow(
                con,
                from_month=arguments.get("from_month"),
                to_month=arguments.get("to_month"),
                include_eur_approx=bool(arguments.get("include_eur_approx", False)),
                redact_mode=redact_mode,
            )
        if name == "get_depot_summary":
            return get_depot_summary(con, redact_mode=redact_mode)
        if name == "get_recurring_payments":
            return get_recurring_payments(
                con,
                cadence=arguments.get("cadence"),
                direction=arguments.get("direction"),
                redact_mode=redact_mode,
            )
        if name == "get_spending_by_category":
            return get_spending_by_category(
                con,
                from_month=arguments.get("from_month"),
                to_month=arguments.get("to_month"),
                redact_mode=redact_mode,
            )
        if name == "get_total_net_worth":
            return get_total_net_worth(
                con,
                include_eur_approx=bool(arguments.get("include_eur_approx", False)),
                redact_mode=redact_mode,
            )
        raise QueryError(f"Unbekanntes Tool: {name}")
    finally:
        con.close()


def handle_request(
    db_path: str,
    message: Dict[str, Any],
    redact_mode: Optional[str] = None,
    allow_annotations: bool = False,
    rules_path: Optional[Path] = None,
    annotations_path: Optional[Path] = None,
) -> Optional[Dict[str, Any]]:
    """Verarbeitet eine einzelne MCP-JSON-RPC-2.0-Nachricht und gibt die Antwort zurück."""
    method = message.get("method")
    msg_id = message.get("id")
    params = message.get("params") or {}

    # Benachrichtigungen ohne id werden nicht beantwortet
    if msg_id is None:
        return None

    def ok(result: Any) -> Dict[str, Any]:
        return {"jsonrpc": "2.0", "id": msg_id, "result": result}

    def err(code: int, text: str) -> Dict[str, Any]:
        return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": code, "message": text}}

    if method == "initialize":
        proto = params.get("protocolVersion") or DEFAULT_PROTOCOL_VERSION
        return ok(
            {
                "protocolVersion": proto,
                "capabilities": {"tools": {}, "resources": {}, "prompts": {}},
                "serverInfo": SERVER_INFO,
            }
        )

    if method == "ping":
        return ok({})

    if method == "tools/list":
        exposed = list(TOOLS) + (list(ANNOTATION_TOOLS) if allow_annotations else [])
        return ok({"tools": exposed})

    if method == "tools/call":
        name = params.get("name")
        args = params.get("arguments") or {}
        if not isinstance(name, str) or not isinstance(args, dict):
            return err(-32602, "Ungültige Parameter für tools/call.")
        try:
            payload = _call_tool(
                db_path,
                name,
                args,
                redact_mode=redact_mode,
                allow_annotations=allow_annotations,
                rules_path=rules_path,
                annotations_path=annotations_path,
            )
            return ok(
                {
                    "content": [
                        {"type": "text", "text": json.dumps(payload, ensure_ascii=False, indent=2)}
                    ],
                    "isError": False,
                }
            )
        except QueryError as exc:
            return ok(
                {
                    "content": [{"type": "text", "text": str(exc)}],
                    "isError": True,
                }
            )

    if method == "resources/list":
        return ok({"resources": RESOURCES})

    if method == "resources/read":
        uri = params.get("uri")
        if uri != "finance://schema":
            return err(-32602, f"Unbekannte Resource-URI: {uri}")
        try:
            payload = _call_tool(db_path, "warehouse_overview", {}, redact_mode=redact_mode)
        except QueryError as exc:
            return err(-32000, str(exc))
        return ok(
            {
                "contents": [
                    {
                        "uri": uri,
                        "mimeType": "application/json",
                        "text": json.dumps(payload, ensure_ascii=False, indent=2),
                    }
                ]
            }
        )

    if method == "prompts/list":
        return ok({"prompts": PROMPTS})

    if method == "prompts/get":
        name = params.get("name")
        args = params.get("arguments") or {}
        if not isinstance(name, str) or not isinstance(args, dict):
            return err(-32602, "Ungültige Parameter für prompts/get.")
        try:
            return ok(_render_prompt(name, args))
        except QueryError as exc:
            return err(-32602, str(exc))

    return err(-32601, f"Unbekannte Methode: {method}")


def serve_stdio(
    db_path: str,
    stdin=None,
    stdout=None,
    redact_mode: Optional[str] = None,
    allow_annotations: bool = False,
    rules_path: Optional[Path] = None,
    annotations_path: Optional[Path] = None,
) -> int:
    in_stream = stdin or sys.stdin
    out_stream = stdout or sys.stdout
    for raw_line in in_stream:
        line = raw_line.strip()
        if not line:
            continue
        try:
            message = json.loads(line)
        except json.JSONDecodeError:
            response = {
                "jsonrpc": "2.0",
                "id": None,
                "error": {"code": -32700, "message": "Ungültiges JSON."},
            }
        else:
            response = handle_request(
                db_path,
                message,
                redact_mode=redact_mode,
                allow_annotations=allow_annotations,
                rules_path=rules_path,
                annotations_path=annotations_path,
            )
        if response is not None:
            out_stream.write(json.dumps(response, ensure_ascii=False) + "\n")
            out_stream.flush()
    return 0


def main() -> int:
    base = default_base_dir()
    default_db = str(base / "warehouse.duckdb")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", default=default_db, help="Pfad zur lokalen DuckDB-Datei")
    parser.add_argument(
        "--redact",
        action="store_true",
        help="Optionaler Privacy-Modus: maskiert IBANs, Kontonummern, Hashes und E-Mails",
    )
    parser.add_argument(
        "--redact-strict",
        action="store_true",
        help="Strenger Privacy-Modus: pseudonymisiert zusätzlich Gegenpartei-Namen und entfernt Verwendungszwecke",
    )
    parser.add_argument(
        "--allow-annotations",
        action="store_true",
        help="Opt-in: enables annotate_transaction and upsert_merchant_rule tools (writes only to annotations.json/rules.json)",
    )
    parser.add_argument(
        "--rules-file",
        type=Path,
        help="Optional path to rules.json when --allow-annotations is enabled",
    )
    parser.add_argument(
        "--annotations-file",
        type=Path,
        help="Optional path to annotations.json when --allow-annotations is enabled",
    )
    args = parser.parse_args()
    mode = "strict" if args.redact_strict else ("standard" if args.redact else None)
    return serve_stdio(
        args.db,
        redact_mode=mode,
        allow_annotations=args.allow_annotations,
        rules_path=args.rules_file,
        annotations_path=args.annotations_file,
    )


if __name__ == "__main__":
    raise SystemExit(main())
