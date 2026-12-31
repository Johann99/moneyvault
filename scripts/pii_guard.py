#!/usr/bin/env python3
"""Pre-commit & CI guard blocking accidental commits of PII, bank data, or secrets.

Checks:
1. Forbidden filenames, extensions, and sensitive folders (.env, .pem, .duckdb, .csv, .pdf, .eml, ...).
2. Private keys, OAuth/API tokens, JWTs, Google Service Account JSONs, Enable Banking App IDs.
3. Real European IBANs, Luhn-valid credit card numbers, real email addresses, local user paths,
   and real Google Sheets / Drive / Gmail resource links.
4. Optional local personal denylist (~/.config/moneyvault/pii-denylist.txt, outside Git) containing
   personal terms (real name, address, employer, personal email, IBAN suffix) that must never enter Git.

Never echoes matched secret/PII values to terminal output.
"""

import argparse
from pathlib import Path
import re
import subprocess
import sys
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

# Split sensitive marker regexes so this script itself never triggers secret scanners.
_PRIV_KEY_RE = re.compile("-----BEGIN " + r"[A-Z0-9 ]*PRIVATE KEY-----")
_SERVICE_ACCOUNT_RE = re.compile(r'"type"\s*:\s*"service_account"|"private_key_id"\s*:\s*"[0-9a-fA-F]{16,}"')
_GOOGLE_SECRET_RE = re.compile(
    r"\bAIza[0-9A-Za-z\-_]{35}\b"
    r"|\bya29\.[0-9A-Za-z\-_]{20,}\b"
    r"|\bGOCSPX-[0-9A-Za-z\-_]{16,}\b"
    r'|"(?:refresh_token|client_secret)"\s*:\s*"[A-Za-z0-9._/\-]{12,}"'
)
_GITHUB_TOKEN_RE = re.compile(
    r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b|\bgithub_pat_[A-Za-z0-9_]{20,}\b"
)
_AWS_KEY_RE = re.compile(r"\bAKIA[0-9A-Z]{16}\b")
_API_KEY_RE = re.compile(
    r"\b(?:sk|pk)_live_[A-Za-z0-9]{16,}\b|\bsk-(?:proj-)?[A-Za-z0-9_\-]{32,}\b"
)
_JWT_RE = re.compile(r"\beyJ[A-Za-z0-9_\-]{12,}\.eyJ[A-Za-z0-9_\-]{12,}\.[A-Za-z0-9_\-]{12,}\b")
_APP_ID_ASSIGN_RE = re.compile(
    r"ENABLE_BANKING_APP_ID\s*=\s*([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})"
)
_IBAN_RE = re.compile(
    r"\b([A-Z]{2}\d{2}(?:[ ]?[A-Z0-9]{4}){2,7}(?:[ ]?[A-Z0-9]{1,4})?)\b"
)
_CARD_PAN_RE = re.compile(r"(?<!\d)(\d{4}[ -]?\d{4}[ -]?\d{4}[ -]?\d{4})(?!\d)")
_EMAIL_RE = re.compile(r"(?<!://)\b([A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,})\b")
_LOCAL_USER_PATH_RE = re.compile(
    r"(?:(?:/Users/|/home/)([A-Za-z0-9._\-]+)|C:\\Users\\([A-Za-z0-9._\-]+))"
)
_GOOGLE_URL_RE = re.compile(
    r"(?:docs\.google\.com/spreadsheets/d/([A-Za-z0-9_\-]{20,})"
    r"|drive\.google\.com/(?:drive/folders|file/d)/([A-Za-z0-9_\-]{18,})"
    r"|mail\.google\.com/mail/u/\d+/#[a-z]+/([A-Za-z0-9_\-]{14,}))"
)

FORBIDDEN_DIRS = {
    "imports",
    "exports",
    "receipts",
    "sessions",
    "backups",
    "secrets",
    "data",
}
FORBIDDEN_EXTENSIONS = {
    ".pem",
    ".key",
    ".p12",
    ".pfx",
    ".crt",
    ".cer",
    ".duckdb",
    ".wal",
    ".sqlite",
    ".sqlite3",
    ".db",
    ".parquet",
    ".csv",
    ".tsv",
    ".xlsx",
    ".xls",
    ".pdf",
    ".eml",
    ".mbox",
    ".ofx",
    ".qif",
    ".beancount",
    ".journal",
    ".ledger",
    ".hledger",
    ".mt940",
    ".sta",
    ".xml",
}
FORBIDDEN_EXACT_NAMES = {
    ".env",
    "config.json",
    "rules.json",
    "annotations.json",
    "assets.json",
    "id_rsa",
    "id_ed25519",
    "google-service-account.json",
    "gmail-credentials.json",
    "gmail-token.json",
    "gdrive-token.json",
}
FORBIDDEN_NAME_PATTERNS = (
    re.compile(r"^\.env\..+"),
    re.compile(r".*-import-session\.json$"),
    re.compile(r".*(?:credentials|client_secret|service[-_]account|token).*\.json$", re.IGNORECASE),
)
ALLOWED_EXACT_FILES = {
    ".env.example",
    "config.json.example",
}

SYNTHETIC_APP_IDS = {
    "00000000-0000-0000-0000-000000000000",
    "12345678-1234-1234-1234-123456789abc",
}
# Well-known synthetic / documentation IBANs used in offline test fixtures only
SYNTHETIC_IBANS = {
    "DE89370400440532013000",  # ISO/Wikipedia standard German test IBAN
    "DE44500105175407324931",  # Standard test IBAN
    "DE11100100100000001234",  # Synthetic fixture IBAN
}
SYNTHETIC_EMAIL_DOMAINS = {
    "example.com",
    "example.org",
    "example.net",
    "example.de",
    "localhost",
}
SYNTHETIC_EMAIL_TLDS = (".example", ".test", ".invalid", ".localhost")
# Generic non-personal vendor addresses used strictly in offline docs/tests
SYNTHETIC_DOC_TEST_EMAILS = {
    f"{local}@{dom}"
    for local, dom in (
        ("auto-confirm", "amazon.de"),
        ("invoices", "amazon.de"),
        ("garantie", "amazon.de"),
        ("no_reply", "email.apple.com"),
        ("no_reply", "paypal.com"),
        ("invoice", "shop.de"),
        ("invoices", "myshop.de"),
        ("garage", "autohaus.de"),
        ("kundenservice", "stadtwerke.org"),
    )
}
GENERIC_USERNAMES = {
    "you",
    "yourname",
    "user",
    "username",
    "alice",
    "bob",
    "runner",
    "vscode",
    "moneyvault",
    "path",
    "home",
}
IGNORE_MARKER = "pii-guard: ignore"


def _luhn_valid(digits: str) -> bool:
    if len(digits) != 16 or not digits.isdigit():
        return False
    if len(set(digits)) == 1:
        return False
    total = 0
    for idx, ch in enumerate(reversed(digits)):
        val = int(ch)
        if idx % 2 == 1:
            val *= 2
            if val > 9:
                val -= 9
        total += val
    return total % 10 == 0


def _is_synthetic_iban(compact: str) -> bool:
    if compact in SYNTHETIC_IBANS:
        return True
    # DE00... / IE00... synthetic dummy patterns used across tests
    if len(compact) >= 15 and compact[2:4] == "00":
        return True
    return False


def _is_allowed_email(addr: str, rel_path: str) -> bool:
    lower = addr.lower()
    _, domain = lower.rsplit("@", 1)
    if domain in SYNTHETIC_EMAIL_DOMAINS or domain.endswith(SYNTHETIC_EMAIL_TLDS):
        return True
    if lower in SYNTHETIC_DOC_TEST_EMAILS and (
        rel_path.startswith("tests/") or rel_path.startswith("docs/")
    ):
        return True
    return False


def check_forbidden_path(rel_path: str) -> Optional[str]:
    norm = rel_path.replace("\\", "/")
    while norm.startswith("./"):
        norm = norm[2:]
    p = Path(norm)
    name = p.name
    if norm in ALLOWED_EXACT_FILES or name in ALLOWED_EXACT_FILES:
        return None
    parts = [part.lower() for part in p.parts[:-1]]
    for part in parts:
        if part in FORBIDDEN_DIRS:
            return f"FORBIDDEN_DIR ({part}/)"
    lower_name = name.lower()
    if lower_name in FORBIDDEN_EXACT_NAMES:
        return f"FORBIDDEN_FILE ({name})"
    for rx in FORBIDDEN_NAME_PATTERNS:
        if rx.fullmatch(name):
            return f"FORBIDDEN_FILE_PATTERN ({name})"
    suffix = p.suffix.lower()
    if suffix in FORBIDDEN_EXTENSIONS:
        return f"FORBIDDEN_EXTENSION ({suffix})"
    return None


def load_personal_denylist(denylist_path: Optional[Path] = None) -> List[str]:
    """Loads optional local ~/.config/moneyvault/pii-denylist.txt (one sensitive term per line)."""
    if denylist_path is None:
        denylist_path = Path.home() / ".config/moneyvault/pii-denylist.txt"
    path = denylist_path.expanduser()
    if not path.is_file() or path.is_symlink():
        return []
    terms: List[str] = []
    try:
        for raw_line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#"):
                continue
            if len(line) < 4:
                continue
            terms.append(line.lower())
    except OSError:
        return []
    return terms


def scan_text(
    rel_path: str,
    text: str,
    personal_denylist: Sequence[str] = (),
) -> List[Tuple[str, int, str]]:
    """Scans file text for secrets and PII. Returns list of (rel_path, line_no, rule_name)."""
    findings: List[Tuple[str, int, str]] = []
    for lineno, line in enumerate(text.splitlines(), start=1):
        if IGNORE_MARKER in line:
            continue

        if _PRIV_KEY_RE.search(line):
            findings.append((rel_path, lineno, "PRIVATE_KEY"))
        if _SERVICE_ACCOUNT_RE.search(line):
            findings.append((rel_path, lineno, "GOOGLE_SERVICE_ACCOUNT"))
        if _GOOGLE_SECRET_RE.search(line):
            findings.append((rel_path, lineno, "GOOGLE_OAUTH_SECRET"))
        if _GITHUB_TOKEN_RE.search(line):
            findings.append((rel_path, lineno, "GITHUB_TOKEN"))
        if _AWS_KEY_RE.search(line):
            findings.append((rel_path, lineno, "AWS_ACCESS_KEY"))
        if _API_KEY_RE.search(line):
            findings.append((rel_path, lineno, "API_SECRET_KEY"))
        if _JWT_RE.search(line):
            findings.append((rel_path, lineno, "JWT_TOKEN"))

        for m in _APP_ID_ASSIGN_RE.finditer(line):
            if m.group(1).lower() not in SYNTHETIC_APP_IDS:
                findings.append((rel_path, lineno, "ENABLE_BANKING_APP_ID"))

        for m in _IBAN_RE.finditer(line):
            compact = m.group(1).replace(" ", "")
            # Real EU IBANs are 15..34 chars (ISINs are 12 chars)
            if 15 <= len(compact) <= 34 and not _is_synthetic_iban(compact):
                findings.append((rel_path, lineno, "IBAN"))

        for m in _CARD_PAN_RE.finditer(line):
            digits = re.sub(r"[ -]", "", m.group(1))
            if _luhn_valid(digits):
                findings.append((rel_path, lineno, "CREDIT_CARD_PAN"))

        for m in _EMAIL_RE.finditer(line):
            if not _is_allowed_email(m.group(1), rel_path):
                findings.append((rel_path, lineno, "EMAIL_ADDRESS"))

        for m in _LOCAL_USER_PATH_RE.finditer(line):
            uname = (m.group(1) or m.group(2) or "").strip().lower()
            if uname and uname not in GENERIC_USERNAMES and not uname.startswith("<"):
                findings.append((rel_path, lineno, "LOCAL_USER_PATH"))

        for m in _GOOGLE_URL_RE.finditer(line):
            res_id = (m.group(1) or m.group(2) or m.group(3) or "").lower()
            if res_id and not any(tok in res_id for tok in ("example", "dummy", "sample", "test", "placeholder")):
                findings.append((rel_path, lineno, "GOOGLE_RESOURCE_URL"))

        if personal_denylist:
            lower_line = line.lower()
            for idx, term in enumerate(personal_denylist, start=1):
                if term in lower_line:
                    findings.append((rel_path, lineno, f"PERSONAL_DENYLIST (#{idx})"))

    return findings


def _git_staged_files() -> List[str]:
    out = subprocess.check_output(
        ["git", "diff", "--cached", "--name-only", "--diff-filter=ACMR", "-z"],
    )
    return [chunk.decode("utf-8", errors="surrogateescape") for chunk in out.split(b"\x00") if chunk]


def _git_tracked_files() -> List[str]:
    out = subprocess.check_output(["git", "ls-files", "-z"])
    return [chunk.decode("utf-8", errors="surrogateescape") for chunk in out.split(b"\x00") if chunk]


def _read_staged_blob(rel_path: str) -> Optional[bytes]:
    try:
        return subprocess.check_output(["git", "show", f":{rel_path}"])
    except subprocess.CalledProcessError:
        return None


def _is_binary(raw: bytes) -> bool:
    return b"\x00" in raw[:8192]


def scan_entries(
    entries: Iterable[Tuple[str, Optional[bytes]]],
    personal_denylist: Sequence[str] = (),
) -> List[Tuple[str, int, str]]:
    """Scans (rel_path, content_bytes) pairs for forbidden paths and PII/secret patterns."""
    all_findings: List[Tuple[str, int, str]] = []
    for rel_path, raw in entries:
        path_issue = check_forbidden_path(rel_path)
        if path_issue:
            all_findings.append((rel_path, 0, path_issue))
        if raw is None or _is_binary(raw):
            continue
        text = raw.decode("utf-8", errors="ignore")
        all_findings.extend(scan_text(rel_path, text, personal_denylist=personal_denylist))
    return all_findings


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--staged", action="store_true", help="Scan staged Git index blobs (pre-commit hook)")
    mode.add_argument("--tracked", action="store_true", help="Scan all tracked Git files (CI / full audit)")
    parser.add_argument(
        "--denylist",
        type=Path,
        default=None,
        help="Optional local denylist path (default: ~/.config/moneyvault/pii-denylist.txt)",
    )
    parser.add_argument("files", nargs="*", help="Explicit file paths to scan")
    args = parser.parse_args(argv)

    denylist = load_personal_denylist(args.denylist)
    entries: List[Tuple[str, Optional[bytes]]] = []

    if args.staged:
        for rel in _git_staged_files():
            entries.append((rel, _read_staged_blob(rel)))
    elif args.tracked:
        for rel in _git_tracked_files():
            p = Path(rel)
            entries.append((rel, p.read_bytes() if p.is_file() else None))
    elif args.files:
        for f in args.files:
            p = Path(f)
            entries.append((f, p.read_bytes() if p.is_file() else None))
    else:
        parser.error("Specify --staged, --tracked, or one or more file paths.")

    findings = scan_entries(entries, personal_denylist=denylist)
    if findings:
        print("PII / SECRET GUARD BLOCKED THIS ACTION:", file=sys.stderr)
        print("Matched values are intentionally NOT printed to avoid log leaks.", file=sys.stderr)
        for rel_path, lineno, rule in findings:
            loc = f"{rel_path}:{lineno}" if lineno > 0 else rel_path
            print(f"  - {loc} [{rule}]", file=sys.stderr)
        print(
            "\nFix: remove real personal data/secrets or keep them outside Git in ~/.config/moneyvault/.\n"
            "For synthetic test fixtures only, use RFC 2606 domains (*.example / example.com) and DE00... IBANs.",
            file=sys.stderr,
        )
        return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
