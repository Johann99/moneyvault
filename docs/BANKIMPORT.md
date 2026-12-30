# Bank Import Guide (Enable Banking AIS)

Works on **Linux, macOS, and Windows (WSL2)**. Always run the synthetic offline test first to verify your Python environment:

```sh
.venv/bin/python tests/import_offline.py
```

## Finding Your Bank

Use the discovery CLI to look up exact provider names in the Enable Banking directory (live API call):

```sh
.venv/bin/python scripts/discover_banks.py --country DE --search ing dkb c24 paypal
```

Save your banks locally in `~/.config/personal-finance/config.json` (see `config.json.example`), or configure them via `scripts/ui.py` / `scripts/setup.py`.

## Authorizing & Fetching a Bank

Live fetches require your explicit confirmation. Even with a saved session, `bankimport.py` contacts the Enable Banking API:

```sh
.venv/bin/python scripts/bankimport.py "ING-DiBa" --from 2025-12-25
```

Useful options:
- `--country AT` — ISO-2 country code (default from `config.json` or `DE`)
- `--auth-method PUSH_OTP` — optional Enable Banking auth method (automatically applied for C24)
- `--allow-auth-host banking.example.com` — allow an official direct OAuth domain of your bank (or save it under `auth_hosts` in `config.json`)
- `--renew` — force a fresh bank authorization instead of reusing an active session
- `--from YYYY-MM-DD` — start date for transaction history (default `2026-01-01`; banks may cap available history)

## How Authorization & Sessions Work

1. Before a new authorization, the client queries `GET /aspsps` for your country, `AIS`, and `psu_type`, and requests the provider's `maximum_consent_validity` (often 90–180 days).
2. After you confirm in the terminal, the client validates the returned login URL against a strict HTTPS allowlist (`auth.enablebanking.com/ais/...`, `tilisy.enablebanking.com`, or configured official bank OAuth hosts) and opens your browser.
3. After approving read-only access in your bank, your browser redirects to `https://localhost:8443/callback?...`. **A connection error in the browser is expected** because no local web server runs on port 8443.
4. Copy the full `https://localhost:8443/callback?...` URL from your browser's address bar, paste it into the hidden prompt, press Enter, and overwrite your clipboard afterwards. Never bypass TLS warnings.
5. The client persists the **confirmed** `access.valid_until` returned by `POST /sessions` and prints it in UTC. Sessions can still expire early on the bank side.

## Local Storage Layout

All fetched data is stored locally in plaintext under `~/.config/personal-finance/` (mode `700`):
- `imports/<BANK>/<TIMESTAMP>/index.json` — run metadata and stable account metadata (`identification_hash`, currency, account type, product)
- `imports/<BANK>/<TIMESTAMP>/konto-N/` — raw paginated JSON responses (`page-XXXX.json`), `balances.json`, and anonymized `report.json`
- `<BANK>-import-session.json` — saved session per provider (reused automatically while valid)

Never share raw files, session files, or callback URLs in chats, issues, or commits.

## Optional: Local C24 CSV Completeness Check

Verify a local C24 CSV export against your latest local C24 API fetch without contacting the network:

```sh
.venv/bin/python scripts/bankimport.py C24 --csv "/path/to/c24_transactions.csv" --from 2026-01-01 --to 2026-12-26
```

Use closed calendar days (`--to`). Only booked EUR rows are compared by booking date and signed amount (matching the last 10 digits of German IBANs). Matching date and amount counts completeness, not unique transaction identity.
