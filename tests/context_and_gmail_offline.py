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
from connectors.gdrive_receipts import GoogleDriveReceiptArchiver  # noqa: E402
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
    apply_annotation_batch,
    apply_rules,
    get_unmapped_merchants,
    get_unmatched_receipts,
    ingest_imports_dir,
    open_warehouse,
    run_export,
    run_matching,
    run_readonly_sql,
    save_transaction_annotation,
    upsert_merchant_rule,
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

    # Regression check: purchase receipt with boilerplate refund/cancellation footer MUST NOT become 'refund'
    parsed_footer = parse_email_record(
        {
            "message_id": "unit-footer-1",
            "date": "2026-03-21",
            "from": "TravelApp <receipts@travelapp.example>",
            "subject": "Confirmed: Your trip, here is your receipt",
            "body_text": "Total paid: 199.00 EUR\nCancellation policy: full refund if cancelled within 48h.",
        }
    )
    assert parsed_footer["doc_type"] == "receipt"
    parsed_booking = parse_email_record(
        {
            "message_id": "unit-footer-2",
            "date": "2026-03-21",
            "from": "AirLine <booking@airline.example>",
            "subject": "Buchungsbestätigung AB12CD",
            "body_text": "Gesamtbetrag: 149,50 €\nHinweis: Erstattung beantragen im Hilfecenter.",
        }
    )
    assert parsed_booking["doc_type"] == "order"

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


def test_pdf_gdrive_and_annotation_writeback(base: Path, db_path: Path) -> None:
    # 1. Mocked Gmail API message WITH PDF attachment + local 0600 archive + mocked Google Drive upload
    fake_pdf = b"%PDF-1.4\n% synthetic invoice\n"
    raw_pdf_b64 = base64.urlsafe_b64encode(fake_pdf).decode("ascii")
    raw_body = base64.urlsafe_b64encode("Ihre Rechnung liegt im Anhang.".encode("utf-8")).decode("ascii")

    class FakeExec:
        def __init__(self, payload):
            self._payload = payload

        def execute(self):
            return self._payload

    class FakeAttachments:
        def get(self, **kwargs):
            assert kwargs["messageId"] == "gmail-pdf-1"
            assert kwargs["id"] == "att-pdf-1"
            return FakeExec({"data": raw_pdf_b64})

    class FakeMessages:
        def list(self, **kwargs):
            return FakeExec({"messages": [{"id": "gmail-pdf-1"}]})

        def get(self, **kwargs):
            return FakeExec(
                {
                    "id": "gmail-pdf-1",
                    "threadId": "thr-pdf-1",
                    "internalDate": "1773792000000",
                    "snippet": "CloudHost Rechnung im Anhang",
                    "payload": {
                        "headers": [
                            {"name": "From", "value": "CloudHost <billing@cloudhost.example>"},
                            {"name": "Subject", "value": "Ihre Rechnung 03/2026"},
                            {"name": "Date", "value": "Wed, 18 Mar 2026 09:00:00 +0000"},
                        ],
                        "parts": [
                            {"mimeType": "text/plain", "body": {"data": raw_body}},
                            {
                                "filename": "../Rechnung_2026_03.pdf",
                                "mimeType": "application/pdf",
                                "body": {"attachmentId": "att-pdf-1"},
                            },
                        ],
                    },
                }
            )

        def attachments(self):
            return FakeAttachments()

    class FakeGmailService:
        def users(self):
            return self

        def messages(self):
            return FakeMessages()

    cred_file = base / "gmail-creds-2.json"
    cred_file.write_text("{}", encoding="utf-8")
    os.chmod(cred_file, 0o600)
    fetched = fetch_gmail_messages(
        cred_file,
        base / "gmail-token-2.json",
        include_attachments=True,
        service_builder=lambda _s: FakeGmailService(),
    )
    assert len(fetched) == 1
    assert len(fetched[0]["attachments"]) == 1
    # Inject extracted PDF text (simulating pypdf when email body had no amount/order ID)
    fetched[0]["attachments"][0]["extracted_text"] = (
        "Rechnungsnummer: CLD-2026-03\nGesamtbetrag: 19,99 €"
    )

    # Mocked Google Drive v3 service verifying folder creation (<YYYY>) + sha256 idempotency
    created_folders = []
    uploaded_files = []

    class FakeDriveFiles:
        def __init__(self):
            self._folders = {}
            self._files = {}

        def list(self, **kwargs):
            q = kwargs.get("q", "")
            if "mimeType = 'application/vnd.google-apps.folder'" in q:
                for name, fid in self._folders.items():
                    if f"name = '{name}'" in q:
                        return FakeExec({"files": [{"id": fid, "name": name}]})
                return FakeExec({"files": []})
            for sha, info in self._files.items():
                if sha in q:
                    return FakeExec({"files": [info]})
            return FakeExec({"files": []})

        def create(self, **kwargs):
            body = kwargs["body"]
            if body.get("mimeType") == "application/vnd.google-apps.folder":
                fid = f"folder-{body['name']}"
                self._folders[body["name"]] = fid
                created_folders.append((body["name"], body["parents"]))
                return FakeExec({"id": fid})
            fid = f"drv-file-{len(self._files) + 1}"
            url = f"https://drive.google.com/file/d/{fid}/view"
            sha = body["appProperties"]["moneyvault_sha256"]
            self._files[sha] = {"id": fid, "webViewLink": url}
            uploaded_files.append((body["name"], body["parents"], sha))
            return FakeExec({"id": fid, "webViewLink": url})

    class FakeDriveService:
        def __init__(self):
            self._f = FakeDriveFiles()

        def files(self):
            return self._f

    drive_service = FakeDriveService()
    archiver = GoogleDriveReceiptArchiver(
        root_folder_id="root-mv-folder",
        drive_service=drive_service,
    )
    receipts_dir = base / "receipts"

    con = open_warehouse(str(db_path))
    try:
        res1 = ingest_email_records(
            con,
            fetched,
            provider="Gmail",
            source_ref="mock_pdf_api",
            receipts_dir=receipts_dir,
            gdrive_archiver=archiver,
        )
        assert res1["attachments_saved"] == 1
        assert res1["gdrive_uploaded"] == 1
        assert created_folders == [("2026", ["root-mv-folder"])]
        assert len(uploaded_files) == 1
        # Path traversal stripped from "../Rechnung_2026_03.pdf"
        assert ".." not in uploaded_files[0][0]
        assert uploaded_files[0][1] == ["folder-2026"]

        # Re-ingesting is 100% idempotent — must NOT re-upload to Google Drive!
        res2 = ingest_email_records(
            con,
            fetched,
            provider="Gmail",
            source_ref="mock_pdf_api",
            receipts_dir=receipts_dir,
            gdrive_archiver=archiver,
        )
        assert res2["gdrive_uploaded"] == 0
        assert len(uploaded_files) == 1

        # Extracted PDF text supplied amount (19.99 EUR) & order_id (CLD-2026-03) and local file is 0600
        att_row = con.execute(
            """
            SELECT ra.filename, ra.local_path, ra.gdrive_url, rc.amount, rc.order_id, rc.gmail_link
            FROM normalized.receipt_attachments ra
            JOIN normalized.receipt_context rc ON rc.context_id = ra.context_id
            WHERE rc.message_id = 'gmail-pdf-1'
            """
        ).fetchone()
        assert att_row[0] == "Rechnung_2026_03.pdf"
        local_pdf = Path(att_row[1])
        assert local_pdf.is_file()
        assert (local_pdf.stat().st_mode & 0o777) == 0o600
        assert att_row[2] == "https://drive.google.com/file/d/drv-file-1/view"
        assert str(att_row[3]) == "19.99"
        assert att_row[4] == "CLD-2026-03"
        assert att_row[5] == "https://mail.google.com/mail/u/0/#all/gmail-pdf-1"

        # Match & verify booked_transactions surfaces Gmail link + Drive link + attachment name
        match_receipt_context(con)
        cloud_tx = con.execute(
            """
            SELECT tx_key, context_attachment_names, context_gmail_link, context_gdrive_links, context_receipt_paths
            FROM analytics.booked_transactions
            WHERE entry_reference = 'TX-CLOUD-1'
            """
        ).fetchone()
        cloud_tx_key = cloud_tx[0]
        assert "Rechnung_2026_03.pdf" in (cloud_tx[1] or "")
        assert cloud_tx[2] == "https://mail.google.com/mail/u/0/#all/gmail-pdf-1"
        assert "https://drive.google.com/file/d/drv-file-1/view" in (cloud_tx[3] or "")
        assert str(receipts_dir) in (cloud_tx[4] or "")

        # Redaction: standard masks local_path/context_receipt_paths; strict masks links & filenames
        std_tx = run_readonly_sql(
            con,
            "SELECT context_receipt_paths, context_gdrive_links FROM analytics.booked_transactions WHERE entry_reference = 'TX-CLOUD-1'",
            redact_mode="standard",
        )
        assert std_tx["rows"][0]["context_receipt_paths"].startswith("REDACTED_")
        assert "drive.google.com" in std_tx["rows"][0]["context_gdrive_links"]

        strict_tx = run_readonly_sql(
            con,
            "SELECT context_attachment_names, context_gmail_link, context_gdrive_links FROM analytics.booked_transactions WHERE entry_reference = 'TX-CLOUD-1'",
            redact_mode="strict",
        )
        assert strict_tx["rows"][0]["context_attachment_names"] == "[REDACTED]"
        assert strict_tx["rows"][0]["context_gmail_link"] == "[REDACTED]"
        assert strict_tx["rows"][0]["context_gdrive_links"] == "[REDACTED]"
    finally:
        con.close()

    # 2. CLI guard: --gdrive-folder-id without --yes-cloud-upload must fail
    try:
        gmail_cli.main(["--db", str(db_path), "--match-only", "--gdrive-folder-id", "folder-1"])
    except WarehouseError:
        pass
    else:
        raise AssertionError("Expected WarehouseError without --yes-cloud-upload")

    # 3. Sandboxed LLM Annotation Write-Back (default MCP = read-only, opt-in = annotate + upsert rule)
    default_tools = handle_request(str(db_path), {"jsonrpc": "2.0", "id": 20, "method": "tools/list"})
    assert len(default_tools["result"]["tools"]) == 8
    blocked_write = handle_request(
        str(db_path),
        {
            "jsonrpc": "2.0",
            "id": 21,
            "method": "tools/call",
            "params": {"name": "annotate_transaction", "arguments": {"tx_key": cloud_tx_key, "is_tax_relevant": True}},
        },
        allow_annotations=False,
    )
    assert blocked_write["result"]["isError"] is True

    optin_tools = handle_request(
        str(db_path),
        {"jsonrpc": "2.0", "id": 22, "method": "tools/list"},
        allow_annotations=True,
    )
    assert len(optin_tools["result"]["tools"]) == 10

    ann_file = base / "annotations.json"
    rules_file = base / "rules.json"
    flag_resp = handle_request(
        str(db_path),
        {
            "jsonrpc": "2.0",
            "id": 23,
            "method": "tools/call",
            "params": {
                "name": "annotate_transaction",
                "arguments": {
                    "tx_key": cloud_tx_key,
                    "category": "Work Expenses",
                    "tags": ["werbungskosten", "hosting"],
                    "note": "Server hosting for work projects (invoice linked)",
                    "is_tax_relevant": True,
                },
            },
        },
        allow_annotations=True,
        rules_path=rules_file,
        annotations_path=ann_file,
    )
    assert flag_resp["result"]["isError"] is False
    assert (ann_file.stat().st_mode & 0o777) == 0o600

    # Unknown tx_key must be rejected cleanly
    bad_tx = handle_request(
        str(db_path),
        {
            "jsonrpc": "2.0",
            "id": 24,
            "method": "tools/call",
            "params": {"name": "annotate_transaction", "arguments": {"tx_key": "does-not-exist", "is_tax_relevant": True}},
        },
        allow_annotations=True,
        rules_path=rules_file,
        annotations_path=ann_file,
    )
    assert bad_tx["result"]["isError"] is True

    # Upsert rule via MCP
    rule_resp = handle_request(
        str(db_path),
        {
            "jsonrpc": "2.0",
            "id": 25,
            "method": "tools/call",
            "params": {
                "name": "upsert_merchant_rule",
                "arguments": {
                    "name": "retourenshop_rule",
                    "match": {"counterparty_contains": ["retourenshop"]},
                    "set": {"merchant_alias": "RetourenShop", "category": "Shopping"},
                },
            },
        },
        allow_annotations=True,
        rules_path=rules_file,
        annotations_path=ann_file,
    )
    assert rule_resp["result"]["isError"] is False
    assert (rules_file.stat().st_mode & 0o777) == 0o600

    # CLI `moneyvault annotate batch` works end-to-end
    batch_file = base / "llm-batch.json"
    write_json(
        batch_file,
        {
            "rules": [
                {
                    "name": "pos_alpha_rule",
                    "match": {"counterparty_contains": ["terminal alpha"]},
                    "set": {"merchant_alias": "Corner Cafe", "category": "Dining"},
                }
            ],
            "annotations": {
                cloud_tx_key: {"note": "Confirmed Werbungskosten 2026"}
            },
        },
    )
    buf = io.StringIO()
    old_stdout = sys.stdout
    try:
        sys.stdout = buf
        assert cli_main(
            [
                "annotate",
                "--db",
                str(db_path),
                "--rules",
                str(rules_file),
                "--annotations",
                str(ann_file),
                "batch",
                str(batch_file),
            ]
        ) == 0
    finally:
        sys.stdout = old_stdout
    batch_out = json.loads(buf.getvalue())
    assert batch_out["annotations_updated"] == 1
    assert batch_out["rules_upserted"] == 1

    # Export data_transactions.csv and verify tax flag + tags + note + attachment + Gmail & Drive links!
    out_sheet = base / "export-tax-sheet"
    run_export(str(db_path), out_dir=out_sheet, include_transactions=True)
    with (out_sheet / "data_transactions.csv").open(encoding="utf-8") as handle:
        tx_rows = list(csv.DictReader(handle))
    cloud_csv = next(r for r in tx_rows if r["signed_amount"] == "-19.99")
    assert cloud_csv["category"] == "Work Expenses"
    assert cloud_csv["is_tax_relevant"] == "True"
    assert "werbungskosten" in cloud_csv["tags_json"]
    assert cloud_csv["annotation_note"] == "Confirmed Werbungskosten 2026"
    assert "Rechnung_2026_03.pdf" in cloud_csv["context_attachment_names"]
    assert cloud_csv["context_gmail_link"] == "https://mail.google.com/mail/u/0/#all/gmail-pdf-1"
    assert cloud_csv["context_gdrive_links"] == "https://drive.google.com/file/d/drv-file-1/view"

    # 4. 1:N chain expansion (order_id_chain & thread_chain), doc_type priority & transaction_context_details
    con = open_warehouse(str(db_path))
    try:
        chain_records = [
            # Follow-up invoice for TX-AMZ-1 sharing order_id WITHOUT amount in text -> order_id_chain
            {
                "message_id": "m-amz-chain-contract",
                "thread_id": "thr-amz-99",
                "date": "2026-03-16",
                "from": "Amazon.de <garantie@amazon.de>",
                "subject": "Vertrag / Garantiebestätigung zu 304-1234567-8901234",
                "body_text": "Garantievertrag für Bestellung 304-1234567-8901234 (ohne Betrag im Text).",
            },
            # Follow-up thread reply for TX-CLOUD-1 sharing thread_id='thr-pdf-1' & same domain WITHOUT amount -> thread_chain
            {
                "message_id": "gmail-pdf-followup",
                "thread_id": "thr-pdf-1",
                "date": "2026-03-19",
                "from": "CloudHost <billing@cloudhost.example>",
                "subject": "Re: Ihre Rechnung 03/2026 - Zahlungsbestätigung",
                "body_text": "Vielen Dank, Ihre Zahlung ist eingegangen.",
            },
        ]
        ingest_email_records(con, chain_records, provider="Gmail", source_ref="chain_test")
        m_chain = match_receipt_context(con)
        assert m_chain["by_reason"].get("thread_chain") == 1

        # TX-CLOUD-1 now has 2 linked emails (invoice + receipt); invoice MUST win primary context_doc_type!
        cloud_pri = con.execute(
            """
            SELECT context_count, context_doc_type, context_gmail_link
            FROM analytics.booked_transactions
            WHERE entry_reference = 'TX-CLOUD-1'
            """
        ).fetchone()
        assert cloud_pri[0] >= 2
        assert cloud_pri[1] == "invoice"
        assert cloud_pri[2] == "https://mail.google.com/mail/u/0/#all/gmail-pdf-1"

        # analytics.transaction_context_details lists all N linked emails individually with pdf_text_snippet
        det_rows = con.execute(
            """
            SELECT doc_type, match_reason, attachment_names, pdf_text_snippet
            FROM analytics.transaction_context_details
            WHERE tx_key = ?
            """,
            [cloud_tx_key],
        ).fetchall()
        assert len(det_rows) >= 2
        assert det_rows[0][0] == "invoice"  # sorted invoice first
        assert any(r[1] == "thread_chain" for r in det_rows)
        assert any("CLD-2026-03" in (r[3] or "") for r in det_rows)

        # Strict redaction strips pdf_text_snippet
        red_det = run_readonly_sql(
            con,
            "SELECT pdf_text_snippet FROM analytics.transaction_context_details WHERE pdf_text_snippet IS NOT NULL",
            redact_mode="strict",
        )
        assert red_det["rows"][0]["pdf_text_snippet"] == "[REDACTED]"

        # 5. Systemic regression guards:
        #    (a) Credit note with invoice subject ("Deine Rechnung" + negative total) classifies as refund
        cn = parse_email_record(
            {
                "message_id": "unit-apple-cn",
                "date": "2026-03-22",
                "from": "Apple <no_reply@email.apple.com>",
                "subject": "Deine Rechnung von Apple",
                "body_text": "Belegnummer: MX9T10VLXY-1\nGesamtbetrag: -7,99 €",
            }
        )
        assert cn["doc_type"] == "refund"
        assert str(cn["amount"]) == "7.99"

        #    (b) Cross-brand false positive guard: distinct named brand (EnergieWerk GmbH) MUST NOT
        #        absorb an unrelated brand's invoice (OtherBrand) even when the amount is unique!
        con.execute(
            """
            INSERT INTO normalized.transactions (
                tx_key, account_key, provider, key_strategy, entry_reference, status,
                booking_date, effective_date, direction, signed_amount, currency,
                counterparty_name, remittance_text, content_hash, first_seen_run, last_seen_run, version_count
            ) VALUES (
                'tx-energy-fp', 'C24:hash-ctx-1', 'C24', 'entry_reference', 'TX-ENERGY-FP', 'BOOK',
                DATE '2026-03-27', DATE '2026-03-27', 'DBIT', -7.99, 'EUR',
                'EnergieWerk GmbH', 'Abschlag Strom', 'hash-fp', 'r1', 'r1', 1
            )
            """
        )
        ingest_email_records(
            con,
            [
                {
                    "message_id": "m-otherbrand-799",
                    "date": "2026-03-27",
                    "from": "MusicApp <billing@musicapp.example>",
                    "subject": "Ihre Rechnung #MUS-7788",
                    "body_text": "Gesamtbetrag: 7,99 €",
                }
            ],
            provider="Gmail",
            source_ref="fp_guard_test",
        )
        match_receipt_context(con)
        fp_count = con.execute(
            "SELECT context_count FROM analytics.booked_transactions WHERE tx_key = 'tx-energy-fp'"
        ).fetchone()[0]
        assert fp_count == 0
    finally:
        con.close()

    # 6. Config-driven Gmail & Google Sheets parsing in warehouse.config (zero wrapper scripts)
    from warehouse.config import ConfigError, load_user_config

    cfg_dir = base / "cfg-test"
    cfg_dir.mkdir()
    write_json(
        cfg_dir / "config.json",
        {
            "banks": ["C24"],
            "gmail": {
                "enabled": True,
                "days": 60,
                "save_attachments": True,
                "gdrive_folder_id": "drv-root-1",
                "ipv4": True,
            },
            "export": {
                "google_sheets": {
                    "enabled": True,
                    "spreadsheet_id": "sheet-xyz",
                    "full": True,
                    "timeout": 45,
                    "ipv4": True,
                }
            },
        },
    )
    loaded = load_user_config(cfg_dir)
    assert loaded["gmail"]["enabled"] is True
    assert loaded["gmail"]["days"] == 60
    assert loaded["gmail"]["gdrive_folder_id"] == "drv-root-1"
    assert loaded["gmail"]["credentials"] == str(cfg_dir / "gmail-credentials.json")
    assert loaded["export"]["google_sheets"]["enabled"] is True
    assert loaded["export"]["google_sheets"]["spreadsheet_id"] == "sheet-xyz"
    assert loaded["export"]["google_sheets"]["timeout"] == 45
    assert loaded["export"]["google_sheets"]["ipv4"] is True

    # Path traversal in config.json must be rejected
    write_json(cfg_dir / "config.json", {"gmail": {"credentials": "../../etc/passwd"}})
    try:
        load_user_config(cfg_dir)
    except ConfigError:
        pass
    else:
        raise AssertionError("Expected ConfigError for path traversal in config.json")

    # 7. Read-only IMAP connector (Gmail X-GM-RAW + localized \All folder + generic IMAP + chmod 600 guard)
    from connectors.imap_mail import fetch_imap_messages

    imap_env = base / "imap.env"
    imap_env.write_text("IMAP_USER=test@example.com\nIMAP_PASSWORD=abcd efgh ijkl mnop\n", encoding="utf-8")
    os.chmod(imap_env, 0o644)
    try:
        fetch_imap_messages(host="imap.gmail.com", credentials_path=imap_env, imap_factory=lambda h, p: None)
    except WarehouseError:
        pass
    else:
        raise AssertionError("Expected WarehouseError for insecure 0644 imap.env")

    os.chmod(imap_env, 0o600)
    sample_eml = (
        b"Message-ID: <imap-inv-1@example.test>\r\n"
        b"Date: Thu, 19 Mar 2026 09:30:00 +0100\r\n"
        b"From: StromWerk <rechnung@stromwerk.example>\r\n"
        b"Subject: Ihre Strom-Rechnung 03/2026\r\n"
        b"MIME-Version: 1.0\r\n"
        b"Content-Type: multipart/mixed; boundary=\"B1\"\r\n\r\n"
        b"--B1\r\nContent-Type: text/plain; charset=utf-8\r\n\r\n"
        b"Rechnungsnummer: STR-2026-03\r\nGesamtbetrag: 89,40 EUR\r\n"
        b"--B1\r\nContent-Type: application/pdf; name=\"Rechnung_Strom.pdf\"\r\n"
        b"Content-Disposition: attachment; filename=\"Rechnung_Strom.pdf\"\r\n"
        b"Content-Transfer-Encoding: base64\r\n\r\n"
        + base64.b64encode(b"%PDF-1.4\n% synthetic strom pdf\n")
        + b"\r\n--B1--\r\n"
    )
    private_eml = (
        b"Message-ID: <priv-1@example.test>\r\n"
        b"Date: Thu, 19 Mar 2026 10:00:00 +0100\r\n"
        b"From: Friend <friend@example.test>\r\n"
        b"Subject: Dinner tonight?\r\n"
        b"Content-Type: text/plain; charset=utf-8\r\n\r\nSee you at 7!\r\n"
    )

    imap_log = []

    class FakeImapClient:
        def __init__(self, is_gmail: bool):
            self.is_gmail = is_gmail

        def login(self, user, password):
            imap_log.append(("login", user, password))
            return "OK", [b"Logged in"]

        def list(self):
            if self.is_gmail:
                return "OK", [rb'(\HasNoChildren \All) "/" "[Gmail]/Alle Nachrichten"']
            return "OK", [rb'(\HasNoChildren) "/" "INBOX"']

        def select(self, mailbox, readonly=False):
            assert readonly is True, "IMAP must always select readonly=True!"
            imap_log.append(("select", mailbox, readonly))
            return "OK", [b"2"]

        def uid(self, cmd, *args):
            if cmd == "SEARCH":
                imap_log.append(("search", args))
                if self.is_gmail and "X-GM-RAW" in args:
                    return "OK", [b"101"]
                return "OK", [b"101 102"]
            if cmd == "FETCH":
                uid_s, spec = args[0], args[1]
                assert "BODY.PEEK" in spec, "IMAP must always use BODY.PEEK to preserve \\Seen!"
                if "HEADER.FIELDS" in spec:
                    hdr = b"From: StromWerk\r\nSubject: Ihre Strom-Rechnung 03/2026\r\n" if uid_s == "101" else b"From: Friend\r\nSubject: Dinner tonight?\r\n"
                    return "OK", [(b"1 (BODY[HEADER.FIELDS] {40}", hdr), b")"]
                if uid_s == "101":
                    meta = b"1 (X-GM-MSGID 1829000000000000 X-GM-THRID 1829000000000001 BODY[] {500}" if self.is_gmail else b"1 (BODY[] {500}"
                    return "OK", [(meta, sample_eml), b")"]
                return "OK", [(b"2 (BODY[] {100}", private_eml), b")"]
            return "NO", []

        def logout(self):
            return "BYE", []

    # Gmail IMAP: strips app password spaces, detects localized '[Gmail]/Alle Nachrichten', sets gmail_link + thread_id + PDF attachment
    gm_recs = fetch_imap_messages(
        host="imap.gmail.com",
        credentials_path=imap_env,
        folder="auto",
        newer_than_days=30,
        imap_factory=lambda h, p: FakeImapClient(is_gmail=True),
    )
    assert ("login", "test@example.com", "abcdefghijklmnop") in imap_log
    assert any(e[0] == "select" and "Alle Nachrichten" in e[1] and e[2] is True for e in imap_log)
    assert len(gm_recs) == 1
    assert gm_recs[0]["gmail_link"].startswith("https://mail.google.com/mail/u/0/#all/")
    assert gm_recs[0]["thread_id"] is not None
    assert gm_recs[0]["attachments"][0]["filename"] == "Rechnung_Strom.pdf"

    # Generic IMAP (e.g. Posteo/GMX/iCloud): pre-filters headers and skips private non-financial email (uid 102)!
    gen_recs = fetch_imap_messages(
        host="imap.gmx.net",
        credentials_path=imap_env,
        folder="auto",
        newer_than_days=30,
        imap_factory=lambda h, p: FakeImapClient(is_gmail=False),
    )
    assert len(gen_recs) == 1
    assert "Strom-Rechnung" in gen_recs[0]["subject"]

    # Email config block parsing in warehouse.config
    write_json(
        cfg_dir / "config.json",
        {
            "email": {
                "enabled": True,
                "host": "imap.gmail.com",
                "folder": "auto",
                "days": 60,
                "gdrive_folder_id": "drv-123",
                "ipv4": True,
            }
        },
    )
    e_cfg = load_user_config(cfg_dir)["email"]
    assert e_cfg["enabled"] is True
    assert e_cfg["provider"] == "Gmail"
    assert e_cfg["credentials"] == str(cfg_dir / "imap.env")
    assert e_cfg["gdrive_folder_id"] == "drv-123"


def main() -> None:
    os.umask(0o077)
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        db_path = build_synthetic_db(base)
        test_merchant_aliases_and_unmapped(base, db_path)
        test_email_ingest_and_context_matching(base, db_path)
        test_exports_and_cli_and_mocked_gmail_api(base, db_path)
        test_pdf_gdrive_and_annotation_writeback(base, db_path)
    print("OK")


if __name__ == "__main__":
    main()
