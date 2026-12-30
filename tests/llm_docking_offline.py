"""Synthetischer Offline-Test für Multi-Bank-Konfiguration, Read-only-Query-CLI und MCP-Server."""

import io
import json
import os
from pathlib import Path
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import bankimport as bi  # noqa: E402
import discover_banks  # noqa: E402,F401  # Import darf keinen Live-Call auslösen!
import inspect_banks  # noqa: E402,F401  # Import darf keinen Live-Call auslösen!
import query as query_cli  # noqa: E402
from connectors.trade_republic import ingest_trade_republic_csv  # noqa: E402
from warehouse import (  # noqa: E402
    ConfigError,
    QueryError,
    bank_slug,
    configured_banks,
    ingest_imports_dir,
    open_readonly,
    open_warehouse,
    resolve_bank_config,
    run_matching,
    run_readonly_sql,
    validate_readonly_sql,
    warehouse_overview,
)
from warehouse.mcp_server import handle_request, serve_stdio  # noqa: E402


def write_json(path: Path, payload) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def test_multi_bank_config(base: Path) -> None:
    # Pfadsicherheit für Banknamen
    assert bank_slug("C24") == "C24"
    assert bank_slug("ING-DiBa") == "ING-DiBa"
    assert bank_slug("Deutsche Bank") == "Deutsche_Bank"
    for bad in ("", "../evil", "a/b", "a\\b", "bad\nname", ".."):
        try:
            bank_slug(bad)
        except ConfigError:
            pass
        else:
            raise AssertionError(f"ConfigError erwartet für {bad!r}")

    # Lokale config.json für beliebige Banken (z. B. Bruder-Setup)
    write_json(
        base / "config.json",
        {
            "country": "DE",
            "psu_type": "personal",
            "language": "de",
            "banks": [
                {"name": "ING-DiBa", "auth_hosts": ["banking.ing.de"]},
                {"name": "Deutsche Bank", "country": "DE"},
                {"name": "Erste Bank", "country": "AT"},
            ],
        },
    )
    assert configured_banks(base) == ["ING-DiBa", "Deutsche Bank", "Erste Bank"]

    ing = resolve_bank_config(base, "ING-DiBa")
    assert ing["slug"] == "ING-DiBa"
    assert ing["country"] == "DE"
    assert ing["auth_hosts"] == ["banking.ing.de"]

    erste = resolve_bank_config(base, "Erste Bank")
    assert erste["slug"] == "Erste_Bank"
    assert erste["country"] == "AT"

    # Auth-Domain-Allowlist mit config.json / --allow-auth-host
    assert bi.validate_auth_url("https://banking.ing.de/oauth", "ING-DiBa", extra_hosts=ing["auth_hosts"]) == "banking.ing.de"
    try:
        bi.validate_auth_url("https://banking.ing.de.evil.com/oauth", "ING-DiBa", extra_hosts=ing["auth_hosts"])
    except bi.Stop:
        pass
    else:
        raise AssertionError("Spoofed host hätte abgelehnt werden müssen")


def build_demo_warehouse(base: Path) -> Path:
    imports = base / "imports"
    run_dir = imports / "ING-DiBa" / "20260401-100000-000001"
    write_json(
        run_dir / "index.json",
        {
            "provider": "ING-DiBa",
            "ab": "2026-01-01",
            "tag": "2026-04-01",
            "accounts": [
                {
                    "index": 1,
                    "identification_hash": "ing-main-1",
                    "currency": "EUR",
                    "cash_account_type": "CACC",
                    "product": "Girokonto",
                    "pages": 1,
                }
            ],
        },
    )
    write_json(
        run_dir / "konto-1" / "balances.json",
        {
            "balances": [
                {
                    "balance_type": "CLBD",
                    "reference_date": "2026-04-01",
                    "balance_amount": {"currency": "EUR", "amount": "1500.00"},
                }
            ]
        },
    )
    write_json(
        run_dir / "konto-1" / "page-0001.json",
        {
            "transactions": [
                {
                    "entry_reference": "ING-1",
                    "status": "BOOK",
                    "booking_date": "2026-03-01",
                    "credit_debit_indicator": "CRDT",
                    "transaction_amount": {"currency": "EUR", "amount": "2000.00"},
                    "debtor": {"name": "Arbeitgeber"},
                },
                {
                    "entry_reference": "ING-2",
                    "status": "BOOK",
                    "booking_date": "2026-03-05",
                    "credit_debit_indicator": "DBIT",
                    "transaction_amount": {"currency": "EUR", "amount": "500.00"},
                    "creditor": {"name": "Miete"},
                },
            ]
        },
    )

    tr_csv = base / "tr.csv"
    tr_csv.write_text(
        "datetime,date,account_type,category,type,asset_class,name,symbol,shares,price,amount,fee,tax,currency,original_amount,original_currency,fx_rate,description,transaction_id,counterparty_name,counterparty_iban,payment_reference,mcc_code\n"
        "2026-03-10T10:00:00Z,2026-03-10,DEFAULT,TRADING,BUY,FUND,Welt ETF,IE00TEST01,5.000000,100.000000,-501.00,-1.00,,EUR,,,,Kauf,tr-1,,,,\n",
        encoding="utf-8",
    )

    db_dir = base / "private"
    db_dir.mkdir(mode=0o700)
    db_path = db_dir / "warehouse.duckdb"
    con = open_warehouse(str(db_path))
    ingest_imports_dir(con, imports)
    run_matching(con)
    ingest_trade_republic_csv(con, tr_csv)
    con.close()
    return db_path


def test_readonly_sql_and_mcp(db_path: Path) -> None:
    # 1. SQL-Validierung (erlaubte vs. blockierte Statements)
    assert validate_readonly_sql("SELECT 1;") == "SELECT 1"
    assert validate_readonly_sql("-- comment\nWITH x AS (SELECT 'DELETE; DROP' AS s) SELECT * FROM x")
    for forbidden in [
        "",
        "   ",
        "SELECT 1; SELECT 2",
        "DELETE FROM normalized.transactions",
        "INSERT INTO normalized.accounts VALUES ('x')",
        "DROP TABLE normalized.accounts",
        "COPY normalized.transactions TO '/tmp/x.csv'",
        "ATTACH '/tmp/other.db' AS other",
        "PRAGMA database_list",
        "SET enable_external_access = true",
    ]:
        try:
            validate_readonly_sql(forbidden)
        except QueryError:
            pass
        else:
            raise AssertionError(f"QueryError erwartet für: {forbidden}")

    # 2. Physische Read-only- & External-Access-Sperre testen
    con = open_readonly(str(db_path))
    try:
        ov = warehouse_overview(con)
        assert ov["bank_providers"][0]["provider"] == "ING-DiBa"
        assert ov["depot_providers"][0]["provider"] == "TradeRepublic"
        assert "monthly_cashflow" in ov["schema"]["analytics"]

        # Zeilenlimit & Truncation prüfen (+ ungültiges max_rows ablehnen)
        res = run_readonly_sql(con, "SELECT * FROM analytics.booked_transactions ORDER BY effective_date", max_rows=1)
        assert res["row_count"] == 1
        assert res["truncated"] is True
        try:
            run_readonly_sql(con, "SELECT 1", max_rows="not-an-int")
        except QueryError:
            pass
        else:
            raise AssertionError("QueryError für ungültiges max_rows erwartet")

        # Dateisystemzugriff über DuckDB-Funktionen muss durch enable_external_access=False scheitern
        try:
            run_readonly_sql(con, "SELECT * FROM read_csv_auto('/etc/hosts')")
        except QueryError:
            pass
        else:
            raise AssertionError("Externer Dateizugriff hätte blockiert werden müssen")
    finally:
        con.close()

    # 3. MCP-stdio-Protokoll Ende-zu-Ende testen
    requests = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05"}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "ping"},
        {"jsonrpc": "2.0", "id": 3, "method": "tools/list"},
        {"jsonrpc": "2.0", "id": 4, "method": "resources/list"},
        {"jsonrpc": "2.0", "id": 5, "method": "resources/read", "params": {"uri": "finance://schema"}},
        {"jsonrpc": "2.0", "id": 6, "method": "tools/call", "params": {"name": "warehouse_overview", "arguments": {}}},
        {"jsonrpc": "2.0", "id": 7, "method": "tools/call", "params": {"name": "get_balances", "arguments": {"provider": "ING-DiBa"}}},
        {"jsonrpc": "2.0", "id": 8, "method": "tools/call", "params": {"name": "get_monthly_cashflow", "arguments": {"from_month": "2026-03"}}},
        {"jsonrpc": "2.0", "id": 9, "method": "tools/call", "params": {"name": "get_depot_summary", "arguments": {}}},
        {"jsonrpc": "2.0", "id": 10, "method": "tools/call", "params": {"name": "run_sql", "arguments": {"sql": "SELECT provider, COUNT(*) AS n FROM analytics.booked_transactions GROUP BY 1"}}},
        {"jsonrpc": "2.0", "id": 11, "method": "tools/call", "params": {"name": "run_sql", "arguments": {"sql": "DROP TABLE normalized.accounts"}}},
    ]
    in_buf = io.StringIO("\n".join(json.dumps(r) for r in requests) + "\n")
    out_buf = io.StringIO()
    assert serve_stdio(str(db_path), stdin=in_buf, stdout=out_buf) == 0

    responses = [json.loads(line) for line in out_buf.getvalue().splitlines() if line.strip()]
    # Notification ohne id erzeugt keine Antwort -> 11 Antworten
    assert len(responses) == 11
    by_id = {r["id"]: r for r in responses}
    assert by_id[1]["result"]["serverInfo"]["name"] == "personal-finance"
    assert by_id[2]["result"] == {}
    assert len(by_id[3]["result"]["tools"]) == 5
    assert by_id[4]["result"]["resources"][0]["uri"] == "finance://schema"
    assert "ING-DiBa" in by_id[5]["result"]["contents"][0]["text"]
    assert by_id[6]["result"]["isError"] is False
    assert json.loads(by_id[7]["result"]["content"][0]["text"])["rows"][0]["amount"] == "1500.00"
    assert json.loads(by_id[8]["result"]["content"][0]["text"])["rows"][0]["effective_net"] == "1500.00"
    assert json.loads(by_id[9]["result"]["content"][0]["text"])["positions"][0]["symbol"] == "IE00TEST01"
    assert json.loads(by_id[10]["result"]["content"][0]["text"])["rows"] == [{"provider": "ING-DiBa", "n": 2}]
    assert by_id[11]["result"]["isError"] is True

    # Unbekannte Methode liefert JSON-RPC-Fehler -32601
    unknown = handle_request(str(db_path), {"jsonrpc": "2.0", "id": 99, "method": "nope"})
    assert unknown["error"]["code"] == -32601

    # 4. Read-only Query-CLI testen
    for argv in [
        ["query", "--db", str(db_path), "overview"],
        ["query", "--db", str(db_path), "balances"],
        ["query", "--db", str(db_path), "cashflow", "--from", "2026-03"],
        ["query", "--db", str(db_path), "depot"],
        ["query", "--db", str(db_path), "sql", "SELECT COUNT(*) AS n FROM analytics.booked_transactions"],
    ]:
        sys.argv = argv
        buf = io.StringIO()
        old_stdout = sys.stdout
        try:
            sys.stdout = buf
            assert query_cli.main() == 0
        finally:
            sys.stdout = old_stdout
        assert json.loads(buf.getvalue())


def main() -> None:
    os.umask(0o077)
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        test_multi_bank_config(base)
        db_path = build_demo_warehouse(base)
        test_readonly_sql_and_mcp(db_path)
    print("OK")


if __name__ == "__main__":
    main()
