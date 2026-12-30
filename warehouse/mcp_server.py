"""Lokaler, strikt lesender MCP-Server (JSON-RPC 2.0 über stdio) für beliebige LLM-Clients.

Öffnet warehouse.duckdb je Abfrage mit read_only=True und enable_external_access=False,
sodass weder Schreibzugriffe noch Zugriffe auf lokale Schlüssel oder Sitzungsdateien möglich sind.
"""

import argparse
import json
from pathlib import Path
import sys
from typing import Any, Dict, Optional

from warehouse.config import default_base_dir
from warehouse.query import (
    DEFAULT_MAX_ROWS,
    QueryError,
    get_balances,
    get_depot_summary,
    get_monthly_cashflow,
    open_readonly,
    run_readonly_sql,
    warehouse_overview,
)

SERVER_INFO = {"name": "moneyvault", "version": "0.1.0"}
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
            "(excluding internal transfers and PayPal funding legs)."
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
        "name": "get_depot_summary",
        "description": (
            "Returns brokerage positions, derived cash summary, and annual tax summary "
            "from the analytics.depot_* views."
        ),
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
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


def _call_tool(db_path: str, name: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
    con = open_readonly(db_path)
    try:
        if name == "warehouse_overview":
            return warehouse_overview(con)
        if name == "run_sql":
            sql = arguments.get("sql")
            max_rows = arguments.get("max_rows", DEFAULT_MAX_ROWS)
            return run_readonly_sql(con, sql, max_rows=max_rows)
        if name == "get_balances":
            return get_balances(con, provider=arguments.get("provider"))
        if name == "get_monthly_cashflow":
            return get_monthly_cashflow(
                con,
                from_month=arguments.get("from_month"),
                to_month=arguments.get("to_month"),
            )
        if name == "get_depot_summary":
            return get_depot_summary(con)
        raise QueryError(f"Unbekanntes Tool: {name}")
    finally:
        con.close()


def handle_request(db_path: str, message: Dict[str, Any]) -> Optional[Dict[str, Any]]:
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
                "capabilities": {"tools": {}, "resources": {}},
                "serverInfo": SERVER_INFO,
            }
        )

    if method == "ping":
        return ok({})

    if method == "tools/list":
        return ok({"tools": TOOLS})

    if method == "tools/call":
        name = params.get("name")
        args = params.get("arguments") or {}
        if not isinstance(name, str) or not isinstance(args, dict):
            return err(-32602, "Ungültige Parameter für tools/call.")
        try:
            payload = _call_tool(db_path, name, args)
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
            payload = _call_tool(db_path, "warehouse_overview", {})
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

    return err(-32601, f"Unbekannte Methode: {method}")


def serve_stdio(db_path: str, stdin=None, stdout=None) -> int:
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
            response = handle_request(db_path, message)
        if response is not None:
            out_stream.write(json.dumps(response, ensure_ascii=False) + "\n")
            out_stream.flush()
    return 0


def main() -> int:
    default_db = str(default_base_dir() / "warehouse.duckdb")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", default=default_db, help="Pfad zur lokalen DuckDB-Datei")
    args = parser.parse_args()
    return serve_stdio(args.db)


if __name__ == "__main__":
    raise SystemExit(main())
