"""Lokale, benutzerspezifische Bank- und Sync-Konfiguration (außerhalb von Git)."""

import json
from pathlib import Path
import re
from typing import Any, Dict, List, Optional, Sequence

DEFAULT_COUNTRY = "DE"
DEFAULT_PSU_TYPE = "personal"
DEFAULT_LANGUAGE = "de"


def default_base_dir() -> Path:
    """Returns ~/.config/moneyvault (falling back to existing legacy ~/.config/personal-finance)."""
    primary = Path.home() / ".config/moneyvault"
    legacy = Path.home() / ".config/personal-finance"
    if not primary.exists() and legacy.is_dir():
        return legacy
    return primary

# Bewährte Anbieter-Defaults; weitere Banken funktionieren ohne Codeänderung über config.json oder CLI.
BUILTIN_BANK_DEFAULTS: Dict[str, Dict[str, Any]] = {
    "C24": {"auth_method": "PUSH_OTP", "auth_hosts": []},
    "N26": {"auth_hosts": ["app.n26.com", "n26.com", "aisp.tech26.de"]},
    "PayPal": {"auth_hosts": ["www.paypal.com", "paypal.com"]},
}

VALID_COUNTRY_RE = re.compile(r"^[A-Z]{2}$")
VALID_HOST_RE = re.compile(r"^[a-z0-9](?:[a-z0-9.-]{0,251}[a-z0-9])?$")


class ConfigError(Exception):
    pass


def bank_slug(bank_name: str) -> str:
    """Erzeugt einen pfadsicheren Dateinamen-Slug für einen Banknamen."""
    cleaned = (bank_name or "").strip()
    if not cleaned or "/" in cleaned or "\\" in cleaned or ".." in cleaned:
        raise ConfigError("Ungültiger Bankname.")
    if any(ord(ch) < 32 for ch in cleaned):
        raise ConfigError("Ungültige Steuerzeichen im Banknamen.")
    slug = re.sub(r"\s+", "_", cleaned)
    if not re.fullmatch(r"[A-Za-z0-9._-]+", slug):
        slug = re.sub(r"[^A-Za-z0-9._-]+", "_", slug).strip("_")
    if not slug or slug in (".", ".."):
        raise ConfigError("Bankname konnte nicht in einen sicheren Dateinamen überführt werden.")
    return slug


def normalize_country(value: Optional[str], fallback: str = DEFAULT_COUNTRY) -> str:
    code = (value or fallback).strip().upper()
    if not VALID_COUNTRY_RE.fullmatch(code):
        raise ConfigError(f"Ungültiger Ländercode: {code!r} (erwartet ISO-2 wie DE, AT, FR).")
    return code


def normalize_hosts(hosts: Optional[Sequence[str]]) -> List[str]:
    result: List[str] = []
    for raw in hosts or ():
        host = (raw or "").strip().lower()
        if not host:
            continue
        if not VALID_HOST_RE.fullmatch(host) or "." not in host:
            raise ConfigError(f"Ungültiger Hostname in auth_hosts: {raw!r}.")
        if host not in result:
            result.append(host)
    return result


def _resolve_config_path(base_dir: Path, raw_value: Optional[str], default_name: str) -> str:
    if raw_value is None or not str(raw_value).strip():
        return str(base_dir / default_name)
    cleaned = str(raw_value).strip()
    if ".." in Path(cleaned).parts:
        raise ConfigError(f"Path traversal not allowed in config.json: {cleaned!r}")
    candidate = Path(cleaned).expanduser()
    if candidate.is_absolute():
        return str(candidate)
    return str(base_dir / candidate)


def _parse_email_config(base_dir: Path, raw_email: Any) -> Dict[str, Any]:
    if raw_email is None:
        raw_email = {}
    if not isinstance(raw_email, dict):
        raise ConfigError("'email' in config.json must be a JSON object.")
    port = int(raw_email.get("port", 993))
    if port < 1 or port > 65535:
        raise ConfigError("'email.port' must be between 1 and 65535.")
    days = int(raw_email.get("days", 90))
    if days < 0:
        raise ConfigError("'email.days' must be >= 0.")
    max_results = int(raw_email.get("max_results", 200))
    if max_results < 1 or max_results > 1000:
        raise ConfigError("'email.max_results' must be between 1 and 1000.")
    timeout = int(raw_email.get("timeout", 30))
    if timeout < 1:
        raise ConfigError("'email.timeout' must be >= 1.")
    host = str(raw_email.get("host") or "imap.gmail.com").strip()
    if not VALID_HOST_RE.fullmatch(host.lower()) or "." not in host:
        raise ConfigError(f"Invalid 'email.host' in config.json: {host!r}")
    provider = str(raw_email.get("provider") or ("Gmail" if "gmail" in host.lower() else "IMAP")).strip()
    folder = str(raw_email.get("folder") or "auto").strip() or "auto"
    gdrive_folder_id = str(raw_email.get("gdrive_folder_id") or "").strip() or None
    query = str(raw_email.get("query") or "").strip() or None
    return {
        "enabled": bool(raw_email.get("enabled", False)),
        "provider": provider,
        "host": host,
        "port": port,
        "folder": folder,
        "credentials": _resolve_config_path(base_dir, raw_email.get("credentials"), "imap.env"),
        "query": query,
        "days": days,
        "max_results": max_results,
        "save_attachments": bool(raw_email.get("save_attachments", True)),
        "receipts_dir": _resolve_config_path(base_dir, raw_email.get("receipts_dir"), "receipts"),
        "gdrive_folder_id": gdrive_folder_id,
        "gdrive_credentials": _resolve_config_path(
            base_dir, raw_email.get("gdrive_credentials"), "google-service-account.json"
        ),
        "gdrive_token": _resolve_config_path(
            base_dir, raw_email.get("gdrive_token"), "gdrive-token.json"
        ),
        "timeout": timeout,
        "ipv4": bool(raw_email.get("ipv4", False)),
    }


def _parse_gmail_config(base_dir: Path, raw_gmail: Any) -> Dict[str, Any]:
    if raw_gmail is None:
        raw_gmail = {}
    if not isinstance(raw_gmail, dict):
        raise ConfigError("'gmail' in config.json must be a JSON object.")
    days = int(raw_gmail.get("days", 90))
    if days < 0:
        raise ConfigError("'gmail.days' must be >= 0.")
    max_results = int(raw_gmail.get("max_results", 200))
    if max_results < 1 or max_results > 1000:
        raise ConfigError("'gmail.max_results' must be between 1 and 1000.")
    gdrive_folder_id = str(raw_gmail.get("gdrive_folder_id") or "").strip() or None
    query = str(raw_gmail.get("query") or "").strip() or None
    return {
        "enabled": bool(raw_gmail.get("enabled", False)),
        "credentials": _resolve_config_path(
            base_dir, raw_gmail.get("credentials"), "gmail-credentials.json"
        ),
        "token": _resolve_config_path(base_dir, raw_gmail.get("token"), "gmail-token.json"),
        "query": query,
        "days": days,
        "max_results": max_results,
        "include_attachments": bool(raw_gmail.get("include_attachments", True)),
        "save_attachments": bool(raw_gmail.get("save_attachments", True)),
        "receipts_dir": _resolve_config_path(base_dir, raw_gmail.get("receipts_dir"), "receipts"),
        "gdrive_folder_id": gdrive_folder_id,
        "gdrive_credentials": _resolve_config_path(
            base_dir, raw_gmail.get("gdrive_credentials"), "google-service-account.json"
        ),
        "gdrive_token": _resolve_config_path(
            base_dir, raw_gmail.get("gdrive_token"), "gdrive-token.json"
        ),
        "ipv4": bool(raw_gmail.get("ipv4", False)),
    }


def _parse_export_config(base_dir: Path, raw_export: Any) -> Dict[str, Any]:
    if raw_export is None:
        raw_export = {}
    if not isinstance(raw_export, dict):
        raise ConfigError("'export' in config.json must be a JSON object.")
    raw_gs = raw_export.get("google_sheets") or {}
    if not isinstance(raw_gs, dict):
        raise ConfigError("'export.google_sheets' in config.json must be a JSON object.")
    timeout = int(raw_gs.get("timeout", 30))
    if timeout < 1:
        raise ConfigError("'export.google_sheets.timeout' must be >= 1.")
    max_tx_rows = int(raw_gs.get("max_tx_rows", 5000))
    if max_tx_rows < 1:
        raise ConfigError("'export.google_sheets.max_tx_rows' must be >= 1.")
    redact_mode = raw_gs.get("redact_mode")
    if redact_mode is not None:
        redact_mode = str(redact_mode).strip().lower() or None
        if redact_mode not in (None, "standard", "strict"):
            raise ConfigError("'export.google_sheets.redact_mode' must be 'standard', 'strict', or null.")
    spreadsheet_id = str(raw_gs.get("spreadsheet_id") or "").strip() or None
    enabled = bool(raw_gs.get("enabled", False))
    if enabled and not spreadsheet_id:
        raise ConfigError("'export.google_sheets.spreadsheet_id' is required when enabled=true.")
    return {
        "google_sheets": {
            "enabled": enabled,
            "spreadsheet_id": spreadsheet_id,
            "credentials": _resolve_config_path(
                base_dir, raw_gs.get("credentials"), "google-service-account.json"
            ),
            "full": bool(raw_gs.get("full", False)),
            "max_tx_rows": max_tx_rows,
            "redact_mode": redact_mode,
            "timeout": timeout,
            "ipv4": bool(raw_gs.get("ipv4", False)),
        }
    }


def load_user_config(base_dir: Path) -> Dict[str, Any]:
    """Loads ~/.config/moneyvault/config.json if present."""
    cfg_path = base_dir / "config.json"
    if not cfg_path.is_file():
        return {
            "country": DEFAULT_COUNTRY,
            "psu_type": DEFAULT_PSU_TYPE,
            "language": DEFAULT_LANGUAGE,
            "banks": [],
            "email": _parse_email_config(base_dir, {}),
            "gmail": _parse_gmail_config(base_dir, {}),
            "export": _parse_export_config(base_dir, {}),
        }
    try:
        raw = json.loads(cfg_path.read_bytes())
    except (OSError, json.JSONDecodeError) as exc:
        raise ConfigError("config.json konnte nicht gelesen werden.") from exc
    if not isinstance(raw, dict):
        raise ConfigError("config.json muss ein JSON-Objekt enthalten.")

    country = normalize_country(raw.get("country"), DEFAULT_COUNTRY)
    psu_type = (raw.get("psu_type") or DEFAULT_PSU_TYPE).strip().lower()
    language = (raw.get("language") or DEFAULT_LANGUAGE).strip().lower()
    banks: List[Dict[str, Any]] = []
    raw_banks = raw.get("banks") or []
    if not isinstance(raw_banks, list):
        raise ConfigError("'banks' in config.json muss eine Liste sein.")

    for item in raw_banks:
        if isinstance(item, str):
            name = item.strip()
            entry: Dict[str, Any] = {"name": name}
        elif isinstance(item, dict) and isinstance(item.get("name"), str) and item["name"].strip():
            name = item["name"].strip()
            entry = dict(item, name=name)
        else:
            raise ConfigError("Jeder Eintrag in 'banks' benötigt ein Feld 'name'.")
        bank_slug(name)
        banks.append(
            {
                "name": name,
                "country": normalize_country(entry.get("country"), country),
                "psu_type": (entry.get("psu_type") or psu_type).strip().lower(),
                "language": (entry.get("language") or language).strip().lower(),
                "auth_method": (entry.get("auth_method") or "").strip() or None,
                "auth_hosts": normalize_hosts(entry.get("auth_hosts")),
            }
        )

    return {
        "country": country,
        "psu_type": psu_type,
        "language": language,
        "banks": banks,
        "email": _parse_email_config(base_dir, raw.get("email")),
        "gmail": _parse_gmail_config(base_dir, raw.get("gmail")),
        "export": _parse_export_config(base_dir, raw.get("export")),
    }


def resolve_bank_config(
    base_dir: Path,
    bank_name: str,
    country: Optional[str] = None,
    psu_type: Optional[str] = None,
    language: Optional[str] = None,
    auth_method: Optional[str] = None,
    extra_auth_hosts: Optional[Sequence[str]] = None,
) -> Dict[str, Any]:
    """Kombiniert Builtin-Defaults, lokale config.json und CLI-Overrides für eine Bank."""
    clean_name = (bank_name or "").strip()
    slug = bank_slug(clean_name)
    cfg = load_user_config(base_dir)
    builtin = BUILTIN_BANK_DEFAULTS.get(clean_name, {})

    configured = next((b for b in cfg["banks"] if b["name"] == clean_name), None)
    base_country = configured["country"] if configured else cfg["country"]
    base_psu = configured["psu_type"] if configured else cfg["psu_type"]
    base_lang = configured["language"] if configured else cfg["language"]
    base_method = (
        configured["auth_method"]
        if configured and configured.get("auth_method") is not None
        else builtin.get("auth_method")
    )

    hosts = normalize_hosts(
        list(builtin.get("auth_hosts") or [])
        + list((configured or {}).get("auth_hosts") or [])
        + list(extra_auth_hosts or [])
    )

    return {
        "name": clean_name,
        "slug": slug,
        "country": normalize_country(country, base_country),
        "psu_type": (psu_type or base_psu).strip().lower(),
        "language": (language or base_lang).strip().lower(),
        "auth_method": (auth_method or base_method or "").strip() or None,
        "auth_hosts": hosts,
    }


def configured_banks(base_dir: Path, con=None) -> List[str]:
    """Ermittelt die zu synchronisierenden Banken aus config.json, lokalen Sitzungen oder Warehouse."""
    cfg = load_user_config(base_dir)
    if cfg["banks"]:
        return [b["name"] for b in cfg["banks"]]

    discovered: List[str] = []
    if base_dir.is_dir():
        for sf in sorted(base_dir.glob("*-import-session.json")):
            stem = sf.name[: -len("-import-session.json")]
            if stem and stem not in discovered:
                discovered.append(stem)

    if con is not None:
        rows = con.execute(
            "SELECT DISTINCT provider FROM normalized.accounts ORDER BY provider"
        ).fetchall()
        for (provider,) in rows:
            if provider and provider not in discovered:
                discovered.append(provider)

    return discovered
