"""Consent-Ablauf-Benachrichtigungen für den Hintergrund-Sync (strikt lesend, opt-in Versand).

Prüft lokal ohne Bank- oder Datenbankzugriff ausschließlich den Status der
Enable-Banking-Sitzungen (ablaufend, abgelaufen oder fehlend).
Versand erfolgt standardmäßig nur auf stdout; Desktop- oder HTTPS-Webhook-
Benachrichtigungen (z. B. ntfy) werden nur bei explizitem Opt-in ausgelöst.
"""

from datetime import date
from pathlib import Path
import platform
import subprocess
from typing import Any, Callable, Dict, List, Optional, Sequence
from urllib.parse import urlparse

import httpx

from warehouse.redact import redact_payload
from warehouse.sync import EXPIRY_WARNING_DAYS, inspect_session


class NotifyError(Exception):
    pass


def evaluate_alerts(
    base_dir: Path,
    banks: Sequence[str],
    app_id: Optional[str] = None,
    warn_days: int = EXPIRY_WARNING_DAYS,
    now_ts: Optional[float] = None,
    today: Optional[date] = None,
    redact_mode: Optional[str] = None,
) -> Dict[str, Any]:
    """Prüft ausschließlich den lokalen Sitzungs-/Consent-Status ohne Netzwerkzugriff."""
    ref_today = date.today() if today is None else today
    alerts: List[Dict[str, Any]] = []

    for bank in banks:
        session = inspect_session(base_dir, bank, app_id=app_id, now_ts=now_ts)
        status = session["status"]
        days_rem = session["days_remaining"]
        if status in ("expired", "invalid", "app_mismatch"):
            alerts.append(
                {
                    "kind": "consent_expired",
                    "severity": "critical",
                    "provider": bank,
                    "message": f"{bank}: Bank-Sitzung ist abgelaufen oder ungültig ({status}) — Re-Autorisierung nötig.",
                    "details": {
                        "status": status,
                        "valid_until_utc": session["valid_until_utc"],
                    },
                }
            )
        elif status == "missing":
            alerts.append(
                {
                    "kind": "consent_missing",
                    "severity": "warning",
                    "provider": bank,
                    "message": f"{bank}: Keine lokale Sitzung vorhanden.",
                    "details": {"status": status},
                }
            )
        elif days_rem is not None and days_rem <= warn_days:
            alerts.append(
                {
                    "kind": "consent_expiring_soon",
                    "severity": "warning",
                    "provider": bank,
                    "message": f"{bank}: Bank-Consent läuft in {days_rem} Tagen ab ({session['valid_until_utc']}).",
                    "details": {
                        "status": status,
                        "days_remaining": days_rem,
                        "valid_until_utc": session["valid_until_utc"],
                    },
                }
            )

    report: Dict[str, Any] = {
        "checked_date": ref_today.isoformat(),
        "alert_count": len(alerts),
        "has_critical": any(a["severity"] == "critical" for a in alerts),
        "alerts": alerts,
    }
    return redact_payload(report, mode=redact_mode)


def _format_plain_summary(report: Dict[str, Any]) -> str:
    if not report["alerts"]:
        return f"MoneyVault ({report['checked_date']}): Alle Bank-Sitzungen aktiv."
    lines = [f"MoneyVault ({report['checked_date']}): {report['alert_count']} Sitzungs-Hinweis(e):"]
    for a in report["alerts"]:
        lines.append(f"- [{a['severity'].upper()}] {a['message']}")
    return "\n".join(lines)


def dispatch_alerts(
    report: Dict[str, Any],
    channel: str = "stdout",
    webhook_url: Optional[str] = None,
    sender: Optional[Callable[[str, str], None]] = None,
) -> Dict[str, Any]:
    """Sendet ausgewertete Sitzungs-Warnungen über den gewählten Opt-in-Kanal."""
    summary = _format_plain_summary(report)
    if channel == "stdout":
        return {"channel": "stdout", "sent": True, "summary": summary}

    if not report["alerts"]:
        return {"channel": channel, "sent": False, "reason": "no_alerts"}

    if channel == "desktop":
        sys_name = platform.system()
        clean_msg = " ".join(summary.splitlines()).strip()[:300]
        if sys_name == "Darwin":
            # Nachricht per argv übergeben, niemals direkt in AppleScript-Code interpolieren
            subprocess.run(
                [
                    "osascript",
                    "-e",
                    "on run argv",
                    "-e",
                    'display notification (item 1 of argv) with title "MoneyVault"',
                    "-e",
                    "end run",
                    "--",
                    clean_msg,
                ],
                check=False,
            )
            return {"channel": "desktop", "sent": True}
        if sys_name == "Linux":
            subprocess.run(["notify-send", "--", "MoneyVault", clean_msg], check=False)
            return {"channel": "desktop", "sent": True}
        raise NotifyError(f"Desktop-Benachrichtigungen werden auf {sys_name} nicht unterstützt.")

    if channel in ("webhook", "ntfy"):
        if not webhook_url:
            raise NotifyError(f"Kanal '{channel}' erfordert eine HTTPS-URL (--webhook-url).")
        parsed = urlparse(webhook_url.strip())
        if parsed.scheme != "https" or not parsed.netloc:
            raise NotifyError("Webhook-/ntfy-URL muss HTTPS verwenden.")
        safe_report = redact_payload(report, mode="standard")
        safe_summary = _format_plain_summary(safe_report)
        if sender is not None:
            sender(webhook_url.strip(), safe_summary)
            return {"channel": channel, "sent": True}
        with httpx.Client(timeout=15, trust_env=False, follow_redirects=False) as client:
            if channel == "ntfy":
                resp = client.post(
                    webhook_url.strip(),
                    content=safe_summary.encode("utf-8"),
                    headers={"Title": "MoneyVault Consent Alert", "Content-Type": "text/plain; charset=utf-8"},
                )
            else:
                resp = client.post(
                    webhook_url.strip(),
                    json={"text": safe_summary, "report": safe_report},
                )
            if resp.status_code >= 400:
                raise NotifyError(f"Webhook antwortete mit HTTP {resp.status_code}.")
        return {"channel": channel, "sent": True}

    raise NotifyError(f"Unbekannter Benachrichtigungskanal: {channel!r}")
