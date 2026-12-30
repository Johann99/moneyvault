"""Synthetischer Offline-Test für den Trade-Republic-CSV-Konnektor und Depot-Views."""

from decimal import Decimal
import os
from pathlib import Path
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from connectors.trade_republic import ingest_trade_republic_csv
from warehouse import open_warehouse
from warehouse.ingest import WarehouseError

HEADER = (
    "datetime,date,account_type,category,type,asset_class,name,symbol,shares,price,"
    "amount,fee,tax,currency,original_amount,original_currency,fx_rate,description,"
    "transaction_id,counterparty_name,counterparty_iban,payment_reference,mcc_code\n"
)

SYNTHETIC_CSV_V1 = HEADER + "\n".join(
    [
        # Einzahlung
        "2026-01-05T09:00:00Z,2026-01-05,DEFAULT,CASH,TRANSFER_INSTANT_INBOUND,,,,, ,1000.00,,,EUR,,,,Einzahlung,tr-1,Eigenkonto,DE00000000000000000042,,",
        # ETF-Kauf (Bruchstücke, Gebühr)
        "2026-01-10T10:00:00Z,2026-01-10,DEFAULT,TRADING,BUY,FUND,Welt ETF,IE00SYNTH001,10.500000,50.000000,-526.00,-1.00,,EUR,,,,Sparplan,tr-2,,,,",
        # Dividende/Ausschüttung: shares=10.500000 sind Bestandsanteile am Ex-Tag -> darf Bestand NICHT erhöhen!
        "2026-03-15T12:00:00Z,2026-03-15,DEFAULT,CASH,DIVIDEND,FUND,Welt ETF,IE00SYNTH001,10.500000,,18.50,,-4.50,EUR,25.00,USD,1.080000,Dividende,tr-3,,,,",
        # Teilverkauf (negative shares)
        "2026-04-20T14:00:00Z,2026-04-20,DEFAULT,TRADING,SELL,FUND,Welt ETF,IE00SYNTH001,-2.500000,55.000000,136.50,-1.00,-2.00,EUR,,,,Verkauf,tr-4,,,,",
        # Kostenlose Einbuchung (kein Betrag, keine Währung)
        "2026-05-01T08:00:00Z,2026-05-01,DEFAULT,DELIVERY,FREE_RECEIPT,STOCK,Muster AG,DE00SYNTH002,3.000000,,,,,,,,,Gratisaktie,tr-5,,,,",
        # Tender Offer (Ausbuchung Stücke) + Cash Offer (Erlös) -> Position geschlossen!
        "2026-06-01T08:00:00Z,2026-06-01,DEFAULT,CORPORATE_ACTION,TENDER_OFFER,STOCK,Muster AG,DE00SYNTH002,-3.000000,,,,,,,,,Abfindung Stücke,tr-6,,,,",
        "2026-06-02T08:00:00Z,2026-06-02,DEFAULT,CASH,OFFER,STOCK,Muster AG,DE00SYNTH002,,,150.00,,,EUR,,,,Abfindung Bar,tr-7,,,,",
        # Zinsen + Steueroptimierung
        "2026-06-30T22:00:00Z,2026-06-30,DEFAULT,CASH,INTEREST_PAYMENT,,,,,,12.34,,-3.25,EUR,,,,Zinsen,tr-8,,,,",
        "2026-07-02T10:00:00Z,2026-07-02,DEFAULT,CASH,TAX_OPTIMIZATION,,,,,,3.25,,,EUR,,,,Steuerkorrektur,tr-9,,,,",
    ]
) + "\n"

# Version 2 korrigiert Steuer bei tr-8 (Historisierungstest)
SYNTHETIC_CSV_V2 = SYNTHETIC_CSV_V1.replace(
    "12.34,,-3.25,EUR,,,,Zinsen,tr-8",
    "12.34,,-3.00,EUR,,,,Zinsen korrigiert,tr-8",
)


def main() -> None:
    os.umask(0o077)
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        csv1 = base / "tr_v1.csv"
        csv2 = base / "tr_v2.csv"
        csv1.write_text(SYNTHETIC_CSV_V1, encoding="utf-8")
        csv2.write_text(SYNTHETIC_CSV_V2, encoding="utf-8")

        con = open_warehouse(":memory:")

        # 1. Erst-Import
        s1 = ingest_trade_republic_csv(con, csv1)
        assert s1["rows_read"] == 9
        assert s1["inserted"] == 9
        assert s1["updated"] == 0
        assert s1["min_date"] == "2026-01-05"
        assert s1["max_date"] == "2026-07-02"

        # 2. Idempotenz: gleicher Export erneut
        s1_repeat = ingest_trade_republic_csv(con, csv1)
        assert s1_repeat["inserted"] == 0
        assert s1_repeat["updated"] == 0
        assert s1_repeat["unchanged"] == 9

        # 3. Historisierung: korrigierte Datei aktualisiert genau 1 Zeile
        s2 = ingest_trade_republic_csv(con, csv2)
        assert s2["inserted"] == 0
        assert s2["updated"] == 1
        assert s2["unchanged"] == 8

        hist = con.execute(
            """
            SELECT h.version_num, h.tax_amount
            FROM normalized.security_transaction_history h
            JOIN normalized.security_transactions t ON t.sec_tx_key = h.sec_tx_key
            WHERE t.external_tx_id = 'tr-8'
            ORDER BY h.version_num
            """
        ).fetchall()
        assert hist == [(1, Decimal("-3.25")), (2, Decimal("-3.00"))]

        # 4. Depotbestände prüfen:
        #    - IE00SYNTH001: 10.5 - 2.5 = 8.0 (Dividende mit shares=10.5 hat Bestand NICHT verfälscht!)
        #    - DE00SYNTH002: 3.0 - 3.0 = 0.0 (is_open = False)
        positions = con.execute(
            """
            SELECT symbol, total_shares, is_open, buy_count, sell_count,
                   income_event_count, total_bought_amount, total_sold_amount, total_distributions
            FROM analytics.depot_positions
            ORDER BY symbol
            """
        ).fetchall()
        assert positions == [
            (
                "DE00SYNTH002",
                Decimal("0.000000"),
                False,
                0,
                0,
                0,
                Decimal("0.00"),
                Decimal("0.00"),
                Decimal("0.00"),
            ),
            (
                "IE00SYNTH001",
                Decimal("8.000000"),
                True,
                1,
                1,
                1,
                Decimal("526.00"),
                Decimal("136.50"),
                Decimal("18.50"),
            ),
        ]

        # 5. Cash-Übersicht prüfen: 1000 - 526 + 18.50 + 136.50 + 150 + 12.34 + 3.25 = 794.59
        cash = con.execute(
            """
            SELECT currency, derived_cash_balance, total_deposits, total_interest, total_distributions, total_fees
            FROM analytics.depot_cash_summary
            """
        ).fetchone()
        assert cash == (
            "EUR",
            Decimal("794.59"),
            Decimal("1000.00"),
            Decimal("12.34"),
            Decimal("18.50"),
            Decimal("2.00"),
        )

        # 6. Jahres-Steuerübersicht prüfen
        tax = con.execute(
            """
            SELECT year, interest_income, dividend_income, tax_refunds, total_withheld_tax
            FROM analytics.depot_annual_tax_summary
            """
        ).fetchone()
        assert tax == (
            "2026",
            Decimal("12.34"),
            Decimal("18.50"),
            Decimal("3.25"),
            Decimal("-9.50"),
        )

        # 7. Ungültiges CSV wird sauber abgelehnt
        bad_csv = base / "bad.csv"
        bad_csv.write_text("foo,bar\n1,2\n", encoding="utf-8")
        try:
            ingest_trade_republic_csv(con, bad_csv)
        except WarehouseError:
            pass
        else:
            raise AssertionError("WarehouseError für ungültiges CSV erwartet")

        con.close()

    print("OK")


if __name__ == "__main__":
    main()
