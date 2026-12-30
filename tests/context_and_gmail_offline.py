"""Synthetic offline tests for merchant aliases, unmapped_merchants, and read-only Gmail/email context."""

import base64
import csv
from datetime import datetime, timezone
import io
import json
import os
from pathlib import Path
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import gmail_import as gmail_cli  # noqa: E402
from connectors.gmail import (  # noqa: E402
    GMAIL_READONLY_SCOPES,
    fetch_gmail_messages,
    ingest_email_file,
    ingest_email_records,
    match_receipt_context,
    parse_email_record,
)
from warehouse import (  # noqa: E402
    WarehouseError,
    apply_rules,
    get_unmapped_merchants,
    get_unmatched_receipts,
    ingest_imports_dir,
    open_warehouse,
    run_export,
    run_matching,
    run_readonly_sql,
    warehouse_overview,
)
from warehouse.cli import main as cli_main  # noqa: E402
from warehouse.mcp_server import handle_request  # noqa: E402


def write_json(path: Path, payload) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def build_synthetic_db(base: Path) -> Path:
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
                    "identification_hash": "hash-ctx-1",
                    "currency": "EUR",
                    "cash_account_type": "CACC",
                    "product": "Checking",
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
                    "balance_amount": {"currency": "EUR", "amount": "2400.00"},
                }
            ]
        },
    )
    write_json(
        run_dir / "konto-1" / "page-0001.json",
        {
            "transactions": [
                {
                    "entry_reference": "TX-GROC-1",
                    "status": "BOOK",
                    "booking_date": "2026-03-05",
                    "credit_debit_indicator": "DBIT",
                    "transaction_amount": {"currency": "EUR", "amount": "42.30"},
                    "creditor": {"name": "Nordstadt Handel KG"},
                    "remittance_information": ["EC-POS Filiale 401"],
                },
                {
                    "entry_reference": "TX-GROC-2",
                    "status": "BOOK",
                    "booking_date": "2026-03-12",
                    "credit_debit_indicator": "DBIT",
                    "transaction_amount": {"currency": "EUR", "amount": "38.10"},
                    "creditor": {"name": "Nordstadt Handel KG"},
                    "remittance_information": ["EC-POS Filiale 401"],
                },
                {
                    "entry_reference": "TX-AMZ-1",
                    "status": "BOOK",
                    "booking_date": "2026-03-15",
                    "credit_debit_indicator": "DBIT",
                    "transaction_amount": {"currency": "EUR", "amount": "54.90"},
                    "creditor": {"name": "AMZN Mktp DE"},
                    "remittance_information": ["304-1234567-8901234 AMAZON EU"],
                },
                {
                    "entry_reference": "TX-CLOUD-1",
                    "status": "BOOK",
                    "booking_date": "2026-03-18",
                    "credit_debit_indicator": "DBIT",
                    "transaction_amount": {"currency": "EUR", "amount": "19.99"},
                    "creditor": {"name": "CloudHost Services GmbH"},
                    "remittance_information": ["Monatliche Abrechnung"],
                },
                {
                    "entry_reference": "TX-UNIQUE-1",
                    "status": "BOOK",
                    "booking_date": "2026-03-20",
                    "credit_debit_indicator": "DBIT",
                    "transaction_amount": {"currency": "EUR", "amount": "14.50"},
                    "creditor": {"name": "SUMUP *CRYPTIC POS 99"},
                    "remittance_information": ["Kartenzahlung"],
                },
                {
                    "entry_reference": "TX-REFUND-1",
                    "status": "BOOK",
                    "booking_date": "2026-03-24",
                    "credit_debit_indicator": "CRDT",
                    "transaction_amount": {"currency": "EUR", "amount": "39.90"},
                    "debtor": {"name": "RetourenShop GmbH"},
                    "remittance_information": ["Gutschrift Retoure"],
                },
                {
                    "entry_reference": "TX-AMB-1",
                    "status": "BOOK",
                    "booking_date": "2026-03-25",
                    "credit_debit_indicator": "DBIT",
                    "transaction_amount": {"currency": "EUR", "amount": "9.99"},
                    "creditor": {"name": "POS Terminal Alpha"},
                    "remittance_information": ["Kartenzahlung"],
                },
                {
                    "entry_reference": "TX-AMB-2",
                    "status": "BOOK",
                    "booking_date": "2026-03-25",
                    "credit_debit_indicator": "DBIT",
                    "transaction_amount": {"currency": "EUR", "amount": "9.99"},
                    "creditor": {"name": "POS Terminal Beta"},
                    "remittance_information": ["Kartenzahlung"],
                },
            ]
        },
    )

    db_path = base / "warehouse.duckdb"
    con = open_warehouse(str(db_path))
    ingest_imports_dir(con, base / "imports")
    run_matching(con)
    con.close()
    return db_path


def test_merchant_aliases_and_unmapped(base: Path, db_path: Path) -> None:
    con = open_warehouse(str(db_path))
    try:
        # Before rules: Nordstadt Handel KG appears first (2 tx)
        unmapped_before = get_unmapped_merchants(con, limit=20)
        assert unmapped_before["rows"][0]["counterparty_name"] == "Nordstadt Handel KG"
        assert unmapped_before["rows"][0]["tx_count"] == 2

        rules_file = base / "rules.json"
        write_json(
            rules_file,
            {
                "rules": [
                    {
                        "name": "groceries_alias",
                        "match": {"counterparty_contains": ["nordstadt handel"]},
                        "set": {
                            "merchant_alias": "REWE Kaufpark",
                            "category": "Groceries",
                            "tags": ["supermarket"],
                        },
                    },
                    {
                        "name": "amazon_alias",
                        "match": {"counterparty_contains": ["amzn mktp"]},
                        "set": {
                            "merchant_alias": "Amazon",
                        },
                    },
                ]
            },
        )
        unique_tx_key = con.execute(
            "SELECT tx_key FROM normalized.transactions WHERE entry_reference = 'TX-UNIQUE-1'"
        ).fetchone()[0]
        ann_file = base / "annotations.json"
        write_json(
            ann_file,
            {
                "annotations": {
                    unique_tx_key: {
                        "merchant_alias": "=CMD('evil') Bakery",
                        "category": "Food & Coffee",
                    }
                }
            },
        )

        stats = apply_rules(con, rules_path=rules_file, annotations_path=ann_file)
        assert stats["rule_annotations_applied"] == 3
        assert stats["manual_annotations_upserted"] == 1

        # display_merchant & merchant_summary reflect REWE Kaufpark
        rows = con.execute(
            """
            SELECT entry_reference, counterparty_name, merchant_alias, display_merchant, category
            FROM analytics.booked_transactions
            WHERE entry_reference IN ('TX-GROC-1', 'TX-AMZ-1', 'TX-UNIQUE-1')
            ORDER BY entry_reference
            """
        ).fetchall()
        by_ref = {r[0]: r for r in rows}
        assert by_ref["TX-GROC-1"][2] == "REWE Kaufpark"
        assert by_ref["TX-GROC-1"][3] == "REWE Kaufpark"
        assert by_ref["TX-GROC-1"][4] == "Groceries"
        assert by_ref["TX-AMZ-1"][3] == "Amazon"
        assert by_ref["TX-UNIQUE-1"][3] == "=CMD('evil') Bakery"

        ms_names = {
            r[0]
            for r in con.execute("SELECT merchant_name FROM analytics.merchant_summary").fetchall()
        }
        assert "REWE Kaufpark" in ms_names
        assert "Nordstadt Handel KG" not in ms_names

        # Mapped merchants no longer show up in analytics.unmapped_merchants
        unmapped_after = {r["counterparty_name"] for r in get_unmapped_merchants(con)["rows"]}
        assert "Nordstadt Handel KG" not in unmapped_after
        assert "AMZN Mktp DE" not in unmapped_after
        assert "SUMUP *CRYPTIC POS 99" not in unmapped_after
        assert "CloudHost Services GmbH" in unmapped_after
    finally:
        con.close()


def test_email_ingest_and_context_matching(base: Path, db_path: Path) -> None:
    # 1. Pure parser unit check (HTML stripping, German money format with 19% VAT, Amazon order ID)
    parsed = parse_email_record(
        {
            "message_id": "unit-1",
            "date": "2026-03-14T11:20:00+01:00",
            "from": "Amazon.de <auto-confirm@amazon.de>",
            "subject": "Ihre Amazon.de Bestellung 304-1234567-8901234",
            "body_html": (
                "<html><script>alert('xss')</script><body>"
                "<p>Artikel: Ergonomische Maus &amp; USB-C Hub</p>"
                "<p>Gesamtbetrag (inkl. 19% MwSt.): 54,90 €</p>"
                "</body></html>"
            ),
        }
    )
    assert parsed["doc_type"] == "order"
    assert parsed["order_id"] == "304-1234567-8901234"
    assert str(parsed["amount"]) == "54.90"
    assert parsed["currency"] == "EUR"
    assert "Ergonomische Maus & USB-C Hub" in parsed["items_summary"]
    assert "alert" not in (parsed["snippet"] or "")

    # 2. Local JSON + .eml directory ingestion
    email_dir = base / "emails"
    email_dir.mkdir()
    write_json(
        email_dir / "receipts.json",
        {
            "messages": [
                {
                    "message_id": "m-amz-order",
                    "date": "2026-03-14",
                    "from": "Amazon.de <auto-confirm@amazon.de>",
                    "subject": "Bestellbestätigung 304-1234567-8901234",
                    "body_text": "Artikel: Ergonomische Maus & USB-C Hub\nGesamtbetrag: 54,90 €",
                },
                {
                    "message_id": "m-amz-invoice",
                    "date": "2026-03-15",
                    "from": "Amazon.de <invoices@amazon.de>",
                    "subject": "Rechnung zu Bestellung 304-1234567-8901234",
                    "body_text": "Rechnungsbetrag: 54,90 EUR",
                },
                {
                    "message_id": "m-cloud-inv",
                    "date": "2026-03-17",
                    "from": "Billing <billing@cloudhost.example>",
                    "subject": "Ihre Rechnung #INV-2026-03",
                    "body_text": "Leistung: Cloud Server Starter\nGesamtbetrag (inkl. 19% MwSt.): 19,99 €",
                },
                {
                    "message_id": "m-bakery-unique",
                    "date": "2026-03-20",
                    "from": "Baeckerei Sonne <beleg@sonne-bakes.example>",
                    "subject": "=HYPERLINK(\"http://evil\",\"Quittung\")",
                    "body_text": "Kassenbon Beleg\nSumme: 14,50 €\nKontakt: kunde@example.org",
                },
                {
                    "message_id": "m-refund-matched",
                    "date": "2026-03-22",
                    "from": "RetourenShop <service@retourenshop.example>",
                    "subject": "Ihre Erstattung ist unterwegs",
                    "body_text": "Erstattungsbetrag: 39,90 €",
                },
                {
                    "message_id": "m-refund-missing",
                    "date": "2026-03-26",
                    "from": "SneakerStore <returns@sneakerstore.example>",
                    "subject": "Rückzahlung für Ihre Retoure",
                    "body_text": "Bestellnummer: SNK-998877\nErstattungsbetrag: 79,00 €",
                },
                {
                    "message_id": "m-ambiguous",
                    "date": "2026-03-25",
                    "from": "Unbekannter Laden <info@mystery.example>",
                    "subject": "Quittung über 9,99 €",
                    "body_text": "Gesamtbetrag: 9,99 €",
                },
            ]
        },
    )

    eml_content = (
        "Message-ID: <eml-sub-001@example.test>\r\n"
        "Date: Thu, 19 Mar 2026 09:30:00 +0100\r\n"
        "From: StreamBox <billing@streambox.example>\r\n"
        "Subject: Your StreamBox Subscription Renewal\r\n"
        "Content-Type: text/plain; charset=utf-8\r\n"
        "\r\n"
        "Order Total: $12.99\r\n"
    )
    (email_dir / "streambox.eml").write_text(eml_content, encoding="utf-8")

    con = open_warehouse(str(db_path))
    try:
        before_tx_count = con.execute("SELECT COUNT(*) FROM analytics.booked_transactions").fetchone()[0]

        ing1 = ingest_email_file(con, email_dir, provider="EmailFile")
        assert ing1["processed"] == 8
        assert ing1["inserted"] == 8

        # Idempotent re-ingest
        ing2 = ingest_email_file(con, email_dir, provider="EmailFile")
        assert ing2["inserted"] == 0
        assert ing2["unchanged"] == 8

        # Check .eml parsed USD subscription
        eml_row = con.execute(
            "SELECT doc_type, merchant_hint, amount, currency FROM normalized.receipt_context WHERE message_id = 'eml-sub-001@example.test'"
        ).fetchone()
        assert eml_row[0] == "subscription"
        assert eml_row[1] == "StreamBox"
        assert str(eml_row[2]) == "12.99"
        assert eml_row[3] == "USD"

        # Add a manual context link and verify auto matcher preserves it
        groc_tx_key = con.execute(
            "SELECT tx_key FROM normalized.transactions WHERE entry_reference = 'TX-GROC-1'"
        ).fetchone()[0]
        eml_ctx_id = con.execute(
            "SELECT context_id FROM normalized.receipt_context WHERE message_id = 'eml-sub-001@example.test'"
        ).fetchone()[0]
        con.execute(
            """
            INSERT INTO normalized.transaction_context_links (
                tx_key, context_id, match_reason, confidence, created_by, created_at
            ) VALUES (?, ?, 'manual_override', 'high', 'manual', ?)
            """,
            [groc_tx_key, eml_ctx_id, datetime.now(timezone.utc)],
        )

        m_stats = match_receipt_context(con)
        assert m_stats["manual_links_preserved"] == 1
        assert m_stats["by_reason"].get("order_id_and_amount") == 2  # order + invoice on TX-AMZ-1
        assert m_stats["by_reason"].get("amount_date_merchant") == 2  # CloudHost + Refund
        assert m_stats["by_reason"].get("amount_unique_window") == 1  # Unique bakery 14.50

        # Transaction count MUST NOT multiply even when 2 emails link to TX-AMZ-1!
        after_tx_count = con.execute("SELECT COUNT(*) FROM analytics.booked_transactions").fetchone()[0]
        assert after_tx_count == before_tx_count

        amz = con.execute(
            """
            SELECT context_count, context_order_id, context_confidence, context_summary
            FROM analytics.booked_transactions
            WHERE entry_reference = 'TX-AMZ-1'
            """
        ).fetchone()
        assert amz[0] == 2
        assert amz[1] == "304-1234567-8901234"
        assert amz[2] == "high"
        assert "Ergonomische Maus & USB-C Hub" in amz[3]
        assert "[invoice]" in amz[3]

        # Ambiguous 9.99 transactions MUST remain unlinked (0 false positives)
        amb_ctx = con.execute(
            "SELECT context_count FROM analytics.booked_transactions WHERE entry_reference IN ('TX-AMB-1', 'TX-AMB-2')"
        ).fetchall()
        assert amb_ctx == [(0,), (0,)]

        # Unmatched refund shows up cleanly in analytics.unmatched_receipts
        unmatched_refunds = get_unmatched_receipts(con, doc_type="refund")
        assert unmatched_refunds["row_count"] == 1
        assert unmatched_refunds["rows"][0]["order_id"] == "SNK-998877"
        assert unmatched_refunds["rows"][0]["amount"] == "79.00"

        # warehouse_overview includes receipt_context & unmapped_merchants_count
        ov = warehouse_overview(con)
        assert any(c["doc_type"] == "order" and c["linked_count"] == 1 for c in ov["receipt_context"])
        assert ov["unmapped_merchants_count"] > 0

        # Redaction checks (standard masks emails; strict masks display_merchant & context_summary)
        std_res = run_readonly_sql(
            con,
            "SELECT sender_email, subject, items_summary FROM normalized.receipt_context WHERE message_id = 'm-bakery-unique'",
            redact_mode="standard",
        )
        assert std_res["rows"][0]["sender_email"].startswith("REDACTED_")

        strict_res = run_readonly_sql(
            con,
            "SELECT display_merchant, merchant_alias, context_summary FROM analytics.booked_transactions WHERE entry_reference = 'TX-UNIQUE-1'",
            redact_mode="strict",
        )
        assert strict_res["rows"][0]["display_merchant"].startswith("PARTY_")
        assert strict_res["rows"][0]["merchant_alias"].startswith("PARTY_")
        assert strict_res["rows"][0]["context_summary"] == "[REDACTED]"
    finally:
        con.close()


def test_exports_and_cli_and_mocked_gmail_api(base: Path, db_path: Path) -> None:
    # 1. Full export includes display_merchant & context_summary with CWE-1236 sanitization
    out_dir = base / "export-full"
    res = run_export(str(db_path), out_dir=out_dir, include_transactions=True, redact_mode="standard")
    assert res["tabs"]["data_transactions"] == 8
    with (out_dir / "data_transactions.csv").open(encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    by_amt = {(r["effective_date"], r["signed_amount"]): r for r in rows}

    amz_row = by_amt[("2026-03-15", "-54.90")]
    assert amz_row["display_merchant"] == "Amazon"
    assert amz_row["context_order_id"] == "304-1234567-8901234"
    assert "Ergonomische Maus" in amz_row["context_summary"]

    bakery_row = by_amt[("2026-03-20", "-14.50")]
    assert bakery_row["display_merchant"].startswith("'=CMD(")
    assert bakery_row["merchant_alias"].startswith("'=CMD(")

    # Beancount export uses display_merchant (REWE Kaufpark)
    bc_path = base / "out" / "ledger.beancount"
    run_export(str(db_path), export_format="beancount", out_file=bc_path)
    assert "REWE Kaufpark" in bc_path.read_text(encoding="utf-8")

    # 2. Mocked Gmail API read-only fetch: verifies scope, query, base64url decode, and chmod 600 guard
    cred_file = base / "gmail-creds.json"
    cred_file.write_text("{}", encoding="utf-8")
    os.chmod(cred_file, 0o644)
    tok_file = base / "gmail-token.json"
    try:
        fetch_gmail_messages(cred_file, tok_file, service_builder=lambda _s: None)
    except WarehouseError:
        pass
    else:
        raise AssertionError("Expected WarehouseError for insecure 0644 credentials file")

    os.chmod(cred_file, 0o600)
    seen_scopes = []
    seen_queries = []

    raw_body = base64.urlsafe_b64encode("Rechnung\nGesamtbetrag: 29,50 €\nBestellnummer: GML-445566".encode("utf-8")).decode("ascii")

    class FakeExec:
        def __init__(self, payload):
            self._payload = payload

        def execute(self):
            return self._payload

    class FakeMessages:
        def list(self, **kwargs):
            seen_queries.append(kwargs["q"])
            return FakeExec({"messages": [{"id": "gmail-msg-1"}]})

        def get(self, **kwargs):
            assert kwargs["id"] == "gmail-msg-1"
            assert kwargs["format"] == "full"
            return FakeExec(
                {
                    "id": "gmail-msg-1",
                    "threadId": "thr-1",
                    "internalDate": "1773907200000",
                    "snippet": "Ihre Rechnung über 29,50 €",
                    "payload": {
                        "headers": [
                            {"name": "From", "value": "ToolShop <billing@toolshop.example>"},
                            {"name": "Subject", "value": "Rechnung GML-445566"},
                            {"name": "Date", "value": "Thu, 19 Mar 2026 08:00:00 +0000"},
                        ],
                        "parts": [{"mimeType": "text/plain", "body": {"data": raw_body}}],
                    },
                }
            )

    class FakeService:
        def users(self):
            return self

        def messages(self):
            return FakeMessages()

    def fake_builder(scopes):
        seen_scopes.extend(scopes)
        return FakeService()

    fetched = fetch_gmail_messages(
        cred_file,
        tok_file,
        newer_than_days=30,
        max_results=50,
        service_builder=fake_builder,
    )
    assert seen_scopes == GMAIL_READONLY_SCOPES == ["https://www.googleapis.com/auth/gmail.readonly"]
    assert "newer_than:30d" in seen_queries[0]
    assert len(fetched) == 1

    con = open_warehouse(str(db_path))
    try:
        g_res = ingest_email_records(con, fetched, provider="Gmail", source_ref="mock_api")
        assert g_res["inserted"] == 1
        row = con.execute(
            "SELECT doc_type, merchant_hint, amount, order_id FROM normalized.receipt_context WHERE message_id = 'gmail-msg-1'"
        ).fetchone()
        assert row == ("invoice", "ToolShop", __import__("decimal").Decimal("29.50"), "GML-445566")
    finally:
        con.close()

    # 3. Standalone CLI scripts/gmail_import.py --match-only & unified CLI
    buf = io.StringIO()
    old_stdout = sys.stdout
    try:
        sys.stdout = buf
        assert gmail_cli.main(["--db", str(db_path), "--match-only"]) == 0
        payload = json.loads(buf.getvalue())
        assert payload["context_matching"]["links_created"] == 5

        buf = io.StringIO()
        sys.stdout = buf
        assert cli_main(["query", "--db", str(db_path), "unmapped-merchants"]) == 0
        assert json.loads(buf.getvalue())["row_count"] > 0

        buf = io.StringIO()
        sys.stdout = buf
        assert cli_main(["query", "--db", str(db_path), "unmatched-receipts", "--doc-type", "refund"]) == 0
        assert json.loads(buf.getvalue())["row_count"] == 1
    finally:
        sys.stdout = old_stdout

    # 4. MCP prompt resolve-merchants & updated refund-check
    p_res = handle_request(
        str(db_path),
        {"jsonrpc": "2.0", "id": 10, "method": "prompts/get", "params": {"name": "resolve-merchants", "arguments": {"limit": "20"}}},
    )
    assert "analytics.unmapped_merchants" in p_res["result"]["messages"][0]["content"]["text"]
    r_res = handle_request(
        str(db_path),
        {"jsonrpc": "2.0", "id": 11, "method": "prompts/get", "params": {"name": "refund-check", "arguments": {}}},
    )
    assert "analytics.unmatched_receipts" in r_res["result"]["messages"][0]["content"]["text"]


def main() -> None:
    os.umask(0o077)
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        db_path = build_synthetic_db(base)
        test_merchant_aliases_and_unmapped(base, db_path)
        test_email_ingest_and_context_matching(base, db_path)
        test_exports_and_cli_and_mocked_gmail_api(base, db_path)
    print("OK")


if __name__ == "__main__":
    main()
