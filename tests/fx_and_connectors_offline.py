"""Synthetischer Offline-Test für FX-Extraktion, Multi-Currency-Approximation, CSV/CAMT.053, Assets, Kurse & Matching."""

from datetime import date
from decimal import Decimal
import json
import os
from pathlib import Path
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from connectors import (  # noqa: E402
    ingest_camt053,
    ingest_fx_rates,
    ingest_generic_csv,
    ingest_manual_assets,
    ingest_market_prices,
    ingest_trade_republic_csv,
)
from warehouse import (  # noqa: E402
    WarehouseError,
    get_monthly_cashflow,
    get_total_net_worth,
    ingest_imports_dir,
    open_warehouse,
    run_matching,
)


def write_json(path: Path, payload) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def main() -> None:
    os.umask(0o077)
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        db_path = base / "warehouse.duckdb"
        con = open_warehouse(str(db_path))

        # 1. Enable Banking Run mit:
        #    - normaler EUR-Buchung
        #    - Fremdwährungs-Kartenzahlung auf EUR-Konto inkl. echtem Bankkurs (exchange_rate)
        #    - echtem USD-Fremdwährungskonto (ohne Bankkurs -> EZB-Approximation)
        #    - CHF-Konto ohne FX-Kurs -> unconverted_count > 0
        #    - Depot-Einzahlung an Trade Republic & Kreditkarten-Abrechnung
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
                        "number": "0000001234",
                        "identification_hash": "c24-eur-1",
                        "currency": "EUR",
                        "cash_account_type": "CACC",
                        "product": "Girokonto",
                        "pages": 1,
                    },
                    {
                        "index": 2,
                        "identification_hash": "c24-usd-1",
                        "currency": "USD",
                        "cash_account_type": "CACC",
                        "product": "USD Pocket",
                        "pages": 1,
                    },
                    {
                        "index": 3,
                        "identification_hash": "c24-chf-1",
                        "currency": "CHF",
                        "cash_account_type": "CACC",
                        "product": "CHF Pocket",
                        "pages": 1,
                    },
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
                        "balance_amount": {"currency": "EUR", "amount": "5000.00"},
                    }
                ]
            },
        )
        write_json(
            run_dir / "konto-1" / "page-0001.json",
            {
                "transactions": [
                    {
                        "entry_reference": "EUR-1",
                        "status": "BOOK",
                        "booking_date": "2026-03-05",
                        "credit_debit_indicator": "DBIT",
                        "transaction_amount": {"currency": "EUR", "amount": "50.00"},
                        "creditor": {"name": "US Cloud Host"},
                        "exchange_rate": {
                            "unit_currency": "EUR",
                            "exchange_rate": "1.085000",
                            "rate_type": "SALE",
                            "instructed_amount": {"currency": "USD", "amount": "54.25"},
                        },
                    },
                    {
                        "entry_reference": "DEPOT-1",
                        "status": "BOOK",
                        "booking_date": "2026-03-10",
                        "credit_debit_indicator": "DBIT",
                        "transaction_amount": {"currency": "EUR", "amount": "500.00"},
                        "creditor": {"name": "Trade Republic Bank GmbH"},
                        "remittance_information": ["Einzahlung Depot"],
                    },
                    {
                        "entry_reference": "CC-SETTLE-1",
                        "status": "BOOK",
                        "booking_date": "2026-03-25",
                        "credit_debit_indicator": "DBIT",
                        "transaction_amount": {"currency": "EUR", "amount": "120.00"},
                        "creditor": {"name": "Barclays Kreditkarte Abrechnung"},
                        "remittance_information": ["Visa Monatsabrechnung"],
                    },
                ]
            },
        )
        write_json(
            run_dir / "konto-2" / "balances.json",
            {
                "balances": [
                    {
                        "balance_type": "CLBD",
                        "reference_date": "2026-04-01",
                        "balance_amount": {"currency": "USD", "amount": "1100.00"},
                    }
                ]
            },
        )
        write_json(
            run_dir / "konto-2" / "page-0001.json",
            {
                "transactions": [
                    {
                        "entry_reference": "USD-1",
                        "status": "BOOK",
                        "booking_date": "2026-03-12",
                        "credit_debit_indicator": "DBIT",
                        "transaction_amount": {"currency": "USD", "amount": "110.00"},
                        "creditor": {"name": "NYC Coffee"},
                    },
                    {
                        "entry_reference": "USD-BANKRATE",
                        "status": "BOOK",
                        "booking_date": "2026-03-15",
                        "credit_debit_indicator": "DBIT",
                        "transaction_amount": {"currency": "USD", "amount": "108.00"},
                        "creditor": {"name": "Direct FX Merchant"},
                        "exchange_rate": {
                            "unit_currency": "EUR",
                            "exchange_rate": "1.080000",
                            "instructed_amount": {"currency": "EUR", "amount": "100.00"},
                        },
                    },
                ]
            },
        )
        write_json(
            run_dir / "konto-3" / "balances.json",
            {"balances": []},
        )
        write_json(
            run_dir / "konto-3" / "page-0001.json",
            {
                "transactions": [
                    {
                        "entry_reference": "CHF-1",
                        "status": "BOOK",
                        "booking_date": "2026-03-16",
                        "credit_debit_indicator": "DBIT",
                        "transaction_amount": {"currency": "CHF", "amount": "20.00"},
                        "creditor": {"name": "Zurich Bakery"},
                    }
                ]
            },
        )

        ingest_imports_dir(con, base / "imports")

        # Bank-FX-Felder wurden auf EUR-1 gespeichert
        fx_row = con.execute(
            """
            SELECT original_amount, original_currency, fx_rate, fx_unit_currency, fx_rate_type
            FROM normalized.transactions
            WHERE entry_reference = 'EUR-1'
            """
        ).fetchone()
        assert fx_row == (Decimal("-54.25"), "USD", Decimal("1.085000"), "EUR", "SALE"), fx_row

        # 2. Lokale EZB-Referenzkurse (Wide-CSV-Format) nur für USD laden (CHF bleibt bewusst ohne Kurs!)
        ecb_csv = base / "ecb_rates.csv"
        ecb_csv.write_text("Date,USD\n2026-03-01,1.1000\n2026-03-15,1.1000\n", encoding="utf-8")
        fx_stats = ingest_fx_rates(con, ecb_csv)
        assert fx_stats["rates_loaded"] == 2
        assert fx_stats["sources"] == ["ecb_reference_approx"]

        # Prüfen der Priorität in transactions_eur_approx:
        # EUR-1 -> native (-50.00, approx=False)
        # USD-BANKRATE -> bank_rate (-100.00, approx=False)
        # USD-1 -> ecb_reference_approx (-100.00, approx=True)
        # CHF-1 -> unconverted_missing_rate (NULL, approx=True)
        tx_fx = {
            r[0]: r[1:]
            for r in con.execute(
                """
                SELECT entry_reference, eur_amount, fx_source, is_approximated_fx
                FROM analytics.transactions_eur_approx
                WHERE entry_reference IN ('EUR-1', 'USD-BANKRATE', 'USD-1', 'CHF-1')
                """
            ).fetchall()
        }
        assert tx_fx["EUR-1"] == (Decimal("-50.00"), "native", False)
        assert tx_fx["USD-BANKRATE"] == (Decimal("-100.00"), "bank_rate", False)
        assert tx_fx["USD-1"] == (Decimal("-100.00"), "ecb_reference_approx", True)
        assert tx_fx["CHF-1"] == (None, "unconverted_missing_rate", True)

        # monthly_cashflow_eur_approx meldet INCOMPLETE wegen fehlendem CHF-Kurs
        cf = get_monthly_cashflow(con, include_eur_approx=True)
        mar_approx = [r for r in cf["consolidated_eur_approx"] if r["month"] == "2026-03"][0]
        assert mar_approx["unconverted_count"] == 1
        assert mar_approx["has_approximated_fx"] is True
        assert mar_approx["fx_disclosure"].startswith("INCOMPLETE:")

        # Jetzt CHF-Kurs per JSON nachladen -> danach APPROXIMATED statt INCOMPLETE
        chf_json = base / "chf_rate.json"
        write_json(
            chf_json,
            {"rates": [{"date": "2026-03-10", "base_currency": "EUR", "quote_currency": "CHF", "rate": "0.9500"}]},
        )
        ingest_fx_rates(con, chf_json)
        cf2 = get_monthly_cashflow(con, include_eur_approx=True)
        mar_approx2 = [r for r in cf2["consolidated_eur_approx"] if r["month"] == "2026-03"][0]
        assert mar_approx2["unconverted_count"] == 0
        assert mar_approx2["has_approximated_fx"] is True
        assert Decimal(mar_approx2["approx_share_pct"]) > 0
        assert mar_approx2["fx_disclosure"].startswith("APPROXIMATED:")

        # 3. Generischer CSV-Importer: Barclays Kreditkarte inkl. Monatsabrechnung + Einzelkäufe + Cutoff
        cc_csv = base / "barclays.csv"
        cc_csv.write_text(
            "Datum;Händler;Beschreibung;Betrag;Währung;Referenz\n"
            "18.03.2026;Hotel Berlin;Übernachtung;-90,00;EUR;BAR-1\n"
            "20.03.2026;Restaurant;Abendessen;-30,00;EUR;BAR-2\n"
            "26.03.2026;Lastschrift Ausgleich;Abrechnung März;120,00;EUR;BAR-SETTLE\n"
            "02.04.2026;Zukunft;Sollte Cutoff greifen;-10,00;EUR;BAR-CUT\n",
            encoding="utf-8",
        )
        cc_mapping = {
            "provider": "Barclays",
            "account_name": "Visa",
            "cash_account_type": "CARD",
            "currency": "EUR",
            "columns": {
                "booking_date": "Datum",
                "counterparty_name": "Händler",
                "remittance_text": "Beschreibung",
                "amount": "Betrag",
                "currency": "Währung",
                "entry_reference": "Referenz",
            },
        }
        cc_stats = ingest_generic_csv(con, cc_csv, cc_mapping, skip_on_or_after=date(2026, 4, 1))
        assert cc_stats["rows_read"] == 4
        assert cc_stats["rows_eligible"] == 3
        assert cc_stats["tx_inserted"] == 3
        # Idempotenz prüfen
        cc_stats2 = ingest_generic_csv(con, cc_csv, cc_mapping, skip_on_or_after=date(2026, 4, 1))
        assert cc_stats2["tx_inserted"] == 0 and cc_stats2["tx_unchanged"] == 3

        # 4. CAMT.053 XML-Importer (inkl. Bank-FX und Saldo + XXE-Schutz)
        camt_xml = base / "statement.xml"
        camt_xml.write_text(
            """<?xml version="1.0" encoding="UTF-8"?>
<Document xmlns="urn:iso:std:iso:20022:tech:xsd:camt.053.001.02">
  <BkToCstmrStmt>
    <Stmt>
      <Acct>
        <Id><IBAN>DE89370400440532013000</IBAN></Id>
        <Ccy>EUR</Ccy>
        <Nm>Historisches Giro</Nm>
      </Acct>
      <Bal>
        <Tp><CdOrPrtry><Cd>CLBD</Cd></CdOrPrtry></Tp>
        <Amt Ccy="EUR">800.00</Amt>
        <CdtDbtInd>CRDT</CdtDbtInd>
        <Dt><Dt>2025-12-31</Dt></Dt>
      </Bal>
      <Ntry>
        <Amt Ccy="EUR">45.00</Amt>
        <CdtDbtInd>DBIT</CdtDbtInd>
        <Sts>BOOK</Sts>
        <BookgDt><Dt>2025-12-15</Dt></BookgDt>
        <ValDt><Dt>2025-12-15</Dt></ValDt>
        <AcctSvcrRef>CAMT-REF-1</AcctSvcrRef>
        <NtryDtls>
          <TxDtls>
            <RltdPties><Cdtr><Nm>London Shop</Nm></Cdtr></RltdPties>
            <AmtDtls>
              <InstdAmt>
                <Amt Ccy="GBP">38.25</Amt>
                <CcyXchg><UnitCcy>EUR</UnitCcy><XchgRate>0.850000</XchgRate></CcyXchg>
              </InstdAmt>
            </AmtDtls>
            <RmtInf><Ustrd>Souvenirs</Ustrd></RmtInf>
          </TxDtls>
        </NtryDtls>
      </Ntry>
    </Stmt>
  </BkToCstmrStmt>
</Document>""",
            encoding="utf-8",
        )
        camt_stats = ingest_camt053(con, camt_xml, provider="DKB")
        assert camt_stats["tx_inserted"] == 1
        assert camt_stats["balances_loaded"] == 1
        camt_fx = con.execute(
            "SELECT original_amount, original_currency, fx_rate FROM normalized.transactions WHERE entry_reference = 'CAMT-REF-1'"
        ).fetchone()
        assert camt_fx == (Decimal("-38.25"), "GBP", Decimal("0.850000"))

        # XXE / DOCTYPE muss abgelehnt werden
        evil_xml = base / "evil.xml"
        evil_xml.write_text("<!DOCTYPE foo [<!ENTITY xxe SYSTEM 'file:///etc/passwd'>]><Document/>", encoding="utf-8")
        try:
            ingest_camt053(con, evil_xml, provider="DKB")
        except WarehouseError:
            pass
        else:
            raise AssertionError("XXE-XML hätte abgelehnt werden müssen")

        # 5. Trade Republic CSV + Depot-Matching + Kursdaten + Manuelle Assets
        tr_csv = base / "tr.csv"
        tr_csv.write_text(
            "date,datetime,account_type,category,type,asset_class,symbol,name,shares,price,amount,fee,tax,currency,"
            "original_amount,original_currency,fx_rate,description,transaction_id,counterparty_name,counterparty_iban,payment_reference,status\n"
            "2026-03-11,2026-03-11T10:00:00Z,DEFAULT,CASH,CUSTOMER_INBOUND,,,,, ,500.00,0,0,EUR,,,,Einzahlung,TR-IN-1,Max Mustermann,DE11100100100000001234,Einzahlung Depot,EXECUTED\n"
            "2026-03-12,2026-03-12T11:00:00Z,DEFAULT,TRADING,BUY,ETF,IE00B4L5Y983,MSCI World,5,80.00,-401.00,1.00,0,EUR,,,,Kauf,TR-BUY-1,,,,EXECUTED\n",
            encoding="utf-8",
        )
        ingest_trade_republic_csv(con, tr_csv)

        match_stats = run_matching(con)
        assert match_stats["depot_funding_pairs"] == 1, match_stats
        assert match_stats["credit_card_settlement_pairs"] == 1, match_stats

        # Prüfen: DEPOT-1 (-500 EUR) und CC-SETTLE-1 (-120 EUR) & BAR-SETTLE (+120 EUR) zählen NICHT als Ausgaben/Einnahmen!
        mar_eur = con.execute(
            "SELECT effective_expense FROM analytics.monthly_cashflow WHERE month = '2026-03' AND currency = 'EUR'"
        ).fetchone()[0]
        # Nur EUR-1 (50) + BAR-1 (90) + BAR-2 (30) = 170.00 EUR!
        assert mar_eur == Decimal("170.00"), f"Erwartet 170.00, erhalten {mar_eur}"

        # Kursdaten + Manuelle Assets laden
        prices_csv = base / "prices.csv"
        prices_csv.write_text("symbol,date,price,currency\nIE00B4L5Y983,2026-04-01,90.00,EUR\n", encoding="utf-8")
        p_stats = ingest_market_prices(con, prices_csv)
        assert p_stats["prices_loaded"] == 1

        val = con.execute(
            "SELECT market_value, unrealized_pnl, has_market_price FROM analytics.depot_valuation WHERE symbol = 'IE00B4L5Y983'"
        ).fetchone()
        # 5 shares * 90 = 450.00 EUR, net_invested = 401.00 EUR -> PnL = +49.00 EUR
        assert val == (Decimal("450.00"), Decimal("49.00"), True), val

        assets_json = base / "assets.json"
        write_json(
            assets_json,
            {
                "assets": [
                    {"name": "Notgroschen Bar", "asset_class": "cash", "as_of_date": "2026-04-01", "currency": "EUR", "amount": 1000},
                    {"name": "Studienkredit", "asset_class": "loan", "as_of_date": "2026-04-01", "currency": "EUR", "amount": 2000},
                ]
            },
        )
        a_stats = ingest_manual_assets(con, assets_json)
        assert a_stats == {"file": "assets.json", "assets_loaded": 1, "liabilities_loaded": 1, "total_items": 2}

        nw = get_total_net_worth(con, include_eur_approx=True)
        # EUR: C24 (5000) + DKB (800) + TR cash (99) + TR securities (450) + Cash (1000) - Loan (2000) = 5349.00 EUR
        # USD: C24 USD (1100 USD / 1.10 = 1000.00 EUR approx)
        # Total approx = 6349.00 EUR
        approx_nw = nw["consolidated_eur_approx"]
        assert Decimal(approx_nw["exact_amount_eur"]) == Decimal("5349.00"), approx_nw
        assert Decimal(approx_nw["approximated_amount_eur"]) == Decimal("1000.00"), approx_nw
        assert Decimal(approx_nw["total_net_worth_eur"]) == Decimal("6349.00"), approx_nw
        assert approx_nw["has_approximated_fx"] is True
        assert approx_nw["fx_disclosure"].startswith("APPROXIMATED:")

        con.close()
    print("OK")


if __name__ == "__main__":
    main()
