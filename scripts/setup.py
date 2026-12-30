"""Interactive terminal setup wizard for MoneyVault (Linux, macOS, WSL2)."""

import argparse
from datetime import date
import json
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from connectors.trade_republic import ingest_trade_republic_csv  # noqa: E402
from warehouse.config import default_base_dir  # noqa: E402
from warehouse.ingest import WarehouseError, ingest_imports_dir, open_warehouse  # noqa: E402
from warehouse.matching import run_matching  # noqa: E402
from warehouse.setup_wizard import (  # noqa: E402
    SetupError,
    collect_status,
    generate_automation_snippets,
    save_env_config,
    save_user_config,
)


def _mark(ok: bool) -> str:
    return "[OK]" if ok else "[  ]"


def _ask(prompt: str, default: str = "") -> str:
    suffix = f" [{default}]" if default else ""
    answer = input(f"{prompt}{suffix}: ").strip()
    return answer if answer else default


def _ask_yes_no(prompt: str, default_yes: bool = False) -> bool:
    hint = "[Y/n]" if default_yes else "[y/N]"
    raw = input(f"{prompt} {hint} ").strip().lower()
    if not raw:
        return default_yes
    return raw in ("y", "yes", "j", "ja")


def print_status(status: dict) -> None:
    env = status["env"]
    wh = status["warehouse"]
    print("\n=== MoneyVault · Status ===")
    print(f"  {_mark(env['configured'])} Enable Banking (.env + PEM key outside Git, mode 600)")
    print(f"  {_mark(bool(status['banks']))} Configured banks: {', '.join(status['banks']) or 'none yet'}")
    for plan in status["sync_plans"]:
        days = f"{plan['days_remaining']} days" if plan["days_remaining"] is not None else "-"
        print(
            f"      - {plan['bank']}: session={plan['session_status']} ({days}), "
            f"next sync from {plan['date_from']}"
        )
    bank_tx = sum(p["booked_tx_count"] for p in wh["bank_providers"])
    depot_ev = sum(p["event_count"] for p in wh["depot_providers"])
    print(f"  {_mark(wh['exists'])} DuckDB warehouse: {bank_tx} bank transactions, {depot_ev} depot events")
    print(
        f"  {_mark(status['gsheets']['gspread_installed'] and status['gsheets']['credentials_exists'])} "
        "Optional Google Sheets export"
    )
    print()


def run_wizard(repo_root: Path, base_dir: Path, db_path: Path) -> int:
    os.umask(0o077)
    status = collect_status(repo_root, base_dir, db_path=db_path)
    print_status(status)

    # Step 1: Enable Banking (.env)
    if not status["env"]["configured"] or _ask_yes_no("Step 1: Reconfigure Enable Banking (.env)?", False):
        print("\nNote: Create a personal AIS app at Enable Banking with callback https://localhost:8443/callback")
        print("and store your PEM private key outside this repo (e.g. ~/.config/moneyvault/enable-banking.pem).")
        if _ask_yes_no("Save Enable Banking App ID and PEM key path now?", not status["env"]["configured"]):
            app_id = _ask("ENABLE_BANKING_APP_ID (UUID)")
            default_key = status["env"]["key_path_display"] or str(base_dir / "enable-banking.pem")
            key_path = _ask("ENABLE_BANKING_KEY_PATH", default_key)
            try:
                save_env_config(repo_root, app_id, key_path)
                print("  -> .env saved (mode 600).")
            except SetupError as exc:
                print("  Error:", exc)

    # Step 2: Country & Banks (config.json)
    cfg = status["config"]
    if not cfg["banks"] or _ask_yes_no("Step 2: Edit bank list (~/.config/moneyvault/config.json)?", False):
        country = _ask("Default country code (ISO-2)", cfg.get("country", "DE")).upper()
        print("Tip: Find exact bank names anytime with:")
        print(f"  .venv/bin/python scripts/discover_banks.py --country {country} --search <keyword>")
        existing_names = ", ".join(b["name"] for b in cfg["banks"]) if cfg["banks"] else "C24, N26, PayPal"
        raw_banks = _ask("Banks (comma-separated, exact Enable Banking names)", existing_names)
        bank_entries = []
        existing_by_name = {b["name"]: b for b in cfg["banks"]}
        for part in raw_banks.split(","):
            name = part.strip()
            if not name:
                continue
            prev = existing_by_name.get(name, {})
            entry = {"name": name, "country": prev.get("country", country)}
            if prev.get("auth_method"):
                entry["auth_method"] = prev["auth_method"]
            if prev.get("auth_hosts"):
                entry["auth_hosts"] = prev["auth_hosts"]
            bank_entries.append(entry)
        try:
            save_user_config(base_dir, bank_entries, country=country)
            print("  -> config.json saved.")
        except SetupError as exc:
            print("  Error:", exc)

    status = collect_status(repo_root, base_dir, db_path=db_path)

    # Step 3: Optional live first fetch per bank (explicit approval required!)
    missing_or_expired = [p["bank"] for p in status["sync_plans"] if not p["ready_noninteractive"]]
    if status["env"]["configured"] and missing_or_expired:
        print("\nStep 3: Banks without an active session:", ", ".join(missing_or_expired))
        py_bin = str(repo_root / ".venv/bin/python") if (repo_root / ".venv/bin/python").is_file() else sys.executable
        for bank in missing_or_expired:
            if _ask_yes_no(f"Start live authorization & fetch for '{bank}' now?", False):
                start = _ask("Start date (--from)", date(2025, 12, 25).isoformat())
                subprocess.run(
                    [py_bin, str(repo_root / "scripts/bankimport.py"), bank, "--from", start],
                    cwd=str(repo_root),
                    check=False,
                )

    # Step 4: Optional Trade Republic CSV import + DuckDB build
    if _ask_yes_no("\nStep 4: Import a local Trade Republic CSV export now?", False):
        tr_path_raw = _ask("Path to Trade Republic CSV")
        if tr_path_raw:
            tr_path = Path(tr_path_raw).expanduser()
            try:
                con = open_warehouse(str(db_path))
                try:
                    tr_stats = ingest_trade_republic_csv(con, tr_path)
                finally:
                    con.close()
                print("  -> Trade Republic imported:", json.dumps(tr_stats, ensure_ascii=False))
            except (OSError, WarehouseError) as exc:
                print("  Error:", exc)

    if (base_dir / "imports").is_dir() and _ask_yes_no("Ingest local bank runs into DuckDB and run transfer/PayPal matching?", True):
        con = open_warehouse(str(db_path))
        try:
            ing = ingest_imports_dir(con, base_dir / "imports")
            mat = run_matching(con)
        finally:
            con.close()
        print("  -> Ingest:", json.dumps(ing, ensure_ascii=False))
        print("  -> Matching:", json.dumps(mat, ensure_ascii=False))

    # Step 5: Summary (MCP JSON + OS Automation)
    final_status = collect_status(repo_root, base_dir, db_path=db_path)
    print_status(final_status)
    print("=== Connect Any LLM (Read-only MCP Config) ===")
    print(json.dumps(final_status["mcp_snippet"], ensure_ascii=False, indent=2))

    auto = generate_automation_snippets(repo_root, base_dir)
    print(f"\n=== Background Sync ({auto['detected_os']}) ===")
    print("Ready-to-copy templates for Linux (systemd), macOS (launchd), and WSL are in docs/AUTOMATION.md or scripts/ui.py.")
    print("\nTip: For the browser click-through UI, run:")
    print("  .venv/bin/python scripts/ui.py")
    return 0


def main() -> int:
    default_base = default_base_dir()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-dir", type=Path, default=default_base, help="Local config directory")
    parser.add_argument("--db", type=Path, help="Path to local DuckDB file")
    parser.add_argument("--status", action="store_true", help="Show local status only (non-interactive)")
    args = parser.parse_args()

    db_path = args.db or (args.base_dir / "warehouse.duckdb")
    if args.status:
        print_status(collect_status(ROOT, args.base_dir, db_path=db_path))
        return 0
    return run_wizard(ROOT, args.base_dir, db_path)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (KeyboardInterrupt, EOFError):
        print("\nCancelled.")
        sys.exit(1)
