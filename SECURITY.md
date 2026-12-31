# Security & Privacy

- **Read-only by design**: Bank connections use Account Information Services (AIS) only. The software never initiates payments or transfers.
- **Secrets stay outside Git**: Keep `.env`, RSA private keys (`.pem`), bank sessions, raw API responses, CSV exports, and `warehouse.duckdb` outside the repository (recommended: `~/.config/moneyvault/` with directory mode `700` and key/database file mode `600`).
- **No real financial data in Git or tests**: Never commit real exports, IBANs, callback URLs, tokens, or personal configs. All repository tests use synthetic fixtures only.
- **Automated PII & Secret Pre-Commit Guard**: Activate the built-in zero-dependency Git pre-commit hook on every clone:
  ```sh
  git config core.hooksPath .githooks
  ```
  (Alternatively, `pre-commit install` works with `.pre-commit-config.yaml`.) The guard ([scripts/pii_guard.py](scripts/pii_guard.py)) blocks sensitive files (`.env`, `.pem`, `.duckdb`, `.csv`, `.pdf`, `.eml`, credentials/tokens) and scans staged blobs for private keys, OAuth/API tokens, real IBANs, Luhn-valid card numbers, non-synthetic email addresses, local user paths, and Google Sheet/Drive/Gmail IDs. You can also place an optional local file `~/.config/moneyvault/pii-denylist.txt` (outside Git, one personal term per line — e.g. real name, street, employer, IBAN suffix) to block any commit containing those terms. GitHub Actions CI runs the same check (`scripts/pii_guard.py --tracked`) on every push and PR.
- **Cloud sync caution**: If your home or downloads folder is synced to cloud storage (iCloud, Dropbox, OneDrive), keep sensitive keys and exports in an unsynced local directory.
- **Isolated LLM access**: `warehouse/query.py`, `scripts/query.py`, `warehouse/mcp_server.py`, and `warehouse/export.py` open DuckDB strictly with `read_only=True` and `enable_external_access=False`. They cannot write to the database or access keys/sessions.
- **Explicit opt-in for external services**: Live bank fetches require explicit user action, and optional Google Sheets exports require `--yes-cloud-export` (defaulting to aggregated summaries without individual transaction descriptions).
- **Safe bug reports**: When reporting API issues, share only the HTTP status code, endpoint name without identifiers, and a synthetic example.
