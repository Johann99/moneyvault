"""Incremental local sync: overlap-buffered fetch, DuckDB ingestion, and transfer/PayPal matching.

Live fetches require explicit user invocation. --dry-run and --skip-fetch perform zero network calls.
By default, expired or missing sessions never open a browser (pass --allow-reauth to authorize interactively).
"""

import argparse
from datetime import date
import json
import os
from pathlib import Path
import sys
from types import SimpleNamespace
from uuid import UUID

import httpx
from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import bankimport as bi  # noqa: E402
from connectors.gdrive_receipts import GoogleDriveReceiptArchiver  # noqa: E402
from connectors.gmail import (  # noqa: E402
    DEFAULT_GMAIL_QUERY,
    fetch_gmail_messages,
    ingest_email_records,
    match_receipt_context,
)
from connectors.imap_mail import fetch_imap_messages  # noqa: E402
from warehouse.config import (  # noqa: E402
    ConfigError,
    configured_banks,
    load_user_config,
    resolve_bank_config,
)
from warehouse.export import ExportError, run_export  # noqa: E402
from warehouse.ingest import WarehouseError, ingest_imports_dir, open_warehouse  # noqa: E402
from warehouse.matching import run_matching  # noqa: E402
from warehouse.notify import NotifyError, dispatch_alerts, evaluate_alerts  # noqa: E402
from warehouse.rules import apply_rules  # noqa: E402
from warehouse.sync import (  # noqa: E402
    DEFAULT_OVERLAP_DAYS,
    DEFAULT_START_DATE,
    plan_sync,
)


def _read_app_id(env_path: Path):
    if not env_path.is_file():
        return None
    raw = dotenv_values(env_path).get("ENABLE_BANKING_APP_ID")
    if not raw:
        return None
    try:
        return str(UUID(raw))
    except ValueError:
        return None


def main() -> int:
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "banks",
        nargs="*",
        metavar="BANK",
        help="Provider names (default: from ~/.config/moneyvault/config.json or saved sessions)",
    )
    parser.add_argument("--db", default=str(bi.BASE / "warehouse.duckdb"), help="Path to local DuckDB file")
    parser.add_argument("--overlap-days", type=int, default=DEFAULT_OVERLAP_DAYS, help="Overlap buffer in days (default: 7)")
    parser.add_argument("--from", "--ab", dest="ab", type=date.fromisoformat, help="Manual start date override (YYYY-MM-DD)")
    parser.add_argument("--dry-run", action="store_true", help="Print sync plan only (no API calls, no writes)")
    parser.add_argument("--skip-fetch", action="store_true", help="Skip API fetch; run local ingestion and matching only")
    parser.add_argument("--no-gmail", action="store_true", help="Skip configured Gmail fetch even if gmail.enabled=true in config.json")
    parser.add_argument("--no-export", action="store_true", help="Skip configured Google Sheets export even if enabled in config.json")
    parser.add_argument("--allow-reauth", action="store_true", help="Allow interactive browser login for expired sessions")
    parser.add_argument("--check-alerts", action="store_true", help="Evaluate expiring/expired bank consent alerts after sync")
    parser.add_argument("--notify", choices=["stdout", "desktop", "webhook", "ntfy"], default="stdout", help="Optional alert delivery channel when --check-alerts is set")
    parser.add_argument("--webhook-url", help="HTTPS URL for --notify webhook or ntfy")
    args = parser.parse_args()

    if args.overlap_days < 0:
        parser.error("--overlap-days muss >= 0 sein.")
    if args.ab and args.ab > date.today():
        raise bi.Stop("Startdatum liegt in der Zukunft.")

    app_id = _read_app_id(Path(".env"))
    con = open_warehouse(args.db)
    gs_export_plan = None
    output = None
    any_failed = False
    reauth_needed = []
    try:
        try:
            user_cfg = load_user_config(bi.BASE)
            banks = list(dict.fromkeys(args.banks)) if args.banks else configured_banks(bi.BASE, con)
            bank_configs = {b: resolve_bank_config(bi.BASE, b) for b in banks}
        except ConfigError as exc:
            raise bi.Stop(str(exc)) from None

        email_cfg = user_cfg["email"]
        gmail_cfg = user_cfg["gmail"]
        gs_cfg = user_cfg["export"]["google_sheets"]

        plans = plan_sync(
            con,
            bi.BASE,
            banks,
            app_id=app_id,
            overlap_days=args.overlap_days,
            default_start=DEFAULT_START_DATE,
            override_from=args.ab,
        )
        if args.dry_run:
            dry_payload = {"mode": "dry_run", "plans": plans}
            if email_cfg["enabled"]:
                dry_payload["email"] = {
                    "enabled": True,
                    "provider": email_cfg["provider"],
                    "host": email_cfg["host"],
                    "days": email_cfg["days"],
                    "save_attachments": email_cfg["save_attachments"],
                    "gdrive_enabled": bool(email_cfg["gdrive_folder_id"]),
                    "credentials_present": Path(email_cfg["credentials"]).is_file(),
                }
            if gmail_cfg["enabled"]:
                dry_payload["gmail"] = {
                    "enabled": True,
                    "days": gmail_cfg["days"],
                    "save_attachments": gmail_cfg["save_attachments"],
                    "gdrive_enabled": bool(gmail_cfg["gdrive_folder_id"]),
                    "token_present": Path(gmail_cfg["token"]).is_file(),
                }
            if gs_cfg["enabled"]:
                dry_payload["google_sheets"] = {
                    "enabled": True,
                    "full": gs_cfg["full"],
                    "timeout": gs_cfg["timeout"],
                    "ipv4": gs_cfg["ipv4"],
                }
            print(json.dumps(dry_payload, ensure_ascii=False, indent=2))
            return 0

        fetch_results = {}

        if not args.skip_fetch:
            bi.private_dir(bi.BASE)
            if not Path(".env").is_file():
                raise bi.Stop("Bitte im Projektordner mit bestehender .env starten.")
            runnable = [p for p in plans if p["ready_noninteractive"] or args.allow_reauth]
            for p in plans:
                if not p["ready_noninteractive"] and not args.allow_reauth:
                    reauth_needed.append(p["bank"])
                    fetch_results[p["bank"]] = "reauth_required"

            if runnable:
                with httpx.Client(timeout=60, trust_env=False, follow_redirects=False) as http:
                    api = bi.Client(http, dotenv_values(".env"))
                    config = api.request("application").json()
                    if not (
                        config.get("environment") == "PRODUCTION"
                        and config.get("active")
                        and "AIS" in config.get("services", [])
                        and bi.CALLBACK in config.get("redirect_urls", [])
                    ):
                        raise bi.Stop("App-Aktivierung, AIS und registrierte Callback-URL prüfen.")
                    for p in runnable:
                        run_args = SimpleNamespace(ab=date.fromisoformat(p["date_from"]), neu=False)
                        failed = bi.run(api, p["bank"], run_args, bank_cfg=bank_configs[p["bank"]])
                        fetch_results[p["bank"]] = "partial_failure" if failed else "ok"
                        if failed:
                            any_failed = True

        ingest_stats = ingest_imports_dir(con, bi.BASE / "imports")
        match_stats = run_matching(con)
        rules_file = bi.BASE / "rules.json"
        annotations_file = bi.BASE / "annotations.json"
        rules_stats = None
        if rules_file.is_file() or annotations_file.is_file():
            rules_stats = apply_rules(con, rules_path=rules_file, annotations_path=annotations_file)

        email_stats = None
        if not args.skip_fetch and not args.no_gmail and email_cfg["enabled"]:
            if not Path(email_cfg["credentials"]).is_file():
                email_stats = {"status": "credentials_missing"}
                reauth_needed.append(f"Email({email_cfg['provider']})")
            else:
                try:
                    records = fetch_imap_messages(
                        host=email_cfg["host"],
                        port=email_cfg["port"],
                        folder=email_cfg["folder"],
                        credentials_path=Path(email_cfg["credentials"]),
                        query=email_cfg["query"] or DEFAULT_GMAIL_QUERY,
                        newer_than_days=(email_cfg["days"] if email_cfg["days"] > 0 else None),
                        max_results=email_cfg["max_results"],
                        timeout=email_cfg["timeout"],
                        ipv4_only=email_cfg["ipv4"],
                    )
                    archiver = None
                    if email_cfg["gdrive_folder_id"]:
                        archiver = GoogleDriveReceiptArchiver(
                            root_folder_id=email_cfg["gdrive_folder_id"],
                            credentials_path=Path(email_cfg["gdrive_credentials"]),
                            token_path=Path(email_cfg["gdrive_token"]),
                            ipv4_only=email_cfg["ipv4"],
                        )
                    email_stats = ingest_email_records(
                        con,
                        records,
                        provider=email_cfg["provider"],
                        source_ref=f"imap_sync:{email_cfg['host']}:{email_cfg['days']}d",
                        receipts_dir=(
                            Path(email_cfg["receipts_dir"]) if email_cfg["save_attachments"] else None
                        ),
                        gdrive_archiver=archiver,
                    )
                except (WarehouseError, OSError) as exc:
                    email_stats = {"status": "error", "error": str(exc)}
                    any_failed = True

        gmail_stats = None
        if not args.skip_fetch and not args.no_gmail and gmail_cfg["enabled"]:
            if not Path(gmail_cfg["token"]).is_file() and not args.allow_reauth:
                gmail_stats = {"status": "reauth_required"}
                reauth_needed.append("Gmail")
            else:
                try:
                    records = fetch_gmail_messages(
                        credentials_path=Path(gmail_cfg["credentials"]),
                        token_path=Path(gmail_cfg["token"]),
                        query=gmail_cfg["query"] or DEFAULT_GMAIL_QUERY,
                        max_results=gmail_cfg["max_results"],
                        newer_than_days=(gmail_cfg["days"] if gmail_cfg["days"] > 0 else None),
                        include_attachments=gmail_cfg["include_attachments"],
                    )
                    archiver = None
                    if gmail_cfg["gdrive_folder_id"]:
                        archiver = GoogleDriveReceiptArchiver(
                            root_folder_id=gmail_cfg["gdrive_folder_id"],
                            credentials_path=Path(gmail_cfg["gdrive_credentials"]),
                            token_path=Path(gmail_cfg["gdrive_token"]),
                            ipv4_only=gmail_cfg["ipv4"],
                        )
                    gmail_stats = ingest_email_records(
                        con,
                        records,
                        provider="Gmail",
                        source_ref=f"gmail_sync:{gmail_cfg['days']}d",
                        receipts_dir=(Path(gmail_cfg["receipts_dir"]) if gmail_cfg["save_attachments"] else None),
                        gdrive_archiver=archiver,
                    )
                except WarehouseError as exc:
                    gmail_stats = {"status": "error", "error": str(exc)}
                    any_failed = True

        context_stats = None
        if con.execute("SELECT COUNT(*) FROM normalized.receipt_context").fetchone()[0] > 0:
            context_stats = match_receipt_context(con)

        output = {
            "plans": plans,
            "fetch": fetch_results,
            "reauth_needed": reauth_needed,
            "ingest": ingest_stats,
            "matching": match_stats,
        }
        if rules_stats is not None:
            output["rules"] = rules_stats
        if email_stats is not None:
            output["email"] = email_stats
        if gmail_stats is not None:
            output["gmail"] = gmail_stats
        if context_stats is not None:
            output["context_matching"] = context_stats
        if args.check_alerts:
            alert_report = evaluate_alerts(bi.BASE, banks, app_id=app_id)
            dispatch = dispatch_alerts(alert_report, channel=args.notify, webhook_url=args.webhook_url)
            output["alerts"] = alert_report
            output["notify"] = dispatch

        if not args.skip_fetch and not args.no_export and gs_cfg["enabled"] and not any_failed:
            gs_export_plan = gs_cfg
    finally:
        con.close()

    # Run configured Google Sheets export after closing write connection (read-only lock safety)
    if gs_export_plan is not None and output is not None:
        try:
            output["google_sheets_export"] = run_export(
                db_path=args.db,
                spreadsheet_id=gs_export_plan["spreadsheet_id"],
                credentials_path=Path(gs_export_plan["credentials"]),
                include_transactions=gs_export_plan["full"],
                max_transaction_rows=gs_export_plan["max_tx_rows"],
                redact_mode=gs_export_plan["redact_mode"],
                timeout=gs_export_plan["timeout"],
                ipv4_only=gs_export_plan["ipv4"],
            )
        except ExportError as exc:
            output["google_sheets_export"] = {"status": "error", "error": str(exc)}
            any_failed = True

    if output is not None:
        print(json.dumps(output, ensure_ascii=False, indent=2))
    if any_failed:
        return 1
    if reauth_needed:
        return 2
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except bi.Stop as exc:
        print(exc)
    except (KeyboardInterrupt, EOFError):
        print("Abgebrochen.")
    except Exception as exc:
        print("Lokaler Fehler:", type(exc).__name__, "– Konfiguration, Netzwerk oder Warehouse prüfen.")
    sys.exit(1)
