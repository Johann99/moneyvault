"""Check Enable Banking application status and inspect selected providers (live API query)."""

import argparse
import json
import os
from pathlib import Path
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
    parser.add_argument("banks", nargs="*", help="Optional exact provider names to inspect")
    parser.add_argument("--country", default="DE", help="ISO-2 country code (default: DE)")
    args = parser.parse_args()

    load_dotenv()
    app_id = os.environ["ENABLE_BANKING_APP_ID"]
    key_path = Path(os.environ["ENABLE_BANKING_KEY_PATH"]).expanduser()
    token = build_token(app_id, key_path)

    with httpx.Client(
        base_url="https://api.enablebanking.com",
        headers={"Authorization": f"Bearer {token}"},
        timeout=30,
        trust_env=False,
        follow_redirects=False,
    ) as client:
        response = client.get("/application")
        response.raise_for_status()
        app = response.json()
        print("APPLICATION STATUS")
        print("Environment:", app.get("environment"))
        print("Active:", app.get("active"))
        print("Services:", app.get("services"))

        if args.banks:
            response = client.get("/aspsps", params={"country": args.country.upper(), "service": "AIS"})
            response.raise_for_status()
            wanted = set(args.banks)
            for bank in response.json()["aspsps"]:
                if bank.get("name") in wanted:
                    print("\n" + "=" * 60)
                    print(bank["name"])
                    print("=" * 60)
                    print(json.dumps(bank, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
