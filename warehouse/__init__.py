"""Lokales DuckDB-Warehouse mit Roh-, Normalisierungs-, Matching-, Sync- und Lese-Schicht."""

from warehouse.config import (
    ConfigError,
    bank_slug,
    configured_banks,
    default_base_dir,
    load_user_config,
    resolve_bank_config,
)
from warehouse.export import ExportError, build_export_tabs, export_to_csv_dir, export_to_gsheets, run_export
from warehouse.ingest import ingest_imports_dir, ingest_run, open_warehouse
from warehouse.matching import run_matching
from warehouse.query import (
    QueryError,
    get_balances,
    get_depot_summary,
    get_monthly_cashflow,
    open_readonly,
    run_readonly_sql,
    validate_readonly_sql,
    warehouse_overview,
)
from warehouse.schema import init_schema
from warehouse.sync import compute_sync_start, inspect_session, plan_sync

__all__ = [
    "ConfigError",
    "bank_slug",
    "configured_banks",
    "load_user_config",
    "resolve_bank_config",
    "init_schema",
    "open_warehouse",
    "ingest_run",
    "ingest_imports_dir",
    "run_matching",
    "inspect_session",
    "compute_sync_start",
    "plan_sync",
    "QueryError",
    "open_readonly",
    "validate_readonly_sql",
    "run_readonly_sql",
    "warehouse_overview",
    "get_balances",
    "get_monthly_cashflow",
    "get_depot_summary",
]
