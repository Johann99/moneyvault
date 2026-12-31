"""Lokales DuckDB-Warehouse mit Roh-, Normalisierungs-, Matching-, Regel-, Sync- und Lese-Schicht."""

from warehouse.annotations import (
    apply_annotation_batch,
    save_transaction_annotation,
    upsert_merchant_rule,
)
from warehouse.config import (
    ConfigError,
    bank_slug,
    configured_banks,
    default_base_dir,
    load_user_config,
    resolve_bank_config,
)
from warehouse.export import (
    ExportError,
    build_export_tabs,
    export_budget_csv,
    export_to_csv_dir,
    export_to_gsheets,
    render_beancount,
    render_hledger,
    run_export,
)
from warehouse.ingest import WarehouseError, ingest_imports_dir, ingest_run, open_warehouse
from warehouse.matching import run_matching
from warehouse.notify import NotifyError, dispatch_alerts, evaluate_alerts
from warehouse.query import (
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
    validate_readonly_sql,
    warehouse_overview,
)
from warehouse.redact import redact_payload, redact_records, redact_text, redact_value
from warehouse.rules import apply_rules, load_annotations_file, load_rules_file
from warehouse.schema import init_schema
from warehouse.sync import compute_sync_start, inspect_session, plan_sync

__all__ = [
    "ConfigError",
    "ExportError",
    "NotifyError",
    "QueryError",
    "WarehouseError",
    "bank_slug",
    "configured_banks",
    "default_base_dir",
    "load_user_config",
    "resolve_bank_config",
    "init_schema",
    "open_warehouse",
    "ingest_run",
    "ingest_imports_dir",
    "run_matching",
    "apply_rules",
    "save_transaction_annotation",
    "upsert_merchant_rule",
    "apply_annotation_batch",
    "load_rules_file",
    "load_annotations_file",
    "inspect_session",
    "compute_sync_start",
    "plan_sync",
    "evaluate_alerts",
    "dispatch_alerts",
    "open_readonly",
    "validate_readonly_sql",
    "run_readonly_sql",
    "warehouse_overview",
    "get_balances",
    "get_monthly_cashflow",
    "get_depot_summary",
    "get_recurring_payments",
    "get_spending_by_category",
    "get_total_net_worth",
    "get_unmapped_merchants",
    "get_unmatched_receipts",
    "redact_text",
    "redact_value",
    "redact_records",
    "redact_payload",
    "build_export_tabs",
    "export_to_csv_dir",
    "export_to_gsheets",
    "export_budget_csv",
    "render_beancount",
    "render_hledger",
    "run_export",
]
