"""Dateibasierte Bank-Konnektoren: generischer CSV-Importer und ISO-20022-CAMT.053-XML-Importer.

Ermöglicht historische Nachimporte (vor API-Startdatum), geschlossene Konten und
Kreditkarten-Exporte — strikt lokal, idempotent und ohne Duplikate zu Live-API-Daten.
"""

import csv
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
import hashlib
import io
import json
from pathlib import Path
import re
from typing import Any, Dict, List, Optional, Tuple
import xml.etree.ElementTree as ET

import duckdb

from warehouse.ingest import (
    WarehouseError,
    _clean_str,
    _prepare_transactions,
    _sha256,
    _upsert_account,
    _upsert_transaction,
)


def _parse_flexible_date(value: Any, fmt: Optional[str] = None) -> Optional[date]:
    raw = _clean_str(value)
    if not raw:
        return None
    if fmt:
        return datetime.strptime(raw, fmt).date()
    if len(raw) >= 10 and raw[4] == "-" and raw[7] == "-":
        return date.fromisoformat(raw[:10])
    for candidate in ("%d.%m.%Y", "%d/%m/%Y", "%Y/%m/%d", "%d.%m.%y"):
        try:
            return datetime.strptime(raw, candidate).date()
        except ValueError:
            continue
    raise WarehouseError(f"Ungültiges Datumsformat in Bankdatei: {raw!r}")


def _parse_flexible_decimal(value: Any, quant: str = "0.01") -> Optional[Decimal]:
    raw = _clean_str(value)
    if raw is None:
        return None
    cleaned = raw.replace(" ", "").replace("\u00a0", "").replace("€", "").replace("EUR", "").strip()
    if not cleaned:
        return None
    if "," in cleaned and "." in cleaned:
        if cleaned.rfind(",") > cleaned.rfind("."):
            cleaned = cleaned.replace(".", "").replace(",", ".")
        else:
            cleaned = cleaned.replace(",", "")
    elif "," in cleaned:
        cleaned = cleaned.replace(",", ".")
    try:
        dec = Decimal(cleaned)
    except (InvalidOperation, ValueError) as exc:
        raise WarehouseError(f"Ungültiger Dezimalwert in Bankdatei: {raw!r}") from exc
    if not dec.is_finite():
        raise WarehouseError("Nicht-endlicher Dezimalwert in Bankdatei.")
    return dec.quantize(Decimal(quant))


def _resolve_file_account_key(
    con: duckdb.DuckDBPyConnection,
    provider: str,
    account_key: Optional[str],
    account_number: Optional[str],
    account_name: str,
) -> Tuple[str, str]:
    """Verknüpft Dateiimporte nach Möglichkeit mit bestehenden Konten derselben IBAN/Nummer."""
    if account_key:
        return account_key, "file_explicit"
    clean_num = _clean_str(account_number)
    if clean_num:
        # Falls eine deutsche IBAN angegeben ist, auch mit 10-stelligem Suffix abgleichen
        iban_clean = clean_num.replace(" ", "").upper()
        suffix = iban_clean[-10:] if len(iban_clean) == 22 and iban_clean.startswith("DE") else iban_clean
        row = con.execute(
            """
            SELECT account_key, identity_confidence
            FROM normalized.accounts
            WHERE provider = ?
              AND (account_number = ? OR account_number = ?)
            LIMIT 1
            """,
            [provider, clean_num, suffix],
        ).fetchone()
        if row:
            return row[0], row[1]
        return f"{provider}:num:{suffix}", "iban_suffix"
    slug = re.sub(r"[^A-Za-z0-9._-]+", "_", account_name.strip()).strip("_") or "default"
    return f"{provider}:file:{slug}", "file_account"


def _ingest_prepared_bank_rows(
    con: duckdb.DuckDBPyConnection,
    provider: str,
    file_name: str,
    file_sha256: str,
    account_key: str,
    confidence: str,
    account_entry: Dict[str, Any],
    api_like_rows: List[Dict[str, Any]],
    balances: Optional[List[Dict[str, Any]]] = None,
    skip_on_or_after: Optional[date] = None,
) -> Dict[str, Any]:
    now = datetime.now(timezone.utc)
    run_stamp = f"file-{file_sha256[:12]}"
    prepared = _prepare_transactions(account_key, provider, api_like_rows)
    if skip_on_or_after is not None:
        prepared = [
            tx
            for tx in prepared
            if tx["effective_date"] is None or tx["effective_date"] < skip_on_or_after
        ]

    dates = [tx["effective_date"] for tx in prepared if tx["effective_date"] is not None]
    min_date = min(dates) if dates else None
    max_date = max(dates) if dates else None

    stats: Dict[str, Any] = {
        "provider": provider,
        "account_key": account_key,
        "file": file_name,
        "rows_read": len(api_like_rows),
        "rows_eligible": len(prepared),
        "tx_inserted": 0,
        "tx_updated": 0,
        "tx_unchanged": 0,
        "balances_loaded": 0,
        "min_date": min_date.isoformat() if min_date else None,
        "max_date": max_date.isoformat() if max_date else None,
    }

    con.begin()
    try:
        con.execute(
            """
            INSERT INTO raw.file_imports (
                provider, file_sha256, file_name, row_count, min_date, max_date, ingested_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT (provider, file_sha256) DO UPDATE SET
                file_name = EXCLUDED.file_name,
                row_count = EXCLUDED.row_count,
                min_date = EXCLUDED.min_date,
                max_date = EXCLUDED.max_date,
                ingested_at = EXCLUDED.ingested_at
            """,
            [provider, file_sha256, file_name, len(api_like_rows), min_date, max_date, now],
        )

        # Konto anlegen/aktualisieren, ohne den Live-API-Watermark vorzuschieben (is_complete=False)
        _upsert_account(
            con,
            account_key=account_key,
            provider=provider,
            confidence=confidence,
            entry=account_entry,
            run_stamp=run_stamp,
            run_date=max_date,
            is_complete=False,
            max_booked_date=None,
        )

        for bal in balances or []:
            con.execute(
                """
                INSERT INTO normalized.balances (
                    account_key, provider, run_stamp, run_date, balance_type,
                    reference_date, currency, amount, last_change_date_time,
                    credit_limit_included, ingested_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, NULL, NULL, ?)
                ON CONFLICT (account_key, run_stamp, balance_type, currency) DO UPDATE SET
                    run_date = EXCLUDED.run_date,
                    reference_date = EXCLUDED.reference_date,
                    amount = EXCLUDED.amount,
                    ingested_at = EXCLUDED.ingested_at
                """,
                [
                    account_key,
                    provider,
                    run_stamp,
                    bal.get("reference_date") or max_date,
                    bal["balance_type"],
                    bal.get("reference_date"),
                    bal["currency"],
                    bal["amount"],
                    now,
                ],
            )
            stats["balances_loaded"] += 1

        for tx in prepared:
            outcome = _upsert_transaction(con, tx, run_stamp, now)
            if outcome == "inserted":
                stats["tx_inserted"] += 1
            elif outcome == "updated":
                stats["tx_updated"] += 1
            elif outcome == "unchanged":
                stats["tx_unchanged"] += 1
        con.commit()
    except Exception:
        con.rollback()
        raise

    return stats


def ingest_generic_csv(
    con: duckdb.DuckDBPyConnection,
    csv_path: Path,
    mapping: Dict[str, Any],
    skip_on_or_after: Optional[date] = None,
) -> Dict[str, Any]:
    """Importiert eine beliebige Bank-/Kreditkarten-CSV anhand einer JSON-Mapping-Spezifikation.

    Beispiel-Mapping:
      {
        "provider": "Barclays",
        "account_name": "Visa",
        "cash_account_type": "CARD",
        "currency": "EUR",
        "date_format": "%d.%m.%Y",
        "columns": {
          "booking_date": "Buchungsdatum",
          "value_date": "Valuta",
          "amount": "Betrag",
          "counterparty_name": "Empfänger",
          "remittance_text": "Verwendungszweck",
          "entry_reference": "Referenz"
        }
      }
    """
    provider = _clean_str(mapping.get("provider"))
    if not provider:
        raise WarehouseError("CSV-Mapping benötigt das Feld 'provider'.")
    cols = mapping.get("columns")
    if not isinstance(cols, dict):
        raise WarehouseError("CSV-Mapping benötigt ein Objekt 'columns'.")
    if not cols.get("booking_date") and not cols.get("transaction_date"):
        raise WarehouseError("CSV-Mapping benötigt 'columns.booking_date' oder 'columns.transaction_date'.")
    if not cols.get("amount") and not (cols.get("debit") and cols.get("credit")):
        raise WarehouseError("CSV-Mapping benötigt 'columns.amount' oder 'columns.debit' + 'columns.credit'.")

    raw_bytes = csv_path.read_bytes()
    file_sha256 = hashlib.sha256(raw_bytes).hexdigest()
    encoding = _clean_str(mapping.get("encoding"))
    if encoding:
        text = raw_bytes.decode(encoding)
    else:
        try:
            text = raw_bytes.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = raw_bytes.decode("cp1252")

    skip_rows = int(mapping.get("skip_rows") or 0)
    lines = text.splitlines()
    if skip_rows > 0:
        lines = lines[skip_rows:]
    body = "\n".join(lines).strip()
    if not body:
        raise WarehouseError("Bank-CSV ist leer.")

    delim = mapping.get("delimiter") or csv.Sniffer().sniff(lines[0], ",;\t").delimiter
    reader = csv.DictReader(io.StringIO(body), delimiter=delim)
    if not reader.fieldnames:
        raise WarehouseError("CSV-Kopfzeile fehlt.")
    header_map = {h.strip(): h for h in reader.fieldnames if h is not None}

    def get_col(row: Dict[str, Any], key: str) -> Optional[str]:
        col_name = cols.get(key)
        if not col_name:
            return None
        actual = header_map.get(col_name, col_name)
        return _clean_str(row.get(actual))

    date_fmt = _clean_str(mapping.get("date_format"))
    default_currency = (_clean_str(mapping.get("currency")) or "EUR").upper()
    default_status = (_clean_str(mapping.get("default_status")) or "BOOK").upper()
    invert_sign = bool(mapping.get("invert_sign", False))

    api_rows: List[Dict[str, Any]] = []
    for row in reader:
        if not any(_clean_str(v) for v in row.values()):
            continue
        b_date = _parse_flexible_date(get_col(row, "booking_date"), date_fmt)
        t_date = _parse_flexible_date(get_col(row, "transaction_date"), date_fmt)
        v_date = _parse_flexible_date(get_col(row, "value_date"), date_fmt)

        if cols.get("amount"):
            amt = _parse_flexible_decimal(get_col(row, "amount"), "0.01")
            if amt is None:
                continue
            if invert_sign:
                amt = -amt
            dir_raw = (get_col(row, "direction") or "").upper()
            if dir_raw in ("DBIT", "DEBIT", "S", "SOLL", "-"):
                direction = "DBIT"
                amt = -abs(amt)
            elif dir_raw in ("CRDT", "CREDIT", "H", "HABEN", "+"):
                direction = "CRDT"
                amt = abs(amt)
            else:
                direction = "DBIT" if amt < 0 else "CRDT"
        else:
            debit = _parse_flexible_decimal(get_col(row, "debit"), "0.01")
            credit = _parse_flexible_decimal(get_col(row, "credit"), "0.01")
            if debit is not None and debit != 0:
                direction = "DBIT"
                amt = -abs(debit)
            elif credit is not None and credit != 0:
                direction = "CRDT"
                amt = abs(credit)
            else:
                continue

        currency = (get_col(row, "currency") or default_currency).upper()
        cp_name = get_col(row, "counterparty_name")
        cp_iban = get_col(row, "counterparty_iban")
        remittance = get_col(row, "remittance_text")
        entry_ref = get_col(row, "entry_reference")
        tx_id = get_col(row, "transaction_id")
        btc = get_col(row, "bank_transaction_code")
        status = (get_col(row, "status") or default_status).upper()

        tx_obj: Dict[str, Any] = {
            "status": status,
            "booking_date": b_date.isoformat() if b_date else None,
            "transaction_date": t_date.isoformat() if t_date else None,
            "value_date": v_date.isoformat() if v_date else None,
            "credit_debit_indicator": direction,
            "transaction_amount": {"currency": currency, "amount": f"{abs(amt):.2f}"},
            "entry_reference": entry_ref,
            "transaction_id": tx_id,
            "bank_transaction_code": btc,
            "remittance_information": [remittance] if remittance else [],
        }
        party_key = "creditor" if direction == "DBIT" else "debtor"
        acct_key = "creditor_account" if direction == "DBIT" else "debtor_account"
        if cp_name:
            tx_obj[party_key] = {"name": cp_name}
        if cp_iban:
            tx_obj[acct_key] = {"iban": cp_iban}

        # Optionale Bank-FX-Felder aus CSV übernehmen
        orig_amt = _parse_flexible_decimal(get_col(row, "original_amount"), "0.01")
        orig_cur = get_col(row, "original_currency")
        fx_rate = _parse_flexible_decimal(get_col(row, "fx_rate"), "0.000001")
        if orig_amt is not None or orig_cur or fx_rate is not None:
            ex: Dict[str, Any] = {}
            if fx_rate is not None:
                ex["exchange_rate"] = f"{fx_rate:.6f}"
            if mapping.get("fx_unit_currency"):
                ex["unit_currency"] = str(mapping["fx_unit_currency"]).upper()
            if orig_amt is not None and orig_cur:
                ex["instructed_amount"] = {"currency": orig_cur.upper(), "amount": f"{abs(orig_amt):.2f}"}
            tx_obj["exchange_rate"] = ex

        api_rows.append(tx_obj)

    account_name = _clean_str(mapping.get("account_name")) or _clean_str(mapping.get("product")) or "CSV Account"
    account_number = _clean_str(mapping.get("account_number")) or _clean_str(mapping.get("iban"))
    account_key, confidence = _resolve_file_account_key(
        con, provider, _clean_str(mapping.get("account_key")), account_number, account_name
    )
    account_entry = {
        "number": account_number,
        "currency": default_currency,
        "cash_account_type": (_clean_str(mapping.get("cash_account_type")) or "CACC").upper(),
        "product": _clean_str(mapping.get("product")) or account_name,
        "account_id_type": "CSV",
    }
    return _ingest_prepared_bank_rows(
        con=con,
        provider=provider,
        file_name=csv_path.name,
        file_sha256=file_sha256,
        account_key=account_key,
        confidence=confidence,
        account_entry=account_entry,
        api_like_rows=api_rows,
        skip_on_or_after=skip_on_or_after,
    )


def _xml_text(elem: Optional[ET.Element], path: str) -> Optional[str]:
    if elem is None:
        return None
    found = elem.find(path)
    if found is None or found.text is None:
        return None
    return _clean_str(found.text)


def _strip_ns(root: ET.Element) -> None:
    """Entfernt XML-Namespaces in-place für versionsunabhängiges CAMT.053-Parsing."""
    for elem in root.iter():
        if isinstance(elem.tag, str) and "}" in elem.tag:
            elem.tag = elem.tag.split("}", 1)[1]


def ingest_camt053(
    con: duckdb.DuckDBPyConnection,
    xml_path: Path,
    provider: str,
    product: str = "CAMT.053 Account",
    cash_account_type: str = "CACC",
    skip_on_or_after: Optional[date] = None,
) -> Dict[str, Any]:
    """Importiert einen ISO-20022-CAMT.053-Kontoauszug (XML) idempotent inkl. Salden & Bank-FX."""
    raw_bytes = xml_path.read_bytes()
    file_sha256 = hashlib.sha256(raw_bytes).hexdigest()
    # Schutz gegen XML-Entity-/DTD-Angriffe (XXE / Billion Laughs)
    head = raw_bytes[:4096].upper()
    if b"<!DOCTYPE" in head or b"<!ENTITY" in head:
        raise WarehouseError("CAMT.053-XML enthält unzulässige DTD/ENTITY-Deklarationen.")

    try:
        root = ET.fromstring(raw_bytes)
    except ET.ParseError as exc:
        raise WarehouseError(f"Ungültiges CAMT.053-XML: {exc}") from exc
    _strip_ns(root)

    stmts = root.findall(".//Stmt")
    if not stmts:
        raise WarehouseError("Kein <Stmt>-Element in CAMT.053-XML gefunden.")

    results: List[Dict[str, Any]] = []
    for idx, stmt in enumerate(stmts, start=1):
        iban = _xml_text(stmt, "./Acct/Id/IBAN")
        other_id = _xml_text(stmt, "./Acct/Id/Othr/Id")
        acct_num = iban or other_id
        acct_cur = (_xml_text(stmt, "./Acct/Ccy") or "EUR").upper()
        acct_name = _xml_text(stmt, "./Acct/Nm") or product

        balances: List[Dict[str, Any]] = []
        for bal in stmt.findall("./Bal"):
            bal_code = _xml_text(bal, "./Tp/CdOrPrtry/Cd") or "CLBD"
            amt_elem = bal.find("./Amt")
            if amt_elem is None or not amt_elem.text:
                continue
            bal_amt = _parse_flexible_decimal(amt_elem.text, "0.01")
            if bal_amt is None:
                continue
            ind = (_xml_text(bal, "./CdtDbtInd") or "CRDT").upper()
            signed_bal = -abs(bal_amt) if ind == "DBIT" else abs(bal_amt)
            bal_cur = (amt_elem.attrib.get("Ccy") or acct_cur).upper()
            ref_raw = _xml_text(bal, "./Dt/Dt") or _xml_text(bal, "./Dt/DtTm")
            ref_date = _parse_flexible_date(ref_raw) if ref_raw else None
            balances.append(
                {
                    "balance_type": bal_code,
                    "currency": bal_cur,
                    "amount": signed_bal,
                    "reference_date": ref_date,
                }
            )

        api_rows: List[Dict[str, Any]] = []
        for ntry in stmt.findall("./Ntry"):
            amt_elem = ntry.find("./Amt")
            if amt_elem is None or not amt_elem.text:
                continue
            amt = _parse_flexible_decimal(amt_elem.text, "0.01")
            if amt is None:
                continue
            currency = (amt_elem.attrib.get("Ccy") or acct_cur).upper()
            direction = (_xml_text(ntry, "./CdtDbtInd") or "DBIT").upper()
            if direction not in ("DBIT", "CRDT"):
                direction = "DBIT"
            status = (_xml_text(ntry, "./Sts") or _xml_text(ntry, "./Sts/Cd") or "BOOK").upper()
            b_raw = _xml_text(ntry, "./BookgDt/Dt") or _xml_text(ntry, "./BookgDt/DtTm")
            v_raw = _xml_text(ntry, "./ValDt/Dt") or _xml_text(ntry, "./ValDt/DtTm")
            b_date = _parse_flexible_date(b_raw) if b_raw else None
            v_date = _parse_flexible_date(v_raw) if v_raw else None
            entry_ref = _xml_text(ntry, "./AcctSvcrRef") or _xml_text(ntry, "./NtryRef")

            tx_dtls = ntry.find("./NtryDtls/TxDtls")
            tx_id = _xml_text(tx_dtls, "./Refs/TxId") or _xml_text(tx_dtls, "./Refs/EndToEndId")
            if tx_id == "NOTPROVIDED":
                tx_id = None

            if direction == "DBIT":
                cp_name = _xml_text(tx_dtls, "./RltdPties/Cdtr/Nm") or _xml_text(tx_dtls, "./RltdPties/Cdtr/Pty/Nm")
                cp_iban = _xml_text(tx_dtls, "./RltdPties/CdtrAcct/Id/IBAN")
            else:
                cp_name = _xml_text(tx_dtls, "./RltdPties/Dbtr/Nm") or _xml_text(tx_dtls, "./RltdPties/Dbtr/Pty/Nm")
                cp_iban = _xml_text(tx_dtls, "./RltdPties/DbtrAcct/Id/IBAN")

            rem_parts = [
                _clean_str(u.text)
                for u in (tx_dtls.findall("./RmtInf/Ustrd") if tx_dtls is not None else [])
                if _clean_str(u.text)
            ]
            if not rem_parts:
                addtl = _xml_text(ntry, "./AddtlNtryInf")
                if addtl:
                    rem_parts = [addtl]

            domn = _xml_text(ntry, "./BkTxCd/Domn/Cd")
            fmly = _xml_text(ntry, "./BkTxCd/Domn/Fmly/Cd")
            sub = _xml_text(ntry, "./BkTxCd/Domn/Fmly/SubFmlyCd")
            btc = ":".join(p for p in (domn, fmly, sub) if p) or _xml_text(ntry, "./BkTxCd/Prtry/Cd")

            tx_obj: Dict[str, Any] = {
                "status": status,
                "booking_date": b_date.isoformat() if b_date else None,
                "value_date": v_date.isoformat() if v_date else None,
                "credit_debit_indicator": direction,
                "transaction_amount": {"currency": currency, "amount": f"{abs(amt):.2f}"},
                "entry_reference": entry_ref,
                "transaction_id": tx_id,
                "bank_transaction_code": btc,
                "remittance_information": rem_parts,
            }
            party_key = "creditor" if direction == "DBIT" else "debtor"
            acct_key = "creditor_account" if direction == "DBIT" else "debtor_account"
            if cp_name:
                tx_obj[party_key] = {"name": cp_name}
            if cp_iban:
                tx_obj[acct_key] = {"iban": cp_iban}

            # Echte Bank-FX-Daten aus CAMT.053 AmtDtls/InstdAmt auslesen
            instd_elem = tx_dtls.find("./AmtDtls/InstdAmt/Amt") if tx_dtls is not None else None
            ccy_xchg = tx_dtls.find("./AmtDtls/InstdAmt/CcyXchg") if tx_dtls is not None else None
            if ccy_xchg is None and tx_dtls is not None:
                ccy_xchg = tx_dtls.find("./AmtDtls/TxAmt/CcyXchg")
            if instd_elem is not None or ccy_xchg is not None:
                ex: Dict[str, Any] = {}
                if instd_elem is not None and instd_elem.text:
                    inst_dec = _parse_flexible_decimal(instd_elem.text, "0.01")
                    inst_ccy = instd_elem.attrib.get("Ccy")
                    if inst_dec is not None and inst_ccy:
                        ex["instructed_amount"] = {"currency": inst_ccy.upper(), "amount": f"{abs(inst_dec):.2f}"}
                if ccy_xchg is not None:
                    rate_val = _xml_text(ccy_xchg, "./XchgRate")
                    unit_ccy = _xml_text(ccy_xchg, "./UnitCcy") or _xml_text(ccy_xchg, "./SrcCcy")
                    if rate_val:
                        ex["exchange_rate"] = rate_val
                    if unit_ccy:
                        ex["unit_currency"] = unit_ccy.upper()
                if ex:
                    tx_obj["exchange_rate"] = ex

            api_rows.append(tx_obj)

        account_key, confidence = _resolve_file_account_key(
            con, provider, None, acct_num, f"{acct_name}_{idx}"
        )
        account_entry = {
            "number": acct_num[-10:] if acct_num and len(acct_num) == 22 and acct_num.startswith("DE") else acct_num,
            "currency": acct_cur,
            "cash_account_type": cash_account_type.upper(),
            "product": acct_name,
            "account_id_type": "CAMT053",
        }
        # Bei mehreren <Stmt> in einer Datei bleibt file_sha256 eindeutig pro Statement
        stmt_sha = file_sha256 if len(stmts) == 1 else _sha256(f"{file_sha256}:stmt:{idx}")
        results.append(
            _ingest_prepared_bank_rows(
                con=con,
                provider=provider,
                file_name=xml_path.name,
                file_sha256=stmt_sha,
                account_key=account_key,
                confidence=confidence,
                account_entry=account_entry,
                api_like_rows=api_rows,
                balances=balances,
                skip_on_or_after=skip_on_or_after,
            )
        )

    if len(results) == 1:
        return results[0]
    return {
        "provider": provider,
        "file": xml_path.name,
        "statements": results,
        "tx_inserted": sum(r["tx_inserted"] for r in results),
        "tx_updated": sum(r["tx_updated"] for r in results),
        "tx_unchanged": sum(r["tx_unchanged"] for r in results),
        "balances_loaded": sum(r["balances_loaded"] for r in results),
    }
