# Optional Read-Only Gmail & Email Receipt Context Connector

Bank statements often show cryptic legal names (e.g. a local grocery franchisee) or generic marketplace charges (e.g. Amazon or PayPal) without item details. MoneyVault's optional email context connector enriches your DuckDB warehouse with structured invoice, order, subscription, contract, and refund context — **100% locally and strictly read-only**.

## Security & Privacy Guarantees

- **Read-only OAuth scope only**: Live Gmail fetches request **strictly** `https://www.googleapis.com/auth/gmail.readonly` — MoneyVault can never send, modify, label, or delete emails.
- **Finance-only query filter**: By default, only emails matching receipt/invoice/order/refund/subscription keywords are fetched (`DEFAULT_GMAIL_QUERY`), so private non-financial conversations are never ingested.
- **Explicit opt-in**: `scripts/sync.py` never calls Gmail on its own; live Gmail ingestion only runs when you explicitly pass `--live` to `scripts/gmail_import.py`.
- **Private credentials (`chmod 600`)**: `gmail-credentials.json` and `gmail-token.json` live outside Git in `~/.config/moneyvault/` and are verified for mode `0600` (symlinks rejected).
- **Redaction & formula safety**: `sender_email` is always masked under `--redact`, email subjects/summaries are stripped under `--redact-strict`, and all exported text cells pass through CWE-1236 formula-injection sanitization.

---

## Option A: Read-Only IMAP + App Password (Recommended — Zero Google Cloud, Works With Any Provider)

The simplest, zero-overhead way to connect **Gmail, iCloud, GMX, Web.de, Posteo, Mailbox.org, Fastmail, or Outlook** — **zero Google Cloud OAuth setup, zero 7-day token expiry, zero extra Python packages** (uses Python's built-in TLS `imaplib.IMAP4_SSL` with `readonly=True` and `BODY.PEEK[]` so messages are never even marked as read):

1. Create a read-only **App Password** for your mailbox:
   - **Gmail**: Visit [myaccount.google.com/apppasswords](https://myaccount.google.com/apppasswords) → name it `MoneyVault` → copy the 16-character password.
   - **iCloud / GMX / Web.de / Posteo / Fastmail**: Use your provider's IMAP host (e.g. `imap.mail.me.com`, `imap.gmx.net`, `imap.web.de`, `posteo.de`) + App Password.
2. Save credentials outside Git with strict permissions:
   ```sh
   mkdir -p ~/.config/moneyvault && chmod 700 ~/.config/moneyvault
   cat > ~/.config/moneyvault/imap.env <<'EOF'
   IMAP_USER=your.email@example.com
   IMAP_PASSWORD=xxxx xxxx xxxx xxxx
   EOF
   chmod 600 ~/.config/moneyvault/imap.env
   ```
3. Run once (or enable `"email": {"enabled": true, ...}` in `~/.config/moneyvault/config.json` so `scripts/sync.py` handles it automatically):
   ```sh
   .venv/bin/python scripts/gmail_import.py --imap --days 90 --save-attachments
   ```

On Gmail (`imap.gmail.com`), MoneyVault automatically detects your localized *All Mail* folder (`[Gmail]/All Mail`, `[Gmail]/Alle Nachrichten`, etc.), runs Gmail's fast server-side `X-GM-RAW` finance filter, and extracts clickable `gmail_link`s + `thread_id`s for 1:N `thread_chain` linking!

---

## Option B: Local Offline Email Import (Zero Extra Dependencies)

Import `.json`, `.jsonl`, `.eml`, or a folder of `.eml` files with zero external packages or network calls:

```sh
.venv/bin/python scripts/gmail_import.py --file /path/to/receipts-dir/
# Or via unified CLI:
.venv/bin/python -m warehouse.cli import email /path/to/receipts.json
```

Expected JSON format (single object, JSON array, `{"messages": [...]}`, or JSONL):

```json
[
  {
    "message_id": "msg-001",
    "date": "2026-03-14",
    "from": "Amazon.de <auto-confirm@amazon.de>",
    "subject": "Ihre Amazon.de Bestellung 304-1234567-8901234",
    "body_text": "Artikel: Ergonomische Maus & USB-C Hub\nGesamtbetrag: 54,90 €"
  }
]
```

---

## Option C: Live Gmail OAuth API Fetch (Optional Alternative)

### 1. Install optional Gmail dependencies

```sh
.venv/bin/python -m pip install -r requirements-gmail.txt
```

### 2. Create a personal Gmail Desktop OAuth client (Google Cloud)

1. Open [Google Cloud Console](https://console.cloud.google.com/), create or select a personal project, and enable the **Gmail API**.
2. Under **APIs & Services → OAuth consent screen**, choose **External** (Testing mode) and add your own Gmail address as a Test User.
3. Under **Credentials → Create Credentials → OAuth client ID**, choose **Desktop app** and download the JSON file.
4. Save it outside Git with strict permissions:
   ```sh
   mkdir -p ~/.config/moneyvault && chmod 700 ~/.config/moneyvault
   mv ~/Downloads/client_secret_*.json ~/.config/moneyvault/gmail-credentials.json
   chmod 600 ~/.config/moneyvault/gmail-credentials.json
   ```

### 3. Fetch, archive PDFs & match finance receipts (read-only)

```sh
# First run opens a local browser consent screen for gmail.readonly only
# and stores the refreshable token at ~/.config/moneyvault/gmail-token.json (chmod 600).
# --save-attachments archives PDF/image invoices locally under ~/.config/moneyvault/receipts/<YYYY>/ (chmod 600)
# and extracts PDF text locally via pypdf to capture invoice amounts/numbers even when the email body is empty.
.venv/bin/python scripts/gmail_import.py --live --days 90 --save-attachments
```

On a headless server (e.g. Linux homelab), authorize once on your laptop to generate `gmail-token.json`, then copy both `gmail-credentials.json` and `gmail-token.json` via `scp` (`chmod 600`) to `~/.config/moneyvault/` on the server.

---

## Option D: Clean Google Drive Receipt Archival (Opt-In)

Want every matched PDF invoice cleanly filed in Google Drive (`<Your Folder>/<YYYY>/<date>_<merchant>_<filename>.pdf`) with a clickable **`context_gdrive_links`** column right inside your DuckDB warehouse and `data_transactions` Google Sheet?

1. Create a folder in Google Drive (e.g. `MoneyVault Receipts`) and copy its **Folder ID** from the URL (`https://drive.google.com/drive/folders/<FOLDER_ID>`).
2. **Authentication note (Google Drive quota):**
   - **Google Workspace Shared Drives**: Share the folder (Editor) with your Service Account (`~/.config/moneyvault/google-service-account.json`, mode `0600`).
   - **Personal `@gmail.com` My Drive**: Google enforces `0 Byte` storage quota on newly created Service Accounts for binary uploads to personal My Drive (even when shared). Use Desktop OAuth credentials (`--gdrive-credentials` + `--gdrive-token`, least-privilege `drive.file` scope) — or skip Drive uploads altogether and rely on local `0600` PDF archival (`~/.config/moneyvault/receipts/<YYYY>/`) + the clickable **`context_gmail_link`** already included in DuckDB and Google Sheets!
3. Run with explicit opt-in (`--yes-cloud-upload`):

```sh
.venv/bin/python scripts/gmail_import.py --live --days 90 --save-attachments \
  --gdrive-folder-id YOUR_DRIVE_FOLDER_ID --yes-cloud-upload --ipv4
```

Uploads are **100% idempotent** (deduplicated by `sha256` both in DuckDB and via Google Drive `appProperties`), so re-running never creates duplicate folders or PDFs.

### Automatic Sync via `config.json`

To run read-only IMAP email ingestion (or Gmail OAuth) and Google Drive archival automatically inside `scripts/sync.py` (with zero custom wrapper scripts on a server), add an `"email"` section to `~/.config/moneyvault/config.json` — see [config.json.example](../config.json.example) and [docs/AUTOMATION.md](AUTOMATION.md). If `imap.env` is not yet present on a headless host, `scripts/sync.py` never hangs; it exits cleanly with code `2` (`credentials_missing`).

---

## How Matching & DuckDB Layers Work

1. **`raw.email_messages`**: Stores raw message metadata and JSON payload with provenance.
2. **`normalized.receipt_context` & `normalized.receipt_attachments`**: Deterministically extracts `event_date`, `sender_name`, `sender_email`, `sender_domain`, `doc_type` (`order`, `invoice`, `refund`, `return`, `subscription`, `contract`, `receipt`, `other`), `merchant_hint`, `amount`, `currency`, `order_id`, `items_summary`, `gmail_link`, and PDF/image attachment metadata (`filename`, `sha256`, `local_path`, `gdrive_file_id`, `gdrive_url`, `extracted_text_snippet`).
3. **`normalized.transaction_context_links`**: Non-destructively links 1:N receipts to booked bank transactions (`created_by = 'auto_context_matcher'`, preserving any manual links):
   - **High confidence (`order_id_and_amount` / `order_id_in_remittance`)**: Order or invoice ID appears in the transaction's `remittance_text` within `-5..+21` days.
   - **High confidence (`amount_date_merchant`)**: Exact amount + currency + direction (`DBIT` for orders/invoices, `CRDT` for refunds/returns) within date window + merchant/domain token overlap.
   - **Medium confidence (`amount_unique_window`)**: Exact amount + currency + direction within a tight date window when there is strictly **one** candidate transaction (helpful when bank statements show a legal franchisee name instead of the brand name).
   - **1:N chain expansion (`order_id_chain` / `thread_chain`)**: Once a transaction links to one email (e.g. an order confirmation), sibling emails sharing the same `order_id` or Gmail `thread_id` (e.g. a follow-up PDF invoice email that omits the amount in its body) are linked automatically too!
4. **`analytics.booked_transactions`, `analytics.transaction_context_details` & `analytics.recurring_payments`**:
   - `booked_transactions` keeps strictly 1 row per bank booking while prioritizing high-value document types (`invoice > contract > order > refund > return > subscription > receipt`) for primary fields and aggregating all N summaries/PDFs/links.
   - `transaction_context_details` provides 1 row per `(tx_key, email)` including PDF text snippets (`pdf_text_snippet`) for deep LLM inspection.
   - `recurring_payments` carries the latest contract/invoice context + links onto recurring utility/subscription payments!
5. **`analytics.unmatched_receipts`**: Lists receipts not yet linked to a bank booking (incl. attachments & Drive/Gmail links) — ideal for catching missing refunds (`doc_type IN ('refund', 'return')`).

```sh
# Inspect unmatched refunds / orders
.venv/bin/python scripts/query.py unmatched-receipts --doc-type refund

# Re-run local matching after new bank syncs (also runs automatically in scripts/sync.py)
.venv/bin/python scripts/gmail_import.py --match-only
```
