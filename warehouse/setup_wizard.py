"""Gemeinsame Setup-, Status- und Automatisierungs-Logik für Terminal-Wizard und lokale Web-UI."""

from datetime import date
import json
import os
from pathlib import Path
import platform
import re
import secrets
import shlex
from typing import Any, Dict, List, Optional
from uuid import UUID
from xml.sax.saxutils import escape as xml_escape

from dotenv import dotenv_values

from warehouse.config import (
    ConfigError,
    DEFAULT_COUNTRY,
    DEFAULT_LANGUAGE,
    DEFAULT_PSU_TYPE,
    VALID_HOST_RE,
    bank_slug,
    configured_banks,
    load_user_config,
    normalize_country,
    normalize_hosts,
)
from warehouse.query import QueryError, open_readonly, warehouse_overview
from warehouse.sync import inspect_session, plan_sync


class SetupError(Exception):
    pass


def _atomic_write_private(path: Path, content: bytes) -> None:
    os.umask(0o077)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if path.parent.is_symlink() or (os.name == "posix" and (path.parent.stat().st_mode & 0o077)):
        raise SetupError(f"Check private directory permissions (mode 700 required): {path.parent}")
    tmp = path.with_name(f".{path.name}.{secrets.token_hex(8)}.tmp")
    with tmp.open("xb") as handle:
        handle.write(content)
    if os.name == "posix":
        os.chmod(tmp, 0o600)
    tmp.replace(path)


def _is_inside(child: Path, parent: Path) -> bool:
    try:
        child.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False


def check_env_status(repo_root: Path) -> Dict[str, Any]:
    """Prüft .env ohne den App-ID- oder Schlüsselinhalt preiszugeben."""
    env_path = repo_root / ".env"
    if not env_path.is_file():
        return {
            "configured": False,
            "env_exists": False,
            "app_id_valid": False,
            "key_exists": False,
            "key_outside_repo": False,
            "key_mode_ok": False,
            "key_path_display": "",
        }
    vals = dotenv_values(env_path)
    raw_app = (vals.get("ENABLE_BANKING_APP_ID") or "").strip()
    raw_key = (vals.get("ENABLE_BANKING_KEY_PATH") or "").strip()
    app_ok = False
    if raw_app:
        try:
            UUID(raw_app)
            app_ok = True
        except ValueError:
            app_ok = False

    key_exists = False
    key_outside = False
    key_mode_ok = False
    if raw_key:
        kp = Path(raw_key).expanduser()
        key_exists = kp.is_file()
        key_outside = not _is_inside(kp, repo_root)
        if key_exists:
            key_mode_ok = True if os.name != "posix" else not bool(kp.stat().st_mode & 0o077)

    return {
        "configured": app_ok and key_exists and key_outside and key_mode_ok,
        "env_exists": True,
        "app_id_valid": app_ok,
        "key_exists": key_exists,
        "key_outside_repo": key_outside,
        "key_mode_ok": key_mode_ok,
        "key_path_display": raw_key,
    }


def save_env_config(repo_root: Path, app_id: str, key_path: str, fix_key_perms: bool = True) -> Dict[str, Any]:
    """Validiert Enable-Banking-App-ID & PEM-Pfad und schreibt .env mit Modus 600."""
    clean_app = (app_id or "").strip()
    try:
        normalized_app = str(UUID(clean_app))
    except ValueError as exc:
        raise SetupError("Enable Banking App ID must be a valid UUID.") from exc

    clean_key = (key_path or "").strip()
    if not clean_key or "\n" in clean_key or "\r" in clean_key:
        raise SetupError("Invalid PEM key file path.")
    resolved_key = Path(clean_key).expanduser()
    if resolved_key.is_symlink():
        raise SetupError("PEM key path must not be a symlink.")
    if _is_inside(resolved_key, repo_root):
        raise SetupError("The private RSA key must be stored outside this Git repository (e.g. ~/.config/moneyvault/).")
    if not resolved_key.is_file():
        raise SetupError("PEM key file not found at the specified path.")
    if os.name == "posix" and (resolved_key.stat().st_mode & 0o077):
        if fix_key_perms:
            os.chmod(resolved_key, 0o600)
        else:
            raise SetupError("PEM key file requires permissions 600.")

    env_path = repo_root / ".env"
    if env_path.is_symlink():
        raise SetupError("Refusing to overwrite symlink .env file.")
    os.umask(0o077)
    tmp = env_path.with_name(f".env.{secrets.token_hex(8)}.tmp")
    body = f"ENABLE_BANKING_APP_ID={normalized_app}\nENABLE_BANKING_KEY_PATH={clean_key}\n"
    with tmp.open("xb") as handle:
        handle.write(body.encode("utf-8"))
    if os.name == "posix":
        os.chmod(tmp, 0o600)
    tmp.replace(env_path)
    return check_env_status(repo_root)


IMAP_PROVIDER_PRESETS: Dict[str, Dict[str, Any]] = {
    "Gmail": {"host": "imap.gmail.com", "port": 993, "folder": "auto"},
    "iCloud": {"host": "imap.mail.me.com", "port": 993, "folder": "INBOX"},
    "GMX": {"host": "imap.gmx.net", "port": 993, "folder": "INBOX"},
    "Web.de": {"host": "imap.web.de", "port": 993, "folder": "INBOX"},
    "Posteo": {"host": "posteo.de", "port": 993, "folder": "INBOX"},
    "Mailbox.org": {"host": "imap.mailbox.org", "port": 993, "folder": "INBOX"},
    "Fastmail": {"host": "imap.fastmail.com", "port": 993, "folder": "INBOX"},
}


def _read_raw_config(base_dir: Path) -> Dict[str, Any]:
    cfg_path = base_dir / "config.json"
    if not cfg_path.is_file():
        return {}
    try:
        raw = json.loads(cfg_path.read_bytes())
        return raw if isinstance(raw, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def save_user_config(
    base_dir: Path,
    banks: List[Dict[str, Any]],
    country: str = DEFAULT_COUNTRY,
    psu_type: str = DEFAULT_PSU_TYPE,
    language: str = DEFAULT_LANGUAGE,
) -> Dict[str, Any]:
    """Validates and saves banks in ~/.config/moneyvault/config.json (mode 600), preserving email/export settings."""
    try:
        norm_country = normalize_country(country, DEFAULT_COUNTRY)
        clean_banks: List[Dict[str, Any]] = []
        seen = set()
        for item in banks:
            name = (item.get("name") or "").strip() if isinstance(item, dict) else str(item).strip()
            if not name or name in seen:
                continue
            bank_slug(name)
            seen.add(name)
            entry: Dict[str, Any] = {
                "name": name,
                "country": normalize_country(item.get("country") if isinstance(item, dict) else None, norm_country),
            }
            if isinstance(item, dict):
                method = (item.get("auth_method") or "").strip()
                if method:
                    entry["auth_method"] = method
                hosts = normalize_hosts(item.get("auth_hosts"))
                if hosts:
                    entry["auth_hosts"] = hosts
            clean_banks.append(entry)
    except ConfigError as exc:
        raise SetupError(str(exc)) from None

    payload = _read_raw_config(base_dir)
    payload["country"] = norm_country
    payload["psu_type"] = (psu_type or DEFAULT_PSU_TYPE).strip().lower()
    payload["language"] = (language or DEFAULT_LANGUAGE).strip().lower()
    payload["banks"] = clean_banks
    _atomic_write_private(base_dir / "config.json", (json.dumps(payload, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
    return load_user_config(base_dir)


def save_email_config(
    base_dir: Path,
    *,
    enabled: bool,
    provider: str = "Gmail",
    host: str = "imap.gmail.com",
    port: int = 993,
    folder: str = "auto",
    days: int = 90,
    save_attachments: bool = True,
    ipv4: bool = False,
    email_user: str = "",
    app_password: str = "",
) -> Dict[str, Any]:
    """Saves read-only IMAP credentials to imap.env (mode 600) and updates config.json without exposing secrets."""
    clean_provider = (provider or "Gmail").strip() or "Gmail"
    preset = IMAP_PROVIDER_PRESETS.get(clean_provider)
    clean_host = (host or (preset["host"] if preset else "imap.gmail.com")).strip().lower()
    if not VALID_HOST_RE.fullmatch(clean_host) or "." not in clean_host:
        raise SetupError("Please enter a valid IMAP server hostname (e.g. imap.gmail.com).")
    try:
        clean_port = int(port)
        clean_days = int(days)
    except (TypeError, ValueError) as exc:
        raise SetupError("Port and lookback days must be valid numbers.") from exc
    if clean_port < 1 or clean_port > 65535:
        raise SetupError("IMAP port must be between 1 and 65535.")
    if clean_days < 0 or clean_days > 3650:
        raise SetupError("Lookback days must be between 0 and 3650.")
    clean_folder = (folder or (preset["folder"] if preset else "auto")).strip() or "auto"

    clean_user = (email_user or "").strip()
    clean_pw = (app_password or "").strip()
    if "\n" in clean_user or "\r" in clean_user or "\n" in clean_pw or "\r" in clean_pw:
        raise SetupError("Email address and App Password must not contain line breaks.")

    imap_env = base_dir / "imap.env"
    if clean_user or clean_pw:
        if not clean_user or not clean_pw:
            raise SetupError("Please enter both your email address and App Password.")
        if imap_env.is_symlink():
            raise SetupError("Refusing to overwrite symlink imap.env.")
        _atomic_write_private(
            imap_env,
            f"IMAP_USER={clean_user}\nIMAP_PASSWORD={clean_pw}\n".encode("utf-8"),
        )
    elif enabled and not imap_env.is_file():
        raise SetupError("Please enter your email address and App Password before enabling email sync.")

    payload = _read_raw_config(base_dir)
    existing_email = payload.get("email") if isinstance(payload.get("email"), dict) else {}
    existing_email.update(
        {
            "enabled": bool(enabled),
            "provider": clean_provider,
            "host": clean_host,
            "port": clean_port,
            "folder": clean_folder,
            "credentials": "imap.env",
            "days": clean_days,
            "max_results": int(existing_email.get("max_results", 200)),
            "save_attachments": bool(save_attachments),
            "ipv4": bool(ipv4),
        }
    )
    payload["email"] = existing_email
    _atomic_write_private(
        base_dir / "config.json",
        (json.dumps(payload, ensure_ascii=False, indent=2) + "\n").encode("utf-8"),
    )
    cfg = load_user_config(base_dir)["email"]
    return {
        "enabled": cfg["enabled"],
        "provider": cfg["provider"],
        "host": cfg["host"],
        "port": cfg["port"],
        "folder": cfg["folder"],
        "days": cfg["days"],
        "save_attachments": cfg["save_attachments"],
        "ipv4": cfg["ipv4"],
        "credentials_exists": imap_env.is_file(),
    }


def save_gsheets_config(
    repo_root: Path,
    base_dir: Path,
    *,
    enabled: bool,
    spreadsheet_id: str = "",
    credentials_path: str = "",
    full: bool = True,
    ipv4: bool = False,
    timeout: int = 30,
) -> Dict[str, Any]:
    """Saves declarative Google Sheets auto-export settings into config.json (mode 600)."""
    clean_sid = (spreadsheet_id or "").strip()
    if enabled:
        if not clean_sid or not VALID_SPREADSHEET_ID_RE.fullmatch(clean_sid):
            raise SetupError("Please enter a valid Google Spreadsheet ID (the part after /d/ in the URL).")
    elif clean_sid and not VALID_SPREADSHEET_ID_RE.fullmatch(clean_sid):
        raise SetupError("Invalid Google Spreadsheet ID format.")

    cred_raw = (credentials_path or "").strip() or str(base_dir / "google-service-account.json")
    cred_path = Path(cred_raw).expanduser()
    if cred_path.is_symlink():
        raise SetupError("Google Service Account JSON must not be a symlink.")
    if _is_inside(cred_path, repo_root):
        raise SetupError("Store the Google Service Account JSON outside this Git repository (e.g. ~/.config/moneyvault/).")
    if enabled and not cred_path.is_file():
        raise SetupError("Google Service Account JSON not found at the specified path.")
    if cred_path.is_file() and os.name == "posix" and (cred_path.stat().st_mode & 0o077):
        os.chmod(cred_path, 0o600)

    try:
        clean_timeout = int(timeout)
    except (TypeError, ValueError) as exc:
        raise SetupError("Timeout must be an integer (seconds).") from exc
    if clean_timeout < 1 or clean_timeout > 300:
        raise SetupError("Timeout must be between 1 and 300 seconds.")

    # Store cleanly relative to base_dir when inside base_dir
    try:
        rel_cred = str(cred_path.resolve().relative_to(base_dir.resolve()))
    except ValueError:
        rel_cred = str(cred_path)

    payload = _read_raw_config(base_dir)
    export_block = payload.get("export") if isinstance(payload.get("export"), dict) else {}
    export_block["google_sheets"] = {
        "enabled": bool(enabled),
        "spreadsheet_id": clean_sid,
        "credentials": rel_cred,
        "full": bool(full),
        "timeout": clean_timeout,
        "ipv4": bool(ipv4),
    }
    payload["export"] = export_block
    _atomic_write_private(
        base_dir / "config.json",
        (json.dumps(payload, ensure_ascii=False, indent=2) + "\n").encode("utf-8"),
    )
    return load_user_config(base_dir)["export"]["google_sheets"]


def mcp_config_snippet(repo_root: Path, db_path: Path) -> Dict[str, Any]:
    venv_py = repo_root / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    return {
        "mcpServers": {
            "moneyvault": {
                "command": str(venv_py),
                "args": ["-m", "warehouse.mcp_server", "--db", str(db_path)],
                "cwd": str(repo_root),
            }
        }
    }


VALID_SPREADSHEET_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,128}$")


def generate_automation_snippets(
    repo_root: Path,
    base_dir: Path,
    spreadsheet_id: Optional[str] = None,
    full_export: bool = False,
) -> Dict[str, str]:
    """Erzeugt vorbefüllte Automatisierungs-Vorlagen für Linux, macOS und WSL."""
    repo = str(repo_root.resolve())
    cfg_dir = str(base_dir.resolve())
    cmd = ".venv/bin/python scripts/sync.py"
    if spreadsheet_id and spreadsheet_id.strip():
        clean_sid = spreadsheet_id.strip()
        if not VALID_SPREADSHEET_ID_RE.fullmatch(clean_sid):
            raise SetupError("Invalid Google Spreadsheet ID format.")
        flag = " --full" if full_export else ""
        cmd += (
            f" && .venv/bin/python scripts/export.py --spreadsheet-id {shlex.quote(clean_sid)}"
            f" --yes-cloud-export{flag}"
        )

    linux_systemd = (
        "# 1) ~/.config/systemd/user/moneyvault-sync.service\n"
        "[Unit]\n"
        "Description=MoneyVault Incremental Sync\n\n"
        "[Service]\n"
        "Type=oneshot\n"
        f"WorkingDirectory={repo}\n"
        f"ExecStart=/bin/sh -c {shlex.quote(cmd)}\n\n"
        "# 2) ~/.config/systemd/user/moneyvault-sync.timer\n"
        "[Unit]\n"
        "Description=Daily MoneyVault Sync\n\n"
        "[Timer]\n"
        "OnCalendar=daily\n"
        "RandomizedDelaySec=30m\n"
        "Persistent=true\n\n"
        "[Install]\n"
        "WantedBy=timers.target\n\n"
        "# 3) Enable:\n"
        "systemctl --user daemon-reload && systemctl --user enable --now moneyvault-sync.timer"
    )

    macos_launchd = (
        f"# File: ~/Library/LaunchAgents/com.moneyvault.sync.plist\n"
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n'
        '<plist version="1.0"><dict>\n'
        "  <key>Label</key><string>com.moneyvault.sync</string>\n"
        f"  <key>WorkingDirectory</key><string>{xml_escape(repo)}</string>\n"
        f"  <key>ProgramArguments</key><array><string>/bin/sh</string><string>-c</string><string>{xml_escape(cmd)}</string></array>\n"
        "  <key>StartCalendarInterval</key><dict><key>Hour</key><integer>8</integer><key>Minute</key><integer>15</integer></dict>\n"
        f"  <key>StandardOutPath</key><string>{xml_escape(cfg_dir)}/sync.log</string>\n"
        f"  <key>StandardErrorPath</key><string>{xml_escape(cfg_dir)}/sync.err.log</string>\n"
        "</dict></plist>\n\n"
        "# Load:\n"
        "launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.moneyvault.sync.plist"
    )

    wsl_inner = f"cd {shlex.quote(repo)} && {cmd}"
    wsl_cmd = f"wsl.exe -e bash -lc {shlex.quote(wsl_inner)}"

    return {
        "detected_os": platform.system().lower(),
        "linux_systemd": linux_systemd,
        "macos_launchd": macos_launchd,
        "windows_wsl": wsl_cmd,
    }


def collect_status(repo_root: Path, base_dir: Path, db_path: Optional[Path] = None) -> Dict[str, Any]:
    """Sammelt den gesamten lokalen Setup- und Betriebsstatus ohne sensible Inhalte."""
    target_db = db_path or (base_dir / "warehouse.duckdb")
    env_stat = check_env_status(repo_root)
    cfg = load_user_config(base_dir)
    app_id = None
    if env_stat["app_id_valid"]:
        app_id = str(UUID((dotenv_values(repo_root / ".env").get("ENABLE_BANKING_APP_ID") or "").strip()))

    warehouse_info: Dict[str, Any] = {
        "exists": target_db.is_file(),
        "bank_providers": [],
        "depot_providers": [],
        "transaction_links": [],
        "receipt_context": [],
    }
    sync_plans: List[Dict[str, Any]] = []
    con = None
    try:
        if target_db.is_file():
            con = open_readonly(str(target_db))
            ov = warehouse_overview(con)
            warehouse_info["bank_providers"] = ov["bank_providers"]
            warehouse_info["depot_providers"] = ov["depot_providers"]
            warehouse_info["transaction_links"] = ov["transaction_links"]
            warehouse_info["receipt_context"] = ov.get("receipt_context") or []
        banks = configured_banks(base_dir, con)
        if con is not None:
            sync_plans = plan_sync(con, base_dir, banks, app_id=app_id)
        else:
            for b in banks:
                sess = inspect_session(base_dir, b, app_id=app_id)
                sync_plans.append(
                    {
                        "bank": b,
                        "date_from": date(2025, 12, 25).isoformat(),
                        "start_reason": "initial_or_incomplete",
                        "session_status": sess["status"],
                        "valid_until_utc": sess["valid_until_utc"],
                        "days_remaining": sess["days_remaining"],
                        "ready_noninteractive": sess["can_sync_noninteractive"],
                    }
                )
    except QueryError:
        banks = configured_banks(base_dir)
    finally:
        if con is not None:
            con.close()

    try:
        import gspread  # noqa: F401  # type: ignore

        gspread_installed = True
    except ImportError:
        gspread_installed = False

    g_cred = base_dir / "google-service-account.json"
    email_cfg = cfg.get("email") or {}
    gs_cfg = (cfg.get("export") or {}).get("google_sheets") or {}
    receipt_total = sum(int(r.get("total_count") or 0) for r in warehouse_info["receipt_context"])
    receipt_linked = sum(int(r.get("linked_count") or 0) for r in warehouse_info["receipt_context"])
    return {
        "os": platform.system().lower(),
        "env": env_stat,
        "config": cfg,
        "banks": banks,
        "sync_plans": sync_plans,
        "warehouse": warehouse_info,
        "mcp_snippet": mcp_config_snippet(repo_root, target_db),
        "email": {
            "enabled": bool(email_cfg.get("enabled", False)),
            "provider": email_cfg.get("provider") or "Gmail",
            "host": email_cfg.get("host") or "imap.gmail.com",
            "port": int(email_cfg.get("port") or 993),
            "folder": email_cfg.get("folder") or "auto",
            "days": int(email_cfg.get("days") if email_cfg.get("days") is not None else 90),
            "save_attachments": bool(email_cfg.get("save_attachments", True)),
            "ipv4": bool(email_cfg.get("ipv4", False)),
            "credentials_exists": Path(email_cfg.get("credentials") or (base_dir / "imap.env")).is_file(),
            "receipt_count": receipt_total,
            "linked_count": receipt_linked,
            "presets": IMAP_PROVIDER_PRESETS,
        },
        "gsheets": {
            "gspread_installed": gspread_installed,
            "credentials_exists": g_cred.is_file(),
            "default_credentials_path": str(g_cred),
            "auto_enabled": bool(gs_cfg.get("enabled", False)),
            "spreadsheet_id": gs_cfg.get("spreadsheet_id") or "",
            "full": bool(gs_cfg.get("full", True)),
            "ipv4": bool(gs_cfg.get("ipv4", False)),
            "timeout": int(gs_cfg.get("timeout") or 30),
        },
    }
