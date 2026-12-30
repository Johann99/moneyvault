"""Dateibasierter Read-only-Konnektor für Trade-Republic-Transaktionsexporte (CSV)."""

import argparse
from collections import Counter
import csv
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
import hashlib
import io
import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import duckdb

from warehouse.ingest import WarehouseError, open_warehouse

PROVIDER = "TradeRepublic"
REQUIRED_COLUMNS = {"date", "category", "type", "amount", "shares"}
POSITION_CATEGORIES = {"TRADING", "DELIVERY", "CORPORATE_ACTION"}


def _sha256_str(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _clean_str(value: Any) -> Optional[str]:
    if not isinstance(value, str):
        return None
    s = value.strip()
    return s or None


def _parse_decimal(value: Any, quant: str) -> Optional[Decimal]:
    raw = _clean_str(value)
    if raw is None:
        return None
    cleaned = raw.replace(" ", "")
    if "," in cleaned and "." in cleaned:
        cleaned = cleaned.replace(".", "").replace(",", ".")
    elif "," in cleaned:
        cleaned = cleaned.replace(",", ".")
    try:
        dec = Decimal(cleaned)
    except (InvalidOperation, ValueError) as exc:
        raise WarehouseError(f"Ungültiger Dezimalwert in Trade-Republic-CSV: {raw}") from exc
    if not dec.is_finite():
        raise WarehouseError("Nicht-endlicher Dezimalwert in Trade-Republic-CSV.")
    return dec.quantize(Decimal(quant))


def _parse_event_date(value: Any) -> date:
    raw = _clean_str(value)
    if not raw:
        raise WarehouseError("Fehlendes Datum in Trade-Republic-CSV.")
    try:
        if len(raw) >= 10 and raw[4] == "-" and raw[7] == "-":
            return date.fromisoformat(raw[:10])
        return datetime.strptime(raw, "%d.%m.%Y").date()
    except ValueError as exc:
        raise WarehouseError(f"Ungültiges Datumsformat in Trade-Republic-CSV: {raw}") from exc


def _compute_position_delta(category: str, event_type: str, shares: Optional[Decimal]) -> Decimal:
    if category not in POSITION_CATEGORIES or shares is None:
        return Decimal("0.000000")
    if event_type == "SELL" and shares > 0:
        return -shares
    if event_type == "BUY" and shares < 0:
        return abs(shares)
    return shares


def read_trade_republic_csv(csv_path: Path) -> Tuple[str, List[Dict[str, Any]]]:
    """Liest und prüft ein Trade-Republic-CSV und gibt (file_sha256, Zeilen) zurück."""
    raw_bytes = csv_path.read_bytes()
    file_sha256 = hashlib.sha256(raw_bytes).hexdigest()
    try:
        text = raw_bytes.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw_bytes.decode("cp1252")
    if not text.strip():
        raise WarehouseError("Trade-Republic-CSV ist leer.")

    first_line = text.splitlines()[0]
    delim = csv.Sniffer().sniff(first_line, ",;\t").delimiter
    reader = csv.DictReader(io.StringIO(text), delimiter=delim)
    if not reader.fieldnames:
        raise WarehouseError("CSV-Kopfzeile fehlt.")
    fields = [name.strip().lower() for name in reader.fieldnames]
    if len(fields) != len(set(fields)) or not (REQUIRED_COLUMNS <= set(fields)):
        raise WarehouseError(
            "Erwartet wird ein Trade-Republic-Transaktionsexport mit date, category, type, amount und shares."
        )
    reader.fieldnames = fields

    rows = []
    for row_num, row in enumerate(reader, start=1):
        if None in row:
            raise WarehouseError(f"Ungültige Spaltenanzahl in CSV-Zeile {row_num + 1}.")
        rows.append(row)
    if not rows:
        raise WarehouseError("Trade-Republic-CSV enthält keine Datenzeilen.")
    return file_sha256, rows


def _prepare_rows(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    tx_id_counts = Counter(
        _clean_str(r.get("transaction_id")) for r in rows if _clean_str(r.get("transaction_id"))
    )
    fallback_occ = Counter()
    prepared = []

    for row_num, row in enumerate(rows, start=1):
        acct_type = _clean_str(row.get("account_type")) or "DEFAULT"
        account_key = f"{PROVIDER}:depot:{acct_type}"
        event_date = _parse_event_date(row.get("date"))
        event_ts = _clean_str(row.get("datetime"))
        category = (_clean_str(row.get("category")) or "UNKNOWN").upper()
        event_type = (_clean_str(row.get("type")) or "UNKNOWN").upper()
        asset_class = _clean_str(row.get("asset_class"))
        symbol = _clean_str(row.get("symbol"))
        security_name = _clean_str(row.get("name"))

        shares = _parse_decimal(row.get("shares"), "0.000001")
        pos_delta = _compute_position_delta(category, event_type, shares)
        unit_price = _parse_decimal(row.get("price"), "0.000001")
        net_amount = _parse_decimal(row.get("amount"), "0.01")
        fee_amount = _parse_decimal(row.get("fee"), "0.01")
        tax_amount = _parse_decimal(row.get("tax"), "0.01")
        currency = _clean_str(row.get("currency"))
        orig_amount = _parse_decimal(row.get("original_amount"), "0.01")
        orig_currency = _clean_str(row.get("original_currency"))
        fx_rate = _parse_decimal(row.get("fx_rate"), "0.000001")
        description = _clean_str(row.get("description"))
        external_tx_id = _clean_str(row.get("transaction_id"))
        counterparty_name = _clean_str(row.get("counterparty_name"))
        counterparty_iban = _clean_str(row.get("counterparty_iban"))
        payment_ref = _clean_str(row.get("payment_reference"))

        if external_tx_id and tx_id_counts[external_tx_id] == 1:
            key_strategy = "transaction_id"
            sec_tx_key = _sha256_str(f"{account_key}|tx_id|{external_tx_id}")
        else:
            key_strategy = "fingerprint_fallback"
            fp = "|".join(
                [
                    account_key,
                    event_date.isoformat(),
                    event_ts or "",
                    category,
                    event_type,
                    symbol or "",
                    str(shares if shares is not None else ""),
                    str(net_amount if net_amount is not None else ""),
                    currency or "",
                    description or "",
                ]
            )
            fallback_occ[fp] += 1
            sec_tx_key = _sha256_str(f"tr_fp|{fp}|#{fallback_occ[fp]}")

        canonical = json.dumps(
            {
                "event_date": event_date.isoformat(),
                "event_timestamp": event_ts,
                "category": category,
                "event_type": event_type,
                "asset_class": asset_class,
                "symbol": symbol,
                "security_name": security_name,
                "shares": f"{shares:.6f}" if shares is not None else None,
                "position_delta_shares": f"{pos_delta:.6f}",
                "unit_price": f"{unit_price:.6f}" if unit_price is not None else None,
                "net_amount": f"{net_amount:.2f}" if net_amount is not None else None,
                "fee_amount": f"{fee_amount:.2f}" if fee_amount is not None else None,
                "tax_amount": f"{tax_amount:.2f}" if tax_amount is not None else None,
                "currency": currency,
                "original_amount": f"{orig_amount:.2f}" if orig_amount is not None else None,
                "original_currency": orig_currency,
                "fx_rate": f"{fx_rate:.6f}" if fx_rate is not None else None,
                "description": description,
                "counterparty_name": counterparty_name,
                "counterparty_iban": counterparty_iban,
                "payment_reference": payment_ref,
            },
            sort_keys=True,
            ensure_ascii=False,
        )

        prepared.append(
            {
                "row_num": row_num,
                "raw_json": json.dumps(row, sort_keys=True, ensure_ascii=False),
                "sec_tx_key": sec_tx_key,
                "account_key": account_key,
                "external_tx_id": external_tx_id,
                "key_strategy": key_strategy,
                "event_timestamp": event_ts,
                "event_date": event_date,
                "category": category,
                "event_type": event_type,
                "asset_class": asset_class,
                "symbol": symbol,
                "security_name": security_name,
                "shares": shares,
                "position_delta_shares": pos_delta,
                "unit_price": unit_price,
                "net_amount": net_amount,
                "fee_amount": fee_amount,
                "tax_amount": tax_amount,
                "currency": currency,
                "original_amount": orig_amount,
                "original_currency": orig_currency,
                "fx_rate": fx_rate,
                "description": description,
                "counterparty_name": counterparty_name,
                "counterparty_iban": counterparty_iban,
                "payment_reference": payment_ref,
                "content_hash": _sha256_str(canonical),
            }
        )
    return prepared


def ingest_trade_republic_csv(
    con: duckdb.DuckDBPyConnection, csv_path: Path
) -> Dict[str, Any]:
    """Importiert ein lokales Trade-Republic-CSV idempotent in raw + normalized."""
    file_sha256, raw_rows = read_trade_republic_csv(csv_path)
    prepared = _prepare_rows(raw_rows)
    now = datetime.now(timezone.utc)
    dates = [r["event_date"] for r in prepared]

    stats = {
        "rows_read": len(prepared),
        "inserted": 0,
        "updated": 0,
        "unchanged": 0,
        "min_date": min(dates).isoformat(),
        "max_date": max(dates).isoformat(),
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
            [PROVIDER, file_sha256, csv_path.name, len(prepared), min(dates), max(dates), now],
        )

        for item in prepared:
            con.execute(
                """
                INSERT INTO raw.security_import_rows (
                    provider, file_sha256, row_num, raw_json, ingested_at
                ) VALUES (?, ?, ?, ?, ?)
                ON CONFLICT (provider, file_sha256, row_num) DO UPDATE SET
                    raw_json = EXCLUDED.raw_json,
                    ingested_at = EXCLUDED.ingested_at
                """,
                [PROVIDER, file_sha256, item["row_num"], item["raw_json"], now],
            )

            existing = con.execute(
                """
                SELECT content_hash, version_count
                FROM normalized.security_transactions
                WHERE sec_tx_key = ?
                """,
                [item["sec_tx_key"]],
            ).fetchone()

            if not existing:
                con.execute(
                    """
                    INSERT INTO normalized.security_transactions (
                        sec_tx_key, account_key, provider, external_tx_id, key_strategy,
                        event_timestamp, event_date, category, event_type, asset_class,
                        symbol, security_name, shares, position_delta_shares, unit_price,
                        net_amount, fee_amount, tax_amount, currency, original_amount,
                        original_currency, fx_rate, description, counterparty_name,
                        counterparty_iban, payment_reference, content_hash,
                        first_seen_file, last_seen_file, version_count
                    ) VALUES (
                        ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                        ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                        ?, ?, ?, ?, ?, ?, ?, ?, ?, 1
                    )
                    """,
                    [
                        item["sec_tx_key"],
                        item["account_key"],
                        PROVIDER,
                        item["external_tx_id"],
                        item["key_strategy"],
                        item["event_timestamp"],
                        item["event_date"],
                        item["category"],
                        item["event_type"],
                        item["asset_class"],
                        item["symbol"],
                        item["security_name"],
                        item["shares"],
                        item["position_delta_shares"],
                        item["unit_price"],
                        item["net_amount"],
                        item["fee_amount"],
                        item["tax_amount"],
                        item["currency"],
                        item["original_amount"],
                        item["original_currency"],
                        item["fx_rate"],
                        item["description"],
                        item["counterparty_name"],
                        item["counterparty_iban"],
                        item["payment_reference"],
                        item["content_hash"],
                        file_sha256,
                        file_sha256,
                    ],
                )
                con.execute(
                    """
                    INSERT INTO normalized.security_transaction_history (
                        sec_tx_key, version_num, event_date, category, event_type, symbol,
                        shares, position_delta_shares, unit_price, net_amount, fee_amount,
                        tax_amount, currency, content_hash, observed_in_file, observed_at
                    ) VALUES (?, 1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    [
                        item["sec_tx_key"],
                        item["event_date"],
                        item["category"],
                        item["event_type"],
                        item["symbol"],
                        item["shares"],
                        item["position_delta_shares"],
                        item["unit_price"],
                        item["net_amount"],
                        item["fee_amount"],
                        item["tax_amount"],
                        item["currency"],
                        item["content_hash"],
                        file_sha256,
                        now,
                    ],
                )
                stats["inserted"] += 1
                continue

            old_hash, version_count = existing
            if old_hash == item["content_hash"]:
                con.execute(
                    """
                    UPDATE normalized.security_transactions
                    SET last_seen_file = ?
                    WHERE sec_tx_key = ?
                    """,
                    [file_sha256, item["sec_tx_key"]],
                )
                stats["unchanged"] += 1
                continue

            seen_hash = con.execute(
                """
                SELECT 1 FROM normalized.security_transaction_history
                WHERE sec_tx_key = ? AND content_hash = ?
                LIMIT 1
                """,
                [item["sec_tx_key"], item["content_hash"]],
            ).fetchone()
            next_version = version_count if seen_hash else version_count + 1
            if not seen_hash:
                con.execute(
                    """
                    INSERT INTO normalized.security_transaction_history (
                        sec_tx_key, version_num, event_date, category, event_type, symbol,
                        shares, position_delta_shares, unit_price, net_amount, fee_amount,
                        tax_amount, currency, content_hash, observed_in_file, observed_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    [
                        item["sec_tx_key"],
                        next_version,
                        item["event_date"],
                        item["category"],
                        item["event_type"],
                        item["symbol"],
                        item["shares"],
                        item["position_delta_shares"],
                        item["unit_price"],
                        item["net_amount"],
                        item["fee_amount"],
                        item["tax_amount"],
                        item["currency"],
                        item["content_hash"],
                        file_sha256,
                        now,
                    ],
                )

            con.execute(
                """
                UPDATE normalized.security_transactions
                SET event_timestamp = ?,
                    event_date = ?,
                    category = ?,
                    event_type = ?,
                    asset_class = ?,
                    symbol = ?,
                    security_name = ?,
                    shares = ?,
                    position_delta_shares = ?,
                    unit_price = ?,
                    net_amount = ?,
                    fee_amount = ?,
                    tax_amount = ?,
                    currency = ?,
                    original_amount = ?,
                    original_currency = ?,
                    fx_rate = ?,
                    description = ?,
                    counterparty_name = ?,
                    counterparty_iban = ?,
                    payment_reference = ?,
                    content_hash = ?,
                    last_seen_file = ?,
                    version_count = ?
                WHERE sec_tx_key = ?
                """,
                [
                    item["event_timestamp"],
                    item["event_date"],
                    item["category"],
                    item["event_type"],
                    item["asset_class"],
                    item["symbol"],
                    item["security_name"],
                    item["shares"],
                    item["position_delta_shares"],
                    item["unit_price"],
                    item["net_amount"],
                    item["fee_amount"],
                    item["tax_amount"],
                    item["currency"],
                    item["original_amount"],
                    item["original_currency"],
                    item["fx_rate"],
                    item["description"],
                    item["counterparty_name"],
                    item["counterparty_iban"],
                    item["payment_reference"],
                    item["content_hash"],
                    file_sha256,
                    next_version,
                    item["sec_tx_key"],
                ],
            )
            stats["updated"] += 1

        con.commit()
    except Exception:
        con.rollback()
        raise

    return stats


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", required=True, help="Pfad zur DuckDB-Datei oder :memory:")
    parser.add_argument("--csv", required=True, type=Path, help="Pfad zum lokalen Trade-Republic-CSV")
    args = parser.parse_args()
    con = open_warehouse(args.db)
    try:
        summary = ingest_trade_republic_csv(con, args.csv)
    finally:
        con.close()
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
