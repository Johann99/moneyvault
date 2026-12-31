"""Einheitliche MoneyVault-CLI (`moneyvault <command>`) für Setup, Sync, Import, Abfragen, MCP & Export."""

import argparse
from datetime import date
import json
import os
from pathlib import Path
import sys
from typing import List, Optional

from connectors.bank_files import ingest_camt053, ingest_generic_csv
from connectors.fx_rates import ingest_fx_rates
from connectors.gmail import ingest_email_file, match_receipt_context
from connectors.manual_assets import ingest_manual_assets
from connectors.market_prices import ingest_market_prices
from connectors.trade_republic import ingest_trade_republic_csv
from warehouse.annotations import (
    apply_annotation_batch,
    save_transaction_annotation,
)
from warehouse.config import ConfigError, configured_banks, default_base_dir
from warehouse.export import ExportError, run_export
from warehouse.ingest import WarehouseError, open_warehouse
from warehouse.matching import run_matching
from warehouse.mcp_server import serve_stdio
from warehouse.notify import NotifyError, dispatch_alerts, evaluate_alerts
from warehouse.query import (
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
from warehouse.rules import apply_rules


def _build_parser() -> argparse.ArgumentParser:
    base = default_base_dir()
    default_db = str(base / "warehouse.duckdb")

    parser = argparse.ArgumentParser(
        prog="moneyvault",
        description="MoneyVault — local-first EU banking & depot aggregator for any LLM",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    # 1. query
    p_q = sub.add_parser("query", help="Strictly read-only DuckDB queries")
    p_q.add_argument("--db", default=default_db)
    p_q.add_argument("--redact", action="store_true")
    p_q.add_argument("--redact-strict", action="store_true")
    q_sub = p_q.add_subparsers(dest="q_cmd", required=True)
    q_sub.add_parser("overview")
    q_bal = q_sub.add_parser("balances")
    q_bal.add_argument("--provider")
    q_cf = q_sub.add_parser("cashflow")
    q_cf.add_argument("--from", dest="from_month")
    q_cf.add_argument("--to", dest="to_month")
    q_cf.add_argument("--eur-approx", action="store_true")
    q_sub.add_parser("depot")
    q_rec = q_sub.add_parser("recurring")
    q_rec.add_argument("--cadence")
    q_rec.add_argument("--direction", choices=["DBIT", "CRDT"])
    q_cat = q_sub.add_parser("categories")
    q_cat.add_argument("--from", dest="from_month")
    q_cat.add_argument("--to", dest="to_month")
    q_nw = q_sub.add_parser("net-worth")
    q_nw.add_argument("--eur-approx", action="store_true")
    q_unm = q_sub.add_parser("unmapped-merchants")
    q_unm.add_argument("--limit", type=int, default=50)
    q_rc = q_sub.add_parser("unmatched-receipts")
    q_rc.add_argument("--doc-type")
    q_rc.add_argument("--limit", type=int, default=100)
    q_sql = q_sub.add_parser("sql")
    q_sql.add_argument("sql")
    q_sql.add_argument("--max-rows", type=int, default=DEFAULT_MAX_ROWS)

    # 2. mcp
    p_mcp = sub.add_parser("mcp", help="Run local read-only stdio MCP server (opt-in --allow-annotations)")
    p_mcp.add_argument("--db", default=default_db)
    p_mcp.add_argument("--redact", action="store_true")
    p_mcp.add_argument("--redact-strict", action="store_true")
    p_mcp.add_argument("--allow-annotations", action="store_true")
    p_mcp.add_argument("--rules-file", type=Path)
    p_mcp.add_argument("--annotations-file", type=Path)

    # 3. import (unified local file connectors)
    p_imp = sub.add_parser("import", help="Import local files (Trade Republic, CSV, CAMT.053, assets, prices, FX)")
    p_imp.add_argument("--db", default=default_db)
    p_imp.add_argument("--no-match", action="store_true", help="Skip automatic cross-account matching after import")
    imp_sub = p_imp.add_subparsers(dest="imp_kind", required=True)

    imp_tr = imp_sub.add_parser("trade-republic", help="Import Trade Republic 23-column CSV")
    imp_tr.add_argument("file", type=Path)

    imp_csv = imp_sub.add_parser("csv", help="Import generic bank/credit-card CSV using JSON mapping")
    imp_csv.add_argument("file", type=Path)
    imp_csv.add_argument("--mapping", required=True, type=Path, help="Path to JSON column mapping file")
    imp_csv.add_argument("--skip-on-or-after", type=date.fromisoformat, help="Optional cutoff YYYY-MM-DD")

    imp_camt = imp_sub.add_parser("camt053", help="Import ISO 20022 CAMT.053 XML bank statement")
    imp_camt.add_argument("file", type=Path)
    imp_camt.add_argument("--provider", required=True, help="Bank provider name (e.g. DKB, ING)")
    imp_camt.add_argument("--product", default="CAMT.053 Account")
    imp_camt.add_argument("--account-type", default="CACC")
    imp_camt.add_argument("--skip-on-or-after", type=date.fromisoformat, help="Optional cutoff YYYY-MM-DD")

    imp_assets = imp_sub.add_parser("assets", help="Import manual assets & liabilities JSON")
    imp_assets.add_argument("file", type=Path)

    imp_prices = imp_sub.add_parser("prices", help="Import local security price snapshots (CSV/JSON)")
    imp_prices.add_argument("file", type=Path)
    imp_prices.add_argument("--source", default="local_csv")

    imp_fx = imp_sub.add_parser("fx-rates", help="Import local ECB/manual FX rates (CSV/JSON)")
    imp_fx.add_argument("file", type=Path)
    imp_fx.add_argument("--source", default="ecb_reference_approx")

    imp_email = imp_sub.add_parser("email", help="Import local email receipts/invoices (.json, .jsonl, .eml, or dir)")
    imp_email.add_argument("file", type=Path)
    imp_email.add_argument("--provider", default="EmailFile")

    # 4. rules
    p_rules = sub.add_parser("rules", help="Apply declarative tagging/category rules & manual annotations")
    p_rules.add_argument("--db", default=default_db)
    p_rules.add_argument("--rules", type=Path, default=base / "rules.json")
    p_rules.add_argument("--annotations", type=Path, default=base / "annotations.json")

    # 4b. annotate (non-destructive write-back for tax flags, merchant aliases & LLM batches)
    p_ann = sub.add_parser("annotate", help="Flag transactions or apply LLM-generated annotation/rule batches")
    p_ann.add_argument("--db", default=default_db)
    p_ann.add_argument("--rules", type=Path, default=base / "rules.json")
    p_ann.add_argument("--annotations", type=Path, default=base / "annotations.json")
    ann_sub = p_ann.add_subparsers(dest="ann_cmd", required=True)

    ann_tx = ann_sub.add_parser("tx", help="Flag or annotate a single booked transaction by tx_key")
    ann_tx.add_argument("tx_key")
    ann_tx.add_argument("--category")
    ann_tx.add_argument("--merchant-alias")
    ann_tx.add_argument("--tag", action="append", dest="tags")
    ann_tx.add_argument("--note")
    tax_grp = ann_tx.add_mutually_exclusive_group()
    tax_grp.add_argument("--tax-relevant", dest="is_tax_relevant", action="store_true", default=None)
    tax_grp.add_argument("--no-tax-relevant", dest="is_tax_relevant", action="store_false")

    ann_batch = ann_sub.add_parser("batch", help="Apply a JSON batch of {annotations, rules} from an LLM")
    ann_batch.add_argument("file", type=Path)

    # 5. export
    p_exp = sub.add_parser("export", help="Export to CSV tabs, Google Sheets, Beancount, hledger, or Budget CSV")
    p_exp.add_argument("--db", default=default_db)
    p_exp.add_argument("--format", dest="export_format", choices=["tabs", "beancount", "hledger", "budget-csv"], default="tabs")
    p_exp.add_argument("--out-dir", type=Path)
    p_exp.add_argument("--out-file", type=Path)
    p_exp.add_argument("--spreadsheet-id")
    p_exp.add_argument("--credentials", type=Path, default=base / "google-service-account.json")
    p_exp.add_argument("--yes-cloud-export", action="store_true")
    p_exp.add_argument("--full", action="store_true")
    p_exp.add_argument("--include-transfers", action="store_true")
    p_exp.add_argument("--max-tx-rows", type=int, default=5000)
    p_exp.add_argument("--redact", action="store_true")
    p_exp.add_argument("--redact-strict", action="store_true")

    # 6. alerts (Consent-/Sitzungsstatus)
    p_al = sub.add_parser("alerts", help="Check expiring or expired bank consents")
    p_al.add_argument("--db", default=default_db)
    p_al.add_argument("--base-dir", type=Path, default=base)
    p_al.add_argument("--warn-days", type=int, default=14)
    p_al.add_argument("--channel", choices=["stdout", "desktop", "webhook", "ntfy"], default="stdout")
    p_al.add_argument("--webhook-url")
    p_al.add_argument("--redact", action="store_true")
    p_al.add_argument("--redact-strict", action="store_true")

    # 7. Delegated wizards (ui / setup)
    sub.add_parser("ui", help="Launch local click-through setup Web UI")
    p_setup = sub.add_parser("setup", help="Launch interactive terminal setup wizard")
    p_setup.add_argument("--status", action="store_true")

    return parser


def main(argv: Optional[List[str]] = None) -> int:
    os.umask(0o077)
    parser = _build_parser()
    args = parser.parse_args(argv)
    redact_mode = (
        "strict"
        if getattr(args, "redact_strict", False)
        else ("standard" if getattr(args, "redact", False) else None)
    )

    try:
        if args.command == "mcp":
            return serve_stdio(
                args.db,
                redact_mode=redact_mode,
                allow_annotations=args.allow_annotations,
                rules_path=args.rules_file,
                annotations_path=args.annotations_file,
            )

        if args.command == "ui":
            from warehouse.web_ui import main as ui_main

            return ui_main()

        if args.command == "setup":
            from warehouse.setup_wizard import main as setup_main

            sys.argv = ["setup"] + (["--status"] if args.status else [])
            return setup_main()

        if args.command == "query":
            con = open_readonly(args.db)
            try:
                if args.q_cmd == "overview":
                    res = warehouse_overview(con, redact_mode=redact_mode)
                elif args.q_cmd == "balances":
                    res = get_balances(con, provider=args.provider, redact_mode=redact_mode)
                elif args.q_cmd == "cashflow":
                    res = get_monthly_cashflow(
                        con,
                        from_month=args.from_month,
                        to_month=args.to_month,
                        include_eur_approx=args.eur_approx,
                        redact_mode=redact_mode,
                    )
                elif args.q_cmd == "depot":
                    res = get_depot_summary(con, redact_mode=redact_mode)
                elif args.q_cmd == "recurring":
                    res = get_recurring_payments(
                        con, cadence=args.cadence, direction=args.direction, redact_mode=redact_mode
                    )
                elif args.q_cmd == "categories":
                    res = get_spending_by_category(
                        con, from_month=args.from_month, to_month=args.to_month, redact_mode=redact_mode
                    )
                elif args.q_cmd == "net-worth":
                    res = get_total_net_worth(
                        con, include_eur_approx=args.eur_approx, redact_mode=redact_mode
                    )
                elif args.q_cmd == "unmapped-merchants":
                    res = get_unmapped_merchants(
                        con, limit=args.limit, redact_mode=redact_mode
                    )
                elif args.q_cmd == "unmatched-receipts":
                    res = get_unmatched_receipts(
                        con, doc_type=args.doc_type, limit=args.limit, redact_mode=redact_mode
                    )
                elif args.q_cmd == "sql":
                    res = run_readonly_sql(
                        con, args.sql, max_rows=args.max_rows, redact_mode=redact_mode
                    )
                else:
                    raise QueryError("Unbekannter query-Unterbefehl.")
            finally:
                con.close()
            print(json.dumps(res, ensure_ascii=False, indent=2))
            return 0

        if args.command == "import":
            con = open_warehouse(args.db)
            try:
                if args.imp_kind == "trade-republic":
                    res = ingest_trade_republic_csv(con, args.file)
                elif args.imp_kind == "csv":
                    mapping = json.loads(args.mapping.read_text(encoding="utf-8"))
                    res = ingest_generic_csv(con, args.file, mapping, skip_on_or_after=args.skip_on_or_after)
                elif args.imp_kind == "camt053":
                    res = ingest_camt053(
                        con,
                        args.file,
                        provider=args.provider,
                        product=args.product,
                        cash_account_type=args.account_type,
                        skip_on_or_after=args.skip_on_or_after,
                    )
                elif args.imp_kind == "assets":
                    res = ingest_manual_assets(con, args.file)
                elif args.imp_kind == "prices":
                    res = ingest_market_prices(con, args.file, default_source=args.source)
                elif args.imp_kind == "fx-rates":
                    res = ingest_fx_rates(con, args.file, default_source=args.source)
                elif args.imp_kind == "email":
                    res = ingest_email_file(con, args.file, provider=args.provider)
                else:
                    raise WarehouseError("Unbekannter Import-Typ.")
                output = {"import": res}
                if not args.no_match and args.imp_kind in ("trade-republic", "csv", "camt053"):
                    output["matching"] = run_matching(con)
                if not args.no_match and args.imp_kind in ("email", "csv", "camt053"):
                    has_receipts = con.execute("SELECT COUNT(*) FROM normalized.receipt_context").fetchone()[0]
                    if has_receipts:
                        output["context_matching"] = match_receipt_context(con)
            finally:
                con.close()
            print(json.dumps(output, ensure_ascii=False, indent=2))
            return 0

        if args.command == "rules":
            con = open_warehouse(args.db)
            try:
                res = apply_rules(con, rules_path=args.rules, annotations_path=args.annotations)
            finally:
                con.close()
            print(json.dumps(res, ensure_ascii=False, indent=2))
            return 0

        if args.command == "annotate":
            if args.ann_cmd == "tx":
                res = save_transaction_annotation(
                    db_path=args.db,
                    annotations_path=args.annotations,
                    tx_key=args.tx_key,
                    category=args.category,
                    merchant_alias=args.merchant_alias,
                    tags=args.tags,
                    note=args.note,
                    is_tax_relevant=args.is_tax_relevant,
                    rules_path=args.rules,
                )
            elif args.ann_cmd == "batch":
                payload = json.loads(args.file.read_text(encoding="utf-8"))
                res = apply_annotation_batch(
                    db_path=args.db,
                    payload=payload,
                    annotations_path=args.annotations,
                    rules_path=args.rules,
                )
            else:
                raise WarehouseError("Unknown annotate subcommand.")
            print(json.dumps(res, ensure_ascii=False, indent=2))
            return 0

        if args.command == "export":
            if args.spreadsheet_id and not args.yes_cloud_export:
                raise ExportError("Cloud upload requires explicit opt-in via --yes-cloud-export.")
            res = run_export(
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
            )
            print(json.dumps(res, ensure_ascii=False, indent=2))
            return 0

        if args.command == "alerts":
            con = open_readonly(args.db) if Path(args.db).expanduser().is_file() else None
            try:
                banks = configured_banks(args.base_dir, con)
            finally:
                if con is not None:
                    con.close()
            report = evaluate_alerts(
                base_dir=args.base_dir,
                banks=banks,
                warn_days=args.warn_days,
                redact_mode=redact_mode,
            )
            dispatch = dispatch_alerts(report, channel=args.channel, webhook_url=args.webhook_url)
            print(json.dumps({"report": report, "dispatch": dispatch}, ensure_ascii=False, indent=2))
            return 2 if report["has_critical"] else 0

    except (WarehouseError, QueryError, ExportError, ConfigError, NotifyError, OSError, json.JSONDecodeError) as exc:
        print(str(exc), file=sys.stderr)
        return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
