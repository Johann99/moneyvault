"""Synthetischer Offline-Test für das dreischichtige DuckDB-Warehouse inkl. Migration & Matching."""

from datetime import datetime, timezone
from decimal import Decimal
import json
import os
from pathlib import Path
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from warehouse import ingest_imports_dir, open_warehouse, run_matching
from warehouse.ingest import WarehouseError


def write_json(path: Path, payload) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def build_synthetic_imports(root: Path) -> None:
    # --- Lauf 1: C24 LEGACY (nur number, noch kein identification_hash!) + Pocket ---
    c24_run1 = root / "C24" / "20260315-100000-000001"
    write_json(
        c24_run1 / "index.json",
        {
            "ab": "2026-01-01",
            "tag": "2026-03-15",
            "accounts": [
                {
                    "index": 1,
                    "number": "0000000042",
                    "pages": 2,
                },
                {
                    "index": 2,
                    "number": "0000000099",
                    "pages": 1,
                },
            ],
        },
    )
    write_json(
        c24_run1 / "konto-1" / "balances.json",
        {
            "balances": [
                {
                    "balance_type": "CLBD",
                    "reference_date": "2026-03-15",
                    "balance_amount": {"currency": "EUR", "amount": "2500.00"},
                }
            ]
        },
    )
    write_json(
        c24_run1 / "konto-2" / "balances.json",
        {
            "balances": [
                {
                    "balance_type": "CLBD",
                    "reference_date": "2026-03-15",
                    "balance_amount": {"currency": "EUR", "amount": "200.00"},
                }
            ]
        },
    )
    write_json(
        c24_run1 / "konto-1" / "page-0001.json",
        {
            "continuation_key": "cursor-2",
            "transactions": [
                {
                    "entry_reference": "C24-REF-1",
                    "status": "BOOK",
                    "booking_date": "2026-03-01",
                    "value_date": "2026-03-01",
                    "credit_debit_indicator": "CRDT",
                    "transaction_amount": {"currency": "EUR", "amount": "3000.00"},
                    "debtor": {"name": "Musterfirma GmbH"},
                    "remittance_information": ["Gehalt", "03/2026"],
                },
                {
                    "entry_reference": "C24-REF-2",
                    "status": "BOOK",
                    "booking_date": "2026-03-05",
                    "value_date": "2026-03-05",
                    "credit_debit_indicator": "DBIT",
                    "transaction_amount": {"currency": "EUR", "amount": "500.00"},
                    "creditor": {"name": "Eigenkonto N26"},
                    "remittance_information": ["Umbuchung"],
                },
                {
                    "entry_reference": "C24-REF-POCKET-OUT",
                    "status": "BOOK",
                    "booking_date": "2026-03-06",
                    "value_date": "2026-03-06",
                    "credit_debit_indicator": "DBIT",
                    "transaction_amount": {"currency": "EUR", "amount": "150.00"},
                    "creditor": {"name": "Pocket Urlaub"},
                    "creditor_account": {"iban": "DE00000000000000000099"},
                },
                # Unabhängige Ausgabe am 08.03., gleicher Betrag wie N26-Gutschrift -> KEIN False Positive!
                {
                    "entry_reference": "C24-REF-UNRELATED",
                    "status": "BOOK",
                    "booking_date": "2026-03-08",
                    "credit_debit_indicator": "DBIT",
                    "transaction_amount": {"currency": "EUR", "amount": "40.00"},
                    "creditor": {"name": "Laden A"},
                },
            ],
        },
    )
    write_json(
        c24_run1 / "konto-1" / "page-0002.json",
        {
            "transactions": [
                {
                    "entry_reference": "C24-REF-3",
                    "status": "PDNG",
                    "booking_date": "2026-03-14",
                    "credit_debit_indicator": "DBIT",
                    "transaction_amount": {"currency": "EUR", "amount": "25.00"},
                    "creditor": {"name": "PayPal Europe"},
                    "remittance_information": ["PP.1234.PP"],
                }
            ]
        },
    )
    write_json(
        c24_run1 / "konto-2" / "page-0001.json",
        {
            "transactions": [
                {
                    "entry_reference": "C24-POCKET-IN",
                    "status": "BOOK",
                    "booking_date": "2026-03-06",
                    "value_date": "2026-03-06",
                    "credit_debit_indicator": "CRDT",
                    "transaction_amount": {"currency": "EUR", "amount": "150.00"},
                    "debtor": {"name": "Smartkonto"},
                    "debtor_account": {"iban": "DE00000000000000000042"},
                }
            ]
        },
    )

    n26_run1 = root / "N26" / "20260315-100500-000001"
    write_json(
        n26_run1 / "index.json",
        {
            "ab": "2026-01-01",
            "tag": "2026-03-15",
            "accounts": [
                {
                    "index": 1,
                    "number": None,
                    "identification_hash": "n26-main-hash",
                    "currency": "EUR",
                    "cash_account_type": "CACC",
                    "product": "Standard",
                    "account_id_type": "iban",
                    "pages": 1,
                }
            ],
        },
    )
    write_json(
        n26_run1 / "konto-1" / "balances.json",
        {
            "balances": [
                {
                    "balance_type": "CLBD",
                    "reference_date": "2026-03-15",
                    "balance_amount": {"currency": "EUR", "amount": "800.00"},
                }
            ]
        },
    )
    write_json(
        n26_run1 / "konto-1" / "page-0001.json",
        {
            "transactions": [
                {
                    "transaction_id": "N26-TX-1",
                    "status": "BOOK",
                    "booking_date": "2026-03-05",
                    "value_date": "2026-03-05",
                    "credit_debit_indicator": "CRDT",
                    "transaction_amount": {"currency": "EUR", "amount": "500.00"},
                    "debtor": {"name": "Eigenkonto C24"},
                    "remittance_information": ["Umbuchung"],
                },
                # Unabhängige Gutschrift am 08.03. von anderer Person -> darf nicht als Umbuchung verknüpft werden!
                {
                    "transaction_id": "N26-TX-UNRELATED",
                    "status": "BOOK",
                    "booking_date": "2026-03-08",
                    "credit_debit_indicator": "CRDT",
                    "transaction_amount": {"currency": "EUR", "amount": "40.00"},
                    "debtor": {"name": "Bekannter B"},
                    "remittance_information": ["Kino"],
                },
            ]
        },
    )

    pp_run1 = root / "PayPal" / "20260315-101000-000001"
    write_json(
        pp_run1 / "index.json",
        {
            "ab": "2026-01-01",
            "tag": "2026-03-15",
            "accounts": [
                {
                    "index": 1,
                    "number": None,
                    "identification_hash": "pp-wallet-hash",
                    "currency": "EUR",
                    "cash_account_type": "OTHR",
                    "account_id_type": "OTHI",
                    "pages": 1,
                }
            ],
        },
    )
    write_json(
        pp_run1 / "konto-1" / "balances.json",
        {
            "balances": [
                {
                    "balance_type": "XPCD",
                    "reference_date": "2026-03-15",
                    "balance_amount": {"currency": "EUR", "amount": "0.00"},
                }
            ]
        },
    )
    write_json(
        pp_run1 / "konto-1" / "page-0001.json",
        {
            "transactions": [
                # Realistisches PayPal-Muster: transaction_date statt booking_date, Fallback + MONEY_TRANSFER + RJCT
                {
                    "status": "BOOK",
                    "transaction_date": "2026-03-14",
                    "credit_debit_indicator": "DBIT",
                    "transaction_amount": {"currency": "EUR", "amount": "25.00"},
                    "bank_transaction_code": {"code": "PAYMENT", "sub_code": "PAYMENT"},
                    "creditor": {"name": "Beispielshop"},
                    "remittance_information": ["Bestellung 1"],
                },
                {
                    "status": "BOOK",
                    "transaction_date": "2026-03-10",
                    "credit_debit_indicator": "DBIT",
                    "transaction_amount": {"currency": "EUR", "amount": "3.50"},
                    "bank_transaction_code": {"code": "PAYMENT", "sub_code": "PAYMENT"},
                    "creditor": {"name": "Bäckerei"},
                },
                {
                    "status": "BOOK",
                    "transaction_date": "2026-03-10",
                    "credit_debit_indicator": "DBIT",
                    "transaction_amount": {"currency": "EUR", "amount": "3.50"},
                    "bank_transaction_code": {"code": "PAYMENT", "sub_code": "PAYMENT"},
                    "creditor": {"name": "Bäckerei"},
                },
                {
                    "status": "BOOK",
                    "transaction_date": "2026-03-18",
                    "credit_debit_indicator": "DBIT",
                    "transaction_amount": {"currency": "EUR", "amount": "60.00"},
                    "bank_transaction_code": {"code": "PAYMENT", "sub_code": "MONEY_TRANSFER"},
                    "creditor": {"name": "Bankkonto Auszahlung"},
                },
                {
                    "status": "RJCT",
                    "transaction_date": "2026-03-11",
                    "credit_debit_indicator": "DBIT",
                    "transaction_amount": {"currency": "EUR", "amount": "99.00"},
                    "creditor": {"name": "Abgelehnter Kauf"},
                },
            ]
        },
    )

    # --- Lauf 2: C24 NACH NEUANMELDUNG (mit identification_hash UND number -> sanfte Migration!) ---
    c24_run2 = root / "C24" / "20260320-100000-000001"
    write_json(
        c24_run2 / "index.json",
        {
            "ab": "2026-03-01",
            "tag": "2026-03-20",
            "accounts": [
                {
                    "index": 1,
                    "number": "0000000042",
                    "identification_hash": "c24-main-hash",
                    "currency": "EUR",
                    "cash_account_type": "CACC",
                    "product": "Smartkonto",
                    "account_id_type": "iban",
                    "pages": 1,
                },
                {
                    "index": 2,
                    "number": "0000000099",
                    "identification_hash": "c24-pocket-hash",
                    "currency": "EUR",
                    "cash_account_type": "CACC",
                    "product": "Pocket",
                    "account_id_type": "iban",
                    "pages": 1,
                },
            ],
        },
    )
    write_json(
        c24_run2 / "konto-1" / "balances.json",
        {
            "balances": [
                {
                    "balance_type": "CLBD",
                    "reference_date": "2026-03-20",
                    "balance_amount": {"currency": "EUR", "amount": "2400.00"},
                }
            ]
        },
    )
    write_json(
        c24_run2 / "konto-2" / "balances.json",
        {
            "balances": [
                {
                    "balance_type": "CLBD",
                    "reference_date": "2026-03-20",
                    "balance_amount": {"currency": "EUR", "amount": "200.00"},
                }
            ]
        },
    )
    write_json(
        c24_run2 / "konto-1" / "page-0001.json",
        {
            "transactions": [
                {
                    "entry_reference": "C24-REF-2",
                    "status": "BOOK",
                    "booking_date": "2026-03-05",
                    "value_date": "2026-03-05",
                    "credit_debit_indicator": "DBIT",
                    "transaction_amount": {"currency": "EUR", "amount": "500.00"},
                    "creditor": {"name": "Eigenkonto N26"},
                    "remittance_information": ["Umbuchung"],
                },
                {
                    "entry_reference": "C24-REF-3",
                    "status": "BOOK",
                    "booking_date": "2026-03-16",
                    "value_date": "2026-03-16",
                    "credit_debit_indicator": "DBIT",
                    "transaction_amount": {"currency": "EUR", "amount": "25.00"},
                    "creditor": {"name": "PayPal Europe"},
                    "remittance_information": ["PP.1234.PP", "Beispielshop"],
                },
                {
                    "entry_reference": "C24-REF-PP-WITHDRAW",
                    "status": "BOOK",
                    "booking_date": "2026-03-19",
                    "value_date": "2026-03-19",
                    "credit_debit_indicator": "CRDT",
                    "transaction_amount": {"currency": "EUR", "amount": "60.00"},
                    "debtor": {"name": "PayPal Europe"},
                    "remittance_information": ["Auszahlung"],
                },
                {
                    "entry_reference": "C24-REF-4",
                    "status": "BOOK",
                    "booking_date": "2026-03-19",
                    "value_date": "2026-03-19",
                    "credit_debit_indicator": "DBIT",
                    "transaction_amount": {"currency": "EUR", "amount": "75.00"},
                    "creditor": {"name": "Supermarkt"},
                    "remittance_information": ["Einkauf"],
                },
            ]
        },
    )
    write_json(c24_run2 / "konto-2" / "page-0001.json", {"transactions": []})

    # --- Lauf 3: C24 unvollständig (nur identification_hash -> muss dasselbe Konto treffen, aber Fortschritt NICHT ändern) ---
    c24_broken = root / "C24" / "20260325-100000-000001"
    write_json(
        c24_broken / "index.json",
        {
            "ab": "2026-03-15",
            "tag": "2026-03-25",
            "accounts": [
                {
                    "index": 1,
                    "number": None,
                    "identification_hash": "c24-main-hash",
                    "currency": "EUR",
                    "pages": 1,
                }
            ],
        },
    )
    write_json(
        c24_broken / "konto-1" / "page-0001.json",
        {
            "continuation_key": "dangling-cursor",
            "transactions": [
                {
                    "entry_reference": "C24-REF-BROKEN",
                    "status": "BOOK",
                    "booking_date": "2026-03-24",
                    "credit_debit_indicator": "DBIT",
                    "transaction_amount": {"currency": "EUR", "amount": "999.00"},
                }
            ],
        },
    )


def main() -> None:
    os.umask(0o077)
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        imports_root = base / "imports"
        build_synthetic_imports(imports_root)

        db_dir = base / "private-db"
        db_dir.mkdir(mode=0o700)
        db_path = db_dir / "warehouse.duckdb"
        con = open_warehouse(str(db_path))

        first = ingest_imports_dir(con, imports_root)
        assert first["runs_processed"] == 5
        assert first["accounts_complete"] == 6
        assert first["accounts_incomplete"] == 1
        assert first["tx_inserted"] == 15  # C24: 8, N26: 2, PayPal: 5 (inkl. 1 RJCT)
        assert first["tx_updated"] == 1  # C24-REF-3: PDNG -> BOOK
        assert first["tx_unchanged"] == 1  # C24-REF-2 überlappend trotz Migration!

        # Idempotenz: zweiter Durchlauf darf nichts vervielfachen oder neu historisieren
        second = ingest_imports_dir(con, imports_root)
        assert second["tx_inserted"] == 0
        assert second["tx_updated"] == 0

        # C24-Kontomigration prüfen: genau 2 C24-Konten (kein Duplikat!), auf identification_hash hochgestuft
        c24_accts = con.execute(
            """
            SELECT account_key, identity_confidence, identification_hash,
                   last_complete_run, CAST(watermark_booking_date AS VARCHAR),
                   CAST(watermark_run_date AS VARCHAR)
            FROM normalized.accounts
            WHERE provider = 'C24'
            ORDER BY account_key
            """
        ).fetchall()
        assert c24_accts == [
            (
                "C24:num:0000000042",
                "identification_hash",
                "c24-main-hash",
                "20260320-100000-000001",
                "2026-03-19",
                "2026-03-20",
            ),
            (
                "C24:num:0000000099",
                "identification_hash",
                "c24-pocket-hash",
                "20260320-100000-000001",
                "2026-03-06",
                "2026-03-20",
            ),
        ]

        # Unvollständiger Abruf wurde in raw protokolliert, aber nicht normalisiert
        raw_incomplete = con.execute(
            "SELECT is_complete, incomplete_reason, account_key FROM raw.account_runs WHERE run_stamp = '20260325-100000-000001'"
        ).fetchone()
        assert raw_incomplete == (False, "broken_continuation_page_1", "C24:num:0000000042")
        assert con.execute(
            "SELECT COUNT(*) FROM normalized.transactions WHERE entry_reference = 'C24-REF-BROKEN'"
        ).fetchone()[0] == 0

        # Schlüsselstrategien pro Anbieter prüfen
        strategies = dict(
            con.execute(
                "SELECT provider, MIN(key_strategy) FROM normalized.transactions GROUP BY provider"
            ).fetchall()
        )
        assert strategies == {
            "C24": "entry_reference",
            "N26": "transaction_id",
            "PayPal": "fingerprint_fallback",
        }

        # Historisierung für C24-REF-3 prüfen (Version 1 PDNG -> Version 2 BOOK)
        hist = con.execute(
            """
            SELECT h.version_num, h.status, CAST(h.booking_date AS VARCHAR)
            FROM normalized.transaction_history h
            JOIN normalized.transactions t ON t.tx_key = h.tx_key
            WHERE t.entry_reference = 'C24-REF-3'
            ORDER BY h.version_num
            """
        ).fetchall()
        assert hist == [(1, "PDNG", "2026-03-14"), (2, "BOOK", "2026-03-16")]

        # Manuellen Link anlegen, um Schutz vor Überschreiben durch auto_matcher zu testen
        manual_tx = con.execute(
            "SELECT tx_key FROM normalized.transactions WHERE entry_reference = 'C24-REF-1'"
        ).fetchone()[0]
        con.execute(
            """
            INSERT INTO normalized.transaction_links (
                link_id, tx_key, link_type, role, confidence, created_by, created_at
            ) VALUES ('manual:1', ?, 'refund', 'source', 'high', 'user', ?)
            """,
            [manual_tx, datetime.now(timezone.utc)],
        )

        # Automatisches Matching ausführen (2x für Idempotenz!)
        m1 = run_matching(con)
        m2 = run_matching(con)
        assert m1 == m2
        # Erwartet: 3 interne Umbuchungen (C24<->N26, C24<->Pocket, PayPal MONEY_TRANSFER<->C24) + 1 PayPal-Funding (25 EUR)
        assert m1["internal_transfer_pairs"] == 3
        assert m1["paypal_funding_pairs"] == 1
        assert m1["auto_link_rows"] == 8
        # Manueller Link bleibt erhalten
        assert con.execute(
            "SELECT COUNT(*) FROM normalized.transaction_links WHERE created_by = 'user'"
        ).fetchone()[0] == 1

        # Analytische Schicht nach automatischem Matching prüfen:
        # Originalbuchungen (BOOK): 14; ausgeschlossen: 6 Umbuchungs-Legs + 1 Funding-Leg = 7 effektive Buchungen!
        # Effektive Einnahmen: 3000 (Gehalt) + 40 (Bekannter B) = 3040.00
        # Effektive Ausgaben: 40 (Laden A) + 75 (Supermarkt) + 25 (Beispielshop via PayPal) + 3.50 + 3.50 = 147.00
        after = con.execute(
            """
            SELECT booked_count, effective_count, effective_income, effective_expense, effective_net
            FROM analytics.monthly_cashflow
            """
        ).fetchone()
        assert after == (
            14,
            7,
            Decimal("3040.00"),
            Decimal("147.00"),
            Decimal("2893.00"),
        )

        # Net-Worth-Verlauf über Stichtage prüfen (4 Konten mit Saldo)
        net_worth = con.execute(
            """
            SELECT CAST(as_of_date AS VARCHAR), currency, account_count, total_balance
            FROM analytics.net_worth_by_date
            """
        ).fetchall()
        assert net_worth == [
            ("2026-03-15", "EUR", 4, Decimal("3500.00")),
            ("2026-03-20", "EUR", 4, Decimal("3400.00")),
        ]

        con.close()

        # Schutzprüfung: unsichere Verzeichnisrechte (0755) müssen abgelehnt werden
        insecure_dir = base / "public-db"
        insecure_dir.mkdir(mode=0o755)
        os.chmod(insecure_dir, 0o755)
        try:
            open_warehouse(str(insecure_dir / "bad.duckdb"))
        except WarehouseError:
            pass
        else:
            raise AssertionError("WarehouseError für unsichere Verzeichnisrechte erwartet")

    print("OK")


if __name__ == "__main__":
    main()
