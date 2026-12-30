# Background Sync & Optional Google Sheets Export (Linux, macOS, WSL)

Keep your local DuckDB warehouse fresh automatically — and optionally mirror clean summary tabs to a private Google Sheet for mobile access from your phone.

> **Safety note:** `scripts/sync.py` never opens a browser by default. If a bank consent expires (usually after 90–180 days), it exits cleanly with **code `2`** (`reauth_required`). Google Sheets upload is strictly opt-in (`--yes-cloud-export`).

---

## 1. Optional: Google Sheets Export Setup

1. Install the optional dependency (kept out of core `requirements.txt`):
   ```sh
   .venv/bin/python -m pip install -r requirements-gsheets.txt
   ```
2. In Google Cloud Console, enable the **Google Sheets API**, create a **Service Account**, download its JSON key outside Git, and lock down permissions:
   ```sh
   mv ~/Downloads/service-account.json ~/.config/personal-finance/google-service-account.json
   chmod 600 ~/.config/personal-finance/google-service-account.json
   ```
3. Create a private Google Sheet, share it as **Editor** with the service account email, and copy `<SPREADSHEET_ID>` from the URL.

### Manual export commands

```sh
# Privacy-first default: aggregated summary tabs only (no individual transaction text)
.venv/bin/python scripts/export.py --spreadsheet-id "<SPREADSHEET_ID>" --yes-cloud-export

# Full export: also includes cleaned data_transactions tab
.venv/bin/python scripts/export.py --spreadsheet-id "<SPREADSHEET_ID>" --yes-cloud-export --full

# Local CSV bundle only (no cloud upload)
.venv/bin/python scripts/export.py --out-dir ~/.config/personal-finance/exports
```

Only `data_*` tabs (`data_overview`, `data_balances`, `data_cashflow`, `data_depot_positions`, `data_depot_tax`, and optionally `data_transactions`) are ever touched. Your own tabs (charts, budgets, notes) remain intact.

---

## 2. Scheduled Local Sync by OS

Tip: Open the local Web UI (`scripts/ui.py` → Step 6c) to copy these templates with your exact paths already filled in.

### Linux (`systemd --user` timer — recommended)

`Persistent=true` catches up automatically if your laptop was powered off.

1. `~/.config/systemd/user/personal-finance-sync.service`:
   ```ini
   [Unit]
   Description=Personal Finance Incremental Sync

   [Service]
   Type=oneshot
   WorkingDirectory=/PATH/TO/REPO
   ExecStart=/bin/sh -c '.venv/bin/python scripts/sync.py'
   ```
   *(To chain Google Sheets export on success, append `&& .venv/bin/python scripts/export.py --spreadsheet-id "<ID>" --yes-cloud-export`.)*

2. `~/.config/systemd/user/personal-finance-sync.timer`:
   ```ini
   [Unit]
   Description=Daily Personal Finance Sync

   [Timer]
   OnCalendar=daily
   RandomizedDelaySec=30m
   Persistent=true

   [Install]
   WantedBy=timers.target
   ```

3. Enable & verify:
   ```sh
   systemctl --user daemon-reload
   systemctl --user enable --now personal-finance-sync.timer
   systemctl --user list-timers personal-finance-sync.timer
   ```

*(Classic `cron` alternative: `15 8 * * * cd /PATH/TO/REPO && .venv/bin/python scripts/sync.py >/dev/null`.)*

---

### macOS (`launchd` LaunchAgent)

1. `~/Library/LaunchAgents/com.personal-finance.sync.plist`:
   ```xml
   <?xml version="1.0" encoding="UTF-8"?>
   <!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
   <plist version="1.0">
   <dict>
     <key>Label</key>
     <string>com.personal-finance.sync</string>
     <key>WorkingDirectory</key>
     <string>/PATH/TO/REPO</string>
     <key>ProgramArguments</key>
     <array>
       <string>/bin/sh</string>
       <string>-c</string>
       <string>.venv/bin/python scripts/sync.py</string>
     </array>
     <key>StartCalendarInterval</key>
     <dict>
       <key>Hour</key>
       <integer>8</integer>
       <key>Minute</key>
       <integer>15</integer>
     </dict>
     <key>StandardOutPath</key>
     <string>/PATH/TO/HOME/.config/personal-finance/sync.log</string>
     <key>StandardErrorPath</key>
     <string>/PATH/TO/HOME/.config/personal-finance/sync.err.log</string>
   </dict>
   </plist>
   ```

2. Load & verify:
   ```sh
   launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.personal-finance.sync.plist
   launchctl list | grep personal-finance
   ```

---

### Windows (via WSL2)

Run inside WSL2 (Ubuntu/Debian) using either Linux `systemd --user` or Windows Task Scheduler pointing to:

```sh
wsl.exe -e bash -lc "cd /PATH/TO/REPO && .venv/bin/python scripts/sync.py"
```

---

## 3. Exit Codes & Consent Renewal

| Exit Code | Meaning | Action |
|---|---|---|
| `0` | All configured banks synced; warehouse and matching updated | None |
| `2` | One or more banks require fresh consent (`reauth_required`) | Run `.venv/bin/python scripts/bankimport.py "<BANK>" --renew` (or click Connect in `scripts/ui.py`) |
| `1` | Network, config, or partial fetch error | Check logs; incomplete accounts keep their previous watermark |
