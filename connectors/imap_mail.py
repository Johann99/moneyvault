"""Strictly read-only IMAP email receipt/invoice connector (zero external dependencies).

Works with any standard IMAP provider (Gmail, iCloud, GMX, Web.de, Posteo, Mailbox.org,
Fastmail, Outlook) using Python's stdlib `imaplib.IMAP4_SSL` with verified TLS:
- Always opens folders with `readonly=True` and fetches via `BODY.PEEK[]` (never alters \\Seen or deletes).
- Auto-detects the localized `\\All` mailbox (e.g. `[Gmail]/Alle Nachrichten` or `[Gmail]/All Mail`)
  when `folder="auto"`.
- On Gmail (`imap.gmail.com`), uses native `X-GM-RAW` finance search + `X-GM-MSGID`/`X-GM-THRID`
  for fast server-side filtering, clickable `gmail_link`s, and 1:N `thread_chain` linking.
- On generic IMAP servers, uses `SINCE` + lightweight header pre-filtering so private
  non-financial emails are never fetched or ingested.
"""

import contextlib
from datetime import date, timedelta
import imaplib
import os
from pathlib import Path
import re
import socket
import ssl
from typing import Any, Callable, Dict, List, Optional, Tuple

from dotenv import dotenv_values

from connectors.gmail import DEFAULT_GMAIL_QUERY, parse_eml_bytes
from warehouse.ingest import WarehouseError

DEFAULT_IMAP_TIMEOUT = 30
FINANCE_HEADER_KEYWORDS = (
    "rechnung",
    "bestellung",
    "bestellbestätigung",
    "bestelleingangsbestätigung",
    "buchungsbestätigung",
    "quittung",
    "beleg",
    "erstattung",
    "rückzahlung",
    "rueckzahlung",
    "retoure",
    "gutschrift",
    "widerruf",
    "abo",
    "abonnement",
    "vertrag",
    "kündigung",
    "kuendigung",
    "zahlung",
    "invoice",
    "receipt",
    "order",
    "refund",
    "return",
    "subscription",
    "contract",
    "payment",
    "booking confirmation",
    "billing",
)

_IMAP_LIST_RE = re.compile(rb'^\(([^)]*)\)\s+(?:"([^"]*)"|NIL)\s+(.+)$')
_GM_MSGID_RE = re.compile(rb"X-GM-MSGID\s+(\d+)")
_GM_THRID_RE = re.compile(rb"X-GM-THRID\s+(\d+)")
_GMAIL_APP_PW_RE = re.compile(r"^[a-z]{4}(?:\s+[a-z]{4}){3}$", re.IGNORECASE)


@contextlib.contextmanager
def _ipv4_only_context():
    orig_getaddrinfo = socket.getaddrinfo

    def _ipv4_getaddrinfo(host, port, family=0, type=0, proto=0, flags=0):
        return orig_getaddrinfo(host, port, socket.AF_INET, type, proto, flags)

    socket.getaddrinfo = _ipv4_getaddrinfo
    try:
        yield
    finally:
        socket.getaddrinfo = orig_getaddrinfo


def load_imap_credentials(env_path: Path, host: str = "") -> Tuple[str, str]:
    """Loads IMAP_USER and IMAP_PASSWORD from a mode-0600 env file (symlink-rejected)."""
    target = Path(env_path).expanduser()
    if target.is_symlink():
        raise WarehouseError(f"IMAP credentials file must not be a symlink: {target.name}")
    if not target.is_file():
        raise WarehouseError(f"IMAP credentials file not found: {target.name}")
    if os.name == "posix":
        mode = target.stat().st_mode & 0o777
        if mode & 0o077:
            raise WarehouseError(
                f"IMAP credentials permissions are too open ({oct(mode)}). Run: chmod 600 {target}"
            )
    values = dotenv_values(target)
    user = (values.get("IMAP_USER") or "").strip()
    password = (values.get("IMAP_PASSWORD") or "").strip()
    if not user or not password:
        raise WarehouseError(
            f"IMAP credentials file {target.name} must define IMAP_USER and IMAP_PASSWORD."
        )
    # Google displays 16-char app passwords in 4 space-separated groups; strip spaces for Gmail.
    if "gmail" in (host or "").lower() and _GMAIL_APP_PW_RE.fullmatch(password):
        password = re.sub(r"\s+", "", password)
    return user, password


def _quote_imap_mailbox(name: str) -> str:
    cleaned = name.strip()
    if cleaned.startswith('"') and cleaned.endswith('"'):
        return cleaned
    escaped = cleaned.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def _detect_all_mail_folder(imap: Any) -> Optional[str]:
    """Uses RFC 6154 LIST special-use `\\All` flag to find localized All Mail (e.g. `[Gmail]/Alle Nachrichten`)."""
    try:
        typ, lines = imap.list()
    except Exception:
        return None
    if typ != "OK" or not lines:
        return None
    for raw in lines:
        if not isinstance(raw, (bytes, bytearray)):
            continue
        m = _IMAP_LIST_RE.match(bytes(raw).strip())
        if not m:
            continue
        flags = m.group(1).decode("utf-8", errors="ignore").lower()
        name_raw = m.group(3).strip()
        if "\\all" in flags:
            name = name_raw.decode("utf-8", errors="replace").strip()
            if name.startswith('"') and name.endswith('"'):
                name = name[1:-1]
            return name
    return None


def _select_readonly_folder(imap: Any, folder: str, is_gmail: bool) -> str:
    requested = (folder or "auto").strip()
    candidates: List[str] = []
    if requested.lower() == "auto":
        if is_gmail:
            detected = _detect_all_mail_folder(imap)
            if detected:
                candidates.append(detected)
            candidates.extend(["[Gmail]/All Mail", "[Gmail]/Alle Nachrichten", "INBOX"])
        else:
            candidates.append("INBOX")
    else:
        candidates.append(requested)
        if is_gmail:
            detected = _detect_all_mail_folder(imap)
            if detected and detected not in candidates:
                candidates.append(detected)
        if "INBOX" not in candidates:
            candidates.append("INBOX")

    last_err = ""
    for cand in candidates:
        typ, data = imap.select(_quote_imap_mailbox(cand), readonly=True)
        if typ == "OK":
            return cand
        last_err = str(data)
    raise WarehouseError(f"Could not open IMAP folder read-only ({requested}): {last_err}")


def _header_matches_finance(header_bytes: bytes) -> bool:
    text = header_bytes.decode("utf-8", errors="replace").lower()
    return any(k in text for k in FINANCE_HEADER_KEYWORDS)


def _extract_fetch_payload(fetch_data: Any) -> Tuple[Optional[bytes], Optional[str], Optional[str]]:
    raw_eml: Optional[bytes] = None
    gm_msgid_hex: Optional[str] = None
    gm_thrid_hex: Optional[str] = None
    for part in fetch_data or []:
        if isinstance(part, tuple) and len(part) >= 2:
            meta = part[0] if isinstance(part[0], (bytes, bytearray)) else b""
            body = part[1] if isinstance(part[1], (bytes, bytearray)) else None
            if body and (raw_eml is None or len(body) > len(raw_eml)):
                raw_eml = bytes(body)
            m_id = _GM_MSGID_RE.search(bytes(meta))
            if m_id:
                gm_msgid_hex = format(int(m_id.group(1)), "x")
            m_thr = _GM_THRID_RE.search(bytes(meta))
            if m_thr:
                gm_thrid_hex = format(int(m_thr.group(1)), "x")
        elif isinstance(part, (bytes, bytearray)):
            m_id = _GM_MSGID_RE.search(bytes(part))
            if m_id and not gm_msgid_hex:
                gm_msgid_hex = format(int(m_id.group(1)), "x")
            m_thr = _GM_THRID_RE.search(bytes(part))
            if m_thr and not gm_thrid_hex:
                gm_thrid_hex = format(int(m_thr.group(1)), "x")
    return raw_eml, gm_msgid_hex, gm_thrid_hex


def fetch_imap_messages(
    *,
    host: str,
    credentials_path: Path,
    port: int = 993,
    folder: str = "auto",
    query: str = DEFAULT_GMAIL_QUERY,
    newer_than_days: Optional[int] = 90,
    max_results: int = 200,
    timeout: int = DEFAULT_IMAP_TIMEOUT,
    ipv4_only: bool = False,
    imap_factory: Optional[Callable[..., Any]] = None,
) -> List[Dict[str, Any]]:
    """Fetches finance-filtered emails strictly read-only over TLS IMAP (no \\Seen changes)."""
    clean_host = (host or "").strip()
    if not clean_host:
        raise WarehouseError("IMAP host must not be empty (e.g. imap.gmail.com).")
    clean_port = int(port)
    if clean_port < 1 or clean_port > 65535:
        raise WarehouseError(f"Invalid IMAP port: {clean_port}")
    cap = max(1, min(int(max_results), 1000))
    is_gmail = "gmail" in clean_host.lower()

    user, password = load_imap_credentials(credentials_path, host=clean_host)

    ctx = _ipv4_only_context() if ipv4_only else contextlib.nullcontext()
    with ctx:
        if imap_factory is not None:
            imap = imap_factory(clean_host, clean_port)
        else:
            ssl_ctx = ssl.create_default_context()
            imap = imaplib.IMAP4_SSL(clean_host, clean_port, ssl_context=ssl_ctx, timeout=int(timeout))

        try:
            typ, _ = imap.login(user, password)
            if typ != "OK":
                raise WarehouseError("IMAP login failed.")

            _select_readonly_folder(imap, folder, is_gmail=is_gmail)

            uids: List[bytes] = []
            used_gmail_raw_search = False
            if is_gmail:
                eff_query = (query or DEFAULT_GMAIL_QUERY).strip()
                if newer_than_days is not None and int(newer_than_days) > 0:
                    eff_query = f"({eff_query}) newer_than:{int(newer_than_days)}d"
                escaped_q = eff_query.replace("\\", "\\\\").replace('"', '\\"')
                try:
                    typ, data = imap.uid("SEARCH", None, "X-GM-RAW", f'"{escaped_q}"')
                    if typ == "OK" and data and data[0] is not None:
                        uids = [u for u in data[0].split() if u]
                        used_gmail_raw_search = True
                except Exception:
                    used_gmail_raw_search = False

            if not used_gmail_raw_search:
                if newer_than_days is not None and int(newer_than_days) > 0:
                    since_dt = date.today() - timedelta(days=int(newer_than_days))
                    months = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
                    since_str = f"{since_dt.day:02d}-{months[since_dt.month - 1]}-{since_dt.year}"
                    typ, data = imap.uid("SEARCH", None, "SINCE", since_str)
                else:
                    typ, data = imap.uid("SEARCH", None, "ALL")
                if typ == "OK" and data and data[0]:
                    uids = [u for u in data[0].split() if u]

            # Most recent messages first
            uids = list(reversed(uids))
            records: List[Dict[str, Any]] = []
            fetch_spec = "(X-GM-MSGID X-GM-THRID BODY.PEEK[])" if is_gmail else "(BODY.PEEK[])"

            for uid in uids:
                if len(records) >= cap:
                    break
                uid_str = uid.decode("ascii", errors="ignore") if isinstance(uid, (bytes, bytearray)) else str(uid)

                # On generic IMAP (without server-side X-GM-RAW), pre-filter headers before pulling bodies
                if not used_gmail_raw_search:
                    h_typ, h_data = imap.uid("FETCH", uid_str, "(BODY.PEEK[HEADER.FIELDS (FROM SUBJECT DATE)])")
                    if h_typ != "OK":
                        continue
                    hdr_bytes, _, _ = _extract_fetch_payload(h_data)
                    if not hdr_bytes or not _header_matches_finance(hdr_bytes):
                        continue

                f_typ, f_data = imap.uid("FETCH", uid_str, fetch_spec)
                if f_typ != "OK":
                    continue
                raw_eml, gm_msgid_hex, gm_thrid_hex = _extract_fetch_payload(f_data)
                if not raw_eml:
                    continue

                rec = parse_eml_bytes(raw_eml, fallback_id=f"imap-{uid_str}")
                if gm_msgid_hex:
                    rec["message_id"] = gm_msgid_hex
                    rec["gmail_link"] = f"https://mail.google.com/mail/u/0/#all/{gm_msgid_hex}"
                if gm_thrid_hex:
                    rec["thread_id"] = gm_thrid_hex
                records.append(rec)

            return records
        finally:
            try:
                imap.logout()
            except Exception:
                pass
