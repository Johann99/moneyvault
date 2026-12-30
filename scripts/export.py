"""Optional read-only exporter: writes DuckDB views to local CSV files or a Google Sheet.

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
from warehouse.export import ExportError, run_export  # noqa: E402


def main() -> int:
    base = default_base_dir()
    default_db = str(base / "warehouse.duckdb")
    default_creds = base / "google-service-account.json"

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", default=default_db, help="Path to local DuckDB file")
    parser.add_argument("--out-dir", type=Path, help="Local output folder for CSV tabs (mode 700)")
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
        "--full",
        action="store_true",
        help="Also export cleaned individual transactions (data_transactions); default is summary tabs only",
    )
    parser.add_argument(
        "--max-tx-rows",
        type=int,
        default=5000,
        help="Maximum rows for data_transactions when --full is enabled (default: 5000)",
    )
    args = parser.parse_args()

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
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except ExportError as exc:
        print(exc, file=sys.stderr)
        sys.exit(1)
