"""Lokaler, CSRF-geschützter Web-Server (127.0.0.1) für die grafische Einrichtung und Steuerung."""

from datetime import date, datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import secrets
import sys
import threading
from types import SimpleNamespace
from typing import Optional
from urllib.parse import parse_qs, urlsplit

from dotenv import dotenv_values
import httpx

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))

import bankimport as bi  # noqa: E402
from connectors.gmail import ingest_email_records, match_receipt_context  # noqa: E402
from connectors.imap_mail import fetch_imap_messages  # noqa: E402
from connectors.trade_republic import ingest_trade_republic_csv  # noqa: E402
from warehouse.config import ConfigError, configured_banks, load_user_config, resolve_bank_config  # noqa: E402
from warehouse.export import ExportError, run_export  # noqa: E402
from warehouse.ingest import WarehouseError, ingest_imports_dir, open_warehouse  # noqa: E402
from warehouse.matching import run_matching  # noqa: E402
from warehouse.setup_wizard import (  # noqa: E402
    SetupError,
    collect_status,
    generate_automation_snippets,
    save_email_config,
    save_env_config,
    save_gsheets_config,
    save_user_config,
)
from warehouse.sync import DEFAULT_OVERLAP_DAYS, DEFAULT_START_DATE, plan_sync  # noqa: E402
from warehouse.ui_html import UI_HTML  # noqa: E402


class PayloadTooLargeError(Exception):
    pass


class LocalFinanceUIState:
    def __init__(self, repo_root: Path, base_dir: Path, db_path: Path, token: str):
        self.repo_root = repo_root
        self.base_dir = base_dir
        self.db_path = db_path
        self.token = token
        self.pending_auth = {}  # bank -> {"state": str, "cfg": dict}
        self._bankimport_lock = threading.Lock()

    def _open_api_client(self, http: httpx.Client) -> bi.Client:
        env_path = self.repo_root / ".env"
        if not env_path.is_file():
            raise SetupError("Please configure Enable Banking (.env) in Step 2 first.")
        api = bi.Client(http, dotenv_values(env_path))
        config = api.request("application").json()
        if not (
            config.get("environment") == "PRODUCTION"
            and config.get("active")
            and "AIS" in config.get("services", [])
            and bi.CALLBACK in config.get("redirect_urls", [])
        ):
            raise SetupError("Check Enable Banking app activation, AIS service, and registered callback URL.")
        return api

    def discover_banks(self, country: str, query: str) -> dict:
        cc = (country or "DE").strip().upper()
        q = (query or "").strip().lower()
        with httpx.Client(timeout=30, trust_env=False, follow_redirects=False) as http:
            api = self._open_api_client(http)
            providers = api.request(
                "aspsps", params={"country": cc, "service": "AIS", "psu_type": "personal"}
            ).json()["aspsps"]
        matches = []
        for p in sorted(providers, key=lambda item: (item.get("name") or "").lower()):
            name = p.get("name") or ""
            if q and q not in name.lower():
                continue
            secs = p.get("maximum_consent_validity")
            matches.append(
                {
                    "name": name,
                    "country": p.get("country") or cc,
                    "max_days": (secs // 86400) if isinstance(secs, int) and secs > 0 else "?",
                }
            )
            if len(matches) >= 50:
                break
        return {"matches": matches}

    def start_bank_auth(self, bank: str) -> dict:
        cfg = resolve_bank_config(self.base_dir, bank)
        with httpx.Client(timeout=60, trust_env=False, follow_redirects=False) as http:
            api = self._open_api_client(http)
            providers = api.request(
                "aspsps",
                params={"country": cfg["country"], "service": "AIS", "psu_type": cfg["psu_type"]},
            ).json()["aspsps"]
            seconds = bi.consent_seconds(providers, bank, country=cfg["country"])
            state = secrets.token_hex(24)
            until = datetime.now(timezone.utc) + timedelta(seconds=seconds)
            data = {
                "access": {
                    "valid_until": until.isoformat(),
                    "balances": True,
                    "transactions": True,
                    "transactions_extended_history": True,
                },
                "aspsp": {"name": bank, "country": cfg["country"]},
                "state": state,
                "redirect_url": bi.CALLBACK,
                "psu_type": cfg["psu_type"],
                "language": cfg["language"],
            }
            if cfg.get("auth_method"):
                data["auth_method"] = cfg["auth_method"]
            auth_url = api.request("auth", data).json()["url"]
        auth_host = bi.validate_auth_url(auth_url, bank, extra_hosts=cfg.get("auth_hosts"))
        self.pending_auth[bank] = {"state": state, "cfg": cfg}
        duration_label = f"{seconds // 86400} days" if seconds % 86400 == 0 else f"{seconds} seconds"
        return {"auth_url": auth_url, "auth_host": auth_host, "duration_label": duration_label}

    def complete_bank_auth(self, bank: str, callback_url: str, date_from_raw: str) -> dict:
        pending = self.pending_auth.get(bank)
        if not pending:
            raise SetupError("No pending authorization for this bank. Click 'Connect' first.")
        code = bi.callback_code(callback_url, pending["state"])
        cfg = pending["cfg"]
        start = date.fromisoformat(date_from_raw) if date_from_raw else DEFAULT_START_DATE
        if start > date.today():
            raise SetupError("Start date cannot be in the future.")

        with self._bankimport_lock:
            old_base = bi.BASE
            bi.BASE = self.base_dir
            try:
                bi.private_dir(self.base_dir)
                with httpx.Client(timeout=60, trust_env=False, follow_redirects=False) as http:
                    api = self._open_api_client(http)
                    result = api.request("sessions", {"code": code}).json()
                    expiry = bi.confirmed_expiry(result)
                    session = {
                        "app": api.app,
                        "until": expiry,
                        "session_id": result["session_id"],
                        "numbers": [bi.account_number(a) for a in result["accounts"]],
                        "uids": [a.get("uid") for a in result["accounts"]],
                        "accounts": [bi.account_meta(a) for a in result["accounts"]],
                    }
                    if not any(session["uids"]):
                        raise SetupError("No accessible accounts returned by bank authorization.")
                    bi.save(self.base_dir / (cfg["slug"] + "-import-session.json"), json.dumps(session).encode())
                    self.pending_auth.pop(bank, None)
                    failed = bi.run(api, bank, SimpleNamespace(ab=start, neu=False), bank_cfg=cfg)
            finally:
                bi.BASE = old_base

        local_stats = self.run_local_ingest()
        return {
            "bank": bank,
            "confirmed_until": bi.format_expiry(expiry),
            "partial_failure": bool(failed),
            **local_stats,
        }

    def run_local_ingest(self) -> dict:
        con = open_warehouse(str(self.db_path))
        try:
            ing = ingest_imports_dir(con, self.base_dir / "imports") if (self.base_dir / "imports").is_dir() else {}
            mat = run_matching(con)
            ctx = (
                match_receipt_context(con)
                if con.execute("SELECT COUNT(*) FROM normalized.receipt_context").fetchone()[0] > 0
                else {}
            )
        finally:
            con.close()
        return {"ingest": ing, "matching": mat, "context_matching": ctx}

    def run_email_sync_now(self) -> dict:
        cfg = load_user_config(self.base_dir)["email"]
        cred_path = Path(cfg["credentials"])
        if not cred_path.is_file():
            raise SetupError("Please save your email address and App Password first.")
        records = fetch_imap_messages(
            host=cfg["host"],
            port=cfg["port"],
            folder=cfg["folder"],
            credentials_path=cred_path,
            newer_than_days=(cfg["days"] if cfg["days"] > 0 else None),
            max_results=cfg["max_results"],
            timeout=cfg["timeout"],
            ipv4_only=cfg["ipv4"],
        )
        con = open_warehouse(str(self.db_path))
        try:
            ing = ingest_email_records(
                con,
                records,
                provider=cfg["provider"],
                source_ref=f"imap_ui:{cfg['host']}:{cfg['days']}d",
                receipts_dir=(Path(cfg["receipts_dir"]) if cfg["save_attachments"] else None),
            )
            ctx = match_receipt_context(con)
        finally:
            con.close()
        return {"import": ing, "context_matching": ctx}

    def run_live_sync(self) -> dict:
        con = open_warehouse(str(self.db_path))
        try:
            banks = configured_banks(self.base_dir, con)
            app_id = None
            if (self.repo_root / ".env").is_file():
                raw = (dotenv_values(self.repo_root / ".env").get("ENABLE_BANKING_APP_ID") or "").strip()
                app_id = raw or None
            plans = plan_sync(con, self.base_dir, banks, app_id=app_id, overlap_days=DEFAULT_OVERLAP_DAYS)
        finally:
            con.close()

        reauth_needed = [p["bank"] for p in plans if not p["ready_noninteractive"]]
        runnable = [p for p in plans if p["ready_noninteractive"]]
        fetch = {}

        if runnable:
            with self._bankimport_lock:
                old_base = bi.BASE
                bi.BASE = self.base_dir
                try:
                    bi.private_dir(self.base_dir)
                    with httpx.Client(timeout=60, trust_env=False, follow_redirects=False) as http:
                        api = self._open_api_client(http)
                        for p in runnable:
                            cfg = resolve_bank_config(self.base_dir, p["bank"])
                            failed = bi.run(
                                api,
                                p["bank"],
                                SimpleNamespace(ab=date.fromisoformat(p["date_from"]), neu=False),
                                bank_cfg=cfg,
                            )
                            fetch[p["bank"]] = "partial_failure" if failed else "ok"
                finally:
                    bi.BASE = old_base

        local_stats = self.run_local_ingest()
        return {"fetch": fetch, "reauth_needed": reauth_needed, **local_stats}


def make_handler(state: LocalFinanceUIState):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            # Keine sensiblen Pfade/Tokens ins Terminal-Log schreiben
            return

        def _valid_host(self) -> bool:
            host = (self.headers.get("Host") or "").lower()
            port = self.server.server_port
            return host in (f"127.0.0.1:{port}", f"localhost:{port}")

        def _valid_origin(self) -> bool:
            origin = (self.headers.get("Origin") or "").strip().lower()
            port = self.server.server_port
            if origin and origin not in (f"http://127.0.0.1:{port}", f"http://localhost:{port}"):
                return False
            fetch_site = (self.headers.get("Sec-Fetch-Site") or "").strip().lower()
            if fetch_site and fetch_site not in ("same-origin", "none"):
                return False
            return True

        def _valid_token(self, query_token: str = "") -> bool:
            header_token = self.headers.get("X-PF-Token") or ""
            return secrets.compare_digest(header_token, state.token) or secrets.compare_digest(
                query_token, state.token
            )

        def _send_bytes(self, status: int, content_type: str, body: bytes) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header(
                "Content-Security-Policy",
                "default-src 'self'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
                "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'",
            )
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.end_headers()
            self.wfile.write(body)

        def _send_json(self, status: int, payload: dict) -> None:
            self._send_bytes(
                status,
                "application/json; charset=utf-8",
                json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            )

        def _read_json(self) -> dict:
            raw_len = self.headers.get("Content-Length") or "0"
            try:
                length = int(raw_len)
            except ValueError as exc:
                raise SetupError("Invalid Content-Length header.") from exc
            if length < 0:
                raise SetupError("Invalid Content-Length header.")
            if length > 1_000_000:
                raise PayloadTooLargeError("Request payload too large.")
            if length == 0:
                return {}
            raw = self.rfile.read(length)
            try:
                data = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise SetupError("Invalid JSON request body.") from exc
            if not isinstance(data, dict):
                raise SetupError("Expected a JSON object.")
            return data

        def do_GET(self):
            if not self._valid_host():
                return self._send_json(403, {"error": "Invalid Host header."})
            parsed = urlsplit(self.path)
            qs = parse_qs(parsed.query)
            qtok = (qs.get("token") or [""])[0]

            if parsed.path == "/":
                if not self._valid_token(qtok):
                    return self._send_json(403, {"error": "Invalid or missing session token."})
                html = UI_HTML.replace("__PF_SESSION_TOKEN__", state.token).encode("utf-8")
                return self._send_bytes(200, "text/html; charset=utf-8", html)

            if not self._valid_token():
                return self._send_json(403, {"error": "Invalid session token."})

            try:
                if parsed.path == "/api/status":
                    return self._send_json(200, collect_status(state.repo_root, state.base_dir, state.db_path))
                if parsed.path == "/api/automation":
                    sid = (qs.get("spreadsheet_id") or [""])[0]
                    full = (qs.get("full") or ["0"])[0] == "1"
                    return self._send_json(
                        200,
                        generate_automation_snippets(
                            state.repo_root, state.base_dir, spreadsheet_id=sid or None, full_export=full
                        ),
                    )
                return self._send_json(404, {"error": "Endpoint not found."})
            except (SetupError, ConfigError, WarehouseError, ExportError, bi.Stop) as exc:
                return self._send_json(400, {"error": str(exc)})

        def do_POST(self):
            if not self._valid_host() or not self._valid_origin() or not self._valid_token():
                return self._send_json(403, {"error": "Access denied."})
            parsed = urlsplit(self.path)
            try:
                body = self._read_json()
                if parsed.path == "/api/config/env":
                    res = save_env_config(state.repo_root, body.get("app_id", ""), body.get("key_path", ""))
                    return self._send_json(200, res)
                if parsed.path == "/api/config/banks":
                    res = save_user_config(
                        state.base_dir,
                        body.get("banks") or [],
                        country=body.get("country") or "DE",
                    )
                    return self._send_json(200, res)
                if parsed.path == "/api/config/email":
                    res = save_email_config(
                        state.base_dir,
                        enabled=bool(body.get("enabled", True)),
                        provider=body.get("provider") or "Gmail",
                        host=body.get("host") or "",
                        port=body.get("port", 993),
                        folder=body.get("folder") or "auto",
                        days=body.get("days", 90),
                        save_attachments=bool(body.get("save_attachments", True)),
                        ipv4=bool(body.get("ipv4", False)),
                        email_user=body.get("email_user") or "",
                        app_password=body.get("app_password") or "",
                    )
                    return self._send_json(200, res)
                if parsed.path == "/api/email/sync-now":
                    return self._send_json(200, state.run_email_sync_now())
                if parsed.path == "/api/config/gsheets":
                    if body.get("enabled") and not body.get("yes_cloud_export"):
                        raise ExportError("Please check the explicit cloud export consent box first.")
                    res = save_gsheets_config(
                        state.repo_root,
                        state.base_dir,
                        enabled=bool(body.get("enabled", False)),
                        spreadsheet_id=body.get("spreadsheet_id") or "",
                        credentials_path=body.get("credentials_path") or "",
                        full=bool(body.get("full", True)),
                        ipv4=bool(body.get("ipv4", False)),
                        timeout=body.get("timeout", 30),
                    )
                    return self._send_json(200, res)
                if parsed.path == "/api/banks/discover":
                    return self._send_json(
                        200, state.discover_banks(body.get("country") or "DE", body.get("query") or "")
                    )
                if parsed.path == "/api/bank/auth-start":
                    return self._send_json(200, state.start_bank_auth(body.get("bank") or ""))
                if parsed.path == "/api/bank/auth-complete":
                    return self._send_json(
                        200,
                        state.complete_bank_auth(
                            body.get("bank") or "",
                            body.get("callback_url") or "",
                            body.get("date_from") or "",
                        ),
                    )
                if parsed.path == "/api/sync/local":
                    return self._send_json(200, state.run_local_ingest())
                if parsed.path == "/api/sync/live":
                    return self._send_json(200, state.run_live_sync())
                if parsed.path == "/api/trade-republic/import":
                    csv_raw = (body.get("csv_path") or "").strip()
                    if not csv_raw:
                        raise SetupError("Please enter a local path to your Trade Republic CSV file.")
                    csv_path = Path(csv_raw).expanduser()
                    if csv_path.is_symlink():
                        raise SetupError("CSV file must not be a symlink.")
                    if not csv_path.is_file():
                        raise SetupError("CSV file not found.")
                    con = open_warehouse(str(state.db_path))
                    try:
                        stats = ingest_trade_republic_csv(con, csv_path)
                    finally:
                        con.close()
                    return self._send_json(200, stats)
                if parsed.path == "/api/export":
                    sid = (body.get("spreadsheet_id") or "").strip() or None
                    out_raw = (body.get("out_dir") or "").strip()
                    out_dir = Path(out_raw).expanduser() if out_raw else None
                    creds_raw = (body.get("credentials_path") or "").strip()
                    creds = Path(creds_raw).expanduser() if creds_raw else None
                    if sid and not body.get("yes_cloud_export"):
                        raise ExportError("Please check the explicit cloud export consent box.")
                    res = run_export(
                        db_path=str(state.db_path),
                        out_dir=out_dir,
                        spreadsheet_id=sid,
                        credentials_path=creds if sid else None,
                        include_transactions=bool(body.get("full")),
                        ipv4_only=bool(body.get("ipv4", False)),
                    )
                    return self._send_json(200, res)
                return self._send_json(404, {"error": "Endpoint not found."})
            except PayloadTooLargeError as exc:
                return self._send_json(413, {"error": str(exc)})
            except (SetupError, ConfigError, WarehouseError, ExportError, bi.Stop, ValueError, OSError) as exc:
                return self._send_json(400, {"error": str(exc)})

    return Handler


def create_server(
    repo_root: Path,
    base_dir: Path,
    db_path: Optional[Path] = None,
    port: int = 8765,
    token: Optional[str] = None,
):
    """Erstellt den lokalen 127.0.0.1-Server inkl. zufälligem CSRF-Token."""
    os.umask(0o077)
    tok = token or secrets.token_urlsafe(32)
    target_db = db_path or (base_dir / "warehouse.duckdb")
    state = LocalFinanceUIState(repo_root, base_dir, target_db, tok)
    server = ThreadingHTTPServer(("127.0.0.1", port), make_handler(state))
    return server, state
