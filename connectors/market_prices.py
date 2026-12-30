"""Lokaler Konnektor für Wertpapier-Kursdaten (CSV/JSON) für Depot-Marktbewertung.

Keine stillen Netzwerkabrufe: liest ausschließlich lokale Dateien und füllt
normalized.security_prices, woraus analytics.depot_valuation Marktwert und
unrealisierte Gewinne/Verluste berechnet.
"""

import csv
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
import hashlib
import io
import json
from pathlib import Path
from typing import Any, Dict, List, Tuple

import duckdb

from warehouse.ingest import WarehouseError


def _parse_price(value: Any) -> Decimal:
    cleaned = str(value or "").strip().replace(" ", "")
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
        raise WarehouseError(f"Ungültiger Kurs in Kursdatei: {value!r}") from exc
    if not dec.is_finite() or dec <= 0:
        raise WarehouseError(f"Kurs muss positiv und endlich sein: {value!r}")
    return dec.quantize(Decimal("0.000001"))


def _parse_date(value: Any) -> date:
    raw = str(value or "").strip()
    if len(raw) >= 10 and raw[4] == "-" and raw[7] == "-":
        return date.fromisoformat(raw[:10])
    try:
        return datetime.strptime(raw, "%d.%m.%Y").date()
    except ValueError as exc:
        raise WarehouseError(f"Ungültiges Datum in Kursdatei: {raw!r}") from exc


def read_market_prices_file(
    file_path: Path, default_source: str = "local_csv"
) -> Tuple[str, List[Dict[str, Any]]]:
    raw_bytes = file_path.read_bytes()
    file_sha256 = hashlib.sha256(raw_bytes).hexdigest()
    try:
        text = raw_bytes.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw_bytes.decode("cp1252")
    if not text.strip():
        raise WarehouseError("Kursdatei ist leer.")

    entries: List[Dict[str, Any]] = []
    if file_path.suffix.lower() == ".json":
        payload = json.loads(text)
        items = payload.get("prices", payload) if isinstance(payload, dict) else payload
        if not isinstance(items, list):
            raise WarehouseError("Kurs-JSON muss eine Liste oder ein Objekt mit 'prices' enthalten.")
        for item in items:
            if not isinstance(item, dict):
                raise WarehouseError("Jeder Kurs-Eintrag muss ein Objekt sein.")
            symbol = str(item.get("symbol") or item.get("isin") or "").strip()
            if not symbol:
                raise WarehouseError("Kurs-Eintrag benötigt 'symbol' oder 'isin'.")
            currency = str(item.get("currency") or "EUR").strip().upper()
            entries.append(
                {
                    "symbol": symbol,
                    "price_date": _parse_date(item.get("price_date") or item.get("date")),
                    "price": _parse_price(item["price"]),
                    "currency": currency,
                    "source": str(item.get("source") or default_source).strip() or default_source,
                }
            )
    else:
        first_line = text.splitlines()[0]
        delim = csv.Sniffer().sniff(first_line, ",;\t").delimiter
        reader = csv.DictReader(io.StringIO(text), delimiter=delim)
        if not reader.fieldnames:
            raise WarehouseError("Kurs-CSV-Kopfzeile fehlt.")
        lower_map = {h.strip().lower(): h for h in reader.fieldnames if h is not None}
        sym_col = lower_map.get("symbol") or lower_map.get("isin")
        date_col = lower_map.get("price_date") or lower_map.get("date")
        price_col = lower_map.get("price") or lower_map.get("close")
        if not (sym_col and date_col and price_col):
            raise WarehouseError("Kurs-CSV benötigt Spalten symbol/isin, date/price_date und price/close.")
        cur_col = lower_map.get("currency")
        src_col = lower_map.get("source")
        for row in reader:
            symbol = (row.get(sym_col) or "").strip()
            if not symbol:
                continue
            entries.append(
                {
                    "symbol": symbol,
                    "price_date": _parse_date(row.get(date_col)),
                    "price": _parse_price(row.get(price_col)),
                    "currency": ((row.get(cur_col) or "EUR").strip().upper() if cur_col else "EUR"),
                    "source": ((row.get(src_col) or default_source).strip() if src_col else default_source),
                }
            )

    if not entries:
        raise WarehouseError("Keine gültigen Kursdaten in der Datei gefunden.")
    return file_sha256, entries


def ingest_market_prices(
    con: duckdb.DuckDBPyConnection,
    file_path: Path,
    default_source: str = "local_csv",
) -> Dict[str, Any]:
    """Importiert lokale Wertpapierkurse idempotent in normalized.security_prices."""
    file_sha256, entries = read_market_prices_file(file_path, default_source=default_source)
    now = datetime.now(timezone.utc)
    dates = [e["price_date"] for e in entries]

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
            ["market_prices", file_sha256, file_path.name, len(entries), min(dates), max(dates), now],
        )
        for e in entries:
            con.execute(
                """
                INSERT INTO normalized.security_prices (
                    symbol, price_date, price, currency, source, ingested_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT (symbol, price_date, currency, source) DO UPDATE SET
                    price = EXCLUDED.price,
                    ingested_at = EXCLUDED.ingested_at
                """,
                [e["symbol"], e["price_date"], e["price"], e["currency"], e["source"], now],
            )
        con.commit()
    except Exception:
        con.rollback()
        raise

    return {
        "file": file_path.name,
        "prices_loaded": len(entries),
        "symbols": sorted({e["symbol"] for e in entries}),
        "min_date": min(dates).isoformat(),
        "max_date": max(dates).isoformat(),
    }
