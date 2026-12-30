"""Optional read-only exporter: DuckDB views to CSV tabs, Google Sheets, Beancount, hledger, or Budget CSV.

Defaults to aggregated summary tabs only (--summary-only). Individual transactions require --full.
Uploading to Google Sheets requires explicit opt-in via --yes-cloud-export.
"""

import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from warehouse.config import default_base_dir  # noqa: E402
from warehouse.export import DEFAULT_GSHEETS_TIMEOUT, ExportError, run_export  # noqa: E402


def main() -> int:
    base = default_base_dir()
    default_db = str(base / "warehouse.duckdb")
    default_creds = base / "google-service-account.json"

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", default=default_db, help="Path to local DuckDB file")
    parser.add_argument(
        "--format",
        dest="export_format",
        choices=["tabs", "beancount", "hledger", "budget-csv"],
        default="tabs",
        help="Export format (default: tabs)",
    )
    parser.add_argument("--out-dir", type=Path, help="Local output folder for CSV tabs (mode 700)")
    parser.add_argument(
        "--out-file",
        type=Path,
        help="Output file path for beancount / hledger / budget-csv exports",
    )
    parser.add_argument("--spreadsheet-id", help="Optional Google Spreadsheet ID (updates data_* tabs only)")
    parser.add_argument(
        "--credentials",
        type=Path,
        default=default_creds,
        help="Path to local Google Service Account JSON key (mode 600)",
    )
    parser.add_argument(
        "--yes-cloud-export",
        action="store_true",
        help="Explicitly confirm uploading selected tabs to Google Sheets",
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=DEFAULT_GSHEETS_TIMEOUT,
        help=f"HTTP timeout in seconds for Google Sheets API (default: {DEFAULT_GSHEETS_TIMEOUT})",
    )
    parser.add_argument(
        "--ipv4",
        action="store_true",
        help="Force IPv4 for Google Sheets API requests (useful on hosts with flaky IPv6)",
    )
    parser.add_argument(
        "--full",
        action="store_true",
        help="Also export cleaned individual transactions (data_transactions); default is summary tabs only",
    )
    parser.add_argument(
        "--include-transfers",
        action="store_true",
        help="Include internal/depot/card transfers in budget-csv export",
    )
    parser.add_argument(
        "--max-tx-rows",
        type=int,
        default=5000,
        help="Maximum rows for data_transactions when --full is enabled (default: 5000)",
    )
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
    args = parser.parse_args()
    redact_mode = "strict" if args.redact_strict else ("standard" if args.redact else None)

    if args.spreadsheet_id and not args.yes_cloud_export:
        raise ExportError(
            "Cloud upload requires explicit opt-in via --yes-cloud-export "
            "(financial data will be sent to Google Sheets)."
        )

    result = run_export(
        db_path=args.db,
        out_dir=args.out_dir,
        spreadsheet_id=args.spreadsheet_id,
        credentials_path=args.credentials if args.spreadsheet_id else None,
        include_transactions=args.full,
        max_transaction_rows=args.max_tx_rows,
        redact_mode=redact_mode,
        export_format=args.export_format,
        out_file=args.out_file,
        include_transfers=args.include_transfers,
        timeout=args.timeout,
        ipv4_only=args.ipv4,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except ExportError as exc:
        print(exc, file=sys.stderr)
        sys.exit(1)
