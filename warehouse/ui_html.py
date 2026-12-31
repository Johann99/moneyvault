"""HTML/CSS/JS for the zero-dependency local setup and sync Web UI."""

UI_HTML = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>MoneyVault · Local Setup</title>
<style>
  :root {
    --bg: #f6f8fb;
    --card: #ffffff;
    --text: #142033;
    --muted: #5a677d;
    --border: #dfe5ef;
    --primary: #1f6feb;
    --primary-hover: #1558c0;
    --ok-bg: #e7f6ec;
    --ok-fg: #146c38;
    --warn-bg: #fff5df;
    --warn-fg: #8c5a00;
    --err-bg: #fdebec;
    --err-fg: #b42318;
    --code-bg: #0f172a;
    --code-fg: #e2e8f0;
  }
  * { box-sizing: border-box; }
  body {
    margin: 0;
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Ubuntu, sans-serif;
    background: var(--bg);
    color: var(--text);
    line-height: 1.5;
  }
  header {
    background: var(--card);
    border-bottom: 1px solid var(--border);
    padding: 16px 24px;
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 16px;
    flex-wrap: wrap;
  }
  .brand { font-size: 18px; font-weight: 700; display: flex; align-items: center; gap: 10px; }
  .pill {
    font-size: 12px;
    font-weight: 600;
    padding: 3px 10px;
    border-radius: 999px;
    background: var(--ok-bg);
    color: var(--ok-fg);
  }
  .pill.warn { background: var(--warn-bg); color: var(--warn-fg); }
  .pill.err { background: var(--err-bg); color: var(--err-fg); }
  .pill.muted { background: #edf1f7; color: var(--muted); }
  main { max-width: 980px; margin: 24px auto 64px; padding: 0 20px; }
  .stepper {
    display: flex;
    gap: 8px;
    flex-wrap: wrap;
    margin-bottom: 20px;
  }
  .step-btn {
    border: 1px solid var(--border);
    background: var(--card);
    color: var(--text);
    padding: 9px 13px;
    border-radius: 10px;
    cursor: pointer;
    font-size: 13.5px;
    font-weight: 600;
  }
  .step-btn.active {
    background: var(--primary);
    border-color: var(--primary);
    color: #fff;
  }
  .card {
    background: var(--card);
    border: 1px solid var(--border);
    border-radius: 14px;
    padding: 22px;
    margin-bottom: 18px;
    box-shadow: 0 1px 3px rgba(15, 23, 42, 0.04);
  }
  h2 { margin: 0 0 8px; font-size: 20px; }
  h3 { margin: 18px 0 8px; font-size: 15px; }
  p.hint { margin: 0 0 14px; color: var(--muted); font-size: 14px; }
  .trust-strip {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(220px, 1fr));
    gap: 10px;
    margin: 0 0 18px;
  }
  .trust-item {
    background: #f2f9f5;
    border: 1px solid #cdebd7;
    border-radius: 10px;
    padding: 11px 13px;
    font-size: 13px;
    color: #164e2e;
  }
  .trust-item strong { display: block; margin-bottom: 2px; font-size: 13.5px; }
  .safe-note {
    background: #f2f9f5;
    border-left: 3px solid #1a8a49;
    padding: 10px 13px;
    border-radius: 8px;
    font-size: 13px;
    color: #164e2e;
    margin: 0 0 14px;
  }
  .grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); gap: 12px; }
  .stat-box {
    border: 1px solid var(--border);
    border-radius: 12px;
    padding: 14px;
    background: #fbfcfe;
  }
  .stat-title { font-size: 11.5px; text-transform: uppercase; letter-spacing: .04em; color: var(--muted); }
  .stat-val { font-size: 17px; font-weight: 700; margin: 6px 0 4px; }
  label { display: block; font-size: 13px; font-weight: 600; margin: 12px 0 5px; }
  input[type=text], input[type=password], input[type=date], input[type=number], select {
    width: 100%;
    padding: 10px 12px;
    border: 1px solid var(--border);
    border-radius: 9px;
    font-size: 14px;
    background: #fff;
    color: var(--text);
  }
  .row { display: flex; gap: 10px; align-items: flex-end; flex-wrap: wrap; }
  .row > * { flex: 1 1 180px; }
  button.btn, a.btn {
    display: inline-block;
    text-decoration: none;
    border: 1px solid var(--primary);
    background: var(--primary);
    color: #fff;
    padding: 10px 16px;
    border-radius: 9px;
    font-size: 14px;
    font-weight: 600;
    cursor: pointer;
  }
  button.btn:hover, a.btn:hover { background: var(--primary-hover); }
  button.btn:disabled { opacity: 0.6; cursor: wait; }
  button.btn.secondary {
    background: #fff;
    color: var(--text);
    border-color: var(--border);
  }
  button.btn.secondary:hover { background: #f1f5f9; }
  button.btn.small { padding: 6px 11px; font-size: 13px; }
  .actions { display: flex; gap: 10px; flex-wrap: wrap; margin-top: 16px; }
  .banner {
    position: sticky;
    top: 12px;
    z-index: 50;
    padding: 12px 14px;
    border-radius: 10px;
    margin-bottom: 16px;
    font-size: 14px;
    font-weight: 500;
    box-shadow: 0 4px 14px rgba(15, 23, 42, 0.10);
    display: none;
  }
  .banner.show { display: block; }
  .banner.ok { background: var(--ok-bg); color: var(--ok-fg); }
  .banner.err { background: var(--err-bg); color: var(--err-fg); }
  .banner.warn { background: var(--warn-bg); color: var(--warn-fg); }
  table { width: 100%; border-collapse: collapse; margin-top: 10px; font-size: 14px; }
  th, td { text-align: left; padding: 9px 10px; border-bottom: 1px solid var(--border); }
  th { font-size: 12px; color: var(--muted); text-transform: uppercase; }
  pre {
    background: var(--code-bg);
    color: var(--code-fg);
    padding: 14px;
    border-radius: 10px;
    overflow-x: auto;
    font-size: 12.5px;
    line-height: 1.45;
  }
  .panel { display: none; }
  .panel.active { display: block; }
  .checkline { display: flex; align-items: center; gap: 8px; margin-top: 10px; font-size: 14px; font-weight: 500; }
  .checkline input { width: auto; }
  .auth-box {
    margin-top: 14px;
    padding: 14px;
    border-radius: 10px;
    border: 1px solid #b6d4fe;
    background: #eef6ff;
    display: none;
  }
  .auth-box.show { display: block; }
  a.inline-link { color: var(--primary); font-weight: 600; text-decoration: none; }
  a.inline-link:hover { text-decoration: underline; }
</style>
</head>
<body>
<header>
  <div class="brand">
    <span>MoneyVault</span>
    <span class="pill">100% Local · Read-Only</span>
  </div>
  <div style="display:flex; gap:8px; align-items:center;">
    <span id="os-badge" class="pill muted">OS</span>
    <button class="btn secondary small" onclick="refreshStatus()">Refresh</button>
  </div>
</header>

<main>
  <div id="banner" class="banner"></div>

  <nav class="stepper" aria-label="Setup steps">
    <button class="step-btn active" data-step="overview" onclick="showStep('overview')">1. Start</button>
    <button class="step-btn" data-step="env" onclick="showStep('env')">2. Enable Banking</button>
    <button class="step-btn" data-step="banks" onclick="showStep('banks')">3. Banks</button>
    <button class="step-btn" data-step="sync" onclick="showStep('sync')">4. Connect &amp; Sync</button>
    <button class="step-btn" data-step="email" onclick="showStep('email')">5. Email Receipts</button>
    <button class="step-btn" data-step="depot" onclick="showStep('depot')">6. Depot (CSV)</button>
    <button class="step-btn" data-step="llm" onclick="showStep('llm')">7. LLM, Export &amp; Auto</button>
  </nav>

  <!-- 1. Overview -->
  <section id="panel-overview" class="panel active">
    <div class="card">
      <h2>Welcome to MoneyVault</h2>
      <p class="hint">
        Consolidate your EU bank accounts, PayPal, brokerage depot, and email receipts into one clean local layer for any LLM — in about 5 minutes.
      </p>
      <div class="trust-strip">
        <div class="trust-item">
          <strong>100% Private &amp; On Your Machine</strong>
          Runs only on <code>127.0.0.1</code>. Keys, passwords, and your DuckDB database stay locked (<code>chmod 600</code>) outside Git in <code>~/.config/moneyvault/</code>.
        </div>
        <div class="trust-item">
          <strong>Strictly Read-Only</strong>
          Uses regulated EU Open Banking (AIS) and read-only IMAP. MoneyVault can never transfer money, send emails, or edit your mailbox.
        </div>
        <div class="trust-item">
          <strong>Zero Vendor Lock-In</strong>
          No cloud account or subscription required. Plug in Claude, ChatGPT, Gemini, Cursor, Ollama — or opt into your own Google Sheet.
        </div>
      </div>
      <div class="grid" id="status-cards"></div>
      <div class="actions">
        <button class="btn" onclick="showStep('env')">Start guided setup →</button>
        <button class="btn secondary" onclick="showStep('email')">Add email receipts</button>
        <button class="btn secondary" onclick="showStep('llm')">LLM &amp; Export</button>
      </div>
    </div>
  </section>

  <!-- 2. Enable Banking -->
  <section id="panel-env" class="panel">
    <div class="card">
      <h2>Step 2 · Connect Enable Banking (Free Personal AIS)</h2>
      <p class="hint">
        Create a free personal <strong>AIS</strong> app at
        <a class="inline-link" href="https://enablebanking.com/docs/api/linked-accounts/" target="_blank" rel="noopener noreferrer">Enable Banking ↗</a>
        with redirect URL <code>https://localhost:8443/callback</code>, then save the downloaded PEM key outside this folder (e.g. <code>~/.config/moneyvault/enable-banking.pem</code>).
      </p>
      <div class="safe-note">
        <strong>Safe &amp; local:</strong> Your App ID and private key path are stored locally in <code>.env</code> with strict <code>chmod 600</code> permissions and never committed to Git.
      </div>
      <div id="env-status-line" style="margin-bottom:12px;"></div>
      <label for="app-id">Enable Banking App ID (UUID)</label>
      <input id="app-id" type="password" placeholder="e.g. 12345678-1234-1234-1234-123456789abc" autocomplete="off">
      <label for="key-path">Path to your local PEM private key</label>
      <input id="key-path" type="text" placeholder="~/.config/moneyvault/enable-banking.pem">
      <div class="actions">
        <button class="btn" onclick="saveEnv()">Save securely (mode 600)</button>
        <button class="btn secondary" onclick="showStep('banks')">Next: Choose Banks →</button>
      </div>
    </div>
  </section>

  <!-- 3. Banks -->
  <section id="panel-banks" class="panel">
    <div class="card">
      <h2>Step 3 · Choose Your EU Banks &amp; PayPal</h2>
      <p class="hint">
        Works with 2,500+ EU banks and PayPal (e.g. C24, N26, ING-DiBa, DKB, Sparkasse, Revolut, PayPal).
        Saved cleanly to <code>~/.config/moneyvault/config.json</code>.
      </p>
      <div class="row">
        <div>
          <label for="default-country">Country (ISO-2)</label>
          <input id="default-country" type="text" value="DE" maxlength="2">
        </div>
        <div>
          <label for="new-bank-name">Bank Name (exact Enable Banking name)</label>
          <input id="new-bank-name" type="text" placeholder="e.g. C24, ING-DiBa, PayPal">
        </div>
        <div>
          <label for="new-bank-method">Auth Method (optional)</label>
          <input id="new-bank-method" type="text" placeholder="leave empty or PUSH_OTP">
        </div>
      </div>
      <div class="actions">
        <button class="btn secondary" onclick="addBankRow()">+ Add to list</button>
        <button class="btn" onclick="saveBanks()">Save bank list</button>
        <button class="btn secondary" onclick="showStep('sync')">Next: Connect &amp; Sync →</button>
      </div>

      <h3>Configured Banks</h3>
      <table>
        <thead><tr><th>Bank</th><th>Country</th><th>Auth Method</th><th></th></tr></thead>
        <tbody id="banks-tbody"></tbody>
      </table>

      <h3>Not sure of the exact name? Search Enable Banking</h3>
      <div class="row">
        <div>
          <label for="discover-query">Search keyword</label>
          <input id="discover-query" type="text" placeholder="e.g. ing, dkb, sparkasse, paypal">
        </div>
        <div style="flex:0 0 auto;">
          <button class="btn secondary" onclick="discoverBanks()">Search banks</button>
        </div>
      </div>
      <div id="discover-results" style="margin-top:10px;"></div>
    </div>
  </section>

  <!-- 4. Connect & Sync -->
  <section id="panel-sync" class="panel">
    <div class="card">
      <h2>Step 4 · Authorize Read-Only Access &amp; Sync</h2>
      <div class="safe-note">
        <strong>You stay in control:</strong> Bank connections only run when you click. You approve read-only access directly at your bank (up to 180 days per consent) — MoneyVault never sees your bank password.
      </div>
      <p class="hint">
        After approving in your browser, a connection error on <code>https://localhost:8443/callback?...</code> is completely expected — just copy the full URL from your browser address bar and paste it below.
      </p>
      <table>
        <thead><tr><th>Bank</th><th>Session</th><th>Remaining</th><th>Next sync from</th><th>Action</th></tr></thead>
        <tbody id="sync-tbody"></tbody>
      </table>

      <div id="auth-box" class="auth-box">
        <h3 style="margin-top:0;">Complete authorization for <span id="auth-bank-label"></span></h3>
        <p class="hint" id="auth-domain-info" style="margin-bottom:10px;"></p>
        <div class="actions" style="margin-top:0; margin-bottom:12px;">
          <a id="auth-open-link" class="btn" href="#" target="_blank" rel="noopener noreferrer">1. Open bank login in browser ↗</a>
        </div>
        <div class="row">
          <div>
            <label for="auth-callback-url">2. Paste the full <code>https://localhost:8443/callback?...</code> URL</label>
            <input id="auth-callback-url" type="password" placeholder="https://localhost:8443/callback?code=...&state=..." autocomplete="off">
          </div>
          <div style="flex:0 0 180px;">
            <label for="auth-start-date">Fetch from date</label>
            <input id="auth-start-date" type="date" value="2025-12-25">
          </div>
        </div>
        <div class="actions">
          <button id="auth-complete-btn" class="btn" onclick="completeBankAuth()">3. Finish &amp; fetch transactions</button>
          <button class="btn secondary" onclick="closeAuthBox()">Cancel</button>
        </div>
        <p id="auth-progress-note" class="hint" style="margin-top:10px; margin-bottom:0; display:none;"></p>
      </div>

      <div class="actions">
        <button class="btn" onclick="runLiveSync()">Sync active banks now</button>
        <button class="btn secondary" onclick="runLocalIngest()">Re-match locally (Offline)</button>
        <button class="btn secondary" onclick="showStep('email')">Next: Email Receipts →</button>
      </div>
    </div>
  </section>

  <!-- 5. Email Receipts (Optional) -->
  <section id="panel-email" class="panel">
    <div class="card">
      <h2>Step 5 · Link Email Receipts &amp; Invoices (Optional · 15 sec)</h2>
      <p class="hint">
        Automatically match orders, utility contracts, PDF invoices, and refunds from your inbox onto your bank transactions — so cryptic charges like <em>Klarna</em> or <em>Amazon</em> become crystal-clear context with clickable Gmail links.
      </p>
      <div class="safe-note">
        <strong>Strictly read-only &amp; private:</strong> Uses encrypted TLS IMAP with <code>readonly=True</code> and <code>BODY.PEEK[]</code> — never marks emails as read, never deletes or sends anything, and filters strictly for financial receipts. Your App Password is saved locally in <code>imap.env</code> (<code>chmod 600</code>), never in <code>config.json</code> or Git.
      </div>
      <div id="email-status-line" style="margin-bottom:12px;"></div>

      <div class="row">
        <div>
          <label for="email-provider">Email Provider</label>
          <select id="email-provider" onchange="applyEmailPreset()">
            <option value="Gmail">Gmail (recommended · App Password)</option>
            <option value="iCloud">iCloud Mail</option>
            <option value="GMX">GMX</option>
            <option value="Web.de">Web.de</option>
            <option value="Posteo">Posteo</option>
            <option value="Mailbox.org">Mailbox.org</option>
            <option value="Fastmail">Fastmail</option>
            <option value="Custom">Custom IMAP Server</option>
          </select>
        </div>
        <div>
          <label for="email-host">IMAP Host</label>
          <input id="email-host" type="text" value="imap.gmail.com" placeholder="imap.gmail.com">
        </div>
        <div style="flex:0 0 110px;">
          <label for="email-port">Port</label>
          <input id="email-port" type="number" value="993" min="1" max="65535">
        </div>
      </div>

      <p class="hint" id="email-provider-tip" style="margin-top:10px; margin-bottom:6px;">
        For Gmail: open
        <a class="inline-link" href="https://myaccount.google.com/apppasswords" target="_blank" rel="noopener noreferrer">myaccount.google.com/apppasswords ↗</a>,
        create an App Password named <code>MoneyVault</code>, and paste the 16 characters below (zero Google Cloud setup, never expires after 7 days).
      </p>

      <div class="row">
        <div>
          <label for="email-user">Email Address</label>
          <input id="email-user" type="text" placeholder="you@example.com" autocomplete="off">
        </div>
        <div>
          <label for="email-password">App Password (leave blank to keep existing)</label>
          <input id="email-password" type="password" placeholder="xxxx xxxx xxxx xxxx" autocomplete="off">
        </div>
        <div style="flex:0 0 140px;">
          <label for="email-days">Lookback (days)</label>
          <input id="email-days" type="number" value="90" min="0" max="3650">
        </div>
      </div>

      <label class="checkline">
        <input id="email-enabled" type="checkbox" checked>
        Enable automatic read-only receipt sync in daily <code>scripts/sync.py</code>
      </label>
      <label class="checkline">
        <input id="email-save-pdf" type="checkbox" checked>
        Archive PDF invoices locally under <code>~/.config/moneyvault/receipts/&lt;YYYY&gt;/</code> (<code>chmod 600</code>) &amp; extract PDF text
      </label>
      <label class="checkline">
        <input id="email-ipv4" type="checkbox">
        Use IPv4 only (recommended on Linux servers with slow IPv6)
      </label>

      <div class="actions">
        <button class="btn" onclick="saveEmailConfig()">Save email settings (mode 600)</button>
        <button class="btn secondary" onclick="syncEmailNow()">Fetch &amp; match receipts now</button>
        <button class="btn secondary" onclick="showStep('depot')">Next: Depot (CSV) →</button>
      </div>
    </div>
  </section>

  <!-- 6. Depot -->
  <section id="panel-depot" class="panel">
    <div class="card">
      <h2>Step 6 · Import Depot CSV (Optional · e.g. Trade Republic)</h2>
      <p class="hint">
        Brokerage depots without PSD2 access can be imported locally from CSV files.
        Importing the same file multiple times is 100% safe and deduplicated automatically.
      </p>
      <label for="tr-csv-path">Local path to Trade Republic CSV export</label>
      <input id="tr-csv-path" type="text" placeholder="~/Downloads/trade_republic_export.csv">
      <div class="actions">
        <button class="btn" onclick="importTradeRepublic()">Import CSV into DuckDB</button>
        <button class="btn secondary" onclick="showStep('llm')">Next: LLM, Export &amp; Auto →</button>
      </div>
    </div>
  </section>

  <!-- 7. LLM, Export & Automation -->
  <section id="panel-llm" class="panel">
    <div class="card">
      <h2>Step 7a · Connect Any LLM (Local MCP Server)</h2>
      <p class="hint">
        Copy this JSON into any MCP-compatible AI client (Antigravity, Claude Desktop, Cursor, Windsurf, etc.).
      </p>
      <div class="safe-note">
        <strong>Locked-down sandbox:</strong> Opens DuckDB strictly <code>read_only=True</code> with <code>enable_external_access=False</code> — zero access to keys, passwords, or bank sessions.
      </div>
      <label class="checkline" style="margin-top:0;">
        <input id="mcp-redact" type="checkbox" onchange="renderMcpSnippet()">
        Enable privacy redaction (<code>--redact</code>: masks IBANs, account hashes &amp; email addresses for cloud LLMs)
      </label>
      <label class="checkline">
        <input id="mcp-annotate" type="checkbox" onchange="renderMcpSnippet()">
        Allow LLM to flag tax expenses &amp; merchant rules (<code>--allow-annotations</code> — raw bank data stays 100% immutable)
      </label>
      <pre id="mcp-json" style="margin-top:12px;"></pre>
      <div class="actions">
        <button class="btn secondary small" onclick="copyText('mcp-json')">Copy MCP JSON</button>
      </div>
    </div>

    <div class="card">
      <h2>Step 7b · Optional Export (Local CSV or Free Google Sheets for Mobile)</h2>
      <p class="hint">
        Export clean tabs locally as CSV — or opt into syncing to your own private Google Sheet (100% free via Google Sheets API) so you can view everything or plug in ChatGPT from your phone.
      </p>
      <div class="safe-note">
        <strong>Non-destructive:</strong> MoneyVault only ever updates <code>data_*</code> tabs. Your own dashboards, notes, and formulas stay 100% untouched.
      </div>
      <div id="gsheets-status-line" style="margin-bottom:10px;"></div>
      <div class="row">
        <div>
          <label for="export-out-dir">Local CSV output folder (optional)</label>
          <input id="export-out-dir" type="text" placeholder="~/.config/moneyvault/exports">
        </div>
        <div>
          <label for="export-sheet-id">Google Spreadsheet ID (optional)</label>
          <input id="export-sheet-id" type="text" placeholder="the ID after /d/ in your Sheet URL" oninput="loadAutomation()">
        </div>
      </div>
      <label for="export-creds">Google Service Account JSON path (for Google Sheets, mode 600)</label>
      <input id="export-creds" type="text" placeholder="~/.config/moneyvault/google-service-account.json">
      <label class="checkline">
        <input id="export-full" type="checkbox" checked onchange="loadAutomation()">
        Include <code>data_transactions</code> tab (with merchant aliases, tax flags, receipt summaries &amp; clickable Gmail links)
      </label>
      <label class="checkline">
        <input id="export-ipv4" type="checkbox">
        Use IPv4 only for Google Sheets (recommended on networks with slow IPv6)
      </label>
      <label class="checkline">
        <input id="export-cloud-consent" type="checkbox">
        Explicit consent: allow uploading selected <code>data_*</code> tabs to this Google Sheet
      </label>
      <div class="actions">
        <button class="btn" onclick="saveGsheetsConfig()">Save Auto-Export to config.json</button>
        <button class="btn secondary" onclick="runExport()">Run export now</button>
      </div>
    </div>

    <div class="card">
      <h2>Step 7c · Automatic Daily Sync (Linux, macOS, WSL)</h2>
      <p class="hint">
        Once your banks, email receipts, and optional Google Sheets are saved in <code>config.json</code>, a single <code>scripts/sync.py</code> command keeps everything fresh every morning — no custom wrapper scripts needed.
      </p>
      <div class="actions" style="margin-top:0; margin-bottom:12px;">
        <button class="btn secondary small" onclick="showAutoTab('linux_systemd')">Linux (systemd)</button>
        <button class="btn secondary small" onclick="showAutoTab('macos_launchd')">macOS (launchd)</button>
        <button class="btn secondary small" onclick="showAutoTab('windows_wsl')">Windows (WSL)</button>
        <button class="btn small" onclick="copyText('auto-snippet')">Copy template</button>
      </div>
      <pre id="auto-snippet"></pre>
    </div>
  </section>
</main>

<script>
const TOKEN = "__PF_SESSION_TOKEN__";
if (window.history && window.history.replaceState && window.location.search.includes("token=")) {
  window.history.replaceState(null, "", "/");
}
let currentStatus = null;
let editableBanks = [];
let autoSnippets = {};
let activeAutoTab = "linux_systemd";
let pendingAuthBank = null;
let authInFlight = false;

function showBanner(text, kind) {
  const el = document.getElementById("banner");
  el.textContent = text;
  el.className = "banner show " + (kind || "ok");
}

function showStep(step) {
  document.querySelectorAll(".panel").forEach(p => p.classList.remove("active"));
  document.querySelectorAll(".step-btn").forEach(b => b.classList.remove("active"));
  document.getElementById("panel-" + step).classList.add("active");
  document.querySelector('.step-btn[data-step="' + step + '"]').classList.add("active");
}

async function api(path, method, body) {
  const opts = { method: method || "GET", headers: { "X-PF-Token": TOKEN } };
  if (body !== undefined) {
    opts.headers["Content-Type"] = "application/json";
    opts.body = JSON.stringify(body);
  }
  const resp = await fetch(path, opts);
  const data = await resp.json();
  if (!resp.ok || data.error) {
    throw new Error(data.error || ("HTTP " + resp.status));
  }
  return data;
}

function escapeHtml(s) {
  return String(s).replace(/[&<>"']/g, c => ({ "&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;" }[c]));
}

function renderMcpSnippet() {
  if (!currentStatus || !currentStatus.mcp_snippet) return;
  const snippet = JSON.parse(JSON.stringify(currentStatus.mcp_snippet));
  const args = snippet.mcpServers.moneyvault.args;
  if (document.getElementById("mcp-redact").checked) {
    args.push("--redact");
  }
  if (document.getElementById("mcp-annotate").checked) {
    args.push("--allow-annotations");
  }
  document.getElementById("mcp-json").textContent = JSON.stringify(snippet, null, 2);
}

function renderStatus(s) {
  currentStatus = s;
  document.getElementById("os-badge").textContent = "OS: " + (s.os || "?");
  const envOk = s.env.configured;
  const bankTx = s.warehouse.bank_providers.reduce((acc, p) => acc + (p.booked_tx_count || 0), 0);
  const depotEv = s.warehouse.depot_providers.reduce((acc, p) => acc + (p.event_count || 0), 0);
  const activeSessions = s.sync_plans.filter(p => p.ready_noninteractive).length;
  const emailInfo = s.email || {};

  document.getElementById("status-cards").innerHTML = `
    <div class="stat-box">
      <div class="stat-title">Enable Banking</div>
      <div class="stat-val">${envOk ? "Ready" : "Pending"}</div>
      <span class="pill ${envOk ? "" : "warn"}">${envOk ? ".env & PEM valid" : "Complete Step 2"}</span>
    </div>
    <div class="stat-box">
      <div class="stat-title">Banks &amp; Sessions</div>
      <div class="stat-val">${activeSessions} / ${s.banks.length} active</div>
      <span class="pill ${activeSessions > 0 ? "" : "muted"}">${escapeHtml(s.banks.join(", ") || "none yet")}</span>
    </div>
    <div class="stat-box">
      <div class="stat-title">Email Receipts</div>
      <div class="stat-val">${emailInfo.enabled ? "Active" : "Optional"}</div>
      <span class="pill ${emailInfo.enabled ? "" : "muted"}">${emailInfo.receipt_count || 0} receipts · ${emailInfo.linked_count || 0} linked</span>
    </div>
    <div class="stat-box">
      <div class="stat-title">DuckDB Warehouse</div>
      <div class="stat-val">${bankTx} + ${depotEv}</div>
      <span class="pill ${s.warehouse.exists ? "" : "muted"}">${bankTx} bank · ${depotEv} depot</span>
    </div>
    <div class="stat-box">
      <div class="stat-title">Google Sheets</div>
      <div class="stat-val">${s.gsheets.auto_enabled ? "Auto-Sync" : "Optional"}</div>
      <span class="pill ${s.gsheets.auto_enabled ? "" : "muted"}">${s.gsheets.credentials_exists ? "Service key found" : "Not configured"}</span>
    </div>
  `;

  document.getElementById("env-status-line").innerHTML = envOk
    ? '<span class="pill">Enable Banking is configured and valid.</span>'
    : '<span class="pill warn">Not configured yet.</span>';
  if (s.env.key_path_display) {
    document.getElementById("key-path").value = s.env.key_path_display;
  }

  document.getElementById("default-country").value = s.config.country || "DE";
  editableBanks = (s.config.banks && s.config.banks.length)
    ? JSON.parse(JSON.stringify(s.config.banks))
    : s.banks.map(name => ({ name, country: s.config.country || "DE" }));
  renderBanksTable();

  const syncBody = document.getElementById("sync-tbody");
  syncBody.innerHTML = s.sync_plans.length ? s.sync_plans.map(p => {
    const cls = p.session_status === "active" ? "" : (p.session_status === "expiring_soon" ? "warn" : "err");
    const days = p.days_remaining !== null ? (p.days_remaining + " days") : "-";
    return `<tr>
      <td><strong>${escapeHtml(p.bank)}</strong></td>
      <td><span class="pill ${cls}">${escapeHtml(p.session_status)}</span></td>
      <td>${escapeHtml(days)}</td>
      <td><code>${escapeHtml(p.date_from)}</code></td>
      <td><button class="btn secondary small" data-bank="${escapeHtml(p.bank)}" onclick="startBankAuth(this.dataset.bank)">${p.ready_noninteractive ? "Reconnect" : "Connect"}</button></td>
    </tr>`;
  }).join("") : '<tr><td colspan="5" style="color:var(--muted);">No banks configured yet (Step 3).</td></tr>';

  // Email panel state
  const emailBadge = emailInfo.credentials_exists
    ? (emailInfo.enabled
      ? '<span class="pill">Read-only IMAP configured &amp; active (' + escapeHtml(emailInfo.provider || "IMAP") + ')</span>'
      : '<span class="pill muted">Credentials saved (daily sync paused)</span>')
    : '<span class="pill muted">Not configured yet (optional)</span>';
  document.getElementById("email-status-line").innerHTML = emailBadge;
  const provSel = document.getElementById("email-provider");
  const knownProviders = Array.from(provSel.options).map(o => o.value);
  provSel.value = knownProviders.includes(emailInfo.provider) ? emailInfo.provider : "Custom";
  document.getElementById("email-host").value = emailInfo.host || "imap.gmail.com";
  document.getElementById("email-port").value = emailInfo.port || 993;
  document.getElementById("email-days").value = emailInfo.days !== undefined ? emailInfo.days : 90;
  document.getElementById("email-enabled").checked = emailInfo.credentials_exists ? Boolean(emailInfo.enabled) : true;
  document.getElementById("email-save-pdf").checked = emailInfo.save_attachments !== false;
  document.getElementById("email-ipv4").checked = Boolean(emailInfo.ipv4);

  // LLM & Export panel state
  renderMcpSnippet();
  document.getElementById("gsheets-status-line").innerHTML = s.gsheets.auto_enabled
    ? '<span class="pill">Automatic Google Sheets sync is enabled in config.json.</span>'
    : '<span class="pill muted">Auto-export is off (local DuckDB only).</span>';
  if (!document.getElementById("export-sheet-id").value && s.gsheets.spreadsheet_id) {
    document.getElementById("export-sheet-id").value = s.gsheets.spreadsheet_id;
  }
  if (!document.getElementById("export-creds").value && s.gsheets.default_credentials_path) {
    document.getElementById("export-creds").value = s.gsheets.default_credentials_path;
  }
  document.getElementById("export-full").checked = s.gsheets.full !== false;
  document.getElementById("export-ipv4").checked = Boolean(s.gsheets.ipv4);
}

function applyEmailPreset() {
  const prov = document.getElementById("email-provider").value;
  const presets = (currentStatus && currentStatus.email && currentStatus.email.presets) || {};
  if (presets[prov]) {
    document.getElementById("email-host").value = presets[prov].host;
    document.getElementById("email-port").value = presets[prov].port;
  }
  const tip = document.getElementById("email-provider-tip");
  tip.style.display = prov === "Gmail" ? "block" : "none";
}

function renderBanksTable() {
  const tbody = document.getElementById("banks-tbody");
  tbody.innerHTML = editableBanks.length ? editableBanks.map((b, i) => `
    <tr>
      <td><strong>${escapeHtml(b.name)}</strong></td>
      <td>${escapeHtml(b.country || "DE")}</td>
      <td>${escapeHtml(b.auth_method || "-")}</td>
      <td><button class="btn secondary small" onclick="removeBankRow(${i})">Remove</button></td>
    </tr>
  `).join("") : '<tr><td colspan="4" style="color:var(--muted);">No banks in list.</td></tr>';
}

function addBankRow(nameOverride, countryOverride, methodOverride) {
  const name = (nameOverride || document.getElementById("new-bank-name").value).trim();
  const country = (countryOverride || document.getElementById("default-country").value || "DE").trim().toUpperCase();
  const method = (methodOverride !== undefined ? methodOverride : document.getElementById("new-bank-method").value).trim();
  if (!name) return;
  if (!editableBanks.some(b => b.name === name)) {
    const entry = { name, country };
    if (method) entry.auth_method = method;
    editableBanks.push(entry);
    renderBanksTable();
  }
  if (!nameOverride) {
    document.getElementById("new-bank-name").value = "";
    document.getElementById("new-bank-method").value = "";
  }
}

function removeBankRow(idx) {
  editableBanks.splice(idx, 1);
  renderBanksTable();
}

async function refreshStatus() {
  try {
    const s = await api("/api/status");
    renderStatus(s);
    await loadAutomation();
  } catch (e) { showBanner(e.message, "err"); }
}

async function saveEnv() {
  try {
    await api("/api/config/env", "POST", {
      app_id: document.getElementById("app-id").value,
      key_path: document.getElementById("key-path").value
    });
    document.getElementById("app-id").value = "";
    showBanner("Enable Banking credentials saved securely to .env (mode 600).", "ok");
    await refreshStatus();
  } catch (e) { showBanner(e.message, "err"); }
}

async function saveBanks() {
  try {
    await api("/api/config/banks", "POST", {
      country: document.getElementById("default-country").value,
      banks: editableBanks
    });
    showBanner("Bank list saved (existing email & export settings preserved).", "ok");
    await refreshStatus();
  } catch (e) { showBanner(e.message, "err"); }
}

async function saveEmailConfig() {
  try {
    const prov = document.getElementById("email-provider").value;
    await api("/api/config/email", "POST", {
      enabled: document.getElementById("email-enabled").checked,
      provider: prov === "Custom" ? "IMAP" : prov,
      host: document.getElementById("email-host").value,
      port: Number(document.getElementById("email-port").value || 993),
      folder: prov === "Gmail" ? "auto" : "INBOX",
      days: Number(document.getElementById("email-days").value || 90),
      save_attachments: document.getElementById("email-save-pdf").checked,
      ipv4: document.getElementById("email-ipv4").checked,
      email_user: document.getElementById("email-user").value,
      app_password: document.getElementById("email-password").value
    });
    document.getElementById("email-password").value = "";
    showBanner("Email receipt settings saved securely (imap.env mode 600).", "ok");
    await refreshStatus();
  } catch (e) { showBanner(e.message, "err"); }
}

async function syncEmailNow() {
  try {
    showBanner("Fetching finance receipts read-only & matching against transactions...", "warn");
    const res = await api("/api/email/sync-now", "POST", {});
    const imp = res.import || {};
    const mat = res.context_matching || {};
    showBanner(
      "Receipts synced: " + (imp.processed || 0) + " emails, " +
      (imp.attachments_saved || 0) + " PDFs archived, " +
      (mat.links_created || 0) + " transaction links matched.",
      "ok"
    );
    await refreshStatus();
  } catch (e) { showBanner(e.message, "err"); }
}

async function discoverBanks() {
  try {
    showBanner("Searching Enable Banking directory...", "warn");
    const res = await api("/api/banks/discover", "POST", {
      country: document.getElementById("default-country").value,
      query: document.getElementById("discover-query").value
    });
    const el = document.getElementById("discover-results");
    if (!res.matches.length) {
      el.innerHTML = '<p class="hint">No matching banks found.</p>';
    } else {
      el.innerHTML = "<table><thead><tr><th>Name</th><th>Country</th><th>Max Consent</th><th></th></tr></thead><tbody>" +
        res.matches.map(m => `<tr>
          <td><strong>${escapeHtml(m.name)}</strong></td>
          <td>${escapeHtml(m.country)}</td>
          <td>${escapeHtml(m.max_days)} days</td>
          <td><button class="btn secondary small" data-name="${escapeHtml(m.name)}" data-country="${escapeHtml(m.country)}" onclick="addBankRow(this.dataset.name, this.dataset.country, '')">Add</button></td>
        </tr>`).join("") + "</tbody></table>";
    }
    showBanner("Found " + res.matches.length + " provider(s).", "ok");
  } catch (e) { showBanner(e.message, "err"); }
}

async function startBankAuth(bank) {
  try {
    showBanner("Requesting authorization URL for " + bank + "...", "warn");
    const res = await api("/api/bank/auth-start", "POST", { bank });
    pendingAuthBank = bank;
    document.getElementById("auth-bank-label").textContent = bank;
    document.getElementById("auth-domain-info").textContent =
      "Verified login domain: " + res.auth_host + " · Requested validity: " + res.duration_label;
    document.getElementById("auth-open-link").href = res.auth_url;
    document.getElementById("auth-callback-url").value = "";
    document.getElementById("auth-box").classList.add("show");
    showBanner("Complete steps 1–3 in the blue panel below.", "ok");
  } catch (e) { showBanner(e.message, "err"); }
}

function closeAuthBox() {
  pendingAuthBank = null;
  authInFlight = false;
  document.getElementById("auth-callback-url").value = "";
  const btn = document.getElementById("auth-complete-btn");
  if (btn) {
    btn.disabled = false;
    btn.textContent = "3. Finish & fetch transactions";
  }
  const note = document.getElementById("auth-progress-note");
  if (note) {
    note.style.display = "none";
    note.textContent = "";
  }
  document.getElementById("auth-box").classList.remove("show");
}

async function completeBankAuth() {
  if (!pendingAuthBank || authInFlight) return;
  authInFlight = true;
  const btn = document.getElementById("auth-complete-btn");
  const note = document.getElementById("auth-progress-note");
  if (btn) {
    btn.disabled = true;
    btn.textContent = "Connecting & fetching accounts...";
  }
  if (note) {
    note.textContent = "Please wait 15–30 seconds while your bank accounts and transactions are fetched and matched locally.";
    note.style.display = "block";
  }
  try {
    showBanner("Finalizing authorization and fetching transactions for " + pendingAuthBank + " (this takes ~15–30s)...", "warn");
    const res = await api("/api/bank/auth-complete", "POST", {
      bank: pendingAuthBank,
      callback_url: document.getElementById("auth-callback-url").value,
      date_from: document.getElementById("auth-start-date").value
    });
    closeAuthBox();
    showBanner(
      res.bank + " connected (valid until " + res.confirmed_until + "). " +
      "New transactions: " + (res.ingest.tx_inserted || 0) + ".",
      "ok"
    );
    await refreshStatus();
  } catch (e) {
    authInFlight = false;
    if (btn) {
      btn.disabled = false;
      btn.textContent = "3. Finish & fetch transactions";
    }
    if (note) {
      note.style.display = "none";
    }
    showBanner(e.message, "err");
  }
}

async function runLocalIngest() {
  try {
    const res = await api("/api/sync/local", "POST", {});
    showBanner(
      "Local warehouse updated: " + (res.ingest.tx_inserted || 0) + " new, " +
      (res.matching.internal_transfer_pairs || 0) + " transfers, " +
      (res.matching.paypal_funding_pairs || 0) + " PayPal links.",
      "ok"
    );
    await refreshStatus();
  } catch (e) { showBanner(e.message, "err"); }
}

async function runLiveSync() {
  try {
    showBanner("Syncing active banks...", "warn");
    const res = await api("/api/sync/live", "POST", {});
    const reauth = res.reauth_needed && res.reauth_needed.length
      ? " · Re-auth needed for: " + res.reauth_needed.join(", ")
      : "";
    showBanner("Sync finished (" + (res.ingest.tx_inserted || 0) + " new transactions)" + reauth, reauth ? "warn" : "ok");
    await refreshStatus();
  } catch (e) { showBanner(e.message, "err"); }
}

async function importTradeRepublic() {
  try {
    const res = await api("/api/trade-republic/import", "POST", {
      csv_path: document.getElementById("tr-csv-path").value
    });
    showBanner("Trade Republic imported: " + res.inserted + " new, " + res.unchanged + " unchanged (" + res.min_date + " to " + res.max_date + ").", "ok");
    await refreshStatus();
  } catch (e) { showBanner(e.message, "err"); }
}

async function saveGsheetsConfig() {
  try {
    const sid = document.getElementById("export-sheet-id").value.trim();
    await api("/api/config/gsheets", "POST", {
      enabled: Boolean(sid),
      spreadsheet_id: sid,
      credentials_path: document.getElementById("export-creds").value,
      full: document.getElementById("export-full").checked,
      ipv4: document.getElementById("export-ipv4").checked,
      yes_cloud_export: document.getElementById("export-cloud-consent").checked
    });
    showBanner(
      sid ? "Google Sheets auto-export saved to config.json (runs automatically inside scripts/sync.py)."
          : "Google Sheets auto-export disabled in config.json.",
      "ok"
    );
    await refreshStatus();
  } catch (e) { showBanner(e.message, "err"); }
}

async function runExport() {
  try {
    const res = await api("/api/export", "POST", {
      out_dir: document.getElementById("export-out-dir").value,
      spreadsheet_id: document.getElementById("export-sheet-id").value,
      credentials_path: document.getElementById("export-creds").value,
      full: document.getElementById("export-full").checked,
      ipv4: document.getElementById("export-ipv4").checked,
      yes_cloud_export: document.getElementById("export-cloud-consent").checked
    });
    showBanner("Export completed (" + res.mode + "): " + Object.keys(res.tabs).join(", "), "ok");
  } catch (e) { showBanner(e.message, "err"); }
}

async function loadAutomation() {
  const sid = encodeURIComponent(document.getElementById("export-sheet-id").value.trim());
  const full = document.getElementById("export-full").checked ? "1" : "0";
  autoSnippets = await api("/api/automation?spreadsheet_id=" + sid + "&full=" + full);
  if (autoSnippets.detected_os === "darwin" && activeAutoTab === "linux_systemd") {
    activeAutoTab = "macos_launchd";
  }
  showAutoTab(activeAutoTab);
}

function showAutoTab(key) {
  activeAutoTab = key;
  document.getElementById("auto-snippet").textContent = autoSnippets[key] || "";
}

async function copyText(id) {
  const text = document.getElementById(id).textContent;
  await navigator.clipboard.writeText(text);
  showBanner("Copied to clipboard.", "ok");
}

refreshStatus();
</script>
</body>
</html>
"""
