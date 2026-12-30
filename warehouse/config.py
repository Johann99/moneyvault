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


def load_user_config(base_dir: Path) -> Dict[str, Any]:
    """Loads ~/.config/moneyvault/config.json if present."""
    cfg_path = base_dir / "config.json"
    if not cfg_path.is_file():
        return {
            "country": DEFAULT_COUNTRY,
            "psu_type": DEFAULT_PSU_TYPE,
            "language": DEFAULT_LANGUAGE,
            "banks": [],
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
