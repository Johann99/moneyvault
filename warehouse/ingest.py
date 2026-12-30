"""Idempotente Ingestion lokaler Enable-Banking-Abrufe in das DuckDB-Warehouse."""

import argparse
from collections import Counter
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
import hashlib
import json
import os
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import duckdb

from warehouse.schema import init_schema


class WarehouseError(Exception):
    pass


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _parse_date(value: Any) -> Optional[date]:
    if not value or not isinstance(value, str):
        return None
    return date.fromisoformat(value[:10])


def _parse_decimal(value: Any, quant: str = "0.01") -> Decimal:
    try:
        dec = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise WarehouseError("Ungültiger Dezimalbetrag in Rohdaten.") from exc
    if not dec.is_finite():
        raise WarehouseError("Nicht-endlicher Betrag in Rohdaten.")
    return dec.quantize(Decimal(quant))


def _parse_optional_decimal(value: Any, quant: str = "0.01") -> Optional[Decimal]:
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    try:
        dec = Decimal(str(value).strip())
    except (InvalidOperation, ValueError, TypeError):
        return None
    if not dec.is_finite():
        return None
    return dec.quantize(Decimal(quant))


def _clean_str(value: Any) -> Optional[str]:
    if not isinstance(value, str):
        return None
    stripped = value.strip()
    return stripped or None


CONFIDENCE_RANK = {
    "unstable_index": 0,
    "iban_suffix": 1,
    "identification_hash": 2,
}


def resolve_account_key(
    provider: str,
    entry: Dict[str, Any],
    con: Optional[duckdb.DuckDBPyConnection] = None,
) -> Tuple[str, str]:
    """Ermittelt eine stabile Kontoidentität inkl. sanfter Migration (iban_suffix -> identification_hash)."""
    ident_hash = _clean_str(entry.get("identification_hash"))
    number = _clean_str(entry.get("number"))

    if ident_hash:
        if con is not None:
            row = con.execute(
                """
                SELECT account_key FROM normalized.accounts
                WHERE provider = ? AND identification_hash = ?
                LIMIT 1
                """,
                [provider, ident_hash],
            ).fetchone()
            if row:
                return row[0], "identification_hash"
            if number:
                legacy = con.execute(
                    """
                    SELECT account_key FROM normalized.accounts
                    WHERE provider = ? AND account_number = ? AND identification_hash IS NULL
                    LIMIT 1
                    """,
                    [provider, number],
                ).fetchone()
                if legacy:
                    return legacy[0], "identification_hash"
        return f"{provider}:hash:{ident_hash}", "identification_hash"

    if number:
        if con is not None:
            row = con.execute(
                """
                SELECT account_key, identity_confidence FROM normalized.accounts
                WHERE provider = ? AND account_number = ?
                LIMIT 1
                """,
                [provider, number],
            ).fetchone()
            if row:
                return row[0], row[1]
        return f"{provider}:num:{number}", "iban_suffix"

    return f"{provider}:index:{entry['index']}", "unstable_index"


def open_warehouse(db_path: str = ":memory:") -> duckdb.DuckDBPyConnection:
    """Öffnet DuckDB (bei Dateipfad mit restriktivem Umask) und initialisiert das Schema."""
    if db_path != ":memory:":
        os.umask(0o077)
        target = Path(db_path).expanduser()
        target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        if target.parent.is_symlink() or (target.parent.stat().st_mode & 0o077):
            raise WarehouseError("Privaten Ordner für Warehouse prüfen: Rechte 700 erforderlich.")
        db_path = str(target)
    con = duckdb.connect(db_path)
    init_schema(con)
    return con


def _validate_account_pages(
    account_dir: Path, expected_pages: int
) -> Tuple[bool, Optional[str], List[Tuple[int, Optional[str], str, List[Dict[str, Any]]]]]:
    """Prüft die Seitenfolge analog zu bankimport.py auf Vollständigkeit."""
    if not isinstance(expected_pages, int) or expected_pages <= 0:
        return False, "no_completed_pages", []

    pages = []
    seen_cursors = set()
    for page_num in range(1, expected_pages + 1):
        page_file = account_dir / f"page-{page_num:04d}.json"
        if not page_file.is_file():
            return False, f"missing_page_{page_num}", pages
        raw_text = page_file.read_text(encoding="utf-8")
        try:
            payload = json.loads(raw_text)
        except json.JSONDecodeError:
            return False, f"invalid_json_page_{page_num}", pages
        txs = payload.get("transactions")
        if not isinstance(txs, list):
            return False, f"invalid_transactions_page_{page_num}", pages
        cursor = _clean_str(payload.get("continuation_key"))
        if bool(cursor) != (page_num < expected_pages):
            return False, f"broken_continuation_page_{page_num}", pages
        if cursor:
            if cursor in seen_cursors:
                return False, f"duplicate_continuation_page_{page_num}", pages
            seen_cursors.add(cursor)
        pages.append((page_num, cursor, raw_text, txs))
    return True, None, pages


def _normalize_remittance(row: Dict[str, Any]) -> Optional[str]:
    rem = row.get("remittance_information")
    if isinstance(rem, list):
        joined = " ".join(str(part).strip() for part in rem if str(part).strip())
        return joined or None
    if isinstance(rem, str):
        return rem.strip() or None
    return None


def _normalize_counterparty(row: Dict[str, Any], direction: str) -> Tuple[Optional[str], Optional[str]]:
    party_key = "creditor" if direction == "DBIT" else "debtor"
    acct_key = "creditor_account" if direction == "DBIT" else "debtor_account"
    party = row.get(party_key) or {}
    acct = row.get(acct_key) or {}
    name = _clean_str(party.get("name")) if isinstance(party, dict) else None
    iban = _clean_str(acct.get("iban")) if isinstance(acct, dict) else None
    return name, iban


def _normalize_btc(row: Dict[str, Any]) -> Optional[str]:
    btc = row.get("bank_transaction_code")
    if isinstance(btc, dict):
        parts = [_clean_str(btc.get("code")), _clean_str(btc.get("sub_code"))]
        joined = ":".join(p for p in parts if p)
        return joined or None
    return _clean_str(btc)


def _normalize_fx(
    row: Dict[str, Any], direction: str
) -> Tuple[Optional[Decimal], Optional[str], Optional[Decimal], Optional[str], Optional[str]]:
    """Extrahiert echte Bank-Wechselkursdaten aus Enable-Banking-Transaktionen (falls vorhanden)."""
    ex = row.get("exchange_rate")
    if not isinstance(ex, dict):
        alt = row.get("currency_exchange")
        if isinstance(alt, dict):
            ex = alt
        elif isinstance(alt, list) and alt and isinstance(alt[0], dict):
            ex = alt[0]
        else:
            return None, None, None, None, None

    fx_rate = _parse_optional_decimal(ex.get("exchange_rate"), "0.000001")
    fx_unit_currency = _clean_str(ex.get("unit_currency"))
    fx_rate_type = _clean_str(ex.get("rate_type"))

    orig_amount: Optional[Decimal] = None
    orig_currency: Optional[str] = None
    instructed = ex.get("instructed_amount")
    if isinstance(instructed, dict):
        orig_currency = _clean_str(instructed.get("currency"))
        raw_orig = _parse_optional_decimal(instructed.get("amount"), "0.01")
        if raw_orig is not None:
            orig_amount = -abs(raw_orig) if direction == "DBIT" else abs(raw_orig)
    return orig_amount, orig_currency, fx_rate, fx_unit_currency, fx_rate_type


def _prepare_transactions(
    account_key: str, provider: str, rows: List[Dict[str, Any]]
) -> List[Dict[str, Any]]:
    """Normalisiert Transaktionen und wählt eine deterministische Schlüsselstrategie."""
    entry_ref_counts = Counter(
        _clean_str(r.get("entry_reference")) for r in rows if _clean_str(r.get("entry_reference"))
    )
    tx_id_counts = Counter(
        _clean_str(r.get("transaction_id")) for r in rows if _clean_str(r.get("transaction_id"))
    )
    fallback_occ = Counter()
    prepared = []

    for row in rows:
        direction = _clean_str(row.get("credit_debit_indicator")) or "UNKNOWN"
        if direction not in ("DBIT", "CRDT"):
            raise WarehouseError(f"Unbekannte Buchungsrichtung: {direction}")
        amount_obj = row.get("transaction_amount") or {}
        currency = _clean_str(amount_obj.get("currency"))
        if not currency:
            raise WarehouseError("Fehlende Währung in Transaktion.")
        raw_amount = _parse_decimal(amount_obj.get("amount"))
        signed_amount = -abs(raw_amount) if direction == "DBIT" else abs(raw_amount)

        status = _clean_str(row.get("status")) or "UNKNOWN"
        booking_date = _parse_date(row.get("booking_date"))
        transaction_date = _parse_date(row.get("transaction_date"))
        value_date = _parse_date(row.get("value_date"))
        effective_date = booking_date or transaction_date or value_date
        entry_reference = _clean_str(row.get("entry_reference"))
        transaction_id = _clean_str(row.get("transaction_id"))
        bank_tx_code = _normalize_btc(row)
        counterparty_name, counterparty_iban = _normalize_counterparty(row, direction)
        remittance_text = _normalize_remittance(row)
        orig_amount, orig_currency, fx_rate, fx_unit_currency, fx_rate_type = _normalize_fx(row, direction)

        if entry_reference and entry_ref_counts[entry_reference] == 1:
            key_strategy = "entry_reference"
            tx_key = _sha256(f"{account_key}|entry_reference|{entry_reference}")
        elif transaction_id and tx_id_counts[transaction_id] == 1:
            key_strategy = "transaction_id"
            tx_key = _sha256(f"{account_key}|transaction_id|{transaction_id}")
        else:
            key_strategy = "fingerprint_fallback"
            base_fp = "|".join(
                [
                    account_key,
                    str(effective_date or ""),
                    str(value_date or ""),
                    direction,
                    f"{signed_amount:.2f}",
                    currency,
                    bank_tx_code or "",
                    counterparty_name or "",
                    counterparty_iban or "",
                    remittance_text or "",
                ]
            )
            fallback_occ[base_fp] += 1
            tx_key = _sha256(f"fp|{base_fp}|#{fallback_occ[base_fp]}")

        canonical_obj: Dict[str, Any] = {
            "status": status,
            "booking_date": booking_date.isoformat() if booking_date else None,
            "transaction_date": transaction_date.isoformat() if transaction_date else None,
            "value_date": value_date.isoformat() if value_date else None,
            "direction": direction,
            "signed_amount": f"{signed_amount:.2f}",
            "currency": currency,
            "bank_transaction_code": bank_tx_code,
            "counterparty_name": counterparty_name,
            "counterparty_iban": counterparty_iban,
            "remittance_text": remittance_text,
        }
        if any(v is not None for v in (orig_amount, orig_currency, fx_rate, fx_unit_currency, fx_rate_type)):
            canonical_obj["original_amount"] = f"{orig_amount:.2f}" if orig_amount is not None else None
            canonical_obj["original_currency"] = orig_currency
            canonical_obj["fx_rate"] = f"{fx_rate:.6f}" if fx_rate is not None else None
            canonical_obj["fx_unit_currency"] = fx_unit_currency
            canonical_obj["fx_rate_type"] = fx_rate_type

        canonical = json.dumps(canonical_obj, sort_keys=True, ensure_ascii=False)
        prepared.append(
            {
                "tx_key": tx_key,
                "account_key": account_key,
                "provider": provider,
                "key_strategy": key_strategy,
                "entry_reference": entry_reference,
                "transaction_id": transaction_id,
                "status": status,
                "booking_date": booking_date,
                "transaction_date": transaction_date,
                "value_date": value_date,
                "effective_date": effective_date,
                "direction": direction,
                "signed_amount": signed_amount,
                "currency": currency,
                "original_amount": orig_amount,
                "original_currency": orig_currency,
                "fx_rate": fx_rate,
                "fx_unit_currency": fx_unit_currency,
                "fx_rate_type": fx_rate_type,
                "bank_transaction_code": bank_tx_code,
                "counterparty_name": counterparty_name,
                "counterparty_iban": counterparty_iban,
                "remittance_text": remittance_text,
                "content_hash": _sha256(canonical),
            }
        )
    return prepared


def _upsert_account(
    con: duckdb.DuckDBPyConnection,
    account_key: str,
    provider: str,
    confidence: str,
    entry: Dict[str, Any],
    run_stamp: str,
    run_date: Optional[date],
    is_complete: bool,
    max_booked_date: Optional[date],
) -> None:
    existing = con.execute(
        """
        SELECT identity_confidence, first_seen_run, last_seen_run, last_complete_run,
               watermark_booking_date, watermark_run_date,
               identification_hash, account_number, currency, cash_account_type, product, account_id_type
        FROM normalized.accounts
        WHERE account_key = ?
        """,
        [account_key],
    ).fetchone()

    ident_hash = _clean_str(entry.get("identification_hash"))
    number = _clean_str(entry.get("number"))
    currency = _clean_str(entry.get("currency"))
    cash_type = _clean_str(entry.get("cash_account_type"))
    product = _clean_str(entry.get("product"))
    id_type = _clean_str(entry.get("account_id_type"))

    if not existing:
        con.execute(
            """
            INSERT INTO normalized.accounts (
                account_key, provider, identity_confidence, identification_hash,
                account_number, currency, cash_account_type, product, account_id_type,
                first_seen_run, last_seen_run, last_complete_run,
                watermark_booking_date, watermark_run_date
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                account_key,
                provider,
                confidence,
                ident_hash,
                number,
                currency,
                cash_type,
                product,
                id_type,
                run_stamp,
                run_stamp,
                run_stamp if is_complete else None,
                max_booked_date if is_complete else None,
                run_date if is_complete else None,
            ],
        )
        return

    (
        old_conf,
        first_seen,
        last_seen,
        last_complete,
        watermark,
        watermark_run,
        old_hash,
        old_num,
        old_cur,
        old_type,
        old_prod,
        old_id_type,
    ) = existing
    new_conf = confidence if CONFIDENCE_RANK.get(confidence, 0) >= CONFIDENCE_RANK.get(old_conf, 0) else old_conf
    new_first = min(first_seen, run_stamp)
    new_last = max(last_seen, run_stamp)
    new_complete = last_complete
    new_watermark = watermark
    new_watermark_run = watermark_run
    if is_complete:
        new_complete = max(last_complete, run_stamp) if last_complete else run_stamp
        if max_booked_date is not None:
            new_watermark = max(watermark, max_booked_date) if watermark else max_booked_date
        if run_date is not None:
            new_watermark_run = max(watermark_run, run_date) if watermark_run else run_date

    con.execute(
        """
        UPDATE normalized.accounts
        SET identity_confidence = ?,
            identification_hash = ?,
            account_number = ?,
            currency = ?,
            cash_account_type = ?,
            product = ?,
            account_id_type = ?,
            first_seen_run = ?,
            last_seen_run = ?,
            last_complete_run = ?,
            watermark_booking_date = ?,
            watermark_run_date = ?
        WHERE account_key = ?
        """,
        [
            new_conf,
            ident_hash or old_hash,
            number or old_num,
            currency or old_cur,
            cash_type or old_type,
            product or old_prod,
            id_type or old_id_type,
            new_first,
            new_last,
            new_complete,
            new_watermark,
            new_watermark_run,
            account_key,
        ],
    )


def _ingest_balances(
    con: duckdb.DuckDBPyConnection,
    account_key: str,
    provider: str,
    run_stamp: str,
    run_date: Optional[date],
    payload: Dict[str, Any],
    now: datetime,
) -> int:
    balances = payload.get("balances")
    if not isinstance(balances, list):
        return 0
    count = 0
    for bal in balances:
        if not isinstance(bal, dict):
            continue
        amt_obj = bal.get("balance_amount") or {}
        currency = _clean_str(amt_obj.get("currency"))
        if not currency or amt_obj.get("amount") is None:
            continue
        amount = _parse_decimal(amt_obj.get("amount"))
        balance_type = _clean_str(bal.get("balance_type")) or "UNKNOWN"
        ref_date = _parse_date(bal.get("reference_date"))
        last_change = _clean_str(bal.get("last_change_date_time"))
        credit_limit = bal.get("credit_limit_included")
        if not isinstance(credit_limit, bool):
            credit_limit = None
        con.execute(
            """
            INSERT INTO normalized.balances (
                account_key, provider, run_stamp, run_date, balance_type,
                reference_date, currency, amount, last_change_date_time,
                credit_limit_included, ingested_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT (account_key, run_stamp, balance_type, currency) DO UPDATE SET
                run_date = EXCLUDED.run_date,
                reference_date = EXCLUDED.reference_date,
                amount = EXCLUDED.amount,
                last_change_date_time = EXCLUDED.last_change_date_time,
                credit_limit_included = EXCLUDED.credit_limit_included,
                ingested_at = EXCLUDED.ingested_at
            """,
            [
                account_key,
                provider,
                run_stamp,
                run_date,
                balance_type,
                ref_date,
                currency,
                amount,
                last_change,
                credit_limit,
                now,
            ],
        )
        count += 1
    return count


def _upsert_transaction(
    con: duckdb.DuckDBPyConnection, tx: Dict[str, Any], run_stamp: str, now: datetime
) -> str:
    """Fügt eine Transaktion ein oder historisiert Änderungen ohne Duplikate."""
    existing = con.execute(
        """
        SELECT content_hash, first_seen_run, last_seen_run, version_count
        FROM normalized.transactions
        WHERE tx_key = ?
        """,
        [tx["tx_key"]],
    ).fetchone()

    if not existing:
        con.execute(
            """
            INSERT INTO normalized.transactions (
                tx_key, account_key, provider, key_strategy, entry_reference, transaction_id,
                status, booking_date, transaction_date, value_date, effective_date, direction,
                signed_amount, currency, original_amount, original_currency, fx_rate,
                fx_unit_currency, fx_rate_type, bank_transaction_code, counterparty_name,
                counterparty_iban, remittance_text, content_hash,
                first_seen_run, last_seen_run, version_count
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1)
            """,
            [
                tx["tx_key"],
                tx["account_key"],
                tx["provider"],
                tx["key_strategy"],
                tx["entry_reference"],
                tx["transaction_id"],
                tx["status"],
                tx["booking_date"],
                tx["transaction_date"],
                tx["value_date"],
                tx["effective_date"],
                tx["direction"],
                tx["signed_amount"],
                tx["currency"],
                tx.get("original_amount"),
                tx.get("original_currency"),
                tx.get("fx_rate"),
                tx.get("fx_unit_currency"),
                tx.get("fx_rate_type"),
                tx["bank_transaction_code"],
                tx["counterparty_name"],
                tx["counterparty_iban"],
                tx["remittance_text"],
                tx["content_hash"],
                run_stamp,
                run_stamp,
            ],
        )
        con.execute(
            """
            INSERT INTO normalized.transaction_history (
                tx_key, version_num, status, booking_date, transaction_date, value_date,
                effective_date, direction, signed_amount, currency, original_amount,
                original_currency, fx_rate, fx_unit_currency, fx_rate_type,
                bank_transaction_code, counterparty_name, counterparty_iban, remittance_text,
                content_hash, observed_in_run, observed_at
            ) VALUES (?, 1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                tx["tx_key"],
                tx["status"],
                tx["booking_date"],
                tx["transaction_date"],
                tx["value_date"],
                tx["effective_date"],
                tx["direction"],
                tx["signed_amount"],
                tx["currency"],
                tx.get("original_amount"),
                tx.get("original_currency"),
                tx.get("fx_rate"),
                tx.get("fx_unit_currency"),
                tx.get("fx_rate_type"),
                tx["bank_transaction_code"],
                tx["counterparty_name"],
                tx["counterparty_iban"],
                tx["remittance_text"],
                tx["content_hash"],
                run_stamp,
                now,
            ],
        )
        return "inserted"

    old_hash, first_seen, last_seen, version_count = existing
    new_first = min(first_seen, run_stamp)
    new_last = max(last_seen, run_stamp)

    if old_hash == tx["content_hash"]:
        if new_first != first_seen or new_last != last_seen:
            con.execute(
                """
                UPDATE normalized.transactions
                SET first_seen_run = ?, last_seen_run = ?
                WHERE tx_key = ?
                """,
                [new_first, new_last, tx["tx_key"]],
            )
        return "unchanged"

    # Historische Prüfung: denselben Hash nicht erneut als Version anlegen
    seen_hash = con.execute(
        """
        SELECT 1 FROM normalized.transaction_history
        WHERE tx_key = ? AND content_hash = ?
        LIMIT 1
        """,
        [tx["tx_key"], tx["content_hash"]],
    ).fetchone()
    next_version = version_count
    if not seen_hash:
        next_version = version_count + 1
        con.execute(
            """
            INSERT INTO normalized.transaction_history (
                tx_key, version_num, status, booking_date, transaction_date, value_date,
                effective_date, direction, signed_amount, currency, original_amount,
                original_currency, fx_rate, fx_unit_currency, fx_rate_type,
                bank_transaction_code, counterparty_name, counterparty_iban, remittance_text,
                content_hash, observed_in_run, observed_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                tx["tx_key"],
                next_version,
                tx["status"],
                tx["booking_date"],
                tx["transaction_date"],
                tx["value_date"],
                tx["effective_date"],
                tx["direction"],
                tx["signed_amount"],
                tx["currency"],
                tx.get("original_amount"),
                tx.get("original_currency"),
                tx.get("fx_rate"),
                tx.get("fx_unit_currency"),
                tx.get("fx_rate_type"),
                tx["bank_transaction_code"],
                tx["counterparty_name"],
                tx["counterparty_iban"],
                tx["remittance_text"],
                tx["content_hash"],
                run_stamp,
                now,
            ],
        )

    if run_stamp >= last_seen:
        con.execute(
            """
            UPDATE normalized.transactions
            SET status = ?,
                booking_date = ?,
                transaction_date = ?,
                value_date = ?,
                effective_date = ?,
                direction = ?,
                signed_amount = ?,
                currency = ?,
                original_amount = ?,
                original_currency = ?,
                fx_rate = ?,
                fx_unit_currency = ?,
                fx_rate_type = ?,
                bank_transaction_code = ?,
                counterparty_name = ?,
                counterparty_iban = ?,
                remittance_text = ?,
                content_hash = ?,
                first_seen_run = ?,
                last_seen_run = ?,
                version_count = ?
            WHERE tx_key = ?
            """,
            [
                tx["status"],
                tx["booking_date"],
                tx["transaction_date"],
                tx["value_date"],
                tx["effective_date"],
                tx["direction"],
                tx["signed_amount"],
                tx["currency"],
                tx.get("original_amount"),
                tx.get("original_currency"),
                tx.get("fx_rate"),
                tx.get("fx_unit_currency"),
                tx.get("fx_rate_type"),
                tx["bank_transaction_code"],
                tx["counterparty_name"],
                tx["counterparty_iban"],
                tx["remittance_text"],
                tx["content_hash"],
                new_first,
                new_last,
                next_version,
                tx["tx_key"],
            ],
        )
        return "updated"

    con.execute(
        """
        UPDATE normalized.transactions
        SET first_seen_run = ?, version_count = ?
        WHERE tx_key = ?
        """,
        [new_first, next_version, tx["tx_key"]],
    )
    return "historical_backfill"


def ingest_run(
    con: duckdb.DuckDBPyConnection, provider: str, run_dir: Path
) -> Dict[str, int]:
    """Importiert ein einzelnes Abrufverzeichnis (<BANK>/<STAMP>/) in raw + normalized."""
    index_file = run_dir / "index.json"
    if not index_file.is_file():
        raise WarehouseError(f"index.json fehlt in {run_dir.name}.")

    raw_index = index_file.read_text(encoding="utf-8")
    meta = json.loads(raw_index)
    run_stamp = run_dir.name
    requested_from = _parse_date(meta.get("ab"))
    run_date = _parse_date(meta.get("tag"))
    now = datetime.now(timezone.utc)

    stats = {
        "accounts_complete": 0,
        "accounts_incomplete": 0,
        "balances_loaded": 0,
        "tx_inserted": 0,
        "tx_updated": 0,
        "tx_unchanged": 0,
    }

    con.begin()
    try:
        con.execute(
            """
            INSERT INTO raw.import_runs (
                provider, run_stamp, requested_from, run_date, index_json, ingested_at
            ) VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT (provider, run_stamp) DO UPDATE SET
                requested_from = EXCLUDED.requested_from,
                run_date = EXCLUDED.run_date,
                index_json = EXCLUDED.index_json,
                ingested_at = EXCLUDED.ingested_at
            """,
            [provider, run_stamp, requested_from, run_date, raw_index, now],
        )

        for entry in meta.get("accounts", []):
            account_index = int(entry["index"])
            expected_pages = int(entry.get("pages") or 0)
            account_key, confidence = resolve_account_key(provider, entry, con)
            account_dir = run_dir / f"konto-{account_index}"

            is_complete, reason, pages = _validate_account_pages(account_dir, expected_pages)

            con.execute(
                """
                INSERT INTO raw.account_runs (
                    provider, run_stamp, account_index, account_key, identity_confidence,
                    account_number, identification_hash, currency, cash_account_type,
                    product, account_id_type, expected_pages, loaded_pages, is_complete,
                    incomplete_reason, ingested_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (provider, run_stamp, account_index) DO UPDATE SET
                    account_key = EXCLUDED.account_key,
                    identity_confidence = EXCLUDED.identity_confidence,
                    expected_pages = EXCLUDED.expected_pages,
                    loaded_pages = EXCLUDED.loaded_pages,
                    is_complete = EXCLUDED.is_complete,
                    incomplete_reason = EXCLUDED.incomplete_reason,
                    ingested_at = EXCLUDED.ingested_at
                """,
                [
                    provider,
                    run_stamp,
                    account_index,
                    account_key,
                    confidence,
                    _clean_str(entry.get("number")),
                    _clean_str(entry.get("identification_hash")),
                    _clean_str(entry.get("currency")),
                    _clean_str(entry.get("cash_account_type")),
                    _clean_str(entry.get("product")),
                    _clean_str(entry.get("account_id_type")),
                    expected_pages,
                    len(pages),
                    is_complete,
                    reason,
                    now,
                ],
            )

            # Rohseiten und Salden werden zur Nachvollziehbarkeit immer in raw archiviert.
            bal_file = account_dir / "balances.json"
            bal_payload = None
            if bal_file.is_file():
                bal_raw = bal_file.read_text(encoding="utf-8")
                con.execute(
                    """
                    INSERT INTO raw.balance_snapshots (
                        provider, run_stamp, account_index, payload_json, ingested_at
                    ) VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT (provider, run_stamp, account_index) DO UPDATE SET
                        payload_json = EXCLUDED.payload_json,
                        ingested_at = EXCLUDED.ingested_at
                    """,
                    [provider, run_stamp, account_index, bal_raw, now],
                )
                bal_payload = json.loads(bal_raw)

            all_rows: List[Dict[str, Any]] = []
            for page_num, cursor, raw_page, txs in pages:
                con.execute(
                    """
                    INSERT INTO raw.transaction_pages (
                        provider, run_stamp, account_index, page_number,
                        continuation_key, payload_json, ingested_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT (provider, run_stamp, account_index, page_number) DO UPDATE SET
                        continuation_key = EXCLUDED.continuation_key,
                        payload_json = EXCLUDED.payload_json,
                        ingested_at = EXCLUDED.ingested_at
                    """,
                    [provider, run_stamp, account_index, page_num, cursor, raw_page, now],
                )
                all_rows.extend(txs)

            if not is_complete:
                stats["accounts_incomplete"] += 1
                _upsert_account(
                    con, account_key, provider, confidence, entry, run_stamp, run_date, False, None
                )
                continue

            stats["accounts_complete"] += 1
            prepared = _prepare_transactions(account_key, provider, all_rows)
            booked_dates = [
                tx["effective_date"]
                for tx in prepared
                if tx["status"] == "BOOK" and tx["effective_date"] is not None
            ]
            max_booked_date = max(booked_dates) if booked_dates else None

            _upsert_account(
                con,
                account_key,
                provider,
                confidence,
                entry,
                run_stamp,
                run_date,
                True,
                max_booked_date,
            )

            if bal_payload is not None:
                stats["balances_loaded"] += _ingest_balances(
                    con, account_key, provider, run_stamp, run_date, bal_payload, now
                )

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


def ingest_imports_dir(
    con: duckdb.DuckDBPyConnection, imports_root: Path
) -> Dict[str, int]:
    """Liest alle Abrufverzeichnisse (<PROVIDER>/<STAMP>/index.json) chronologisch ein."""
    totals = Counter()
    discovered: List[Tuple[str, str, Path]] = []
    for index_file in imports_root.glob("*/*/index.json"):
        run_dir = index_file.parent
        try:
            meta = json.loads(index_file.read_bytes())
            provider = _clean_str(meta.get("provider")) or run_dir.parent.name
        except (OSError, json.JSONDecodeError):
            provider = run_dir.parent.name
        discovered.append((run_dir.name, provider, run_dir))

    for _, provider, run_dir in sorted(discovered):
        run_stats = ingest_run(con, provider, run_dir)
        totals.update(run_stats)
        totals["runs_processed"] += 1
    return dict(totals)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", required=True, help="Pfad zur DuckDB-Datei oder :memory:")
    parser.add_argument("--imports-dir", required=True, type=Path, help="Ordner mit <BANK>/<STAMP>/")
    args = parser.parse_args()
    con = open_warehouse(args.db)
    try:
        summary = ingest_imports_dir(con, args.imports_dir)
    finally:
        con.close()
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
