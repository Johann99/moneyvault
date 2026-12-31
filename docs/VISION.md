# Product Vision & North Star

**MoneyVault is the local financial context layer for your LLM.**

Consolidation is the USP — not building yet another rigid finance dashboard or budgeting app that demands manual upkeep. Every design decision should follow one guiding principle:

> **Reduce administrative overhead and simplify everyday life.**

---

## Core Architecture Principle: Context Over Dashboards

Most personal finance tools force users to manually categorize transactions, maintain folders, and click through rigid charts. MoneyVault flips that model:

1. **Consolidate once, locally:** Pull checking accounts, pockets, PayPal, brokerage depots, manual assets, and email receipts into one clean, deduplicated, strictly local DuckDB warehouse (`raw` → `normalized` → `analytics`).
2. **Enrich with cross-source context:** Link bank debits non-destructively to emails, invoices, attachments, and recurring contract records — so a cryptic line item on a checking account becomes full, structured context.
3. **Let the LLM do the semantic work:** Give any LLM (via read-only MCP, CLI, or exported sheets) the complete, clean picture so it can reason semantically instead of guessing from raw bank memo strings.
4. **Write back cleanly, non-destructively:** Turn semantic findings into clean flags, tags, and links (e.g. `annotations.json` / `normalized.transaction_annotations` and exported transaction sheets) without ever mutating raw source data.

---

## Flagship End-to-End Use Cases

These real-world personal admin workflows are the yardstick for every new feature:

### 1. Tax Preparation & Automatic Receipt Context
- A debit appears on the checking account.
- MoneyVault links it to the matching Gmail/email message, extracts the invoice/PDF attachment locally (and optionally archives it cleanly into Google Drive under `<Folder>/<YYYY>/`), and attaches clickable Gmail + Drive references directly to the transaction.
- The LLM recognizes semantically from the combined context (*transaction + email + invoice PDF*): **"This is a tax-deductible work expense (*Werbungskosten*)"** (or donation, craftsman service, deductible insurance, capital tax).
- Via the non-destructive annotation write-back (`moneyvault annotate` or opt-in MCP `--allow-annotations`), the transaction is cleanly flagged (`is_tax_relevant = TRUE`, `tags = ["werbungskosten"]`) and surfaced directly in the exported `data_transactions` sheet alongside the linked receipt & Drive link — ready for tax filing with near-zero manual sorting.

### 2. Better Utility & Recurring Contracts (Gas, Electricity, Internet, Mobile, Insurance)
- Consolidated recurring payments + contract emails/invoices give the LLM exact visibility into tariffs, unit prices, price increases, minimum terms, and cancellation windows.
- Instead of digging through portals and inboxes, the user can ask their LLM which gas, electricity, internet, or mobile contracts are overpriced, approaching renewal, or due for switching — backed by exact historical numbers.

### 3. Effortless Personal Admin
- Catch silent subscription creep, spot missing refunds (by matching order/return emails against bank bookings), and track true net worth without double-counting transfers — all from one local source of truth.

---

## Product Guardrails

- **Less overhead, not more:** Prefer automatic matching, sensible defaults, and LLM-assisted suggestions over complex manual configuration UIs.
- **100% local & opt-in:** Raw bank payloads, emails, PDFs, keys, and databases stay on the user's machine (`~/.config/moneyvault/`). Cloud exports (e.g. Google Sheets) and live APIs remain strictly opt-in and read-only.
- **Non-destructive by design:** Never overwrite `raw` source data. All semantic tags, tax flags, merchant aliases, and receipt links live in additive overlay tables (`normalized.transaction_annotations`, `normalized.transaction_links`, `normalized.transaction_context_links`).
