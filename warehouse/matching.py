"""Nicht-destruktives Matching für Umbuchungen, PayPal-, Depot- und Kreditkarten-Buchungen."""

import argparse
from datetime import datetime, timezone
import json
from typing import Any, Dict, List, Optional, Set, Tuple

import duckdb

from warehouse.ingest import open_warehouse

AUTO_CREATED_BY = "auto_matcher"
TRANSFER_KEYWORDS = ("umbuchung", "übertrag", "uebertrag", "eigen", "c24", "n26", "pocket", "space")
CARD_KEYWORDS = ("kreditkarte", "credit card", "visa", "mastercard", "amex", "abrechnung", "kartenzahlung", "card")
DEPOT_INBOUND_EVENTS = {
    "CUSTOMER_INBOUND",
    "CUSTOMER_INPAYMENT",
    "TRANSFER_INBOUND",
    "TRANSFER_INSTANT_INBOUND",
}
DEPOT_OUTBOUND_EVENTS = {
    "CUSTOMER_OUTBOUND_REQUEST",
    "TRANSFER_INSTANT_OUTBOUND",
    "CUSTOMER_INPAYMENT_REVERSAL",
}


def _norm_text(value: Optional[str]) -> str:
    return (value or "").strip().lower()


def _iban_matches(iban: Optional[str], acct_number: Optional[str]) -> bool:
    if not iban or not acct_number:
        return False
    clean_iban = iban.replace(" ", "").upper()
    clean_num = acct_number.strip().zfill(10)
    return len(clean_iban) == 22 and clean_iban.startswith("DE") and clean_iban.endswith(clean_num)


def _mentions_paypal(tx: Dict[str, Any]) -> bool:
    hay = _norm_text(tx["counterparty_name"]) + " " + _norm_text(tx["remittance_text"])
    return "paypal" in hay or "pp." in hay


def _mentions_transfer_hint(tx: Dict[str, Any]) -> bool:
    hay = _norm_text(tx["counterparty_name"]) + " " + _norm_text(tx["remittance_text"])
    return any(kw in hay for kw in TRANSFER_KEYWORDS)


def _is_card_account(tx: Dict[str, Any]) -> bool:
    if (tx.get("cash_account_type") or "").upper() == "CARD":
        return True
    prod = _norm_text(tx.get("product"))
    return any(kw in prod for kw in ("kreditkarte", "credit card", "visa", "mastercard", "amex"))


def _mentions_card_provider(bank_tx: Dict[str, Any], card_tx: Dict[str, Any]) -> bool:
    hay = _norm_text(bank_tx["counterparty_name"]) + " " + _norm_text(bank_tx["remittance_text"])
    prov = _norm_text(card_tx["provider"])
    if prov and prov in hay:
        return True
    return any(kw in hay for kw in CARD_KEYWORDS)


def _mentions_depot_provider(bank_tx: Dict[str, Any], depot_tx: Dict[str, Any]) -> bool:
    hay = _norm_text(bank_tx["counterparty_name"]) + " " + _norm_text(bank_tx["remittance_text"])
    prov = _norm_text(depot_tx["provider"])
    if prov and prov in hay:
        return True
    # z. B. "TradeRepublic" -> "trade republic"
    spaced = prov.replace("republic", " republic").strip()
    if spaced and spaced in hay:
        return True
    ref = _norm_text(depot_tx.get("payment_reference"))
    if ref and len(ref) >= 6 and ref in hay:
        return True
    return False


def _load_booked_transactions(con: duckdb.DuckDBPyConnection) -> List[Dict[str, Any]]:
    rows = con.execute(
        """
        SELECT
            t.tx_key,
            t.account_key,
            t.provider,
            t.effective_date,
            t.signed_amount,
            t.currency,
            t.bank_transaction_code,
            t.counterparty_name,
            t.counterparty_iban,
            t.remittance_text,
            a.account_number,
            a.cash_account_type,
            a.product
        FROM normalized.transactions t
        JOIN normalized.accounts a ON a.account_key = t.account_key
        WHERE t.status = 'BOOK'
          AND t.effective_date IS NOT NULL
        ORDER BY t.effective_date, t.tx_key
        """
    ).fetchall()
    keys = (
        "tx_key",
        "account_key",
        "provider",
        "effective_date",
        "signed_amount",
        "currency",
        "bank_transaction_code",
        "counterparty_name",
        "counterparty_iban",
        "remittance_text",
        "account_number",
        "cash_account_type",
        "product",
    )
    return [dict(zip(keys, row)) for row in rows]


def _load_depot_cash_transfers(con: duckdb.DuckDBPyConnection) -> List[Dict[str, Any]]:
    rows = con.execute(
        """
        SELECT
            sec_tx_key,
            account_key,
            provider,
            event_date,
            event_type,
            net_amount,
            currency,
            counterparty_name,
            counterparty_iban,
            payment_reference
        FROM normalized.security_transactions
        WHERE net_amount IS NOT NULL
          AND currency IS NOT NULL
          AND event_type IN (
              'CUSTOMER_INBOUND', 'CUSTOMER_INPAYMENT', 'TRANSFER_INBOUND', 'TRANSFER_INSTANT_INBOUND',
              'CUSTOMER_OUTBOUND_REQUEST', 'TRANSFER_INSTANT_OUTBOUND', 'CUSTOMER_INPAYMENT_REVERSAL'
          )
        ORDER BY event_date, sec_tx_key
        """
    ).fetchall()
    keys = (
        "sec_tx_key",
        "account_key",
        "provider",
        "event_date",
        "event_type",
        "net_amount",
        "currency",
        "counterparty_name",
        "counterparty_iban",
        "payment_reference",
    )
    return [dict(zip(keys, row)) for row in rows]


def _manual_linked_keys(con: duckdb.DuckDBPyConnection, link_type: str) -> Set[str]:
    rows = con.execute(
        """
        SELECT DISTINCT tx_key
        FROM normalized.transaction_links
        WHERE link_type = ? AND created_by <> ?
        """,
        [link_type, AUTO_CREATED_BY],
    ).fetchall()
    return {r[0] for r in rows}


def _find_credit_card_settlements(
    txs: List[Dict[str, Any]], reserved: Set[str]
) -> List[Tuple[str, str, str]]:
    """Findet 1:1-Paare (bank_tx_key, card_tx_key, confidence) für Kreditkarten-Abrechnungen."""
    card_credits = [
        t for t in txs if _is_card_account(t) and t["signed_amount"] > 0 and t["tx_key"] not in reserved
    ]
    bank_debits = [
        t for t in txs if not _is_card_account(t) and t["signed_amount"] < 0 and t["tx_key"] not in reserved
    ]
    if not card_credits or not bank_debits:
        return []

    card_by_bucket: Dict[Tuple[str, Any], List[Dict[str, Any]]] = {}
    for tx in card_credits:
        card_by_bucket.setdefault((tx["currency"], tx["signed_amount"]), []).append(tx)

    candidates = []
    for bank_tx in bank_debits:
        target_amt = -bank_tx["signed_amount"]
        for card_tx in card_by_bucket.get((bank_tx["currency"], target_amt), []):
            delta = (card_tx["effective_date"] - bank_tx["effective_date"]).days
            if not (-2 <= delta <= 5):
                continue
            iban_match = _iban_matches(bank_tx["counterparty_iban"], card_tx["account_number"])
            mentions = _mentions_card_provider(bank_tx, card_tx)
            if not (iban_match or mentions or bank_tx["provider"] == card_tx["provider"]):
                continue
            confidence = "high" if (iban_match or (mentions and abs(delta) <= 3)) else "medium"
            rank = 0 if confidence == "high" else 1
            candidates.append(
                (rank, not iban_match, abs(delta), bank_tx["tx_key"], card_tx["tx_key"], confidence)
            )

    candidates.sort()
    used_bank: Set[str] = set()
    used_card: Set[str] = set()
    matched = []
    for _, _, _, bank_key, card_key, conf in candidates:
        if bank_key in used_bank or card_key in used_card:
            continue
        used_bank.add(bank_key)
        used_card.add(card_key)
        matched.append((bank_key, card_key, conf))
    return matched


def _find_internal_transfers(
    txs: List[Dict[str, Any]], reserved: Set[str]
) -> List[Tuple[str, str, str]]:
    """Findet 1:1-Paare (out_tx_key, in_tx_key, confidence) für interne Umbuchungen."""
    outs = [t for t in txs if t["signed_amount"] < 0 and t["tx_key"] not in reserved]
    ins = [t for t in txs if t["signed_amount"] > 0 and t["tx_key"] not in reserved]

    ins_by_bucket: Dict[Tuple[str, Any], List[Dict[str, Any]]] = {}
    for tx in ins:
        ins_by_bucket.setdefault((tx["currency"], tx["signed_amount"]), []).append(tx)

    candidates = []
    for out_tx in outs:
        if out_tx["provider"] == "PayPal" and out_tx["bank_transaction_code"] != "PAYMENT:MONEY_TRANSFER":
            continue
        target_amt = -out_tx["signed_amount"]
        for in_tx in ins_by_bucket.get((out_tx["currency"], target_amt), []):
            if in_tx["account_key"] == out_tx["account_key"]:
                continue
            if in_tx["provider"] == "PayPal" and in_tx["bank_transaction_code"] != "PAYMENT:MONEY_TRANSFER":
                continue
            delta = (in_tx["effective_date"] - out_tx["effective_date"]).days
            if not (-1 <= delta <= 3):
                continue

            iban_match = (
                _iban_matches(out_tx["counterparty_iban"], in_tx["account_number"])
                or _iban_matches(in_tx["counterparty_iban"], out_tx["account_number"])
            )
            confidence = None

            if out_tx["provider"] == in_tx["provider"]:
                if abs(delta) <= 2:
                    confidence = "high" if (iban_match or delta == 0) else "medium"
            elif out_tx["provider"] == "PayPal" or in_tx["provider"] == "PayPal":
                bank_leg = in_tx if out_tx["provider"] == "PayPal" else out_tx
                if _mentions_paypal(bank_leg):
                    confidence = "high"
            else:
                if iban_match:
                    confidence = "high"
                elif 0 <= delta <= 3:
                    same_party = (
                        bool(_norm_text(out_tx["counterparty_name"]))
                        and _norm_text(out_tx["counterparty_name"]) == _norm_text(in_tx["counterparty_name"])
                    )
                    if same_party or _mentions_transfer_hint(out_tx) or _mentions_transfer_hint(in_tx):
                        confidence = "medium"

            if confidence is None:
                continue
            rank = 0 if confidence == "high" else 1
            candidates.append(
                (rank, not iban_match, abs(delta), delta < 0, out_tx["tx_key"], in_tx["tx_key"], confidence)
            )

    candidates.sort()
    used_out: Set[str] = set()
    used_in: Set[str] = set()
    matched = []
    for _, _, _, _, out_key, in_key, conf in candidates:
        if out_key in used_out or in_key in used_in:
            continue
        used_out.add(out_key)
        used_in.add(in_key)
        matched.append((out_key, in_key, conf))
    return matched


def _find_paypal_funding(
    txs: List[Dict[str, Any]], reserved: Set[str]
) -> List[Tuple[str, str, str]]:
    """Findet 1:1-Paare (bank_tx_key, paypal_tx_key, confidence) für PayPal-Durchlaufbuchungen."""
    pp_txs = [
        t
        for t in txs
        if t["provider"] == "PayPal"
        and t["bank_transaction_code"] != "PAYMENT:MONEY_TRANSFER"
        and t["tx_key"] not in reserved
    ]
    bank_txs = [
        t
        for t in txs
        if t["provider"] != "PayPal"
        and _mentions_paypal(t)
        and t["tx_key"] not in reserved
    ]

    pp_by_bucket: Dict[Tuple[str, Any], List[Dict[str, Any]]] = {}
    for tx in pp_txs:
        pp_by_bucket.setdefault((tx["currency"], tx["signed_amount"]), []).append(tx)

    candidates = []
    for bank_tx in bank_txs:
        for pp_tx in pp_by_bucket.get((bank_tx["currency"], bank_tx["signed_amount"]), []):
            delta = (bank_tx["effective_date"] - pp_tx["effective_date"]).days
            if not (-2 <= delta <= 7):
                continue
            confidence = "high" if 0 <= delta <= 5 else "medium"
            rank = 0 if confidence == "high" else 1
            candidates.append(
                (rank, delta < 0, abs(delta), bank_tx["tx_key"], pp_tx["tx_key"], confidence)
            )

    candidates.sort()
    used_bank: Set[str] = set()
    used_pp: Set[str] = set()
    matched = []
    for _, _, _, bank_key, pp_key, conf in candidates:
        if bank_key in used_bank or pp_key in used_pp:
            continue
        used_bank.add(bank_key)
        used_pp.add(pp_key)
        matched.append((bank_key, pp_key, conf))
    return matched


def _find_depot_funding(
    txs: List[Dict[str, Any]],
    depot_transfers: List[Dict[str, Any]],
    reserved: Set[str],
) -> List[Tuple[str, str, str]]:
    """Findet 1:1-Paare (bank_tx_key, sec_tx_key, confidence) zwischen Girokonto und Broker-Cash-Events."""
    if not depot_transfers:
        return []
    bank_txs = [
        t for t in txs if t["provider"] != "PayPal" and t["tx_key"] not in reserved
    ]
    depot_by_bucket: Dict[Tuple[str, Any], List[Dict[str, Any]]] = {}
    for dtx in depot_transfers:
        if f"sec:{dtx['sec_tx_key']}" in reserved:
            continue
        depot_by_bucket.setdefault((dtx["currency"], dtx["net_amount"]), []).append(dtx)

    candidates = []
    for bank_tx in bank_txs:
        target_depot_amt = -bank_tx["signed_amount"]
        for dtx in depot_by_bucket.get((bank_tx["currency"], target_depot_amt), []):
            # Richtung plausibilisieren
            if bank_tx["signed_amount"] < 0 and dtx["event_type"] not in DEPOT_INBOUND_EVENTS:
                continue
            if bank_tx["signed_amount"] > 0 and dtx["event_type"] not in DEPOT_OUTBOUND_EVENTS:
                continue
            delta = (dtx["event_date"] - bank_tx["effective_date"]).days
            if not (-2 <= delta <= 5):
                continue
            iban_match = _iban_matches(dtx.get("counterparty_iban"), bank_tx.get("account_number"))
            mentions = _mentions_depot_provider(bank_tx, dtx)
            if not (iban_match or mentions):
                continue
            confidence = "high" if (iban_match or (mentions and abs(delta) <= 3)) else "medium"
            rank = 0 if confidence == "high" else 1
            candidates.append(
                (rank, not iban_match, abs(delta), bank_tx["tx_key"], dtx["sec_tx_key"], confidence)
            )

    candidates.sort()
    used_bank: Set[str] = set()
    used_depot: Set[str] = set()
    matched = []
    for _, _, _, bank_key, sec_key, conf in candidates:
        if bank_key in used_bank or sec_key in used_depot:
            continue
        used_bank.add(bank_key)
        used_depot.add(sec_key)
        matched.append((bank_key, sec_key, conf))
    return matched


def run_matching(con: duckdb.DuckDBPyConnection) -> Dict[str, int]:
    """Berechnet automatische Verknüpfungen idempotent neu, ohne manuelle Links anzutasten."""
    txs = _load_booked_transactions(con)
    depot_transfers = _load_depot_cash_transfers(con)
    now = datetime.now(timezone.utc)

    manual_cc_keys = _manual_linked_keys(con, "credit_card_settlement")
    manual_transfer_keys = _manual_linked_keys(con, "internal_transfer")
    manual_pp_keys = _manual_linked_keys(con, "paypal_funding")
    manual_depot_keys = _manual_linked_keys(con, "depot_funding")

    cc_matches = _find_credit_card_settlements(txs, manual_cc_keys)
    used_keys = set(manual_cc_keys)
    for bank_key, card_key, _ in cc_matches:
        used_keys.add(bank_key)
        used_keys.add(card_key)

    transfers = _find_internal_transfers(txs, used_keys | manual_transfer_keys)
    used_keys |= manual_transfer_keys
    for out_key, in_key, _ in transfers:
        used_keys.add(out_key)
        used_keys.add(in_key)

    pp_matches = _find_paypal_funding(txs, used_keys | manual_pp_keys)
    used_keys |= manual_pp_keys
    for bank_key, pp_key, _ in pp_matches:
        used_keys.add(bank_key)
        used_keys.add(pp_key)

    depot_matches = _find_depot_funding(txs, depot_transfers, used_keys | manual_depot_keys)

    rows_to_insert = []
    for bank_key, card_key, conf in cc_matches:
        link_id = f"auto:credit_card_settlement:{bank_key[:12]}:{card_key[:12]}"
        rows_to_insert.append((link_id, bank_key, "credit_card_settlement", "bank_leg", conf, AUTO_CREATED_BY, now))
        rows_to_insert.append((link_id, card_key, "credit_card_settlement", "card_leg", conf, AUTO_CREATED_BY, now))

    for out_key, in_key, conf in transfers:
        link_id = f"auto:internal_transfer:{out_key[:12]}:{in_key[:12]}"
        rows_to_insert.append((link_id, out_key, "internal_transfer", "source", conf, AUTO_CREATED_BY, now))
        rows_to_insert.append((link_id, in_key, "internal_transfer", "target", conf, AUTO_CREATED_BY, now))

    for bank_key, pp_key, conf in pp_matches:
        link_id = f"auto:paypal_funding:{bank_key[:12]}:{pp_key[:12]}"
        rows_to_insert.append((link_id, bank_key, "paypal_funding", "funding_leg", conf, AUTO_CREATED_BY, now))
        rows_to_insert.append((link_id, pp_key, "paypal_funding", "merchant_leg", conf, AUTO_CREATED_BY, now))

    for bank_key, sec_key, conf in depot_matches:
        link_id = f"auto:depot_funding:{bank_key[:12]}:{sec_key[:12]}"
        rows_to_insert.append((link_id, bank_key, "depot_funding", "bank_leg", conf, AUTO_CREATED_BY, now))
        rows_to_insert.append((link_id, f"sec:{sec_key}", "depot_funding", "depot_leg", conf, AUTO_CREATED_BY, now))

    con.begin()
    try:
        con.execute("DELETE FROM normalized.transaction_links WHERE created_by = ?", [AUTO_CREATED_BY])
        if rows_to_insert:
            con.executemany(
                """
                INSERT INTO normalized.transaction_links (
                    link_id, tx_key, link_type, role, confidence, created_by, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                rows_to_insert,
            )
        con.commit()
    except Exception:
        con.rollback()
        raise

    return {
        "internal_transfer_pairs": len(transfers),
        "internal_transfer_high": sum(1 for _, _, c in transfers if c == "high"),
        "paypal_funding_pairs": len(pp_matches),
        "paypal_funding_high": sum(1 for _, _, c in pp_matches if c == "high"),
        "depot_funding_pairs": len(depot_matches),
        "depot_funding_high": sum(1 for _, _, c in depot_matches if c == "high"),
        "credit_card_settlement_pairs": len(cc_matches),
        "credit_card_settlement_high": sum(1 for _, _, c in cc_matches if c == "high"),
        "auto_link_rows": len(rows_to_insert),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", required=True, help="Pfad zur DuckDB-Datei")
    args = parser.parse_args()
    con = open_warehouse(args.db)
    try:
        stats = run_matching(con)
    finally:
        con.close()
    print(json.dumps(stats, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
