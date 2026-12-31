"""Synthetischer Offline-Security-Regressionstest für alle Audit-Härtungen."""

import json
import os
from pathlib import Path
import sys
import tempfile
import threading
from unittest.mock import patch

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from connectors.gdrive_receipts import GoogleDriveReceiptArchiver  # noqa: E402
from connectors.gmail import parse_email_record  # noqa: E402
from warehouse.annotations import upsert_merchant_rule  # noqa: E402
from warehouse.ingest import WarehouseError, open_warehouse  # noqa: E402
from warehouse.mcp_server import handle_request  # noqa: E402
from warehouse.notify import dispatch_alerts  # noqa: E402
from warehouse.redact import redact_payload  # noqa: E402
from warehouse.setup_wizard import SetupError, generate_automation_snippets, save_env_config  # noqa: E402
from warehouse.web_ui import create_server  # noqa: E402


def main() -> None:
    os.umask(0o077)
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        repo = base / "repo"
        cfg = base / "cfg"
        repo.mkdir(mode=0o700)
        cfg.mkdir(mode=0o700)

        # 1. Shell-/XML-Injection in spreadsheet_id muss abgelehnt werden
        for evil_sid in [
            "abc'; rm -rf / #",
            'abc" && id',
            "abc$(whoami)",
            "abc\ndef",
            "../etc/passwd",
        ]:
            try:
                generate_automation_snippets(repo, cfg, spreadsheet_id=evil_sid)
            except SetupError:
                pass
            else:
                raise AssertionError(f"Ungültige spreadsheet_id hätte abgelehnt werden müssen: {evil_sid!r}")

        ok_snips = generate_automation_snippets(repo, cfg, spreadsheet_id="Sheet_ID-12345", full_export=True)
        assert "Sheet_ID-12345" in ok_snips["linux_systemd"]
        assert "Sheet_ID-12345" in ok_snips["macos_launchd"]

        # 2. Symlink-PEM & Symlink-.env ablehnen
        real_pem = cfg / "real.pem"
        real_pem.write_text("SYNTHETIC", encoding="utf-8")
        os.chmod(real_pem, 0o600)
        sym_pem = cfg / "sym.pem"
        sym_pem.symlink_to(real_pem)
        try:
            save_env_config(repo, "12345678-1234-1234-1234-123456789abc", str(sym_pem))
        except SetupError:
            pass
        else:
            raise AssertionError("Symlink PEM hätte abgelehnt werden müssen")

        # 3. macOS osascript darf Nachricht niemals in AppleScript-Code interpolieren
        calls = []
        report = {
            "checked_date": "2026-04-01",
            "alert_count": 1,
            "has_critical": True,
            "alerts": [{"kind": "consent_expired", "severity": "critical", "provider": "Bank", "message": 'Evil" & do shell script "id" & "'}],
        }
        with patch("warehouse.notify.platform.system", return_value="Darwin"), patch(
            "warehouse.notify.subprocess.run", side_effect=lambda cmd, **kw: calls.append(cmd)
        ):
            dispatch_alerts(report, channel="desktop")
        assert len(calls) == 1
        cmd = calls[0]
        assert cmd[0] == "osascript"
        assert "on run argv" in cmd
        assert "--" in cmd
        # Der unvertraute Text steht erst nach "--" als reines Daten-Argument
        sep_idx = cmd.index("--")
        assert all("do shell script" not in arg for arg in cmd[:sep_idx])
        assert "do shell script" in cmd[sep_idx + 1]

        # 4. Web-UI Origin & Sec-Fetch-Site Schutz + Symlink CSV ablehnen
        db_path = cfg / "warehouse.duckdb"
        open_warehouse(str(db_path)).close()
        server, state = create_server(repo, cfg, db_path=db_path, port=0)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with httpx.Client(base_url=f"http://127.0.0.1:{server.server_port}", trust_env=False, timeout=10) as client:
                evil_origin = client.post(
                    "/api/sync/local",
                    headers={"X-PF-Token": state.token, "Origin": "https://evil.example"},
                    json={},
                )
                assert evil_origin.status_code == 403

                cross_site = client.post(
                    "/api/sync/local",
                    headers={"X-PF-Token": state.token, "Sec-Fetch-Site": "cross-site"},
                    json={},
                )
                assert cross_site.status_code == 403

                real_csv = cfg / "tr.csv"
                real_csv.write_text("date,category,type,amount,shares\n", encoding="utf-8")
                sym_csv = cfg / "sym.csv"
                sym_csv.symlink_to(real_csv)
                sym_resp = client.post(
                    "/api/trade-republic/import",
                    headers={"X-PF-Token": state.token},
                    json={"csv_path": str(sym_csv)},
                )
                assert sym_resp.status_code == 400
        finally:
            server.shutdown()
            server.server_close()

        # 5. ReDoS-Guard & Regex-Längenlimit in annotations.upsert_merchant_rule
        rules_path = cfg / "rules.json"
        for bad_rx in ["(a+)+$", "a" * 300]:
            try:
                upsert_merchant_rule(
                    str(db_path),
                    rules_path,
                    name="bad_rule",
                    match={"regex": bad_rx},
                    set_values={"category": "Test"},
                )
            except WarehouseError:
                pass
            else:
                raise AssertionError(f"Unsicherer Regex hätte abgelehnt werden müssen: {bad_rx!r}")

        # 6. MCP Prompt-Parameter-Clamping & Pfad-Redaktion bei --allow-annotations + --redact
        p_res = handle_request(
            str(db_path),
            {"jsonrpc": "2.0", "id": 1, "method": "prompts/get", "params": {"name": "resolve-merchants", "arguments": {"limit": "10; DROP TABLE x"}}},
        )
        assert "LIMIT 30" in p_res["result"]["messages"][0]["content"]["text"]

        rule_res = handle_request(
            str(db_path),
            {
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {
                    "name": "upsert_merchant_rule",
                    "arguments": {
                        "name": "safe_rule",
                        "match": {"counterparty_contains": ["bakery"]},
                        "set": {"category": "Food"},
                    },
                },
            },
            redact_mode="standard",
            allow_annotations=True,
            rules_path=rules_path,
            annotations_path=cfg / "annotations.json",
        )
        rule_payload = json.loads(rule_res["result"]["content"][0]["text"])
        assert rule_payload["rules_file"] == "rules.json"
        assert str(cfg) not in json.dumps(rule_payload)

        # 7. Strict-Redaktion maskiert auch raw JSON/body-Spalten
        strict_raw = redact_payload(
            {"rows": [{"payload_json": '{"body":"Max Mustermann"}', "sender": "Max Mustermann", "amount": "-10.00"}]},
            mode="strict",
        )
        assert strict_raw["rows"][0]["payload_json"] == "[REDACTED]"
        assert strict_raw["rows"][0]["sender"] == "[REDACTED]"

        # 8. Gmail URL-Sanitizing (kein javascript:/Formula in gmail_link/gdrive_url) & Drive Folder-ID Check
        rec = parse_email_record(
            {
                "message_id": "msg 1/../../evil",
                "from": "Shop <billing@shop.example>",
                "subject": "Rechnung 10,00 EUR",
                "gmail_link": "javascript:alert(1)",
                "attachments": [{"filename": "inv.pdf", "gdrive_url": "=HYPERLINK(\"http://evil\")"}],
            },
            provider="Gmail",
        )
        assert rec["gmail_link"].startswith("https://mail.google.com/mail/u/0/#all/")
        assert " " not in rec["gmail_link"] and "/../" not in rec["gmail_link"]
        assert rec["attachments"][0]["gdrive_url"] is None

        try:
            GoogleDriveReceiptArchiver(root_folder_id="bad' or '1'='1")
        except WarehouseError:
            pass
        else:
            raise AssertionError("Ungültige Drive root_folder_id hätte abgelehnt werden müssen")

    print("OK")


if __name__ == "__main__":
    main()
