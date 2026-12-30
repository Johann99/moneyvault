"""Search available AIS banks in the Enable Banking directory (live API query)."""

import argparse
import os
from pathlib import Path
import sys
import time

from dotenv import load_dotenv
import httpx
import jwt


def build_token(app_id: str, key_path: Path) -> str:
    if key_path.is_symlink() or not key_path.is_file():
        raise SystemExit("PEM key file not found or is a symlink.")
    if os.name == "posix" and (key_path.stat().st_mode & 0o077):
        raise SystemExit("PEM key file requires permissions 600.")
    now = int(time.time())
    return jwt.encode(
        {
            "iss": "enablebanking.com",
            "aud": "api.enablebanking.com",
            "iat": now,
            "exp": now + 300,
        },
        key_path.read_bytes(),
        algorithm="RS256",
        headers={"kid": app_id, "typ": "JWT"},
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--country", default="DE", help="ISO-2 country code (default: DE)")
    parser.add_argument("--psu-type", default="personal", help="Account type (personal or business)")
    parser.add_argument("--search", nargs="*", default=[], help="Case-insensitive bank name keywords")
    args = parser.parse_args()

    load_dotenv()
    app_id = os.environ["ENABLE_BANKING_APP_ID"]
    key_path = Path(os.environ["ENABLE_BANKING_KEY_PATH"]).expanduser()
    token = build_token(app_id, key_path)

    with httpx.Client(timeout=30, trust_env=False, follow_redirects=False) as client:
        response = client.get(
            "https://api.enablebanking.com/aspsps",
            params={"country": args.country.upper(), "service": "AIS", "psu_type": args.psu_type},
            headers={"Authorization": f"Bearer {token}"},
        )
        print("HTTP Status:", response.status_code)
        response.raise_for_status()
        banks = response.json()["aspsps"]

    print(f"Available AIS providers ({args.country.upper()}):", len(banks))

    keywords = [k.lower() for k in args.search]
    matches = [
        b for b in banks
        if not keywords or any(k in (b.get("name") or "").lower() for k in keywords)
    ]
    for bank in sorted(matches, key=lambda b: (b.get("name") or "").lower()):
        validity = bank.get("maximum_consent_validity")
        days = f"{validity // 86400} days" if isinstance(validity, int) and validity > 0 else "?"
        methods = [m.get("name") for m in (bank.get("auth_methods") or []) if isinstance(m, dict) and m.get("name")]
        print(
            f"- {bank.get('name')} | {bank.get('country')} | BIC: {bank.get('bic') or '-'} "
            f"| Max consent: {days} | Auth: {', '.join(methods) or '-'}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
