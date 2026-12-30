"""Read-only Gmail & local email receipt/invoice connector and transaction-context matcher.

Populates:
- raw.email_messages (verbatim fetched/imported message metadata + payload)
- normalized.receipt_context (structured merchant, amount, currency, order ID, doc type, items summary)
- normalized.transaction_context_links (non-destructive links to normalized.transactions)

Supports two modes:
1. Local offline import (`ingest_email_file`, `ingest_email_records`) from `.json`, `.jsonl`, or `.eml`
   files/directories with zero external dependencies.
2. Optional live Gmail API fetch (`fetch_gmail_messages`) using strictly
   `https://www.googleapis.com/auth/gmail.readonly` (never send/modify/delete) and a finance-only
   search query so private non-financial emails are never ingested.
"""

import base64
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
import email
from email import policy as email_policy
from email.utils import parseaddr, parsedate_to_datetime
import hashlib
import html
import json
import os
from pathlib import Path
import re
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

import duckdb

from warehouse.ingest import WarehouseError

GMAIL_READONLY_SCOPES = ["https://www.googleapis.com/auth/gmail.readonly"]
DEFAULT_GMAIL_QUERY = (
    "(Rechnung OR Bestellung OR Quittung OR Beleg OR Erstattung OR Rückzahlung OR "
    "Retoure OR Gutschrift OR Abo OR Kündigung OR Vertrag OR "
    "invoice OR receipt OR order OR refund OR subscription)"
)
AUTO_CONTEXT_MATCHER = "auto_context_matcher"

CURRENCY_SYMBOL_MAP = {
    "€": "EUR",
    "eur": "EUR",
    "euro": "EUR",
    "$": "USD",
    "usd": "USD",
    "£": "GBP",
    "gbp": "GBP",
    "chf": "CHF",
}

GENERIC_SENDER_WORDS = {
    "noreply",
    "no-reply",
    "donotreply",
    "do-not-reply",
    "info",
    "mail",
    "mailer",
    "service",
    "support",
    "orders",
    "order",
    "billing",
    "invoices",
    "invoice",
    "receipts",
    "receipt",
    "notifications",
    "notification",
    "kundenservice",
    "bestellung",
    "bestellungen",
    "rechnung",
    "rechnungen",
    "auto-confirm",
    "shipment-tracking",
    "store-news",
    "payments",
    "payment",
}

MERCHANT_STOPWORDS = {
    "gmbh",
    "ag",
    "kg",
    "co",
    "ohg",
    "ug",
    "ltd",
    "limited",
    "inc",
    "llc",
    "bv",
    "sarl",
    "sas",
    "se",
    "de",
    "com",
    "eu",
    "net",
    "org",
    "co",
    "uk",
    "shop",
    "store",
    "online",
    "payments",
    "payment",
    "europe",
    "deutschland",
    "germany",
    "mail",
    "noreply",
    "info",
    "service",
    "orders",
    "billing",
    "support",
    "kundenservice",
    "rechnung",
    "bestellung",
    "digital",
    "services",
    "retail",
    "sagt",
    "danke",
}

_SCRIPT_STYLE_RE = re.compile(r"<(script|style)\b[^>]*>.*?</\1>", re.IGNORECASE | re.DOTALL)
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")
_SUBJECT_PREFIX_RE = re.compile(r"^(?:(?:re|fwd|fw|aw|wg)\s*:\s*)+", re.IGNORECASE)

_AMAZON_ORDER_RE = re.compile(r"\b(\d{3}-\d{7}-\d{7})\b")
_LABELED_ORDER_RE = re.compile(
    r"(?:bestellnummer|bestell-?nr\.?|rechnungsnummer|rechnungs-?nr\.?|auftragsnummer|"
    r"vorgangsnummer|order\s*(?:id|no\.?|number|#)|invoice\s*(?:id|no\.?|number|#))"
    r"\s*[:#]?\s*([A-Z0-9][A-Z0-9\-/]{4,31})",
    re.IGNORECASE,
)

_NUMBER_PATTERN = r"(?<!\d)(?:\d{1,3}(?:[.,\s]\d{3})+|\d+)[.,]\d{2}(?!\d)"
_CURR_TOKEN = r"(?:€|\$|£|\b(?:EUR|Euro|USD|GBP|CHF)\b)"
_CURR_AFTER_RE = re.compile(
    rf"({_NUMBER_PATTERN})\s*({_CURR_TOKEN})",
    re.IGNORECASE,
)
_CURR_BEFORE_RE = re.compile(
    rf"({_CURR_TOKEN})\s*({_NUMBER_PATTERN})",
    re.IGNORECASE,
)
_TOTAL_CUE_RE = re.compile(
    r"(?:gesamtbetrag|gesamtsumme|endbetrag|rechnungsbetrag|erstattungsbetrag|"
    r"rückzahlungsbetrag|rueckzahlungsbetrag|zahlungsbetrag|summe|betrag|"
    r"grand\s+total|order\s+total|total\s+paid|amount\s+paid|refund\s+amount|total)"
    r"[^\n\r]{0,36}?"
    rf"(?:({_CURR_TOKEN})\s*({_NUMBER_PATTERN})|({_NUMBER_PATTERN})\s*({_CURR_TOKEN}))",
    re.IGNORECASE,
)
_ITEM_CUE_RE = re.compile(
    r"(?:artikel|items?|produkt|leistung|tarif|beschreibung)\s*:\s*([^\n\r]{3,180})",
    re.IGNORECASE,
)


def _clean_text(value: Optional[str]) -> str:
    if not value:
        return ""
    text = str(value)
    if "<" in text and ">" in text:
        text = _SCRIPT_STYLE_RE.sub(" ", text)
        text = _HTML_TAG_RE.sub(" ", text)
    text = html.unescape(text)
    return _WS_RE.sub(" ", text).strip()


def _clean_multiline(value: Optional[str]) -> str:
    if not value:
        return ""
    text = str(value)
    if "<" in text and ">" in text:
        text = _SCRIPT_STYLE_RE.sub("\n", text)
        text = re.sub(r"<(?:br|p|div|li|tr|/p|/div|/li|/tr)\b[^>]*>", "\n", text, flags=re.IGNORECASE)
        text = _HTML_TAG_RE.sub(" ", text)
    text = html.unescape(text)
    lines = [_WS_RE.sub(" ", line).strip() for line in text.splitlines()]
    return "\n".join(line for line in lines if line)


def _parse_money_number(raw: str) -> Optional[Decimal]:
    cleaned = re.sub(r"\s+", "", raw.strip())
    if not cleaned:
        return None
    if "," in cleaned and "." in cleaned:
        if cleaned.rfind(",") > cleaned.rfind("."):
            normalized = cleaned.replace(".", "").replace(",", ".")
        else:
            normalized = cleaned.replace(",", "")
    elif "," in cleaned:
        parts = cleaned.split(",")
        if len(parts[-1]) == 2:
            normalized = cleaned.replace(",", ".")
        else:
            normalized = cleaned.replace(",", "")
    else:
        normalized = cleaned
    try:
        dec = Decimal(normalized).quantize(Decimal("0.01"))
    except (InvalidOperation, ValueError):
        return None
    if dec <= Decimal("0.00") or dec > Decimal("999999999.99"):
        return None
    return dec


def _normalize_currency(token: str) -> Optional[str]:
    return CURRENCY_SYMBOL_MAP.get(token.strip().lower())


def _extract_amount_currency(subject: str, body_multiline: str) -> Tuple[Optional[Decimal], Optional[str]]:
    combined = f"{subject}\n{body_multiline}".strip()
    if not combined:
        return None, None

    cue_matches = list(_TOTAL_CUE_RE.finditer(combined))
    for match in reversed(cue_matches):
        curr_before, num_before, num_after, curr_after = match.groups()
        raw_curr = curr_before or curr_after
        raw_num = num_before or num_after
        if raw_curr and raw_num:
            amt = _parse_money_number(raw_num)
            curr = _normalize_currency(raw_curr)
            if amt is not None and curr is not None:
                return amt, curr

    for source in (subject, body_multiline):
        if not source:
            continue
        for m in _CURR_AFTER_RE.finditer(source):
            amt = _parse_money_number(m.group(1))
            curr = _normalize_currency(m.group(2))
            if amt is not None and curr is not None:
                return amt, curr
        for m in _CURR_BEFORE_RE.finditer(source):
            curr = _normalize_currency(m.group(1))
            amt = _parse_money_number(m.group(2))
            if amt is not None and curr is not None:
                return amt, curr

    return None, None


def _extract_order_id(subject: str, body_multiline: str) -> Optional[str]:
    combined = f"{subject}\n{body_multiline}"
    m = _AMAZON_ORDER_RE.search(combined)
    if m:
        return m.group(1)
    m = _LABELED_ORDER_RE.search(combined)
    if m:
        candidate = m.group(1).strip(".,;:#) ")
        if len(candidate) >= 5 and any(ch.isdigit() for ch in candidate):
            return candidate
    return None


def _classify_doc_type(subject: str, body: str) -> str:
    text = f"{subject} {body}".lower()
    if any(
        k in text
        for k in (
            "erstattung",
            "rückzahlung",
            "rueckzahlung",
            "gutschrift",
            "refund",
            "reimbursement",
            "credited back",
        )
    ):
        return "refund"
    if any(
        k in text
        for k in (
            "retoure",
            "rücksendung",
            "ruecksendung",
            "return confirmation",
            "return label",
            "returned item",
        )
    ):
        return "return"
    if any(
        k in text
        for k in (
            "abonnement",
            "mitgliedschaft",
            "subscription",
            "membership",
            "kündigung",
            "kuendigung",
            "verlängerung",
            "renewal",
        )
    ) or re.search(r"\babo\b", text):
        return "subscription"
    if any(k in text for k in ("vertrag", "versicherung", "tarif", "contract", "policy")):
        return "contract"
    if any(k in text for k in ("rechnung", "invoice", "faktura", "abrechnung")):
        return "invoice"
    if any(
        k in text
        for k in (
            "bestellung",
            "bestellbestätigung",
            "versandbestätigung",
            "order confirmation",
            "your order",
            "order #",
            "has shipped",
        )
    ):
        return "order"
    if any(
        k in text
        for k in (
            "quittung",
            "beleg",
            "kassenbon",
            "receipt",
            "zahlungsbestätigung",
            "zahlung erhalten",
            "payment received",
        )
    ):
        return "receipt"
    return "other"


def _extract_sender_parts(sender: str) -> Tuple[Optional[str], Optional[str], Optional[str]]:
    display_name, addr = parseaddr(sender or "")
    sender_name = _clean_text(display_name) or None
    sender_email = addr.strip().lower() or None
    sender_domain = None
    if sender_email and "@" in sender_email:
        sender_domain = sender_email.split("@", 1)[1].strip().lower() or None
    return sender_name, sender_email, sender_domain


def _derive_merchant_hint(
    sender_name: Optional[str], sender_domain: Optional[str], explicit_merchant: Optional[str] = None
) -> Optional[str]:
    if explicit_merchant and _clean_text(explicit_merchant):
        return _clean_text(explicit_merchant)
    if sender_name:
        cleaned = sender_name.strip("\"' ")
        lowered = cleaned.lower()
        if cleaned and lowered not in GENERIC_SENDER_WORDS and "@" not in cleaned:
            return cleaned[:100]
    if sender_domain:
        parts = [p for p in sender_domain.lower().split(".") if p]
        # Strip TLD and common mail subdomains (e.g. mail.amazon.de -> amazon, orders.shop.co.uk -> shop)
        if len(parts) >= 3 and parts[-2] in ("co", "com", "org", "net") and len(parts[-1]) == 2:
            core_parts = parts[:-2]
        elif len(parts) >= 2:
            core_parts = parts[:-1]
        else:
            core_parts = parts
        filtered = [
            p
            for p in core_parts
            if p not in {"mail", "email", "emails", "e", "m", "news", "orders", "order", "billing", "noreply", "info", "notify", "notifications", "service", "support", "account", "accounts", "transactional", "mg", "send"}
        ]
        brand = filtered[-1] if filtered else (core_parts[-1] if core_parts else "")
        if brand:
            return " ".join(part.capitalize() for part in re.split(r"[-_]+", brand) if part)
    return None


def _parse_event_date(raw_date: Any, internal_date_ms: Any = None) -> Tuple[Optional[date], Optional[str]]:
    if raw_date is not None:
        raw_str = str(raw_date).strip()
        if raw_str:
            iso_match = re.match(r"^(\d{4}-\d{2}-\d{2})", raw_str)
            if iso_match:
                try:
                    return date.fromisoformat(iso_match.group(1)), raw_str
                except ValueError:
                    pass
            try:
                dt = parsedate_to_datetime(raw_str)
                if dt is not None:
                    return dt.date(), dt.isoformat()
            except (TypeError, ValueError, IndexError):
                pass
    if internal_date_ms is not None:
        try:
            ms = int(str(internal_date_ms).strip())
            dt = datetime.fromtimestamp(ms / 1000.0, tz=timezone.utc)
            return dt.date(), dt.isoformat()
        except (TypeError, ValueError, OSError):
            pass
    return None, (str(raw_date).strip() if raw_date else None)


def _extract_items_summary(record: Dict[str, Any], subject: str, body_multiline: str) -> Optional[str]:
    explicit_items = record.get("items") or record.get("items_summary")
    if isinstance(explicit_items, list):
        joined = ", ".join(_clean_text(str(item)) for item in explicit_items if _clean_text(str(item)))
        if joined:
            return joined[:240]
    elif isinstance(explicit_items, str) and _clean_text(explicit_items):
        return _clean_text(explicit_items)[:240]

    item_matches = [_clean_text(m.group(1)) for m in _ITEM_CUE_RE.finditer(body_multiline)]
    item_matches = [m for m in item_matches if m]
    if item_matches:
        return "; ".join(dict.fromkeys(item_matches))[:240]

    cleaned_subj = _SUBJECT_PREFIX_RE.sub("", subject or "").strip()
    if cleaned_subj:
        return cleaned_subj[:240]
    return None


def parse_email_record(record: Dict[str, Any], provider: str = "Gmail") -> Dict[str, Any]:
    """Parses a raw email dict into normalized receipt_context fields."""
    if not isinstance(record, dict):
        raise WarehouseError("Email record must be a JSON object.")

    raw_sender = str(record.get("sender") or record.get("from") or "").strip()
    subject = _clean_text(record.get("subject") or "")
    raw_body = record.get("body_text") or record.get("body") or record.get("body_html") or ""
    body_multiline = _clean_multiline(raw_body)
    body_flat = _clean_text(body_multiline)
    snippet = _clean_text(record.get("snippet") or body_flat[:240])[:240]

    event_date, received_at = _parse_event_date(
        record.get("received_at") or record.get("date"),
        internal_date_ms=record.get("internalDate") or record.get("internal_date_ms"),
    )
    sender_name, sender_email, sender_domain = _extract_sender_parts(raw_sender)
    merchant_hint = _derive_merchant_hint(
        sender_name,
        sender_domain,
        explicit_merchant=record.get("merchant") or record.get("merchant_hint"),
    )
    doc_type = str(record.get("doc_type") or "").strip().lower()
    if doc_type not in {"invoice", "order", "refund", "return", "contract", "subscription", "receipt", "other"}:
        doc_type = _classify_doc_type(subject, body_flat or snippet)

    explicit_amt = record.get("amount")
    explicit_curr = record.get("currency")
    amount: Optional[Decimal] = None
    currency: Optional[str] = None
    if explicit_amt is not None and str(explicit_amt).strip():
        amount = _parse_money_number(str(explicit_amt))
    if explicit_curr:
        currency = _normalize_currency(str(explicit_curr)) or str(explicit_curr).strip().upper()
    if amount is None or currency is None:
        parsed_amt, parsed_curr = _extract_amount_currency(subject, body_multiline or snippet)
        if amount is None:
            amount = parsed_amt
        if currency is None:
            currency = parsed_curr

    order_id = _clean_text(record.get("order_id") or "") or _extract_order_id(
        subject, body_multiline or snippet
    )
    items_summary = _extract_items_summary(record, subject, body_multiline)

    message_id = str(record.get("message_id") or record.get("id") or "").strip()
    if not message_id:
        fallback_basis = f"{provider}|{received_at or ''}|{sender_email or raw_sender}|{subject}|{amount or ''}|{order_id or ''}"
        message_id = "synth-" + hashlib.sha256(fallback_basis.encode("utf-8")).hexdigest()[:24]
    thread_id = str(record.get("thread_id") or record.get("threadId") or "").strip() or None

    context_id = hashlib.sha256(f"{provider}|{message_id}".encode("utf-8")).hexdigest()
    hash_basis = json.dumps(
        {
            "event_date": event_date.isoformat() if event_date else None,
            "sender_email": sender_email,
            "subject": subject,
            "doc_type": doc_type,
            "merchant_hint": merchant_hint,
            "amount": str(amount) if amount is not None else None,
            "currency": currency,
            "order_id": order_id,
            "items_summary": items_summary,
            "snippet": snippet,
        },
        sort_keys=True,
        ensure_ascii=False,
    )
    content_hash = hashlib.sha256(hash_basis.encode("utf-8")).hexdigest()

    return {
        "context_id": context_id,
        "provider": provider,
        "message_id": message_id,
        "thread_id": thread_id,
        "event_date": event_date,
        "received_at": received_at,
        "sender": raw_sender or None,
        "sender_name": sender_name,
        "sender_email": sender_email,
        "sender_domain": sender_domain,
        "subject": subject or None,
        "doc_type": doc_type,
        "merchant_hint": merchant_hint,
        "amount": amount,
        "currency": currency,
        "order_id": order_id,
        "items_summary": items_summary,
        "snippet": snippet or None,
        "content_hash": content_hash,
    }


def parse_eml_bytes(raw_bytes: bytes, fallback_id: Optional[str] = None) -> Dict[str, Any]:
    """Parses RFC 5322 .eml bytes into a raw email record dictionary."""
    msg = email.message_from_bytes(raw_bytes, policy=email_policy.default)
    plain_parts: List[str] = []
    html_parts: List[str] = []
    if msg.is_multipart():
        for part in msg.walk():
            disposition = (part.get_content_disposition() or "").lower()
            if disposition == "attachment":
                continue
            ctype = (part.get_content_type() or "").lower()
            if ctype == "text/plain":
                try:
                    plain_parts.append(part.get_content())
                except Exception:
                    payload = part.get_payload(decode=True) or b""
                    plain_parts.append(payload.decode("utf-8", errors="replace"))
            elif ctype == "text/html":
                try:
                    html_parts.append(part.get_content())
                except Exception:
                    payload = part.get_payload(decode=True) or b""
                    html_parts.append(payload.decode("utf-8", errors="replace"))
    else:
        ctype = (msg.get_content_type() or "").lower()
        try:
            content = msg.get_content()
        except Exception:
            payload = msg.get_payload(decode=True) or b""
            content = payload.decode("utf-8", errors="replace")
        if ctype == "text/html":
            html_parts.append(str(content))
        else:
            plain_parts.append(str(content))

    body_text = "\n".join(plain_parts).strip() if plain_parts else "\n".join(html_parts).strip()
    msg_id = str(msg.get("Message-ID") or "").strip().strip("<>")
    if not msg_id:
        msg_id = fallback_id or hashlib.sha256(raw_bytes).hexdigest()[:24]

    return {
        "message_id": msg_id,
        "thread_id": str(msg.get("Thread-Index") or msg.get("In-Reply-To") or "").strip().strip("<>") or None,
        "date": str(msg.get("Date") or "").strip() or None,
        "from": str(msg.get("From") or "").strip(),
        "subject": str(msg.get("Subject") or "").strip(),
        "body_text": body_text,
    }


def ingest_email_records(
    con: duckdb.DuckDBPyConnection,
    records: Iterable[Dict[str, Any]],
    provider: str = "Gmail",
    source_ref: str = "local",
) -> Dict[str, Any]:
    """Idempotently ingests email records into raw.email_messages and normalized.receipt_context."""
    now = datetime.now(timezone.utc)
    processed = 0
    inserted = 0
    updated = 0
    unchanged = 0

    con.begin()
    try:
        for raw_rec in records:
            processed += 1
            parsed = parse_email_record(raw_rec, provider=provider)
            payload_json = json.dumps(raw_rec, ensure_ascii=False, default=str)

            con.execute(
                """
                INSERT INTO raw.email_messages (
                    provider, message_id, thread_id, received_at, sender, subject, snippet,
                    payload_json, source_ref, ingested_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (provider, message_id) DO UPDATE SET
                    thread_id = EXCLUDED.thread_id,
                    received_at = EXCLUDED.received_at,
                    sender = EXCLUDED.sender,
                    subject = EXCLUDED.subject,
                    snippet = EXCLUDED.snippet,
                    payload_json = EXCLUDED.payload_json,
                    source_ref = EXCLUDED.source_ref,
                    ingested_at = EXCLUDED.ingested_at
                """,
                [
                    parsed["provider"],
                    parsed["message_id"],
                    parsed["thread_id"],
                    parsed["received_at"],
                    parsed["sender"],
                    parsed["subject"],
                    parsed["snippet"],
                    payload_json,
                    source_ref,
                    now,
                ],
            )

            existing = con.execute(
                "SELECT content_hash, version_count FROM normalized.receipt_context WHERE context_id = ?",
                [parsed["context_id"]],
            ).fetchone()

            if existing is None:
                con.execute(
                    """
                    INSERT INTO normalized.receipt_context (
                        context_id, provider, message_id, thread_id, event_date, received_at,
                        sender_name, sender_email, sender_domain, subject, doc_type, merchant_hint,
                        amount, currency, order_id, items_summary, snippet, content_hash,
                        first_seen_at, last_seen_at, version_count
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1)
                    """,
                    [
                        parsed["context_id"],
                        parsed["provider"],
                        parsed["message_id"],
                        parsed["thread_id"],
                        parsed["event_date"],
                        parsed["received_at"],
                        parsed["sender_name"],
                        parsed["sender_email"],
                        parsed["sender_domain"],
                        parsed["subject"],
                        parsed["doc_type"],
                        parsed["merchant_hint"],
                        parsed["amount"],
                        parsed["currency"],
                        parsed["order_id"],
                        parsed["items_summary"],
                        parsed["snippet"],
                        parsed["content_hash"],
                        now,
                        now,
                    ],
                )
                inserted += 1
            elif existing[0] == parsed["content_hash"]:
                con.execute(
                    "UPDATE normalized.receipt_context SET last_seen_at = ? WHERE context_id = ?",
                    [now, parsed["context_id"]],
                )
                unchanged += 1
            else:
                con.execute(
                    """
                    UPDATE normalized.receipt_context
                    SET thread_id = ?, event_date = ?, received_at = ?, sender_name = ?,
                        sender_email = ?, sender_domain = ?, subject = ?, doc_type = ?,
                        merchant_hint = ?, amount = ?, currency = ?, order_id = ?,
                        items_summary = ?, snippet = ?, content_hash = ?,
                        last_seen_at = ?, version_count = ?
                    WHERE context_id = ?
                    """,
                    [
                        parsed["thread_id"],
                        parsed["event_date"],
                        parsed["received_at"],
                        parsed["sender_name"],
                        parsed["sender_email"],
                        parsed["sender_domain"],
                        parsed["subject"],
                        parsed["doc_type"],
                        parsed["merchant_hint"],
                        parsed["amount"],
                        parsed["currency"],
                        parsed["order_id"],
                        parsed["items_summary"],
                        parsed["snippet"],
                        parsed["content_hash"],
                        now,
                        int(existing[1]) + 1,
                        parsed["context_id"],
                    ],
                )
                updated += 1
        con.commit()
    except Exception:
        con.rollback()
        raise

    return {
        "provider": provider,
        "processed": processed,
        "inserted": inserted,
        "updated": updated,
        "unchanged": unchanged,
    }


def _load_records_from_path(path: Path) -> List[Dict[str, Any]]:
    suffix = path.suffix.lower()
    if suffix == ".eml":
        return [parse_eml_bytes(path.read_bytes(), fallback_id=path.stem)]
    if suffix in (".jsonl", ".ndjson"):
        records: List[Dict[str, Any]] = []
        for idx, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            stripped = line.strip()
            if not stripped:
                continue
            try:
                obj = json.loads(stripped)
            except json.JSONDecodeError as exc:
                raise WarehouseError(f"Invalid JSONL in {path.name} line {idx}: {exc}") from exc
            if not isinstance(obj, dict):
                raise WarehouseError(f"Expected JSON object in {path.name} line {idx}.")
            records.append(obj)
        return records
    if suffix == ".json":
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise WarehouseError(f"Could not read email JSON {path.name}: {exc}") from exc
        if isinstance(raw, list):
            return raw
        if isinstance(raw, dict):
            if isinstance(raw.get("messages"), list):
                return raw["messages"]
            return [raw]
        raise WarehouseError(f"Unsupported JSON structure in {path.name}.")
    raise WarehouseError(f"Unsupported email file format: {path.suffix} (use .json, .jsonl, or .eml).")


def ingest_email_file(
    con: duckdb.DuckDBPyConnection,
    path: Path,
    provider: str = "EmailFile",
) -> Dict[str, Any]:
    """Ingests local .json, .jsonl, .eml file or a directory of email files (100% offline)."""
    target = Path(path).expanduser()
    if not target.exists():
        raise WarehouseError(f"Email source not found: {target.name}")

    records: List[Dict[str, Any]] = []
    if target.is_dir():
        files = sorted(
            p
            for p in target.iterdir()
            if p.is_file() and p.suffix.lower() in {".eml", ".json", ".jsonl", ".ndjson"}
        )
        for item in files:
            records.extend(_load_records_from_path(item))
        source_ref = target.name
    else:
        records = _load_records_from_path(target)
        source_ref = target.name

    return ingest_email_records(con, records, provider=provider, source_ref=source_ref)


def _tokenize_merchant(text: Optional[str]) -> Set[str]:
    if not text:
        return set()
    cleaned = text.lower()
    # Replace domain dots and punctuation with spaces
    tokens = re.findall(r"[a-z0-9äöüß]{3,}", cleaned)
    return {t for t in tokens if t not in MERCHANT_STOPWORDS and not t.isdigit()}


def _direction_matches(doc_type: str, tx_direction: str) -> bool:
    tx_dir = (tx_direction or "").upper()
    if doc_type in ("refund", "return"):
        return tx_dir == "CRDT"
    if doc_type in ("order", "invoice", "receipt", "subscription", "contract"):
        return tx_dir == "DBIT"
    return True


def match_receipt_context(con: duckdb.DuckDBPyConnection) -> Dict[str, Any]:
    """Non-destructively matches normalized.receipt_context to booked normalized.transactions."""
    tx_rows = con.execute(
        """
        SELECT
            tx_key,
            effective_date,
            direction,
            signed_amount,
            currency,
            display_merchant,
            counterparty_name,
            remittance_text
        FROM analytics.booked_transactions
        WHERE effective_date IS NOT NULL
          AND NOT is_internal_transfer
          AND NOT is_excluded_funding_leg
          AND NOT is_depot_funding
          AND NOT is_credit_card_settlement
        ORDER BY effective_date, tx_key
        """
    ).fetchall()
    tx_cols = (
        "tx_key",
        "effective_date",
        "direction",
        "signed_amount",
        "currency",
        "display_merchant",
        "counterparty_name",
        "remittance_text",
    )
    txs = []
    for row in tx_rows:
        item = dict(zip(tx_cols, row))
        item["abs_amount"] = abs(Decimal(str(item["signed_amount"]))).quantize(Decimal("0.01"))
        item["tokens"] = (
            _tokenize_merchant(item["display_merchant"])
            | _tokenize_merchant(item["counterparty_name"])
            | _tokenize_merchant(item["remittance_text"])
        )
        item["haystack"] = f"{item['counterparty_name'] or ''} {item['remittance_text'] or ''}".lower()
        txs.append(item)

    rc_rows = con.execute(
        """
        SELECT
            context_id,
            event_date,
            doc_type,
            merchant_hint,
            sender_name,
            sender_domain,
            amount,
            currency,
            order_id
        FROM normalized.receipt_context
        ORDER BY event_date NULLS LAST, context_id
        """
    ).fetchall()
    rc_cols = (
        "context_id",
        "event_date",
        "doc_type",
        "merchant_hint",
        "sender_name",
        "sender_domain",
        "amount",
        "currency",
        "order_id",
    )
    receipts = []
    for row in rc_rows:
        item = dict(zip(rc_cols, row))
        item["abs_amount"] = (
            abs(Decimal(str(item["amount"]))).quantize(Decimal("0.01"))
            if item["amount"] is not None
            else None
        )
        domain_stem = (item["sender_domain"] or "").split(".")[0] if item["sender_domain"] else ""
        item["tokens"] = (
            _tokenize_merchant(item["merchant_hint"])
            | _tokenize_merchant(item["sender_name"])
            | _tokenize_merchant(item["sender_domain"])
            | _tokenize_merchant(domain_stem)
        )
        receipts.append(item)

    manual_pairs = {
        (r[0], r[1])
        for r in con.execute(
            "SELECT tx_key, context_id FROM normalized.transaction_context_links WHERE created_by <> ?",
            [AUTO_CONTEXT_MATCHER],
        ).fetchall()
    }

    now = datetime.now(timezone.utc)
    chosen_links: Dict[Tuple[str, str], Tuple[str, str]] = {}
    used_contexts: Set[str] = set()
    used_tx_doctype: Set[Tuple[str, str]] = set()

    # Phase 1: Deterministic Order-ID / Invoice-ID matches in remittance_text
    for rc in receipts:
        order_id = (rc["order_id"] or "").strip()
        if len(order_id) < 6:
            continue
        needle = order_id.lower()
        candidates: List[Tuple[int, int, str, str, str]] = []
        for tx in txs:
            if needle not in tx["haystack"]:
                continue
            if not _direction_matches(rc["doc_type"], tx["direction"]):
                continue
            if rc["event_date"] is not None and tx["effective_date"] is not None:
                delta = (tx["effective_date"] - rc["event_date"]).days
                if delta < -5 or delta > 21:
                    continue
                abs_delta = abs(delta)
            else:
                abs_delta = 0

            amount_exact = (
                rc["abs_amount"] is not None
                and rc["currency"] is not None
                and tx["currency"] == rc["currency"]
                and abs(tx["abs_amount"] - rc["abs_amount"]) <= Decimal("0.01")
            )
            if amount_exact:
                candidates.append((0, abs_delta, tx["tx_key"], "order_id_and_amount", "high"))
            elif rc["currency"] is None or tx["currency"] == rc["currency"]:
                candidates.append((1, abs_delta, tx["tx_key"], "order_id_in_remittance", "high"))

        if candidates:
            candidates.sort()
            _, _, best_tx_key, reason, conf = candidates[0]
            if (best_tx_key, rc["context_id"]) not in manual_pairs:
                chosen_links[(best_tx_key, rc["context_id"])] = (reason, conf)
                used_contexts.add(rc["context_id"])
                used_tx_doctype.add((best_tx_key, rc["doc_type"]))

    # Phase 2 & 3: Exact amount + currency + date window (+ merchant overlap OR unique candidate)
    scored_candidates: List[Tuple[int, int, str, str, str, str, str]] = []
    for rc in receipts:
        if rc["context_id"] in used_contexts:
            continue
        if rc["abs_amount"] is None or not rc["currency"] or rc["event_date"] is None:
            continue
        is_refund = rc["doc_type"] in ("refund", "return")
        min_delta = -3
        max_delta = 14 if is_refund else 7
        unique_min_delta = -2
        unique_max_delta = 10 if is_refund else 5

        merchant_hits = []
        amount_only_hits = []
        for tx in txs:
            if tx["currency"] != rc["currency"]:
                continue
            if not _direction_matches(rc["doc_type"], tx["direction"]):
                continue
            if abs(tx["abs_amount"] - rc["abs_amount"]) > Decimal("0.01"):
                continue
            delta = (tx["effective_date"] - rc["event_date"]).days
            if delta < min_delta or delta > max_delta:
                continue
            overlap = rc["tokens"] & tx["tokens"]
            if overlap:
                merchant_hits.append((0, abs(delta), tx["tx_key"], rc["context_id"], rc["doc_type"], "amount_date_merchant", "high"))
            elif unique_min_delta <= delta <= unique_max_delta:
                amount_only_hits.append((1, abs(delta), tx["tx_key"], rc["context_id"], rc["doc_type"], "amount_unique_window", "medium"))

        if merchant_hits:
            scored_candidates.extend(merchant_hits)
        elif len(amount_only_hits) == 1:
            scored_candidates.extend(amount_only_hits)

    scored_candidates.sort()
    for _, _, tx_key, ctx_id, doc_type, reason, conf in scored_candidates:
        if ctx_id in used_contexts:
            continue
        if (tx_key, doc_type) in used_tx_doctype:
            continue
        if (tx_key, ctx_id) in manual_pairs:
            used_contexts.add(ctx_id)
            continue
        chosen_links[(tx_key, ctx_id)] = (reason, conf)
        used_contexts.add(ctx_id)
        used_tx_doctype.add((tx_key, doc_type))

    con.begin()
    try:
        con.execute(
            "DELETE FROM normalized.transaction_context_links WHERE created_by = ?",
            [AUTO_CONTEXT_MATCHER],
        )
        if chosen_links:
            rows_to_insert = [
                (tx_key, ctx_id, reason, conf, AUTO_CONTEXT_MATCHER, now)
                for (tx_key, ctx_id), (reason, conf) in sorted(chosen_links.items())
            ]
            con.executemany(
                """
                INSERT INTO normalized.transaction_context_links (
                    tx_key, context_id, match_reason, confidence, created_by, created_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                rows_to_insert,
            )
        con.commit()
    except Exception:
        con.rollback()
        raise

    by_reason: Dict[str, int] = {}
    for reason, _ in chosen_links.values():
        by_reason[reason] = by_reason.get(reason, 0) + 1

    return {
        "receipts_scanned": len(receipts),
        "transactions_scanned": len(txs),
        "links_created": len(chosen_links),
        "manual_links_preserved": len(manual_pairs),
        "by_reason": by_reason,
    }


def _check_private_file(path: Path, label: str, must_exist: bool = True) -> None:
    if path.is_symlink():
        raise WarehouseError(f"{label} must not be a symlink: {path.name}")
    if not path.exists():
        if must_exist:
            raise WarehouseError(f"{label} not found: {path.name}")
        return
    if not path.is_file():
        raise WarehouseError(f"{label} must be a regular file: {path.name}")
    if os.name == "posix":
        mode = path.stat().st_mode & 0o777
        if mode & 0o077:
            raise WarehouseError(
                f"{label} permissions are too open ({oct(mode)}). Run: chmod 600 {path}"
            )


def _write_private_json(path: Path, content: str) -> None:
    if path.is_symlink():
        raise WarehouseError(f"Token path must not be a symlink: {path.name}")
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    tmp_path = path.with_suffix(path.suffix + ".tmp")
    fd = os.open(str(tmp_path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(content)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise
    os.chmod(tmp_path, 0o600)
    tmp_path.replace(path)


def _decode_gmail_b64(data: Optional[str]) -> str:
    if not data:
        return ""
    padded = data + "=" * (-len(data) % 4)
    try:
        return base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8", errors="replace")
    except Exception:
        return ""


def _extract_gmail_payload_body(payload: Dict[str, Any]) -> str:
    plain_parts: List[str] = []
    html_parts: List[str] = []

    def _walk(part: Dict[str, Any]) -> None:
        mime = (part.get("mimeType") or "").lower()
        body_data = (part.get("body") or {}).get("data")
        if mime == "text/plain" and body_data:
            plain_parts.append(_decode_gmail_b64(body_data))
        elif mime == "text/html" and body_data:
            html_parts.append(_decode_gmail_b64(body_data))
        for child in part.get("parts") or []:
            if isinstance(child, dict):
                _walk(child)

    _walk(payload)
    if plain_parts:
        return "\n".join(plain_parts).strip()
    if html_parts:
        return "\n".join(html_parts).strip()
    return _decode_gmail_b64((payload.get("body") or {}).get("data"))


def _gmail_message_to_record(msg: Dict[str, Any]) -> Dict[str, Any]:
    payload = msg.get("payload") or {}
    headers = {
        str(h.get("name") or "").lower(): str(h.get("value") or "")
        for h in (payload.get("headers") or [])
        if isinstance(h, dict)
    }
    return {
        "message_id": str(msg.get("id") or ""),
        "thread_id": msg.get("threadId"),
        "internalDate": msg.get("internalDate"),
        "date": headers.get("date"),
        "from": headers.get("from", ""),
        "subject": headers.get("subject", ""),
        "snippet": msg.get("snippet", ""),
        "body_text": _extract_gmail_payload_body(payload),
    }


def fetch_gmail_messages(
    credentials_path: Path,
    token_path: Path,
    query: str = DEFAULT_GMAIL_QUERY,
    max_results: int = 200,
    newer_than_days: Optional[int] = 90,
    service_builder: Any = None,
) -> List[Dict[str, Any]]:
    """Fetches finance-filtered messages from Gmail using strictly gmail.readonly scope."""
    os.umask(0o077)
    cred_file = Path(credentials_path).expanduser()
    tok_file = Path(token_path).expanduser()

    _check_private_file(cred_file, "Gmail OAuth credentials", must_exist=(service_builder is None))
    if tok_file.exists():
        _check_private_file(tok_file, "Gmail OAuth token", must_exist=False)

    effective_query = (query or DEFAULT_GMAIL_QUERY).strip()
    if newer_than_days is not None and int(newer_than_days) > 0:
        effective_query = f"({effective_query}) newer_than:{int(newer_than_days)}d"
    cap = max(1, min(int(max_results), 1000))

    if service_builder is not None:
        service = service_builder(GMAIL_READONLY_SCOPES)
    else:
        try:
            from google.auth.transport.requests import Request
            from google.oauth2.credentials import Credentials
            from google_auth_oauthlib.flow import InstalledAppFlow
            from googleapiclient.discovery import build
        except ImportError as exc:
            raise WarehouseError(
                "Optional Gmail dependencies are not installed. Install them with:\n"
                "  .venv/bin/python -m pip install -r requirements-gmail.txt"
            ) from exc

        creds = None
        if tok_file.is_file():
            creds = Credentials.from_authorized_user_file(str(tok_file), GMAIL_READONLY_SCOPES)
        if not creds or not creds.valid:
            if creds and creds.expired and creds.refresh_token:
                creds.refresh(Request())
            else:
                flow = InstalledAppFlow.from_client_secrets_file(
                    str(cred_file), GMAIL_READONLY_SCOPES
                )
                creds = flow.run_local_server(port=0)
            _write_private_json(tok_file, creds.to_json())

        service = build("gmail", "v1", credentials=creds, cache_discovery=False)

    msg_ids: List[str] = []
    page_token: Optional[str] = None
    while len(msg_ids) < cap:
        batch_size = min(100, cap - len(msg_ids))
        req_kwargs: Dict[str, Any] = {
            "userId": "me",
            "q": effective_query,
            "maxResults": batch_size,
        }
        if page_token:
            req_kwargs["pageToken"] = page_token
        resp = service.users().messages().list(**req_kwargs).execute()
        for item in resp.get("messages") or []:
            if isinstance(item, dict) and item.get("id"):
                msg_ids.append(str(item["id"]))
        page_token = resp.get("nextPageToken")
        if not page_token:
            break

    records: List[Dict[str, Any]] = []
    for mid in msg_ids[:cap]:
        raw_msg = service.users().messages().get(userId="me", id=mid, format="full").execute()
        if isinstance(raw_msg, dict):
            records.append(_gmail_message_to_record(raw_msg))
    return records
