# Security & Privacy

- **Read-only by design**: Bank connections use Account Information Services (AIS) only. The software never initiates payments or transfers.
- **Secrets stay outside Git**: Keep `.env`, RSA private keys (`.pem`), bank sessions, raw API responses, CSV exports, and `warehouse.duckdb` outside the repository (recommended: `~/.config/personal-finance/` with directory mode `700` and key/database file mode `600`).
- **No real financial data in Git or tests**: Never commit real exports, IBANs, callback URLs, tokens, or personal configs. All repository tests use synthetic fixtures only.
- **Cloud sync caution**: If your home or downloads folder is synced to cloud storage (iCloud, Dropbox, OneDrive), keep sensitive keys and exports in an unsynced local directory.
- **Isolated LLM access**: `warehouse/query.py`, `scripts/query.py`, `warehouse/mcp_server.py`, and `warehouse/export.py` open DuckDB strictly with `read_only=True` and `enable_external_access=False`. They cannot write to the database or access keys/sessions.
- **Explicit opt-in for external services**: Live bank fetches require explicit user action, and optional Google Sheets exports require `--yes-cloud-export` (defaulting to aggregated summaries without individual transaction descriptions).
- **Safe bug reports**: When reporting API issues, share only the HTTP status code, endpoint name without identifiers, and a synthetic example.
