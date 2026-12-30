"""Opt-in lokaler Wechselkurs-Importer (EZB-Referenzkurse oder manuelle Kurse).

Keine stillen Netzwerkabrufe: verarbeitet ausschließlich lokale CSV- oder JSON-Dateien.
Alle EZB-Kurse werden explizit mit source='ecb_reference_approx' markiert, damit
Konsolidierungs-Views jederzeit zwischen exakten Bankkursen und Näherungen unterscheiden.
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


def _parse_rate(value: Any) -> Decimal:
    raw = str(value).strip().replace(",", ".")
    try:
        dec = Decimal(raw)
    except (InvalidOperation, ValueError) as exc:
        raise WarehouseError(f"Ungültiger Wechselkurs: {value!r}") from exc
    if not dec.is_finite() or dec <= 0:
        raise WarehouseError(f"Wechselkurs muss positiv und endlich sein: {value!r}")
    return dec.quantize(Decimal("0.000001"))


def _parse_currency(value: Any) -> str:
    code = str(value or "").strip().upper()
    if len(code) != 3 or not code.isalpha():
        raise WarehouseError(f"Ungültiger ISO-Währungscode: {value!r}")
    return code


def read_fx_rates_file(
    file_path: Path, default_source: str = "ecb_reference_approx"
) -> Tuple[str, List[Dict[str, Any]]]:
    """Liest lokale FX-Kurse aus CSV (wide ECB-Format oder long Format) oder JSON."""
    raw_bytes = file_path.read_bytes()
    file_sha256 = hashlib.sha256(raw_bytes).hexdigest()
    try:
        text = raw_bytes.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw_bytes.decode("cp1252")
    if not text.strip():
        raise WarehouseError("FX-Kursdatei ist leer.")

    entries: List[Dict[str, Any]] = []
    suffix = file_path.suffix.lower()

    if suffix == ".json":
        payload = json.loads(text)
        items = payload.get("rates", payload) if isinstance(payload, dict) else payload
        if not isinstance(items, list):
            raise WarehouseError("FX-JSON muss eine Liste oder ein Objekt mit 'rates' enthalten.")
        for item in items:
            if not isinstance(item, dict):
                raise WarehouseError("Jeder FX-JSON-Eintrag muss ein Objekt sein.")
            entries.append(
                {
                    "rate_date": date.fromisoformat(str(item["date"])[:10]),
                    "base_currency": _parse_currency(item.get("base_currency", "EUR")),
                    "quote_currency": _parse_currency(item["quote_currency"]),
                    "rate": _parse_rate(item["rate"]),
                    "source": str(item.get("source") or default_source).strip() or default_source,
                }
            )
    else:
        first_line = text.splitlines()[0]
        delim = csv.Sniffer().sniff(first_line, ",;\t").delimiter
        reader = csv.DictReader(io.StringIO(text), delimiter=delim)
        if not reader.fieldnames:
            raise WarehouseError("FX-CSV-Kopfzeile fehlt.")
        headers = [h.strip() for h in reader.fieldnames if h is not None]
        lower_map = {h.lower(): h for h in headers}

        # Long format: date, base_currency (optional, default EUR), quote_currency, rate, source (optional)
        if "quote_currency" in lower_map and "rate" in lower_map:
            date_col = lower_map.get("date") or lower_map.get("rate_date")
            if not date_col:
                raise WarehouseError("FX-CSV benötigt eine Spalte 'date' oder 'rate_date'.")
            for row in reader:
                raw_date = (row.get(date_col) or "").strip()
                if not raw_date:
                    continue
                base_col = lower_map.get("base_currency")
                src_col = lower_map.get("source")
                entries.append(
                    {
                        "rate_date": date.fromisoformat(raw_date[:10]),
                        "base_currency": _parse_currency(row.get(base_col) if base_col else "EUR"),
                        "quote_currency": _parse_currency(row.get(lower_map["quote_currency"])),
                        "rate": _parse_rate(row.get(lower_map["rate"])),
                        "source": (row.get(src_col) or default_source).strip() if src_col else default_source,
                    }
                )
        # Wide ECB format: Date, USD, JPY, GBP, ... (1 EUR = <rate> <QUOTE>)
        elif "date" in lower_map:
            date_col = lower_map["date"]
            currency_cols = [h for h in headers if h != date_col and len(h.strip()) == 3 and h.strip().isalpha()]
            if not currency_cols:
                raise WarehouseError("FX-CSV enthält weder Long-Format noch ISO-Währungsspalten.")
            for row in reader:
                raw_date = (row.get(date_col) or "").strip()
                if not raw_date:
                    continue
                r_date = date.fromisoformat(raw_date[:10])
                for cur_col in currency_cols:
                    raw_val = (row.get(cur_col) or "").strip()
                    if not raw_val or raw_val.upper() == "N/A":
                        continue
                    entries.append(
                        {
                            "rate_date": r_date,
                            "base_currency": "EUR",
                            "quote_currency": cur_col.strip().upper(),
                            "rate": _parse_rate(raw_val),
                            "source": default_source,
                        }
                    )
        else:
            raise WarehouseError("FX-CSV-Format nicht erkannt (erwartet 'Date' + Währungen oder Long-Format).")

    if not entries:
        raise WarehouseError("Keine gültigen Wechselkurse in der Datei gefunden.")
    return file_sha256, entries


def ingest_fx_rates(
    con: duckdb.DuckDBPyConnection,
    file_path: Path,
    default_source: str = "ecb_reference_approx",
) -> Dict[str, Any]:
    """Importiert lokale FX-Referenzkurse idempotent in raw.file_imports und normalized.fx_rates."""
    file_sha256, entries = read_fx_rates_file(file_path, default_source=default_source)
    now = datetime.now(timezone.utc)
    dates = [e["rate_date"] for e in entries]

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
            ["fx_rates", file_sha256, file_path.name, len(entries), min(dates), max(dates), now],
        )
        for e in entries:
            con.execute(
                """
                INSERT INTO normalized.fx_rates (
                    rate_date, base_currency, quote_currency, rate, source, ingested_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT (rate_date, base_currency, quote_currency, source) DO UPDATE SET
                    rate = EXCLUDED.rate,
                    ingested_at = EXCLUDED.ingested_at
                """,
                [e["rate_date"], e["base_currency"], e["quote_currency"], e["rate"], e["source"], now],
            )
        con.commit()
    except Exception:
        con.rollback()
        raise

    return {
        "file": file_path.name,
        "rates_loaded": len(entries),
        "min_date": min(dates).isoformat(),
        "max_date": max(dates).isoformat(),
        "sources": sorted({e["source"] for e in entries}),
    }
