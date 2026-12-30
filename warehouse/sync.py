"""Inkrementelle Sync-Planung mit Überlappungspuffer und Sitzungsprüfung."""

from datetime import date, datetime, timedelta, timezone
import json
from pathlib import Path
import time
from typing import Any, Dict, List, Optional, Sequence, Tuple

import duckdb

from warehouse.config import bank_slug

DEFAULT_OVERLAP_DAYS = 7
DEFAULT_START_DATE = date(2025, 12, 25)
EXPIRY_WARNING_DAYS = 14


def inspect_session(
    base_dir: Path,
    bank: str,
    app_id: Optional[str] = None,
    now_ts: Optional[float] = None,
) -> Dict[str, Any]:
    """Prüft die lokale Sitzungsdatei eines Anbieters ohne sensible Felder zurückzugeben."""
    now = time.time() if now_ts is None else now_ts
    session_file = base_dir / f"{bank_slug(bank)}-import-session.json"
    if not session_file.is_file():
        return {
            "status": "missing",
            "valid_until_utc": None,
            "days_remaining": None,
            "can_sync_noninteractive": False,
        }

    try:
        data = json.loads(session_file.read_bytes())
        until = float(data["until"])
        saved_app = data.get("app")
    except (KeyError, TypeError, ValueError, json.JSONDecodeError):
        return {
            "status": "invalid",
            "valid_until_utc": None,
            "days_remaining": None,
            "can_sync_noninteractive": False,
        }

    valid_until_utc = datetime.fromtimestamp(until, timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    days_remaining = round((until - now) / 86400, 1)

    if app_id and saved_app != app_id:
        return {
            "status": "app_mismatch",
            "valid_until_utc": valid_until_utc,
            "days_remaining": days_remaining,
            "can_sync_noninteractive": False,
        }

    if until <= now:
        return {
            "status": "expired",
            "valid_until_utc": valid_until_utc,
            "days_remaining": 0.0,
            "can_sync_noninteractive": False,
        }

    status = "expiring_soon" if days_remaining <= EXPIRY_WARNING_DAYS else "active"
    return {
        "status": status,
        "valid_until_utc": valid_until_utc,
        "days_remaining": days_remaining,
        "can_sync_noninteractive": True,
    }


def compute_sync_start(
    con: duckdb.DuckDBPyConnection,
    provider: str,
    overlap_days: int = DEFAULT_OVERLAP_DAYS,
    default_start: date = DEFAULT_START_DATE,
    today: Optional[date] = None,
) -> Tuple[date, str]:
    """Berechnet das inkrementelle Startdatum aus dem konservativsten Kontostand minus Puffer."""
    if overlap_days < 0:
        raise ValueError("overlap_days darf nicht negativ sein.")
    ref_today = date.today() if today is None else today

    row = con.execute(
        """
        SELECT
            COUNT(*),
            COUNT(last_complete_run),
            MIN(COALESCE(watermark_run_date, watermark_booking_date))
        FROM normalized.accounts
        WHERE provider = ?
        """,
        [provider],
    ).fetchone()
    total_accounts, complete_accounts, min_watermark = row

    if not total_accounts or complete_accounts < total_accounts or min_watermark is None:
        return min(default_start, ref_today), "initial_or_incomplete"

    start = min_watermark - timedelta(days=overlap_days)
    return min(start, ref_today), "watermark_minus_overlap"


def plan_sync(
    con: duckdb.DuckDBPyConnection,
    base_dir: Path,
    banks: Sequence[str],
    app_id: Optional[str] = None,
    overlap_days: int = DEFAULT_OVERLAP_DAYS,
    default_start: date = DEFAULT_START_DATE,
    override_from: Optional[date] = None,
    now_ts: Optional[float] = None,
    today: Optional[date] = None,
) -> List[Dict[str, Any]]:
    """Erstellt einen anonymisierten Sync-Plan je Anbieter ohne Netzwerkzugriff."""
    plans = []
    for bank in banks:
        session = inspect_session(base_dir, bank, app_id=app_id, now_ts=now_ts)
        if override_from is not None:
            start_date, reason = override_from, "manual_override"
        else:
            start_date, reason = compute_sync_start(
                con,
                bank,
                overlap_days=overlap_days,
                default_start=default_start,
                today=today,
            )
        plans.append(
            {
                "bank": bank,
                "date_from": start_date.isoformat(),
                "start_reason": reason,
                "session_status": session["status"],
                "valid_until_utc": session["valid_until_utc"],
                "days_remaining": session["days_remaining"],
                "ready_noninteractive": session["can_sync_noninteractive"],
            }
        )
    return plans
