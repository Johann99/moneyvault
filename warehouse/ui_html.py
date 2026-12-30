"""HTML/CSS/JS for the zero-dependency local setup and sync Web UI."""

UI_HTML = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Personal Finance · Local Setup</title>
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
    padding: 9px 14px;
    border-radius: 10px;
    cursor: pointer;
    font-size: 14px;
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
  p.hint { margin: 0 0 16px; color: var(--muted); font-size: 14px; }
  .grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(210px, 1fr)); gap: 12px; }
  .stat-box {
    border: 1px solid var(--border);
    border-radius: 12px;
    padding: 14px;
    background: #fbfcfe;
  }
  .stat-title { font-size: 12px; text-transform: uppercase; letter-spacing: .04em; color: var(--muted); }
  .stat-val { font-size: 18px; font-weight: 700; margin: 6px 0 4px; }
  label { display: block; font-size: 13px; font-weight: 600; margin: 12px 0 5px; }
  input[type=text], input[type=password], input[type=date], select {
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
  button.btn {
    border: 1px solid var(--primary);
    background: var(--primary);
    color: #fff;
    padding: 10px 16px;
    border-radius: 9px;
    font-size: 14px;
    font-weight: 600;
    cursor: pointer;
  }
  button.btn:hover { background: var(--primary-hover); }
  button.btn.secondary {
    background: #fff;
    color: var(--text);
    border-color: var(--border);
  }
  button.btn.secondary:hover { background: #f1f5f9; }
  button.btn.small { padding: 6px 11px; font-size: 13px; }
  .actions { display: flex; gap: 10px; flex-wrap: wrap; margin-top: 16px; }
  .banner {
    padding: 12px 14px;
    border-radius: 10px;
    margin-bottom: 16px;
    font-size: 14px;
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
  .checkline { display: flex; align-items: center; gap: 8px; margin-top: 12px; font-size: 14px; }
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
</style>
</head>
<body>
<header>
  <div class="brand">
    <span>Personal Finance</span>
    <span class="pill">100% Local · Read-only</span>
  </div>
  <div style="display:flex; gap:8px; align-items:center;">
    <span id="os-badge" class="pill muted">OS</span>
    <button class="btn secondary small" onclick="refreshStatus()">Refresh</button>
  </div>
</header>

<main>
  <div id="banner" class="banner"></div>

  <nav class="stepper" aria-label="Setup steps">
    <button class="step-btn active" data-step="overview" onclick="showStep('overview')">1. Overview</button>
    <button class="step-btn" data-step="env" onclick="showStep('env')">2. Enable Banking</button>
    <button class="step-btn" data-step="banks" onclick="showStep('banks')">3. Banks</button>
    <button class="step-btn" data-step="sync" onclick="showStep('sync')">4. Connect &amp; Sync</button>
    <button class="step-btn" data-step="depot" onclick="showStep('depot')">5. Depot (CSV)</button>
    <button class="step-btn" data-step="llm" onclick="showStep('llm')">6. LLM, Export &amp; Auto</button>
  </nav>

  <!-- 1. Overview -->
  <section id="panel-overview" class="panel active">
    <div class="card">
      <h2>EU Banking Aggregator · Local Setup</h2>
      <p class="hint">
        This interface runs strictly on your own machine (<code>127.0.0.1</code>). Keys, bank sessions, and your
        DuckDB warehouse stay private under <code>~/.config/personal-finance/</code>.
      </p>
      <div class="grid" id="status-cards"></div>
      <div class="actions">
        <button class="btn" onclick="showStep('env')">Start setup →</button>
        <button class="btn secondary" onclick="showStep('llm')">Go to LLM &amp; Export</button>
      </div>
    </div>
  </section>

  <!-- 2. Enable Banking -->
  <section id="panel-env" class="panel">
    <div class="card">
      <h2>Step 2 · Configure Enable Banking</h2>
      <p class="hint">
        Create a free personal <strong>AIS</strong> app (read-only) at Enable Banking with redirect URL
        <code>https://localhost:8443/callback</code> and save your private PEM key
        <strong>outside</strong> this Git repository (e.g. <code>~/.config/personal-finance/enable-banking.pem</code>).
      </p>
      <div id="env-status-line" style="margin-bottom:12px;"></div>
      <label for="app-id">Enable Banking App ID (UUID)</label>
      <input id="app-id" type="password" placeholder="e.g. 12345678-1234-1234-1234-123456789abc" autocomplete="off">
      <label for="key-path">Path to local PEM private key</label>
      <input id="key-path" type="text" placeholder="~/.config/personal-finance/enable-banking.pem">
      <div class="actions">
        <button class="btn" onclick="saveEnv()">Save .env securely (mode 600)</button>
        <button class="btn secondary" onclick="showStep('banks')">Next: Banks →</button>
      </div>
    </div>
  </section>

  <!-- 3. Banks -->
  <section id="panel-banks" class="panel">
    <div class="card">
      <h2>Step 3 · Choose Your EU Banks</h2>
      <p class="hint">
        Works with any bank in the Enable Banking directory (e.g. ING-DiBa, DKB, C24, N26, PayPal, Sparkasse, Revolut).
        Saved locally to <code>~/.config/personal-finance/config.json</code>.
      </p>
      <div class="row">
        <div>
          <label for="default-country">Default Country (ISO-2)</label>
          <input id="default-country" type="text" value="DE" maxlength="2">
        </div>
        <div>
          <label for="new-bank-name">Bank Name (exact Enable Banking name)</label>
          <input id="new-bank-name" type="text" placeholder="e.g. ING-DiBa">
        </div>
        <div>
          <label for="new-bank-method">Auth Method (optional)</label>
          <input id="new-bank-method" type="text" placeholder="leave empty or PUSH_OTP">
        </div>
      </div>
      <div class="actions">
        <button class="btn secondary" onclick="addBankRow()">+ Add to list</button>
        <button class="btn" onclick="saveBanks()">Save bank list</button>
      </div>

      <h3>Configured Banks</h3>
      <table>
        <thead><tr><th>Bank</th><th>Country</th><th>Auth Method</th><th></th></tr></thead>
        <tbody id="banks-tbody"></tbody>
      </table>

      <h3>Optional: Search Enable Banking Directory (live query)</h3>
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
      <h2>Step 4 · Connect &amp; Sync Banks</h2>
      <p class="hint">
        Live bank calls only run when you click. After approving read-only access in your browser, a connection error on
        <code>https://localhost:8443/callback?...</code> is expected — copy the full URL from the address bar and paste it below.
      </p>
      <table>
        <thead><tr><th>Bank</th><th>Session</th><th>Remaining</th><th>Next sync from</th><th>Action</th></tr></thead>
        <tbody id="sync-tbody"></tbody>
      </table>

      <div id="auth-box" class="auth-box">
        <h3 style="margin-top:0;">Complete authorization for <span id="auth-bank-label"></span></h3>
        <p class="hint" id="auth-domain-info" style="margin-bottom:10px;"></p>
        <div class="actions" style="margin-top:0; margin-bottom:12px;">
          <a id="auth-open-link" href="#" target="_blank" rel="noopener noreferrer" style="text-decoration:none;">
            <button class="btn" type="button">1. Open bank login in browser ↗</button>
          </a>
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
          <button class="btn" onclick="completeBankAuth()">3. Finish &amp; fetch transactions</button>
          <button class="btn secondary" onclick="closeAuthBox()">Cancel</button>
        </div>
      </div>

      <div class="actions">
        <button class="btn" onclick="runLiveSync()">Sync active banks (Live)</button>
        <button class="btn secondary" onclick="runLocalIngest()">Re-ingest &amp; match locally (Offline)</button>
      </div>
    </div>
  </section>

  <!-- 5. Depot -->
  <section id="panel-depot" class="panel">
    <div class="card">
      <h2>Step 5 · Import Depot CSV (e.g. Trade Republic)</h2>
      <p class="hint">
        Securities-only depots without PSD2 access are imported locally from CSV files.
        Importing the same file multiple times is 100% idempotent.
      </p>
      <label for="tr-csv-path">Local path to Trade Republic CSV export</label>
      <input id="tr-csv-path" type="text" placeholder="~/Downloads/trade_republic_export.csv">
      <div class="actions">
        <button class="btn" onclick="importTradeRepublic()">Import CSV into DuckDB</button>
      </div>
    </div>
  </section>

  <!-- 6. LLM, Export & Automation -->
  <section id="panel-llm" class="panel">
    <div class="card">
      <h2>Step 6a · Connect Any LLM (Read-only MCP)</h2>
      <p class="hint">
        Paste this JSON into any MCP-compatible client (Antigravity, Claude Desktop, Cursor, Windsurf, etc.).
        The server opens DuckDB strictly read-only with no access to keys or local files.
      </p>
      <pre id="mcp-json"></pre>
      <div class="actions">
        <button class="btn secondary small" onclick="copyText('mcp-json')">Copy MCP JSON</button>
      </div>
    </div>

    <div class="card">
      <h2>Step 6b · Optional Export (CSV or Google Sheets for Mobile)</h2>
      <p class="hint">
        Defaults to aggregated summary tabs only (<code>data_overview</code>, <code>data_balances</code>,
        <code>data_cashflow</code>, <code>data_depot_*</code>) — no individual transaction text unless you enable full export.
      </p>
      <div class="row">
        <div>
          <label for="export-out-dir">Local CSV output folder (optional)</label>
          <input id="export-out-dir" type="text" placeholder="~/.config/personal-finance/exports">
        </div>
        <div>
          <label for="export-sheet-id">Google Spreadsheet ID (optional)</label>
          <input id="export-sheet-id" type="text" placeholder="leave empty for local CSV only" oninput="loadAutomation()">
        </div>
      </div>
      <label for="export-creds">Google Service Account JSON path (only for Google Sheets, mode 600)</label>
      <input id="export-creds" type="text" placeholder="~/.config/personal-finance/google-service-account.json">
      <label class="checkline">
        <input id="export-full" type="checkbox" onchange="loadAutomation()">
        Also export cleaned individual transactions (<code>data_transactions</code>)
      </label>
      <label class="checkline">
        <input id="export-cloud-consent" type="checkbox">
        Explicit consent: upload selected tabs to Google Sheets (required when Spreadsheet ID is set)
      </label>
      <div class="actions">
        <button class="btn" onclick="runExport()">Run export</button>
      </div>
    </div>

    <div class="card">
      <h2>Step 6c · Background Sync (Linux, macOS, WSL)</h2>
      <p class="hint">Pick your OS — all paths are pre-filled dynamically for this machine.</p>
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

function renderStatus(s) {
  currentStatus = s;
  document.getElementById("os-badge").textContent = "OS: " + (s.os || "?");
  const envOk = s.env.configured;
  const bankTx = s.warehouse.bank_providers.reduce((acc, p) => acc + (p.booked_tx_count || 0), 0);
  const depotEv = s.warehouse.depot_providers.reduce((acc, p) => acc + (p.event_count || 0), 0);
  const activeSessions = s.sync_plans.filter(p => p.ready_noninteractive).length;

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
      <div class="stat-title">DuckDB Warehouse</div>
      <div class="stat-val">${bankTx} + ${depotEv}</div>
      <span class="pill ${s.warehouse.exists ? "" : "muted"}">${bankTx} bank · ${depotEv} depot</span>
    </div>
    <div class="stat-box">
      <div class="stat-title">Google Sheets (Opt-in)</div>
      <div class="stat-val">${s.gsheets.gspread_installed ? "Ready" : "Optional"}</div>
      <span class="pill muted">${s.gsheets.credentials_exists ? "Key found" : "Not configured"}</span>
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

  document.getElementById("mcp-json").textContent = JSON.stringify(s.mcp_snippet, null, 2);
  if (!document.getElementById("export-creds").value && s.gsheets.default_credentials_path) {
    document.getElementById("export-creds").value = s.gsheets.default_credentials_path;
  }
}

function escapeHtml(s) {
  return String(s).replace(/[&<>"']/g, c => ({ "&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;" }[c]));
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
    showBanner("Bank list saved.", "ok");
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
  document.getElementById("auth-callback-url").value = "";
  document.getElementById("auth-box").classList.remove("show");
}

async function completeBankAuth() {
  if (!pendingAuthBank) return;
  try {
    showBanner("Finalizing authorization and fetching transactions...", "warn");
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
  } catch (e) { showBanner(e.message, "err"); }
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

async function runExport() {
  try {
    const res = await api("/api/export", "POST", {
      out_dir: document.getElementById("export-out-dir").value,
      spreadsheet_id: document.getElementById("export-sheet-id").value,
      credentials_path: document.getElementById("export-creds").value,
      full: document.getElementById("export-full").checked,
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
