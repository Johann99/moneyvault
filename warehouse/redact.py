"""Deterministische PII-Redaktion für Cloud-LLMs, Read-only-CLI und Exporte.

Zwei Modi:
- 'standard': Maskiert IBANs, Kontonummern, Hashes, E-Mail-Adressen und lange Referenznummern;
              erhält Händlernamen, Kategorien, Beträge, Daten und Währungen.
- 'strict':   Maskiert zusätzlich Gegenpartei-Namen deterministisch (PARTY_xxxx) und
              entfernt freie Verwendungszwecktexte ([REDACTED]) für maximale Privatsphäre.
"""

import hashlib
import re
from typing import Any, Dict, List, Optional

VALID_REDACT_MODES = {"standard", "strict"}

# Europäische IBAN (mit optionalen Leerzeichen), E-Mails, Kartennummern, lange Referenznummern
IBAN_RE = re.compile(r"\b[A-Z]{2}\d{2}(?:[ -]?[A-Z0-9]{4}){2,7}(?:[ -]?[A-Z0-9]{1,4})?\b")
EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
CARD_PAN_RE = re.compile(r"\b(?:\d{4}[ -]?){3}\d{4}\b")
LONG_REF_RE = re.compile(r"\b\d{10,}\b")

ALWAYS_MASK_COLUMNS = {
    "counterparty_iban",
    "account_number",
    "identification_hash",
    "sender_email",
    "local_path",
    "context_receipt_paths",
    "annotations_file",
    "rules_file",
}
ACCOUNT_KEY_COLUMNS = {"account_key"}
STRICT_NAME_COLUMNS = {
    "counterparty_name",
    "merchant_name",
    "merchant_alias",
    "display_merchant",
    "sender_name",
    "merchant_hint",
    "context_merchant",
}
STRICT_TEXT_COLUMNS = {
    "remittance_text",
    "description",
    "payment_reference",
    "annotation_note",
    "subject",
    "snippet",
    "items_summary",
    "context_summary",
    "sample_remittance",
    "filename",
    "context_attachment_names",
    "attachment_names",
    "extracted_text_snippet",
    "pdf_text_snippet",
    "latest_context_summary",
    "gmail_link",
    "context_gmail_link",
    "latest_gmail_link",
    "gdrive_url",
    "gdrive_links",
    "context_gdrive_links",
    "latest_gdrive_link",
    "payload_json",
    "raw_json",
    "index_json",
    "sender",
    "body_text",
}


def _short_token(prefix: str, value: str) -> str:
    digest = hashlib.sha256(value.strip().lower().encode("utf-8")).hexdigest()[:6]
    return f"{prefix}_{digest}"


def redact_text(text: str) -> str:
    """Maskiert sensible Muster (IBAN, E-Mail, Kartennummer, lange Ziffernfolgen) im Fließtext."""
    if not text:
        return text
    out = IBAN_RE.sub(lambda m: _short_token("IBAN_REDACTED", m.group(0).replace(" ", "")), text)
    out = EMAIL_RE.sub(lambda m: _short_token("EMAIL_REDACTED", m.group(0)), out)
    out = CARD_PAN_RE.sub(lambda m: _short_token("CARD_REDACTED", m.group(0)), out)
    out = LONG_REF_RE.sub(lambda m: _short_token("REF", m.group(0)), out)
    return out


def redact_value(column_name: str, value: Any, mode: str = "standard") -> Any:
    if value is None or not isinstance(value, str):
        return value
    col = (column_name or "").strip().lower()
    if col in ALWAYS_MASK_COLUMNS:
        return _short_token("REDACTED", value)
    if col in ACCOUNT_KEY_COLUMNS:
        prefix = value.split(":", 1)[0] if ":" in value else "acct"
        return f"{prefix}:{_short_token('ACCT', value)}"
    if mode == "strict":
        if col in STRICT_NAME_COLUMNS:
            return _short_token("PARTY", value)
        if col in STRICT_TEXT_COLUMNS:
            return "[REDACTED]"
    return redact_text(value)


def redact_records(rows: List[Dict[str, Any]], mode: Optional[str] = None) -> List[Dict[str, Any]]:
    if not mode:
        return rows
    if mode not in VALID_REDACT_MODES:
        raise ValueError(f"Ungültiger Redaktionsmodus: {mode!r} (erlaubt: standard, strict)")
    return [
        {k: redact_value(k, v, mode=mode) for k, v in row.items()}
        for row in rows
    ]


def redact_payload(payload: Dict[str, Any], mode: Optional[str] = None) -> Dict[str, Any]:
    """Wendet Redaktion rekursiv auf strukturierte Query-/MCP-Ergebnisse an."""
    if not mode:
        return payload
    if mode not in VALID_REDACT_MODES:
        raise ValueError(f"Ungültiger Redaktionsmodus: {mode!r} (erlaubt: standard, strict)")

    def _walk(obj: Any, key: str = "") -> Any:
        if isinstance(obj, dict):
            return {k: _walk(v, k) for k, v in obj.items()}
        if isinstance(obj, list):
            return [_walk(item, key) for item in obj]
        if isinstance(obj, str):
            return redact_value(key, obj, mode=mode)
        return obj

    redacted = _walk(payload)
    if isinstance(redacted, dict):
        redacted["redaction_mode"] = mode
    return redacted
