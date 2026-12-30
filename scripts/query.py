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
    open_readonly,
    run_readonly_sql,
    warehouse_overview,
)


def main() -> int:
    default_db = str(default_base_dir() / "warehouse.duckdb")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", default=default_db, help="Path to local DuckDB file")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("overview", help="Show connected providers, date ranges, links, and schema")

    p_bal = sub.add_parser("balances", help="Show latest account balances")
    p_bal.add_argument("--provider", help="Optional provider name filter")

    p_cf = sub.add_parser("cashflow", help="Show cleaned monthly income, expenses, and net cashflow")
    p_cf.add_argument("--from", dest="from_month", help="Start month (YYYY-MM)")
    p_cf.add_argument("--to", dest="to_month", help="End month (YYYY-MM)")

    sub.add_parser("depot", help="Show depot positions, cash summary, and annual tax summary")

    p_sql = sub.add_parser("sql", help="Execute a single read-only SQL query")
    p_sql.add_argument("query", help="SELECT/WITH/DESCRIBE/SHOW/EXPLAIN query")
    p_sql.add_argument("--max-rows", type=int, default=DEFAULT_MAX_ROWS, help="Maximum rows (1..1000)")

    args = parser.parse_args()
    con = open_readonly(args.db)
    try:
        if args.command == "overview":
            result = warehouse_overview(con)
        elif args.command == "balances":
            result = get_balances(con, provider=args.provider)
        elif args.command == "cashflow":
            result = get_monthly_cashflow(con, from_month=args.from_month, to_month=args.to_month)
        elif args.command == "depot":
            result = get_depot_summary(con)
        elif args.command == "sql":
            result = run_readonly_sql(con, args.query, max_rows=args.max_rows)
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
