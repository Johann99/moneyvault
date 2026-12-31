"""Synthetischer Offline-Test für den PII- & Secret-Pre-Commit-Guard (scripts/pii_guard.py)."""

import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import pii_guard  # noqa: E402


def main() -> None:
    os.umask(0o077)

    # 1. Verbotene Dateinamen & Pfade müssen blockiert werden
    for bad_path in [
        ".env",
        ".env.local",
        "enable-banking.pem",
        "warehouse.duckdb",
        "exports/data_transactions.csv",
        "receipts/2026/invoice.pdf",
        "mail/rechnung.eml",
        "config.json",
        "C24-import-session.json",
        "gmail-token.json",
        "google-service-account.json",
        "ledger.beancount",
        "rules.json",
        "annotations.json",
    ]:
        assert pii_guard.check_forbidden_path(bad_path) is not None, f"Müsste blockiert werden: {bad_path}"

    for ok_path in [
        ".env.example",
        "config.json.example",
        "README.md",
        "warehouse/ingest.py",
        "tests/pii_guard_offline.py",
    ]:
        assert pii_guard.check_forbidden_path(ok_path) is None, f"Darf nicht blockiert werden: {ok_path}"

    # 2. Synthetische Secrets & echte PII-Muster im Inhalt erkennen
    #    (Muster dynamisch zusammengesetzt, damit diese Testdatei selbst sauber bleibt)
    priv_hdr = "-----BEGIN " + "RSA PRIVATE KEY-----"
    fake_tok = "ghp_" + "A1B2C3D4E5F6G7H8I9J0K1L2"
    fake_google_key = "AIza" + "SyA1234567890abcdefGHIJKLMNO_123456"
    real_looking_iban = "DE27" + "100777770209299700"
    real_looking_email = "max.mustermann" + "@" + "gmail.com"
    local_path = "/Users/" + "johndoe" + "/.config/moneyvault"
    sheet_url = "https://docs.google.com/spreadsheets/d/" + "1AbCdEfGhIjKlMnOpQrStUvWxYz012345"
    # Luhn-gültige synthetische 16-stellige Test-Kartennummer (dynamisch zusammengesetzt)
    luhn_pan = "4532" + "-0151-" + "1283-" + "0366"
    fake_app_id = "ENABLE_BANKING_APP_ID=" + "9b1deb4d-" + "3b7d-4bad-9bdd-2b0d7b3dcb6d"

    cases = [
        ("notes.md", priv_hdr, "PRIVATE_KEY"),
        ("notes.md", fake_tok, "GITHUB_TOKEN"),
        ("notes.md", fake_google_key, "GOOGLE_OAUTH_SECRET"),
        ("notes.md", real_looking_iban, "IBAN"),
        ("notes.md", real_looking_email, "EMAIL_ADDRESS"),
        ("notes.md", local_path, "LOCAL_USER_PATH"),
        ("notes.md", sheet_url, "GOOGLE_RESOURCE_URL"),
        ("notes.md", luhn_pan, "CREDIT_CARD_PAN"),
        ("notes.md", fake_app_id, "ENABLE_BANKING_APP_ID"),
    ]
    for path, content, expected_rule in cases:
        found = pii_guard.scan_text(path, content)
        rules = [r for _, _, r in found]
        assert expected_rule in rules, f"Erwartet {expected_rule} für {path}, erhalten: {rules}"

    # 3. Synthetische Test-Fixtures dürfen NICHT als False Positive gemeldet werden
    safe_text = "\n".join(
        [
            "IBAN DE00000000000000000042 und DE89370400440532013000",
            "ISIN IE00B4L5Y983 (nur 12 Zeichen, keine IBAN)",
            "Email user@example.com und billing@shop.example",
            "Pfad /Users/you/.config/moneyvault und /home/user/repo",
            "ENABLE_BANKING_APP_ID=12345678-1234-1234-1234-123456789abc",
        ]
    )
    assert pii_guard.scan_text("tests/sample.py", safe_text) == []

    # 4. Optionale lokale Personal-Denylist testen (Wert darf nicht im Befundnamen stehen)
    with tempfile.TemporaryDirectory() as tmp:
        deny = Path(tmp) / "pii-denylist.txt"
        secret_surname = "GeheimnameTestwort"
        deny.write_text(f"# Persoenliche Sperrliste\n{secret_surname}\n", encoding="utf-8")
        terms = pii_guard.load_personal_denylist(deny)
        hits = pii_guard.scan_text("README.md", f"Kontakt: {secret_surname.lower()}", personal_denylist=terms)
        assert len(hits) == 1
        assert hits[0][2].startswith("PERSONAL_DENYLIST")
        assert secret_surname.lower() not in hits[0][2].lower()

        # 5. Echter End-to-End Git-Pre-Commit-Hook-Test in isoliertem Temp-Repo
        repo = Path(tmp) / "repo"
        repo.mkdir()
        subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
        subprocess.run(["git", "config", "user.name", "Test User"], cwd=repo, check=True)
        subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo, check=True)
        (repo / "leak.txt").write_text(f"Mein Konto {real_looking_iban}\n", encoding="utf-8")
        subprocess.run(["git", "add", "leak.txt"], cwd=repo, check=True)
        proc = subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "pii_guard.py"), "--staged", "--denylist", str(deny)],
            cwd=repo,
            capture_output=True,
            text=True,
        )
        assert proc.returncode == 1
        assert "IBAN" in proc.stderr
        # Der echte IBAN-Wert darf NICHT im Fehler-Log erscheinen!
        assert real_looking_iban not in proc.stderr

    # 6. Das gesamte aktuelle Repository muss sauber durch --tracked laufen!
    repo_proc = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "pii_guard.py"), "--tracked", "--denylist", "/nonexistent"],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    assert repo_proc.returncode == 0, repo_proc.stderr

    print("OK")


if __name__ == "__main__":
    main()
