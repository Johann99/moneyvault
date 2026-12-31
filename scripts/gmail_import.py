"""Read-only Gmail / local email receipt import, PDF attachment archival & context matching CLI.

Supports:
- Offline local import from .json, .jsonl, .eml files or directories (--file)
- Explicit opt-in live read-only Gmail API fetch (--live, strictly gmail.readonly scope)
- Local PDF/image receipt archival (--save-attachments, default ~/.config/moneyvault/receipts, chmod 600)
- Optional opt-in Google Drive archival into `<folder>/<YYYY>/` (--gdrive-folder-id ... --yes-cloud-upload)
- Re-running local receipt-to-transaction matching only (--match-only)
"""

import argparse
import json
import os
from pathlib import Path
import sys
from typing import List, Optional

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from connectors.gdrive_receipts import GoogleDriveReceiptArchiver  # noqa: E402
from connectors.gmail import (  # noqa: E402
    DEFAULT_GMAIL_QUERY,
    fetch_gmail_messages,
    ingest_email_file,
    ingest_email_records,
    match_receipt_context,
)
from connectors.imap_mail import fetch_imap_messages  # noqa: E402
from warehouse.config import default_base_dir  # noqa: E402
from warehouse.ingest import WarehouseError, open_warehouse  # noqa: E402


def main(argv: Optional[List[str]] = None) -> int:
    os.umask(0o077)
    base = default_base_dir()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--db",
        default=str(base / "warehouse.duckdb"),
        help="Path to local DuckDB warehouse",
    )
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument(
        "--file",
        type=Path,
        help="Offline import from local .json, .jsonl, .eml file or directory",
    )
    mode.add_argument(
        "--live",
        action="store_true",
        help="Explicit opt-in: fetch finance-filtered emails via Gmail OAuth API (read-only)",
    )
    mode.add_argument(
        "--imap",
        action="store_true",
        help="Explicit opt-in: fetch finance-filtered emails via read-only TLS IMAP (Gmail, iCloud, GMX, Web.de, Posteo, ...)",
    )
    mode.add_argument(
        "--match-only",
        action="store_true",
        help="Skip ingestion and only recompute receipt-to-transaction links locally",
    )
    parser.add_argument(
        "--provider",
        help="Optional provider label for --file/--imap imports",
    )
    parser.add_argument(
        "--imap-host",
        default="imap.gmail.com",
        help="IMAP server hostname for --imap (default: imap.gmail.com)",
    )
    parser.add_argument(
        "--imap-port",
        type=int,
        default=993,
        help="IMAP TLS port for --imap (default: 993)",
    )
    parser.add_argument(
        "--imap-folder",
        default="auto",
        help="IMAP folder for --imap (default: auto detects All Mail / INBOX)",
    )
    parser.add_argument(
        "--imap-env",
        type=Path,
        default=base / "imap.env",
        help="Path to mode-0600 env file with IMAP_USER & IMAP_PASSWORD (default: ~/.config/moneyvault/imap.env)",
    )
    parser.add_argument(
        "--credentials",
        type=Path,
        default=base / "gmail-credentials.json",
        help="Path to Gmail OAuth client secrets JSON (mode 0600, used with --live)",
    )
    parser.add_argument(
        "--token",
        type=Path,
        default=base / "gmail-token.json",
        help="Path to stored Gmail OAuth read-only token JSON (mode 0600, used with --live)",
    )
    parser.add_argument(
        "--query",
        default=DEFAULT_GMAIL_QUERY,
        help="Gmail search query for --live (default: finance receipts/invoices/orders/refunds)",
    )
    parser.add_argument(
        "--days",
        type=int,
        default=90,
        help="Lookback window in days for --live (default: 90; 0 disables newer_than filter)",
    )
    parser.add_argument(
        "--max-results",
        type=int,
        default=200,
        help="Maximum Gmail messages to fetch per run (default: 200, max: 1000)",
    )
    parser.add_argument(
        "--no-attachments",
        action="store_true",
        help="Skip downloading PDF/image attachments from Gmail (--live)",
    )
    parser.add_argument(
        "--save-attachments",
        action="store_true",
        help="Archive extracted PDF/image receipts locally under --receipts-dir (chmod 600)",
    )
    parser.add_argument(
        "--receipts-dir",
        type=Path,
        default=base / "receipts",
        help="Local folder for archived PDF/image receipts (default: ~/.config/moneyvault/receipts)",
    )
    parser.add_argument(
        "--gdrive-folder-id",
        help="Optional Google Drive root folder ID to archive receipts under <folder>/<YYYY>/",
    )
    parser.add_argument(
        "--gdrive-credentials",
        type=Path,
        default=base / "google-service-account.json",
        help="Google Service Account JSON or Desktop OAuth JSON for Google Drive archival (mode 0600)",
    )
    parser.add_argument(
        "--gdrive-token",
        type=Path,
        default=base / "gdrive-token.json",
        help="OAuth token path if --gdrive-credentials is a Desktop OAuth client (drive.file scope)",
    )
    parser.add_argument(
        "--yes-cloud-upload",
        action="store_true",
        help="Explicit opt-in required to upload PDF receipts to Google Drive",
    )
    parser.add_argument(
        "--ipv4",
        action="store_true",
        help="Force IPv4 for Google Drive API calls (helpful on networks with broken IPv6)",
    )
    parser.add_argument(
        "--no-match",
        action="store_true",
        help="Skip automatic receipt-to-transaction context matching after ingestion",
    )
    args = parser.parse_args(argv)

    gdrive_archiver = None
    if args.gdrive_folder_id:
        if not args.yes_cloud_upload:
            raise WarehouseError(
                "Google Drive receipt upload requires explicit opt-in via --yes-cloud-upload."
            )
        gdrive_archiver = GoogleDriveReceiptArchiver(
            root_folder_id=args.gdrive_folder_id,
            credentials_path=args.gdrive_credentials,
            token_path=args.gdrive_token,
            ipv4_only=args.ipv4,
        )

    receipts_dir = args.receipts_dir if args.save_attachments else None

    con = open_warehouse(args.db)
    try:
        output = {}
        if args.file:
            output["import"] = ingest_email_file(
                con,
                args.file,
                provider=args.provider or "EmailFile",
                receipts_dir=receipts_dir,
                gdrive_archiver=gdrive_archiver,
            )
        elif args.imap:
            records = fetch_imap_messages(
                host=args.imap_host,
                port=args.imap_port,
                folder=args.imap_folder,
                credentials_path=args.imap_env,
                query=args.query,
                newer_than_days=(args.days if args.days > 0 else None),
                max_results=args.max_results,
                ipv4_only=args.ipv4,
            )
            eff_provider = args.provider or (
                "Gmail" if "gmail" in args.imap_host.lower() else "IMAP"
            )
            output["import"] = ingest_email_records(
                con,
                records,
                provider=eff_provider,
                source_ref=f"imap:{args.imap_host}:{args.days}d",
                receipts_dir=receipts_dir,
                gdrive_archiver=gdrive_archiver,
            )
        elif args.live:
            records = fetch_gmail_messages(
                credentials_path=args.credentials,
                token_path=args.token,
                query=args.query,
                max_results=args.max_results,
                newer_than_days=(args.days if args.days > 0 else None),
                include_attachments=(not args.no_attachments),
            )
            output["import"] = ingest_email_records(
                con,
                records,
                provider="Gmail",
                source_ref=f"gmail_api:{args.days}d",
                receipts_dir=receipts_dir,
                gdrive_archiver=gdrive_archiver,
            )

        if not args.no_match or args.match_only:
            output["context_matching"] = match_receipt_context(con)

        print(json.dumps(output, ensure_ascii=False, indent=2))
        return 0
    finally:
        con.close()


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except WarehouseError as exc:
        print(str(exc), file=sys.stderr)
        raise SystemExit(1)
