"""Synthetischer Offline-Test für Regeln, Analyse-Views, PII-Redaktion, MCP-Prompts, Alerts, Exporter & CLI."""

from datetime import date
from decimal import Decimal
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from warehouse import (  # noqa: E402
    NotifyError,
    apply_rules,
    dispatch_alerts,
    evaluate_alerts,
    get_recurring_payments,
    get_spending_by_category,
    ingest_imports_dir,
    open_warehouse,
    run_export,
    run_matching,
    run_readonly_sql,
)
from warehouse.cli import main as cli_main  # noqa: E402
from warehouse.mcp_server import handle_request  # noqa: E402


def write_json(path: Path, payload) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def main() -> None:
    os.umask(0o077)
    now = time.time()
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        db_path = base / "warehouse.duckdb"
        run_dir = base / "imports" / "C24" / "20260401-100000-000001"
        write_json(
            run_dir / "index.json",
            {
                "provider": "C24",
                "ab": "2026-01-01",
                "tag": "2026-04-01",
                "accounts": [
                    {
                        "index": 1,
                        "number": "0000009999",
                        "identification_hash": "secret-hash-9999",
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
                        "balance_amount": {"currency": "EUR", "amount": "3200.00"},
                    }
                ]
            },
        )
        write_json(
            run_dir / "konto-1" / "page-0001.json",
            {
                "transactions": [
                    {
                        "entry_reference": "SUB-1",
                        "status": "BOOK",
                        "booking_date": "2026-01-15",
                        "credit_debit_indicator": "DBIT",
                        "transaction_amount": {"currency": "EUR", "amount": "39.95"},
                        "creditor": {"name": "Telekom Deutschland GmbH"},
                        "creditor_account": {"iban": "DE89370400440532013000"},
                        "remittance_information": ["DSL Festnetz Vertrag 123456789012 mail@example.com"],
                    },
                    {
                        "entry_reference": "SUB-2",
                        "status": "BOOK",
                        "booking_date": "2026-02-15",
                        "credit_debit_indicator": "DBIT",
                        "transaction_amount": {"currency": "EUR", "amount": "39.95"},
                        "creditor": {"name": "Telekom Deutschland GmbH"},
                        "creditor_account": {"iban": "DE89370400440532013000"},
                        "remittance_information": ["DSL Festnetz Vertrag 123456789012"],
                    },
                    {
                        "entry_reference": "SUB-3",
                        "status": "BOOK",
                        "booking_date": "2026-03-15",
                        "credit_debit_indicator": "DBIT",
                        "transaction_amount": {"currency": "EUR", "amount": "44.95"},
                        "creditor": {"name": "Telekom Deutschland GmbH"},
                        "creditor_account": {"iban": "DE89370400440532013000"},
                        "remittance_information": ["DSL Festnetz Preisanpassung"],
                    },
                    {
                        "entry_reference": "BIG-1",
                        "status": "BOOK",
                        "booking_date": "2026-03-28",
                        "credit_debit_indicator": "DBIT",
                        "transaction_amount": {"currency": "EUR", "amount": "699.00"},
                        "creditor": {"name": "Electronics Store"},
                        "remittance_information": ["=SUM(1,2) Laptop DE44500105175407324931"],
                    },
                ]
            },
        )

        con = open_warehouse(str(db_path))
        ingest_imports_dir(con, base / "imports")
        run_matching(con)

        # 1. Deklarative Regeln & manuelle Overrides testen
        rules_file = base / "rules.json"
        write_json(
            rules_file,
            {
                "rules": [
                    {
                        "name": "telekom_internet",
                        "match": {"counterparty_contains": ["telekom"], "direction": "DBIT"},
                        "set": {
                            "category": "Internet & Mobilfunk",
                            "tags": ["fixkosten", "vertrag"],
                            "is_tax_relevant": True,
                            "note": "Homeoffice pruefen",
                        },
                    }
                ]
            },
        )
        big_key = con.execute(
            "SELECT tx_key FROM normalized.transactions WHERE entry_reference = 'BIG-1'"
        ).fetchone()[0]
        ann_file = base / "annotations.json"
        write_json(
            ann_file,
            {
                "annotations": {
                    big_key: {
                        "category": "Arbeitsmittel",
                        "tags": ["hardware"],
                        "is_tax_relevant": True,
                        "note": "Manuell zugeordnet",
                    }
                }
            },
        )
        r_stats = apply_rules(con, rules_path=rules_file, annotations_path=ann_file)
        assert r_stats["rule_annotations_applied"] == 3
        assert r_stats["manual_annotations_upserted"] == 1

        # Re-Run von Regeln darf manuelle Annotation nicht überschreiben
        r_stats2 = apply_rules(con, rules_path=rules_file)
        assert r_stats2["rule_annotations_applied"] == 3
        manual_cat = con.execute(
            "SELECT category, is_tax_relevant FROM analytics.booked_transactions WHERE tx_key = ?",
            [big_key],
        ).fetchone()
        assert manual_cat == ("Arbeitsmittel", True)

        # 2. Analyse-Views: recurring_payments & spending_by_category
        rec = get_recurring_payments(con, cadence="monthly", direction="DBIT")
        assert rec["row_count"] == 1
        assert rec["rows"][0]["merchant_name"] == "Telekom Deutschland GmbH"
        assert rec["rows"][0]["category"] == "Internet & Mobilfunk"
        assert Decimal(str(rec["rows"][0]["amount_spread_pct"])) > 0

        cats = get_spending_by_category(con, from_month="2026-03", to_month="2026-03")
        cat_map = {r["category"]: Decimal(r["expense"]) for r in cats["rows"]}
        assert cat_map["Internet & Mobilfunk"] == Decimal("44.95")
        assert cat_map["Arbeitsmittel"] == Decimal("699.00")

        # 3. PII-Redaktion (standard & strict)
        sql_std = run_readonly_sql(
            con,
            "SELECT account_key, counterparty_name, counterparty_iban, remittance_text FROM analytics.booked_transactions WHERE entry_reference = 'SUB-1'",
            redact_mode="standard",
        )
        assert sql_std["redaction_mode"] == "standard"
        row_std = sql_std["rows"][0]
        assert "DE89370400440532013000" not in json.dumps(row_std)
        assert "mail@example.com" not in json.dumps(row_std)
        assert "secret-hash-9999" not in json.dumps(row_std)
        assert row_std["counterparty_name"] == "Telekom Deutschland GmbH"

        sql_strict = run_readonly_sql(
            con,
            "SELECT counterparty_name, remittance_text FROM analytics.booked_transactions WHERE entry_reference = 'SUB-1'",
            redact_mode="strict",
        )
        assert sql_strict["rows"][0]["counterparty_name"].startswith("PARTY_")
        assert sql_strict["rows"][0]["remittance_text"] == "[REDACTED]"

        con.close()

        # 4. MCP-Server: Prompts + neue Tools + Redaktionsmodus
        init_res = handle_request(str(db_path), {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
        assert "prompts" in init_res["result"]["capabilities"]

        p_list = handle_request(str(db_path), {"jsonrpc": "2.0", "id": 2, "method": "prompts/list"})
        prompt_names = {p["name"] for p in p_list["result"]["prompts"]}
        assert {"monthly-review", "subscription-audit", "tax-prep-de", "net-worth-check", "fx-fee-audit"} <= prompt_names

        p_get = handle_request(
            str(db_path),
            {"jsonrpc": "2.0", "id": 3, "method": "prompts/get", "params": {"name": "tax-prep-de", "arguments": {"year": "2026"}}},
        )
        assert "2026" in p_get["result"]["messages"][0]["content"]["text"]

        mcp_rec = handle_request(
            str(db_path),
            {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "get_recurring_payments", "arguments": {}}},
            redact_mode="strict",
        )
        mcp_rec_payload = json.loads(mcp_rec["result"]["content"][0]["text"])
        assert mcp_rec_payload["redaction_mode"] == "strict"
        assert mcp_rec_payload["rows"][0]["merchant_name"].startswith("PARTY_")

        # 5. Consent-Alerts & Benachrichtigungen (nur Sitzungsstatus: expiring/expired/missing)
        write_json(base / "C24-import-session.json", {"app": "a1", "until": now + 3 * 86400})
        write_json(base / "N26-import-session.json", {"app": "a1", "until": now - 100})
        report = evaluate_alerts(
            base_dir=base,
            banks=["C24", "N26", "PayPal"],
            warn_days=14,
            now_ts=now,
            today=date(2026, 4, 1),
        )
        kinds = {a["kind"] for a in report["alerts"]}
        assert kinds == {"consent_expiring_soon", "consent_expired", "consent_missing"}
        assert report["has_critical"] is True

        sent_payloads = []
        disp = dispatch_alerts(
            report,
            channel="ntfy",
            webhook_url="https://ntfy.example.invalid/topic",
            sender=lambda url, body: sent_payloads.append((url, body)),
        )
        assert disp["sent"] is True and len(sent_payloads) == 1
        assert "DE44500105175407324931" not in sent_payloads[0][1]

        try:
            dispatch_alerts(report, channel="webhook", webhook_url="http://insecure.example/hook")
        except NotifyError:
            pass
        else:
            raise AssertionError("HTTP-Webhook ohne TLS hätte abgelehnt werden müssen")

        # 6. Offene Finanz-Exporter: Beancount, hledger, Budget CSV
        bc_file = base / "out" / "ledger.beancount"
        hl_file = base / "out" / "ledger.journal"
        budget_file = base / "out" / "budget.csv"

        bc_res = run_export(str(db_path), export_format="beancount", out_file=bc_file, redact_mode="standard")
        assert bc_res["transactions_exported"] == 4
        bc_text = bc_file.read_text(encoding="utf-8")
        assert "open Assets:C24:Girokonto" in bc_text
        assert "Expenses:InternetMobilfunk" in bc_text
        assert "#tax" in bc_text
        assert "DE44500105175407324931" not in bc_text

        hl_res = run_export(str(db_path), export_format="hledger", out_file=hl_file, redact_mode="standard")
        assert hl_res["transactions_exported"] == 4
        hl_text = hl_file.read_text(encoding="utf-8")
        assert "assets:c24:girokonto" in hl_text
        assert "tax:true" in hl_text

        b_res = run_export(str(db_path), export_format="budget-csv", out_file=budget_file, redact_mode="standard")
        assert b_res["rows_exported"] == 4
        b_text = budget_file.read_text(encoding="utf-8")
        assert "'=SUM(1,2)" in b_text  # CWE-1236 Formel-Schutz aktiv
        assert "DE44500105175407324931" not in b_text

        # 7. Unified moneyvault CLI testen (query, rules, alerts)
        buf = io.StringIO()
        old_stdout = sys.stdout
        try:
            sys.stdout = buf
            rc = cli_main(["query", "--db", str(db_path), "--redact", "recurring"])
            assert rc == 0
            out_json = json.loads(buf.getvalue())
            assert out_json["redaction_mode"] == "standard"
            assert out_json["row_count"] == 1
        finally:
            sys.stdout = old_stdout

    print("OK")


if __name__ == "__main__":
    main()
