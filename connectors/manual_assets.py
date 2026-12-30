"""Lokaler Konnektor für manuelle Assets & Verbindlichkeiten (z. B. Immobilien, Kredite, Bargeld, Tagesgeld).

Liest eine lokale JSON-Datei (z. B. ~/.config/moneyvault/assets.json) und aktualisiert
normalized.manual_assets idempotent, damit analytics.total_net_worth das vollständige
Nettovermögen abbildet.
"""

from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
import hashlib
import json
from pathlib import Path
import re
from typing import Any, Dict, List

import duckdb

from warehouse.ingest import WarehouseError

VALID_ASSET_CLASSES = {
    "real_estate",
    "cash",
    "savings",
    "loan",
    "mortgage",
    "pension",
    "crypto",
    "vehicle",
    "equity",
    "other",
}
LIABILITY_CLASSES = {"loan", "mortgage"}


def _slug(text: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", text.strip().lower()).strip("_")
    if not cleaned:
        raise WarehouseError("Asset-Name darf nicht leer sein.")
    return cleaned


def _parse_amount(value: Any) -> Decimal:
    try:
        dec = Decimal(str(value).strip().replace(",", "."))
    except (InvalidOperation, ValueError) as exc:
        raise WarehouseError(f"Ungültiger Betrag in assets.json: {value!r}") from exc
    if not dec.is_finite():
        raise WarehouseError("Nicht-endlicher Betrag in assets.json.")
    return dec.quantize(Decimal("0.01"))


def load_manual_assets_file(file_path: Path) -> Dict[str, Any]:
    raw_bytes = file_path.read_bytes()
    file_sha256 = hashlib.sha256(raw_bytes).hexdigest()
    try:
        payload = json.loads(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise WarehouseError(f"assets.json konnte nicht gelesen werden: {exc}") from exc

    items = payload.get("assets", payload) if isinstance(payload, dict) else payload
    if not isinstance(items, list):
        raise WarehouseError("assets.json muss eine Liste oder ein Objekt mit 'assets' enthalten.")

    parsed: List[Dict[str, Any]] = []
    seen_keys = set()
    for idx, item in enumerate(items, start=1):
        if not isinstance(item, dict):
            raise WarehouseError(f"Eintrag #{idx} in assets.json muss ein Objekt sein.")
        name = str(item.get("name") or "").strip()
        if not name:
            raise WarehouseError(f"Eintrag #{idx} in assets.json benötigt ein Feld 'name'.")
        asset_class = str(item.get("asset_class") or "other").strip().lower()
        if asset_class not in VALID_ASSET_CLASSES:
            raise WarehouseError(
                f"Ungültige asset_class {asset_class!r} (erlaubt: {', '.join(sorted(VALID_ASSET_CLASSES))})."
            )
        currency = str(item.get("currency") or "EUR").strip().upper()
        if len(currency) != 3 or not currency.isalpha():
            raise WarehouseError(f"Ungültige Währung in assets.json: {currency!r}")
        raw_amount = _parse_amount(item["amount"])
        is_liability = bool(
            item["is_liability"]
            if "is_liability" in item
            else (asset_class in LIABILITY_CLASSES or raw_amount < 0)
        )
        signed_amount = -abs(raw_amount) if is_liability else abs(raw_amount)
        raw_date = str(item.get("as_of_date") or date.today().isoformat())[:10]
        as_of = date.fromisoformat(raw_date)
        asset_key = str(item.get("id") or f"manual:{asset_class}:{_slug(name)}").strip()
        if asset_key in seen_keys:
            raise WarehouseError(f"Doppelter Asset-Schlüssel in assets.json: {asset_key!r}")
        seen_keys.add(asset_key)
        note = str(item.get("note") or "").strip() or None
        parsed.append(
            {
                "asset_key": asset_key,
                "name": name,
                "asset_class": asset_class,
                "is_liability": is_liability,
                "as_of_date": as_of,
                "currency": currency,
                "amount": signed_amount,
                "note": note,
            }
        )
    return {"file_sha256": file_sha256, "items": parsed}


def ingest_manual_assets(con: duckdb.DuckDBPyConnection, file_path: Path) -> Dict[str, Any]:
    """Synchronisiert eine lokale assets.json idempotent in normalized.manual_assets."""
    loaded = load_manual_assets_file(file_path)
    items = loaded["items"]
    now = datetime.now(timezone.utc)
    dates = [i["as_of_date"] for i in items]
    source_name = file_path.name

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
            [
                "manual_assets",
                loaded["file_sha256"],
                source_name,
                len(items),
                min(dates) if dates else None,
                max(dates) if dates else None,
                now,
            ],
        )
        # Entfernt alte Einträge derselben Quelldatei, die aus assets.json gelöscht wurden
        con.execute("DELETE FROM normalized.manual_assets WHERE source_file = ?", [source_name])
        for item in items:
            con.execute(
                """
                INSERT INTO normalized.manual_assets (
                    asset_key, name, asset_class, is_liability, as_of_date,
                    currency, amount, note, source_file, ingested_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (asset_key) DO UPDATE SET
                    name = EXCLUDED.name,
                    asset_class = EXCLUDED.asset_class,
                    is_liability = EXCLUDED.is_liability,
                    as_of_date = EXCLUDED.as_of_date,
                    currency = EXCLUDED.currency,
                    amount = EXCLUDED.amount,
                    note = EXCLUDED.note,
                    source_file = EXCLUDED.source_file,
                    ingested_at = EXCLUDED.ingested_at
                """,
                [
                    item["asset_key"],
                    item["name"],
                    item["asset_class"],
                    item["is_liability"],
                    item["as_of_date"],
                    item["currency"],
                    item["amount"],
                    item["note"],
                    source_name,
                    now,
                ],
            )
        con.commit()
    except Exception:
        con.rollback()
        raise

    return {
        "file": source_name,
        "assets_loaded": sum(1 for i in items if not i["is_liability"]),
        "liabilities_loaded": sum(1 for i in items if i["is_liability"]),
        "total_items": len(items),
    }
