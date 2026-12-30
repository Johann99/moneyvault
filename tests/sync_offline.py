"""Synthetischer Offline-Test für inkrementelle Sync-Planung und scripts/sync.py."""

from datetime import date
import json
import os
from pathlib import Path
import sys
import tempfile
import time
from unittest.mock import patch
import uuid

from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat
import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import bankimport as bi  # noqa: E402
import sync as sync_cli  # noqa: E402
from warehouse import compute_sync_start, ingest_imports_dir, inspect_session, open_warehouse, plan_sync  # noqa: E402


def write_json(path: Path, payload) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def main() -> None:
    os.umask(0o077)
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    app_id = str(uuid.uuid4())
    uid_c24 = str(uuid.uuid4())
    now = time.time()

    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        os.chdir(base)
        bi.BASE = base
        db_path = base / "warehouse.duckdb"
        key_path = base / "key.pem"
        key_path.write_bytes(key.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption()))
        os.chmod(key_path, 0o600)
        (base / ".env").write_text(f"ENABLE_BANKING_APP_ID={app_id}\nENABLE_BANKING_KEY_PATH={key_path}\n")

        # Sitzungen vorbereiten: C24 aktiv (expiring_soon), N26 abgelaufen, PayPal fehlt
        write_json(
            base / "C24-import-session.json",
            {
                "app": app_id,
                "until": now + 5 * 86400,
                "session_id": "s-c24",
                "numbers": ["0000000042"],
                "uids": [uid_c24],
                "accounts": [{"identification_hash": "c24-h1", "currency": "EUR"}],
            },
        )
        write_json(
            base / "N26-import-session.json",
            {
                "app": app_id,
                "until": now - 3600,
                "session_id": "s-n26",
                "numbers": [None],
                "uids": [str(uuid.uuid4())],
            },
        )

        # 1. Sitzungsprüfung direkt testen
        assert inspect_session(base, "C24", app_id=app_id, now_ts=now)["status"] == "expiring_soon"
        assert inspect_session(base, "C24", app_id=str(uuid.uuid4()), now_ts=now)["status"] == "app_mismatch"
        assert inspect_session(base, "N26", app_id=app_id, now_ts=now)["status"] == "expired"
        assert inspect_session(base, "PayPal", app_id=app_id, now_ts=now)["status"] == "missing"

        # 2. Bestehender vollständiger C24-Abruf (2026-03-20) + kaputter Abruf (2026-03-25)
        c24_ok = base / "imports" / "C24" / "20260320-100000-000001"
        write_json(
            c24_ok / "index.json",
            {
                "ab": "2026-01-01",
                "tag": "2026-03-20",
                "accounts": [
                    {"index": 1, "number": "0000000042", "identification_hash": "c24-h1", "pages": 1}
                ],
            },
        )
        write_json(
            c24_ok / "konto-1" / "page-0001.json",
            {
                "transactions": [
                    {
                        "entry_reference": "REF-1",
                        "status": "BOOK",
                        "booking_date": "2026-03-18",
                        "credit_debit_indicator": "DBIT",
                        "transaction_amount": {"currency": "EUR", "amount": "12.00"},
                    }
                ]
            },
        )
        c24_bad = base / "imports" / "C24" / "20260325-100000-000001"
        write_json(
            c24_bad / "index.json",
            {
                "ab": "2026-03-13",
                "tag": "2026-03-25",
                "accounts": [
                    {"index": 1, "number": "0000000042", "identification_hash": "c24-h1", "pages": 0}
                ],
            },
        )

        con = open_warehouse(str(db_path))
        ingest_imports_dir(con, base / "imports")

        # C24-Watermark steht bei 2026-03-20 (NICHT 2026-03-25!) -> minus 7 Tage = 2026-03-13
        start_c24, reason_c24 = compute_sync_start(con, "C24", overlap_days=7, today=date(2026, 3, 30))
        assert (start_c24, reason_c24) == (date(2026, 3, 13), "watermark_minus_overlap")
        # N26 hat noch keinen Abruf -> Default-Startdatum
        start_n26, reason_n26 = compute_sync_start(con, "N26", overlap_days=7, today=date(2026, 3, 30))
        assert (start_n26, reason_n26) == (date(2025, 12, 25), "initial_or_incomplete")

        plans = plan_sync(con, base, ["C24", "N26", "PayPal"], app_id=app_id, today=date(2026, 3, 30))
        assert [p["ready_noninteractive"] for p in plans] == [True, False, False]
        con.close()

        # 3. CLI --dry-run darf keinerlei HTTP-Client öffnen
        with patch("sync.httpx.Client", side_effect=AssertionError("Kein HTTP im dry-run")):
            sys.argv = ["sync", "--db", str(db_path), "--dry-run"]
            assert sync_cli.main() == 0

        # 4. CLI --skip-fetch darf keinen HTTP-Client öffnen und führt Ingestion + Matching aus
        with patch("sync.httpx.Client", side_effect=AssertionError("Kein HTTP bei --skip-fetch")):
            sys.argv = ["sync", "--db", str(db_path), "--skip-fetch"]
            assert sync_cli.main() == 0

        # 5. CLI inkrementeller Sync (C24 aktiv, N26 abgelaufen):
        #    - darf KEINEN Browser öffnen
        #    - fragt C24 mit date_from=2026-03-13 an
        #    - gibt Exit-Code 2 zurück (reauth_required für N26)
        seen_date_from = []

        def mock_transport(r):
            if r.url.path == "/application":
                return httpx.Response(
                    200,
                    json=dict(environment="PRODUCTION", active=True, services=["AIS"], redirect_urls=[bi.CALLBACK]),
                )
            if r.url.path.endswith("/balances"):
                return httpx.Response(200, json={"balances": []})
            if r.url.path == f"/accounts/{uid_c24}/transactions":
                seen_date_from.append(r.url.params.get("date_from"))
                return httpx.Response(
                    200,
                    json={
                        "transactions": [
                            {
                                "entry_reference": "REF-1",
                                "status": "BOOK",
                                "booking_date": "2026-03-18",
                                "credit_debit_indicator": "DBIT",
                                "transaction_amount": {"currency": "EUR", "amount": "12.00"},
                            },
                            {
                                "entry_reference": "REF-2",
                                "status": "BOOK",
                                "booking_date": "2026-03-29",
                                "credit_debit_indicator": "DBIT",
                                "transaction_amount": {"currency": "EUR", "amount": "19.50"},
                            },
                        ]
                    },
                )
            raise AssertionError(f"Unerwarteter Endpunkt: {r.url.path}")

        real_client = httpx.Client
        with patch(
            "sync.httpx.Client",
            side_effect=lambda **kw: real_client(transport=httpx.MockTransport(mock_transport), **kw),
        ), patch("bankimport.webbrowser.open", side_effect=AssertionError("Kein Browser im non-interactive Sync")):
            sys.argv = ["sync", "C24", "N26", "--db", str(db_path)]
            rc = sync_cli.main()
            assert rc == 2  # C24 ok, N26 reauth_required

        assert seen_date_from == ["2026-03-13"]

        # Prüfen: REF-1 wurde nicht dupliziert, REF-2 wurde ergänzt -> exakt 2 Buchungen!
        con = open_warehouse(str(db_path))
        tx_count = con.execute("SELECT COUNT(*) FROM normalized.transactions WHERE provider = 'C24'").fetchone()[0]
        assert tx_count == 2
        con.close()

    print("OK")


if __name__ == "__main__":
    main()
