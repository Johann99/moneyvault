"""Strictly read-only CLI to query the local DuckDB warehouse (for users, scripts, and LLMs)."""

import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from warehouse.config import default_base_dir  # noqa: E402
from warehouse.query import (  # noqa: E402
    DEFAULT_MAX_ROWS,
    QueryError,
    get_balances,
    get_depot_summary,
    get_monthly_cashflow,
    get_recurring_payments,
    get_spending_by_category,
    get_total_net_worth,
    get_unmapped_merchants,
    get_unmatched_receipts,
    open_readonly,
    run_readonly_sql,
    warehouse_overview,
)


def main() -> int:
    default_db = str(default_base_dir() / "warehouse.duckdb")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", default=default_db, help="Path to local DuckDB file")
    parser.add_argument(
        "--redact",
        action="store_true",
        help="Optional PII redaction (masks IBANs, account hashes, emails, long refs)",
    )
    parser.add_argument(
        "--redact-strict",
        action="store_true",
        help="Strict PII redaction (also pseudonymizes counterparty names and strips remittance text)",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("overview", help="Show connected providers, date ranges, links, and schema")

    p_bal = sub.add_parser("balances", help="Show latest account balances")
    p_bal.add_argument("--provider", help="Optional provider name filter")

    p_cf = sub.add_parser("cashflow", help="Show cleaned monthly income, expenses, and net cashflow")
    p_cf.add_argument("--from", dest="from_month", help="Start month (YYYY-MM)")
    p_cf.add_argument("--to", dest="to_month", help="End month (YYYY-MM)")
    p_cf.add_argument(
        "--eur-approx",
        action="store_true",
        help="Include consolidated EUR summary with explicit FX approximation disclosure",
    )

    sub.add_parser("depot", help="Show depot positions, valuation, cash summary, and annual tax summary")

    p_rec = sub.add_parser("recurring", help="Show deterministically detected recurring payments/subscriptions")
    p_rec.add_argument("--cadence", help="Filter by cadence (monthly, quarterly, yearly, ...)")
    p_rec.add_argument("--direction", choices=["DBIT", "CRDT"], help="Filter by direction")

    p_cat = sub.add_parser("categories", help="Show monthly spending/income by rule-assigned category")
    p_cat.add_argument("--from", dest="from_month", help="Start month (YYYY-MM)")
    p_cat.add_argument("--to", dest="to_month", help="End month (YYYY-MM)")

    p_nw = sub.add_parser("net-worth", help="Show total net worth (bank + depot + manual assets/liabilities)")
    p_nw.add_argument(
        "--eur-approx",
        action="store_true",
        help="Include consolidated EUR total with explicit FX approximation disclosure",
    )

    p_unm = sub.add_parser("unmapped-merchants", help="Show top counterparties missing category and merchant_alias")
    p_unm.add_argument("--limit", type=int, default=50, help="Maximum rows (default 50)")

    p_rc = sub.add_parser("unmatched-receipts", help="Show email receipts/refunds not linked to a booked transaction")
    p_rc.add_argument("--doc-type", help="Optional filter (refund, return, order, invoice, subscription, ...)")
    p_rc.add_argument("--limit", type=int, default=100, help="Maximum rows (default 100)")

    p_sql = sub.add_parser("sql", help="Execute a single read-only SQL query")
    p_sql.add_argument("query", help="SELECT/WITH/DESCRIBE/SHOW/EXPLAIN query")
    p_sql.add_argument("--max-rows", type=int, default=DEFAULT_MAX_ROWS, help="Maximum rows (1..1000)")

    args = parser.parse_args()
    redact_mode = "strict" if args.redact_strict else ("standard" if args.redact else None)
    con = open_readonly(args.db)
    try:
        if args.command == "overview":
            result = warehouse_overview(con, redact_mode=redact_mode)
        elif args.command == "balances":
            result = get_balances(con, provider=args.provider, redact_mode=redact_mode)
        elif args.command == "cashflow":
            result = get_monthly_cashflow(
                con,
                from_month=args.from_month,
                to_month=args.to_month,
                include_eur_approx=args.eur_approx,
                redact_mode=redact_mode,
            )
        elif args.command == "depot":
            result = get_depot_summary(con, redact_mode=redact_mode)
        elif args.command == "recurring":
            result = get_recurring_payments(
                con, cadence=args.cadence, direction=args.direction, redact_mode=redact_mode
            )
        elif args.command == "categories":
            result = get_spending_by_category(
                con, from_month=args.from_month, to_month=args.to_month, redact_mode=redact_mode
            )
        elif args.command == "net-worth":
            result = get_total_net_worth(
                con, include_eur_approx=args.eur_approx, redact_mode=redact_mode
            )
        elif args.command == "unmapped-merchants":
            result = get_unmapped_merchants(
                con, limit=args.limit, redact_mode=redact_mode
            )
        elif args.command == "unmatched-receipts":
            result = get_unmatched_receipts(
                con, doc_type=args.doc_type, limit=args.limit, redact_mode=redact_mode
            )
        elif args.command == "sql":
            result = run_readonly_sql(
                con, args.query, max_rows=args.max_rows, redact_mode=redact_mode
            )
        else:
            raise QueryError("Unknown command.")
    finally:
        con.close()

    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except QueryError as exc:
        print(exc, file=sys.stderr)
        sys.exit(1)
