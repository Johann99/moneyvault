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


def save_user_config(
    base_dir: Path,
    banks: List[Dict[str, Any]],
    country: str = DEFAULT_COUNTRY,
    psu_type: str = DEFAULT_PSU_TYPE,
    language: str = DEFAULT_LANGUAGE,
) -> Dict[str, Any]:
    """Validates and saves ~/.config/moneyvault/config.json securely with mode 600."""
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

    payload = {
        "country": norm_country,
        "psu_type": (psu_type or DEFAULT_PSU_TYPE).strip().lower(),
        "language": (language or DEFAULT_LANGUAGE).strip().lower(),
        "banks": clean_banks,
    }
    _atomic_write_private(base_dir / "config.json", (json.dumps(payload, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
    return load_user_config(base_dir)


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

    warehouse_info: Dict[str, Any] = {"exists": target_db.is_file(), "bank_providers": [], "depot_providers": [], "transaction_links": []}
    sync_plans: List[Dict[str, Any]] = []
    con = None
    try:
        if target_db.is_file():
            con = open_readonly(str(target_db))
            ov = warehouse_overview(con)
            warehouse_info["bank_providers"] = ov["bank_providers"]
            warehouse_info["depot_providers"] = ov["depot_providers"]
            warehouse_info["transaction_links"] = ov["transaction_links"]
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
    return {
        "os": platform.system().lower(),
        "env": env_stat,
        "config": cfg,
        "banks": banks,
        "sync_plans": sync_plans,
        "warehouse": warehouse_info,
        "mcp_snippet": mcp_config_snippet(repo_root, target_db),
        "gsheets": {
            "gspread_installed": gspread_installed,
            "credentials_exists": g_cred.is_file(),
            "default_credentials_path": str(g_cred),
        },
    }
