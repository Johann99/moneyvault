"""Synthetischer Offline-Test für Terminal-Assistent (scripts/setup.py) und lokale Web-UI."""

import io
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
from unittest.mock import patch
import uuid

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import setup as setup_cli  # noqa: E402
from warehouse.web_ui import create_server  # noqa: E402


def main() -> None:
    os.umask(0o077)
    with tempfile.TemporaryDirectory() as tmp:
        root_tmp = Path(tmp)
        repo_dir = root_tmp / "repo"
        repo_dir.mkdir(mode=0o700)
        base_dir = root_tmp / "config"
        base_dir.mkdir(mode=0o700)
        db_path = base_dir / "warehouse.duckdb"

        # Synthetischer PEM-Dummy außerhalb des Repos (mit zu offenen Rechten 644 -> muss auf 600 korrigiert werden)
        ext_pem = base_dir / "enable-banking.pem"
        ext_pem.write_text("SYNTHETIC-KEY-PLACEHOLDER\n", encoding="utf-8")
        os.chmod(ext_pem, 0o644)

        # Verbotener PEM-Dummy innerhalb des Repos -> muss abgelehnt werden
        in_repo_pem = repo_dir / "bad.pem"
        in_repo_pem.write_text("BAD\n", encoding="utf-8")

        app_id = str(uuid.uuid4())

        # Synthetische TR-CSV für UI-Import
        tr_csv = base_dir / "tr.csv"
        tr_csv.write_text(
            "datetime,date,account_type,category,type,asset_class,name,symbol,shares,price,amount,fee,tax,currency,original_amount,original_currency,fx_rate,description,transaction_id,counterparty_name,counterparty_iban,payment_reference,mcc_code\n"
            "2026-03-10T10:00:00Z,2026-03-10,DEFAULT,TRADING,BUY,FUND,Welt ETF,IE00TEST01,3.000000,100.000000,-301.00,-1.00,,EUR,,,,Kauf,tr-1,,,,\n",
            encoding="utf-8",
        )

        # --- 1. Lokale Web-UI testen ---
        server, state = create_server(repo_dir, base_dir, db_path=db_path, port=0)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base_url = f"http://127.0.0.1:{server.server_port}"
        headers = {"X-PF-Token": state.token}

        try:
            with httpx.Client(base_url=base_url, trust_env=False, timeout=10) as client:
                # CSRF-/Token-Schutz prüfen
                assert client.get("/").status_code == 403
                assert client.get("/?token=wrong").status_code == 403
                assert client.get("/api/status").status_code == 403
                assert client.post("/api/config/banks", json={"banks": []}).status_code == 403

                # Hauptseite mit gültigem Token + Security-Header prüfen
                page = client.get(f"/?token={state.token}")
                assert page.status_code == 200
                assert page.headers["x-frame-options"] == "DENY"
                assert page.headers["x-content-type-options"] == "nosniff"
                assert "frame-ancestors 'none'" in page.headers["content-security-policy"]
                assert "history.replaceState" in page.text
                assert state.token in page.text
                # Keine versehentlich zerschossene Regex durch nicht-raw Python-Strings
                assert "/\\/g" not in page.text
                assert "function showStep(" in page.text

                # Ungültiges JSON liefert sauber 400; übergroßer Body liefert 413
                bad_json = client.post("/api/config/banks", headers=headers, content=b"{invalid")
                assert bad_json.status_code == 400
                too_big = client.post("/api/config/banks", headers=headers, content=b"x" * 1_000_005)
                assert too_big.status_code == 413

                # PEM innerhalb des Repos ablehnen
                bad_env = client.post(
                    "/api/config/env",
                    headers=headers,
                    json={"app_id": app_id, "key_path": str(in_repo_pem)},
                )
                assert bad_env.status_code == 400

                # Gültiges .env speichern + PEM-Rechte 600 prüfen
                ok_env = client.post(
                    "/api/config/env",
                    headers=headers,
                    json={"app_id": app_id, "key_path": str(ext_pem)},
                )
                assert ok_env.status_code == 200
                assert ok_env.json()["configured"] is True
                assert (ext_pem.stat().st_mode & 0o077) == 0

                # Status darf App-ID niemals im Klartext zurückgeben
                st_resp = client.get("/api/status", headers=headers)
                assert st_resp.status_code == 200
                assert app_id not in st_resp.text

                # Bankenliste speichern
                banks_resp = client.post(
                    "/api/config/banks",
                    headers=headers,
                    json={
                        "country": "DE",
                        "banks": [{"name": "ING-DiBa", "country": "DE"}, {"name": "PayPal", "country": "DE"}],
                    },
                )
                assert banks_resp.status_code == 200
                assert [b["name"] for b in banks_resp.json()["banks"]] == ["ING-DiBa", "PayPal"]

                # E-Mail-IMAP-Setup über Web-UI (imap.env mode 600, Passwort nie im Status)
                email_resp = client.post(
                    "/api/config/email",
                    headers=headers,
                    json={
                        "enabled": True,
                        "provider": "Gmail",
                        "host": "imap.gmail.com",
                        "port": 993,
                        "days": 90,
                        "save_attachments": True,
                        "ipv4": True,
                        "email_user": "user@example.com",
                        "app_password": "abcd efgh ijkl mnop",
                    },
                )
                assert email_resp.status_code == 200
                assert email_resp.json()["credentials_exists"] is True
                imap_env_path = base_dir / "imap.env"
                assert imap_env_path.is_file()
                assert (imap_env_path.stat().st_mode & 0o077) == 0

                # Google Sheets Auto-Export-Config über Web-UI (braucht Consent + Datei außerhalb Repo)
                sa_file = base_dir / "google-service-account.json"
                sa_file.write_text("{}\n", encoding="utf-8")
                os.chmod(sa_file, 0o644)
                bad_gs = client.post(
                    "/api/config/gsheets",
                    headers=headers,
                    json={
                        "enabled": True,
                        "spreadsheet_id": "sheet-auto-1",
                        "credentials_path": str(sa_file),
                        "yes_cloud_export": False,
                    },
                )
                assert bad_gs.status_code == 400
                ok_gs = client.post(
                    "/api/config/gsheets",
                    headers=headers,
                    json={
                        "enabled": True,
                        "spreadsheet_id": "sheet-auto-1",
                        "credentials_path": str(sa_file),
                        "full": True,
                        "ipv4": True,
                        "yes_cloud_export": True,
                    },
                )
                assert ok_gs.status_code == 200
                assert ok_gs.json()["enabled"] is True
                assert (sa_file.stat().st_mode & 0o077) == 0

                # Regressionstest: Erneutes Speichern der Bankenliste DARF email & export NICHT löschen!
                banks_resp2 = client.post(
                    "/api/config/banks",
                    headers=headers,
                    json={
                        "country": "DE",
                        "banks": [{"name": "ING-DiBa", "country": "DE"}, {"name": "C24", "country": "DE"}],
                    },
                )
                assert banks_resp2.status_code == 200
                assert banks_resp2.json()["email"]["enabled"] is True
                assert banks_resp2.json()["export"]["google_sheets"]["spreadsheet_id"] == "sheet-auto-1"

                # Status darf niemals App-Passwort oder E-Mail-Adresse aus imap.env im Klartext enthalten
                st_after = client.get("/api/status", headers=headers)
                assert st_after.status_code == 200
                assert "abcd efgh" not in st_after.text
                assert "user@example.com" not in st_after.text
                assert st_after.json()["email"]["enabled"] is True
                assert st_after.json()["gsheets"]["auto_enabled"] is True

                # Trade-Republic-CSV über Web-UI importieren
                tr_resp = client.post(
                    "/api/trade-republic/import",
                    headers=headers,
                    json={"csv_path": str(tr_csv)},
                )
                assert tr_resp.status_code == 200
                assert tr_resp.json()["inserted"] == 1

                # Lokale Ingestion + Matching über Web-UI
                loc_resp = client.post("/api/sync/local", headers=headers, json={})
                assert loc_resp.status_code == 200

                # Cloud-Export ohne ausdrückliche Checkbox muss scheitern
                no_consent = client.post(
                    "/api/export",
                    headers=headers,
                    json={"spreadsheet_id": "sheet-1", "yes_cloud_export": False},
                )
                assert no_consent.status_code == 400

                # Lokaler CSV-Export über Web-UI
                exp_dir = base_dir / "ui-exports"
                exp_resp = client.post(
                    "/api/export",
                    headers=headers,
                    json={"out_dir": str(exp_dir), "full": False},
                )
                assert exp_resp.status_code == 200
                assert (exp_dir / "data_depot_positions.csv").is_file()

                # Automatisierungs-Vorlagen (Linux, macOS, WSL)
                auto_resp = client.get("/api/automation?spreadsheet_id=abc123&full=0", headers=headers)
                assert auto_resp.status_code == 200
                auto = auto_resp.json()
                assert "systemd" in auto["linux_systemd"]
                assert "launchctl" in auto["macos_launchd"]
                assert "abc123" in auto["windows_wsl"]
        finally:
            server.shutdown()
            server.server_close()

        # --- 2. Interaktiver Terminal-Assistent (scripts/setup.py) ---
        cli_repo = root_tmp / "repo-cli"
        cli_repo.mkdir(mode=0o700)
        cli_base = root_tmp / "config-cli"
        cli_base.mkdir(mode=0o700)
        cli_pem = cli_base / "key.pem"
        cli_pem.write_text("SYNTHETIC-KEY\n", encoding="utf-8")
        os.chmod(cli_pem, 0o600)

        answers = iter(
            [
                "j",  # Enable Banking speichern?
                app_id,  # App-ID
                str(cli_pem),  # Key path
                "DE",  # Country
                "ING-DiBa, PayPal",  # Banks
                "n",  # Live-Abruf ING-DiBa überspringen
                "n",  # Live-Abruf PayPal überspringen
                "n",  # Trade Republic überspringen
            ]
        )
        buf = io.StringIO()
        old_stdout = sys.stdout
        try:
            sys.stdout = buf
            with patch("builtins.input", side_effect=lambda _p="": next(answers)):
                rc = setup_cli.run_wizard(cli_repo, cli_base, cli_base / "warehouse.duckdb")
                assert rc == 0
        finally:
            sys.stdout = old_stdout

        out = buf.getvalue()
        assert "mcpServers" in out
        assert (cli_repo / ".env").is_file()
        saved_cfg = json.loads((cli_base / "config.json").read_bytes())
        assert [b["name"] for b in saved_cfg["banks"]] == ["ING-DiBa", "PayPal"]

    print("OK")


if __name__ == "__main__":
    main()
