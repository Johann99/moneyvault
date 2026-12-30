"""Deklarative Tag-/Kategorie-Regeln und manuelle Transaktions-Annotationen (non-destructive).

Originalbuchungen in normalized.transactions bleiben unberührt. Regeln und manuelle
Overrides werden idempotent in normalized.transaction_annotations gespeichert und über
analytics.booked_transactions sowie analytics.spending_by_category bereitgestellt.
"""

from datetime import datetime, timezone
from decimal import Decimal
import json
from pathlib import Path
import re
from typing import Any, Dict, List, Optional

import duckdb

from warehouse.ingest import WarehouseError


def _as_list(value: Any) -> List[str]:
    if value is None:
        return []
    if isinstance(value, str):
        s = value.strip()
        return [s] if s else []
    if isinstance(value, list):
        return [str(v).strip() for v in value if str(v).strip()]
    raise WarehouseError(f"Liste oder String erwartet, erhalten: {type(value).__name__}")


def load_rules_file(rules_path: Path) -> List[Dict[str, Any]]:
    try:
        raw = json.loads(rules_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise WarehouseError(f"Regeldatei konnte nicht gelesen werden: {exc}") from exc
    items = raw.get("rules", raw) if isinstance(raw, dict) else raw
    if not isinstance(items, list):
        raise WarehouseError("rules.json muss eine Liste oder ein Objekt mit 'rules' enthalten.")

    validated: List[Dict[str, Any]] = []
    for idx, rule in enumerate(items, start=1):
        if not isinstance(rule, dict):
            raise WarehouseError(f"Regel #{idx} muss ein JSON-Objekt sein.")
        name = str(rule.get("name") or f"rule_{idx}").strip()
        match = rule.get("match")
        actions = rule.get("set")
        if not isinstance(match, dict) or not match:
            raise WarehouseError(f"Regel {name!r} benötigt ein nicht-leeres 'match'-Objekt.")
        if not isinstance(actions, dict) or not actions:
            raise WarehouseError(f"Regel {name!r} benötigt ein nicht-leeres 'set'-Objekt.")
        compiled_regex = None
        if match.get("regex"):
            try:
                compiled_regex = re.compile(str(match["regex"]))
            except re.error as exc:
                raise WarehouseError(f"Ungültiger Regex in Regel {name!r}: {exc}") from exc
        validated.append(
            {
                "name": name,
                "match": match,
                "compiled_regex": compiled_regex,
                "set": actions,
                "continue_matching": bool(rule.get("continue_matching", False)),
            }
        )
    return validated


def load_annotations_file(annotations_path: Path) -> Dict[str, Dict[str, Any]]:
    try:
        raw = json.loads(annotations_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise WarehouseError(f"Annotationsdatei konnte nicht gelesen werden: {exc}") from exc
    mapping = raw.get("annotations", raw) if isinstance(raw, dict) else None
    if not isinstance(mapping, dict):
        raise WarehouseError("annotations.json muss ein Objekt mit tx_key -> Annotation enthalten.")
    result: Dict[str, Dict[str, Any]] = {}
    for tx_key, entry in mapping.items():
        if not isinstance(tx_key, str) or not tx_key.strip() or not isinstance(entry, dict):
            raise WarehouseError("Ungültiger Eintrag in annotations.json.")
        result[tx_key.strip()] = entry
    return result


def _matches_rule(tx: Dict[str, Any], rule: Dict[str, Any]) -> bool:
    m = rule["match"]
    cp = (tx.get("counterparty_name") or "").lower()
    rem = (tx.get("remittance_text") or "").lower()
    combined = f"{cp} {rem}".strip()
    prov = (tx.get("provider") or "").lower()
    direction = (tx.get("direction") or "").upper()
    currency = (tx.get("currency") or "").upper()
    btc = (tx.get("bank_transaction_code") or "").lower()
    abs_amt = abs(Decimal(str(tx["signed_amount"])))

    if "provider" in m:
        allowed = [p.lower() for p in _as_list(m["provider"])]
        if prov not in allowed:
            return False
    if "direction" in m and direction != str(m["direction"]).strip().upper():
        return False
    if "currency" in m and currency != str(m["currency"]).strip().upper():
        return False
    if "bank_transaction_code" in m:
        allowed_btc = [b.lower() for b in _as_list(m["bank_transaction_code"])]
        if btc not in allowed_btc:
            return False
    if "min_amount" in m and abs_amt < Decimal(str(m["min_amount"])):
        return False
    if "max_amount" in m and abs_amt > Decimal(str(m["max_amount"])):
        return False
    if "counterparty_contains" in m:
        needles = [s.lower() for s in _as_list(m["counterparty_contains"])]
        if not any(n in cp for n in needles):
            return False
    if "remittance_contains" in m:
        needles = [s.lower() for s in _as_list(m["remittance_contains"])]
        if not any(n in rem for n in needles):
            return False
    if "text_contains" in m:
        needles = [s.lower() for s in _as_list(m["text_contains"])]
        if not any(n in combined for n in needles):
            return False
    if rule["compiled_regex"] is not None:
        if not rule["compiled_regex"].search(
            f"{tx.get('counterparty_name') or ''} {tx.get('remittance_text') or ''}"
        ):
            return False
    return True


def apply_rules(
    con: duckdb.DuckDBPyConnection,
    rules_path: Optional[Path] = None,
    annotations_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """Wendet deklarative Regeln und optionale manuelle Overrides idempotent auf das Warehouse an."""
    rules = load_rules_file(rules_path) if rules_path and rules_path.is_file() else []
    manual_file = (
        load_annotations_file(annotations_path)
        if annotations_path and annotations_path.is_file()
        else {}
    )

    tx_rows = con.execute(
        """
        SELECT
            tx_key, provider, direction, signed_amount, currency,
            bank_transaction_code, counterparty_name, remittance_text
        FROM normalized.transactions
        ORDER BY tx_key
        """
    ).fetchall()
    tx_keys = (
        "tx_key",
        "provider",
        "direction",
        "signed_amount",
        "currency",
        "bank_transaction_code",
        "counterparty_name",
        "remittance_text",
    )
    txs = [dict(zip(tx_keys, r)) for r in tx_rows]

    existing_manual = {
        r[0]
        for r in con.execute(
            "SELECT tx_key FROM normalized.transaction_annotations WHERE source = 'manual'"
        ).fetchall()
    }
    now = datetime.now(timezone.utc)

    rule_inserts = []
    for tx in txs:
        if tx["tx_key"] in existing_manual or tx["tx_key"] in manual_file:
            continue
        category: Optional[str] = None
        merchant_alias: Optional[str] = None
        tags: List[str] = []
        note: Optional[str] = None
        is_tax = False
        matched_rule: Optional[str] = None

        for rule in rules:
            if not _matches_rule(tx, rule):
                continue
            actions = rule["set"]
            if matched_rule is None:
                matched_rule = rule["name"]
            if category is None and actions.get("category"):
                category = str(actions["category"]).strip() or None
            if merchant_alias is None and actions.get("merchant_alias"):
                merchant_alias = str(actions["merchant_alias"]).strip() or None
            for tag in _as_list(actions.get("tags")):
                if tag not in tags:
                    tags.append(tag)
            if note is None and actions.get("note"):
                note = str(actions["note"]).strip() or None
            if actions.get("is_tax_relevant"):
                is_tax = True
            if not rule.get("continue_matching", False):
                break

        if matched_rule is not None:
            rule_inserts.append(
                (
                    tx["tx_key"],
                    category,
                    merchant_alias,
                    json.dumps(tags, ensure_ascii=False) if tags else None,
                    note,
                    is_tax,
                    matched_rule,
                    "rule",
                    now,
                )
            )

    con.begin()
    try:
        con.execute("DELETE FROM normalized.transaction_annotations WHERE source = 'rule'")
        if rule_inserts:
            con.executemany(
                """
                INSERT INTO normalized.transaction_annotations (
                    tx_key, category, merchant_alias, tags_json, note, is_tax_relevant, matched_rule, source, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                rule_inserts,
            )
        manual_upserted = 0
        for tx_key, entry in manual_file.items():
            tags = _as_list(entry.get("tags"))
            con.execute(
                """
                INSERT INTO normalized.transaction_annotations (
                    tx_key, category, merchant_alias, tags_json, note, is_tax_relevant, matched_rule, source, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, NULL, 'manual', ?)
                ON CONFLICT (tx_key) DO UPDATE SET
                    category = EXCLUDED.category,
                    merchant_alias = EXCLUDED.merchant_alias,
                    tags_json = EXCLUDED.tags_json,
                    note = EXCLUDED.note,
                    is_tax_relevant = EXCLUDED.is_tax_relevant,
                    matched_rule = NULL,
                    source = 'manual',
                    updated_at = EXCLUDED.updated_at
                """,
                [
                    tx_key,
                    str(entry["category"]).strip() if entry.get("category") else None,
                    str(entry["merchant_alias"]).strip() if entry.get("merchant_alias") else None,
                    json.dumps(tags, ensure_ascii=False) if tags else None,
                    str(entry["note"]).strip() if entry.get("note") else None,
                    bool(entry.get("is_tax_relevant", False)),
                    now,
                ],
            )
            manual_upserted += 1
        con.commit()
    except Exception:
        con.rollback()
        raise

    return {
        "rules_evaluated": len(rules),
        "transactions_scanned": len(txs),
        "rule_annotations_applied": len(rule_inserts),
        "manual_annotations_upserted": manual_upserted,
    }
