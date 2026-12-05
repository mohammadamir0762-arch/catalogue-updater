/* Catalogue Updater - page logic. The Python engine runs in a Web Worker (worker.js). */
"use strict";
(function () {
  // ------------------------------------------------------------------ helpers
  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));
  const ESC = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" };
  const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ESC[c]);
  const isNum = (v) => v !== null && v !== undefined && v !== "" && !Number.isNaN(Number(v));
  const num = (v) => (isNum(v) ? String(Math.round(Number(v) * 1000) / 1000) : "–");
  const money = (v) => (isNum(v) ? "₹" + num(v) : "–");
  const plural = (n, word, many) => `${n} ${n === 1 ? word : many || word + "s"}`;
  const keyOf = (name) => String(name || "").toLowerCase().split(/\s+/).filter(Boolean).join(" ");
  const rowKey = (name, row) => (row ? `${keyOf(name)}#${row}` : keyOf(name));
  const cap = (s) => (s ? s.charAt(0).toUpperCase() + s.slice(1) : s);
  const webText = (s) => cap(String(s || "").replace(/manual_mappings\.csv/g, "your saved decision")
    .replace(/manual mapping/g, "your decision").replace(/ -> /g, " → ").replace(/; please confirm/g, "")
    .replace(/no close match \(closest: '(.+)', score (\d+)\)/, "no close match: the closest is “$1” (score $2)"));
  const score = (v) => (isNum(v) ? String(Math.round(Number(v))) : "–");
  const fmtSize = (n) => (n < 1024 ? `${n} B` : n < 1048576 ? `${Math.round(n / 1024)} KB` : `${(n / 1048576).toFixed(1)} MB`);
  const ICON = {
    arrow: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M5 12h14M13 6l6 6-6 6"/></svg>',
    down: '<svg class="dl-arrow" viewBox="0 0 24 24" aria-hidden="true"><path d="M12 4v12M7 11l5 5 5-5M5 20h14"/></svg>',
  };

  const STATUS = { UPDATED: "Updated", REVIEW: "Manual review", UNMATCHED: "Unmatched / new", SKIPPED: "Skipped" };
  const STATUS_CLASS = { Updated: "ok", "Manual review": "warn", "Unmatched / new": "bad", Skipped: "neutral" };
  const STATUS_LABEL = { Updated: "Updated", "Manual review": "Needs review", "Unmatched / new": "New product", Skipped: "Skipped" };
  const PAGE = 20; // cards shown at once in a long list
  const DECISIONS_KEY = "catalog-sync.decisions.v1";
  const FARMER_NAME = /farmer|extract|deliver|supplier|vendor|purchase|order/i;
  const EXCEL_NAME = /\.(xlsx|xlsm|xls|csv)$/i;
  const MIME = { xlsx: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", csv: "text/csv" };
  const FIELD_LABEL = {
    name: "Product name", variant: "Variant", product_id: "Product ID", item_code: "Item code",
    sale_price: "Sale price", mrp: "MRP", stock: "Stock", quantity: "Pack quantity", unit: "Unit",
    category: "Category", subcategory: "Sub-category", ordered: "Ordered qty", delivered: "Delivered qty",
    cost_price: "Cost price", pack_size: "Pack size", count_of_pack: "Count of pack",
  };

  const bundle = JSON.parse($("#bundle").textContent);

  const state = {
    files: { products: null, farmer: null },
    decisions: loadDecisions(), // saved decisions, keyed by farmer product name
    pending: {}, // chosen on screen, not applied yet
    result: null,
    tab: "updated",
    issueFilter: "all",
    filter: { q: "", kind: "all" }, // filter of the review / new-product lists
    limit: PAGE,
    running: false,
    engine: "loading",
    catalogue: null, // name of the product file the matcher has loaded
    columns: { catalogue: {}, farmer: {} }, // columns picked by hand when a file uses unknown headers
  };

  // ------------------------------------------------------------------ engine (Web Worker)
  let worker = null;
  let seq = 0;
  const waiting = new Map();

  function call(type, payload = {}) {
    return new Promise((resolve, reject) => {
      if (!worker) return reject(new Error("The engine is not running."));
      const id = ++seq;
      waiting.set(id, { resolve, reject });
      worker.postMessage({ type, id, ...payload });
    });
  }

  function startEngine() {
    try {
      const src = new Blob([$("#worker-src").textContent], { type: "text/javascript" });
      worker = new Worker(URL.createObjectURL(src));
    } catch (err) {
      setEngine("error", "This browser blocked background scripts for this page: " + err.message);
      return Promise.reject(err);
    }
    worker.onmessage = (event) => {
      const msg = event.data;
      if (msg.type === "status") return setEngine(msg.state, msg.text);
      const job = waiting.get(msg.id);
      if (!job) return;
      waiting.delete(msg.id);
      if (msg.type === "error") job.reject(new Error(msg.message));
      else job.resolve(msg.data);
    };
    worker.onerror = (event) => {
      setEngine("error", "The engine stopped: " + (event.message || "unknown error"));
      for (const job of waiting.values()) job.reject(new Error(event.message || "engine error"));
      waiting.clear();
    };
    return call("init", { pyodideUrl: PYODIDE_URL, python: bundle.python, config: bundle.config, wheels: bundle.wheels });
  }

  const ENGINE_DOWN = "The engine is not available. Check the internet connection and reload the page.";

  function setEngine(name, text) {
    state.engine = name;
    const box = $("#engine");
    box.className = "engine " + name;
    $(".engine-text", box).textContent = name === "error" ? "Engine could not start"
      : name === "ready" ? "Ready · runs on this computer" : text;
    $(".engine-short", box).textContent = { ready: "Ready", error: "Offline" }[name] || "Loading…";
    box.title = text;
    if (name === "error") {
      // stays on screen (choosing files does not hide it), with the technical reason folded away
      const alert = $("#engine-box");
      alert.innerHTML = `<b>The Python engine could not be downloaded.</b> The first visit needs an internet connection:
        the page downloads Python for the browser once (about 10 MB) and the browser keeps it. Check the connection and
        <button class="link" type="button" data-reload>reload the page</button>.
        <details><summary>Technical details</summary><pre>${esc(text)}</pre></details>`;
      alert.hidden = false;
    }
    updateRunButton();
  }

  // ------------------------------------------------------------------ files
  function sampleFile(kind) {
    const s = bundle.samples[kind];
    const bin = atob(s.data);
    const bytes = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
    return { name: s.name, size: bytes.length, bytes: bytes.buffer, sample: true };
  }

  async function readFile(file) {
    return { name: file.name, size: file.size, bytes: await file.arrayBuffer() };
  }

  async function acceptFiles(kind, list) {
    const files = Array.from(list || []);
    if (!files.length) return;
    const bad = files.find((f) => !EXCEL_NAME.test(f.name));
    if (bad) return showError(`“${bad.name}” is not an Excel or CSV file (.xlsx, .xls, .xlsm or .csv).`);
    hideError();
    if (files.length >= 2) {
      // two files chosen at once: tell them apart by name
      const farmer = files.find((f) => FARMER_NAME.test(f.name)) || files[1];
      const products = files.find((f) => f !== farmer) || files[0];
      [state.files.products, state.files.farmer] = await Promise.all([readFile(products), readFile(farmer)]);
      state.columns = { catalogue: {}, farmer: {} };
    } else {
      state.files[kind] = await readFile(files[0]);
      state.columns[kind === "products" ? "catalogue" : "farmer"] = {};
    }
    state.catalogue = null;
    filesChanged();
  }

  function filesChanged() {
    renderDrops();
    updateRunButton();
    const sec = $("#results");
    if (state.result && !sec.hidden && !sec.classList.contains("stale")) {
      sec.classList.add("stale");
      for (const b of $$("[data-dl]", sec)) { b.disabled = true; b.title = "Run again first: these files are for the previous input"; }
      sec.insertAdjacentHTML("afterbegin", '<div class="stale-note" role="status">These results are for the previous files. Press <b>Run again</b> to see the new ones. The downloads are turned off until then.</div>');
    }
  }

  function renderDrops(bad = []) {
    for (const drop of $$(".drop")) {
      const f = state.files[drop.dataset.kind];
      drop.classList.toggle("has-file", !!f && !bad.includes(drop.dataset.kind));
      drop.classList.toggle("has-error", !!f && bad.includes(drop.dataset.kind));
      $(".drop-file", drop).innerHTML = f
        ? `<b>${esc(f.name)}</b> · ${fmtSize(f.size)}${f.sample ? " · sample file" : ""} · <u>change</u>`
        : "Drop the file here or <u>browse</u> · .xlsx, .xls, .csv";
    }
  }

  // ------------------------------------------------------------------ settings & decisions
  function priceLimit() {
    const input = $("#price-limit");
    if (input.validity.badInput) return null; // e.g. '−5' or '5e': the browser cannot read it
    const raw = input.value.trim();
    const n = Number(raw);
    return raw === "" ? 50 : Number.isFinite(n) && n >= 0 && n <= 1000 ? n : null; // null = not valid
  }

  function options() {
    return {
      stock_mode: $("input[name=stock_mode]:checked").value,
      max_price_change_pct: priceLimit() ?? 50,
      columns: state.columns,
    };
  }

  function updateSettingsSummary() {
    const o = options();
    const n = Object.keys(state.decisions).length;
    $("#settings-summary").textContent =
      `Stock: ${o.stock_mode === "packs" ? "sellable packs" : "as written"} · price check ${o.max_price_change_pct ? o.max_price_change_pct + "%" : "off"} · ${plural(n, "saved decision")}`;
  }

  function loadDecisions() {
    try {
      return JSON.parse(localStorage.getItem(DECISIONS_KEY)) || {};
    } catch {
      return {};
    }
  }

  function saveDecisions() {
    try {
      localStorage.setItem(DECISIONS_KEY, JSON.stringify(state.decisions));
    } catch {
      /* storage blocked (private mode): decisions still work for this visit */
    }
    renderDecisionsBox();
    updateSettingsSummary();
  }

  // A decision is saved per product name, so it is reused next time. When the same name is on
  // several farmer rows, or two rows give different prices for one product, it is saved per row.
  function perRow(o) {
    if (/give different prices/.test(o.reason || "")) return true;
    const out = (state.result && state.result.outcomes) || [];
    return out.filter((x) => keyOf(x.name) === keyOf(o.name)).length > 1;
  }
  const keyFor = (o) => rowKey(o.name, perRow(o) ? o.farmer_row : "");
  function decisionFor(o) {
    for (const k of [rowKey(o.name, o.farmer_row), keyOf(o.name)]) if (state.decisions[k]) return [k, state.decisions[k]];
    return [null, null];
  }

  function decisionText(d) {
    if (d.action === "map") return `use item ${d.item_code || d.product_id}`;
    return d.action === "new" ? "new product" : "skip";
  }

  function renderDecisionsBox() {
    const list = Object.entries(state.decisions);
    $("#decisions-box").innerHTML = list.length
      ? `<ul>${list.map(([k, d]) => `<li><span><b>${esc(d.name)}</b>${d.farmer_row ? ` <span class="muted">(row ${esc(d.farmer_row)})</span>` : ""} → ${esc(decisionText(d))}</span><button class="link" type="button" data-forget="${esc(k)}">remove</button></li>`).join("")}</ul>`
      : '<span class="muted">None yet. Choices you make under “Needs review” appear here.</span>';
    $("#dec-export").disabled = $("#dec-clear").disabled = !list.length;
  }

  const csvCell = (v) => {
    const s = String(v ?? "");
    return /[",\n\r]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
  };

  function decisionsCsv() {
    const list = Object.values(state.decisions);
    if (!list.length) return "";
    const lines = ["farmer_product_name,action,item_code,product_id,note,farmer_row"];
    for (const d of list) lines.push([d.name, d.action, d.item_code, d.product_id, d.note, d.farmer_row || ""].map(csvCell).join(","));
    return lines.join("\n") + "\n";
  }

  function parseCsv(text) {
    const rows = [];
    let row = [], cell = "", quoted = false;
    for (let i = 0; i < text.length; i++) {
      const c = text[i];
      if (quoted) {
        if (c === '"' && text[i + 1] === '"') { cell += '"'; i++; }
        else if (c === '"') quoted = false;
        else cell += c;
      } else if (c === '"') quoted = true;
      else if (c === ",") { row.push(cell); cell = ""; }
      else if (c === "\n" || c === "\r") {
        if (c === "\r" && text[i + 1] === "\n") i++;
        row.push(cell); rows.push(row); row = []; cell = "";
      } else cell += c;
    }
    if (cell || row.length) { row.push(cell); rows.push(row); }
    return rows;
  }

  function importDecisions(text) {
    const rows = parseCsv(text.replace(/^﻿/, ""));
    const head = (rows.shift() || []).map((h) => h.trim().toLowerCase());
    const col = (name) => head.indexOf(name);
    if (col("farmer_product_name") < 0 || col("action") < 0) {
      throw new Error("The CSV needs the columns farmer_product_name and action (like manual_mappings.csv).");
    }
    let count = 0;
    for (const r of rows) {
      const get = (name) => (col(name) >= 0 ? (r[col(name)] || "").trim() : "");
      const name = get("farmer_product_name"), action = get("action").toLowerCase();
      if (!name || !["map", "new", "skip"].includes(action)) continue;
      if (action === "map" && !get("item_code") && !get("product_id")) continue;
      const row = /^\d+$/.test(get("farmer_row")) ? get("farmer_row") : "";
      state.decisions[rowKey(name, row)] = { name, action, item_code: get("item_code"), product_id: get("product_id"), note: get("note"), farmer_row: row };
      count++;
    }
    return count;
  }

  // ------------------------------------------------------------------ run
  function updateRunButton() {
    const btn = $("#run-btn");
    const both = state.files.products && state.files.farmer;
    btn.disabled = !both || state.running || state.engine === "error";
    btn.classList.toggle("busy", state.running);
    $(".run-label", btn).textContent = state.running
      ? state.engine === "ready" ? "Running…" : "Starting engine…"
      : state.result ? "Run again" : "Run update";
    $("#run-hint").textContent = !both
      ? "Choose both files to start."
      : state.engine === "error" ? "The engine could not start."
      : state.engine !== "ready" ? "The engine is still loading. You can press Run already."
      : "Only Sale Price, MRP and Stock are changed. Your files stay on this computer.";
  }

  async function runUpdate({ quiet = false, why = "run" } = {}) {
    const { products, farmer } = state.files;
    if (state.running || !products || !farmer) return;
    state.running = true;
    updateRunButton();
    hideError();
    try {
      await engineReady;
      const previous = state.result;
      const data = await call("run", { products, farmer, mappings: decisionsCsv(), options: options() });
      if (!data.ok) {
        // old results would be misleading now: hide them, and mark the file that has the problem
        state.result = null;
        $("#results").hidden = true;
        const bad = data.swapped ? ["products", "farmer"]
          : data.missing_columns ? [data.missing_columns.file === "catalogue" ? "products" : "farmer"]
          : ["products", "farmer"].filter((k) => data.error.includes(state.files[k].name));
        renderDrops(bad);
        return showError(data.error, data.detail, data);
      }
      state.result = data;
      state.catalogue = products.name;
      renderDrops();
      if (!quiet) {
        state.tab = data.summary.review ? "review" : "updated";
        state.filter = { q: "", kind: "all" };
        state.limit = PAGE;
      }
      renderResults();
      if (quiet && previous) showChanges(previous, data, why);
      if (!quiet) $("#results").scrollIntoView({ behavior: "smooth", block: "start" });
      if (why === "decisions") keepTabsInView();
    } catch (err) {
      if (state.engine !== "error") showError(err.message);
    } finally {
      state.running = false;
      updateRunButton();
    }
  }

  // what a quiet re-run changed, row by row: the result, or the values written
  function showChanges(prev, next, why) {
    if (prev.summary.farmer_file !== next.summary.farmer_file) return;
    const before = new Map(prev.outcomes.map((o) => [o.farmer_row, o]));
    const lines = [];
    for (const o of next.outcomes) {
      const b = before.get(o.farmer_row);
      if (!b) continue;
      if (b.status !== o.status) lines.push(`${o.name}: ${STATUS_LABEL[b.status]} → ${STATUS_LABEL[o.status]}`);
      else if (o.status === STATUS.UPDATED) {
        const diff = [];
        if (b.new_sale !== o.new_sale) diff.push(`sale price ${money(b.new_sale)} → ${money(o.new_sale)}`);
        if (b.new_mrp !== o.new_mrp) diff.push(`MRP ${money(b.new_mrp)} → ${money(o.new_mrp)}`);
        if (b.stock_added !== o.stock_added) diff.push(`stock +${num(b.stock_added)} → +${num(o.stock_added)}`);
        if (diff.length) lines.push(`${o.name}: ${diff.join(", ")}`);
      }
    }
    const title = { settings: "Settings applied", decisions: "Your decisions were applied", imported: "Imported decisions applied" }[why] || "Run again";
    toast(title, lines.length ? lines.slice(0, 6).concat(lines.length > 6 ? [`and ${lines.length - 6} more`] : [])
      : ["Nothing changed in the results."]);
  }

  function keepTabsInView() {
    const tabs = $("#results .tabs");
    const box = tabs && tabs.getBoundingClientRect();
    if (box && (box.top < 60 || box.top > window.innerHeight - 120)) tabs.scrollIntoView({ behavior: "smooth", block: "start" });
    // keyboard users continue on the tab that now shows their decisions, not at the top of the page
    const active = $("#results [role=tab][aria-selected=true]");
    if (active) active.focus({ preventScroll: true });
  }

  // ------------------------------------------------------------------ results
  function renderResults() {
    const r = state.result, s = r.summary, d = r.downloads || {};
    const sec = $("#results");
    sec.hidden = false;
    sec.classList.remove("stale");
    const kpi = (tab, cls, n, label, sub) =>
      `<button class="kpi ${cls}" type="button" data-tab="${tab}"><span class="kpi-num">${n}</span><span class="kpi-label">${label}</span><span class="kpi-sub">${sub}</span></button>`;
    const dl = (key, cls, ico, title, sub) => (d[key]
      ? `<button class="dl ${cls}" type="button" data-dl="${key}"><span class="file-ico">${ico}</span><span><b>${title}</b><small>${sub}</small></span>${ICON.down}</button>`
      : "");
    sec.innerHTML = `
      <div class="results-head">
        <div>
          <h2><span class="num">2</span>Results</h2>
          <p class="muted">Read ${s.catalogue_rows} catalogue rows from <b>${esc(s.product_file)}</b> and ${plural(s.farmer_rows, "farmer row")} from <b>${esc(s.farmer_file)}</b>.
          <button class="link" type="button" id="cols-toggle">Show the columns that were found</button></p>
        </div>
      </div>
      <div class="cols card" id="cols" hidden>
        ${colsTable("Product file", r.columns.product, s.product_sheet, s.product_header_row)}
        ${colsTable("Farmer file", r.columns.farmer, s.farmer_sheet, s.farmer_header_row)}
      </div>
      <div class="kpis">
        ${kpi("updated", "ok", s.updated, "Updated", "matched and written")}
        ${kpi("review", "warn", s.review, s.review === 1 ? "Needs your review" : "Need your review", "not changed until you decide")}
        ${kpi("new", "bad", s.unmatched, "New products", "not in the catalogue")}
        <div class="kpi info"><span class="kpi-num">${s.cells_changed}</span><span class="kpi-label">Cells changed</span><span class="kpi-sub">only Sale Price, MRP and Stock</span></div>
        ${kpi("issues", "", s.issues, "Data issues", issueSub(r.issues))}
      </div>
      <div class="card downloads">
        <h2><span class="num">3</span>Download</h2>
        <div class="dl-grid">
          ${dl("updated", "primary", "XLSX", "Updated Product Excel", `${esc(d.updated ? d.updated.name : "")} · ${plural(s.cells_changed, "changed cell")} highlighted`)}
          ${dl("report", "", "XLSX", "Update Report", "Every change, review item, new product and data issue")}
          ${dl("review_csv", "", "CSV", "Review list", "Rows that need a decision (review items and new products) as a spreadsheet, readable by the command-line tool")}
        </div>
        ${s.review ? `<p class="dl-note"><b>${plural(s.review, "product")} still ${s.review === 1 ? "needs" : "need"} your review.</b> ${s.review === 1 ? "It is" : "They are"} left unchanged in the Excel until you decide. <button class="link" type="button" data-tab="review">Review now</button></p>` : ""}
      </div>
      <div class="card">
        <div class="tabs" role="tablist" aria-label="Results by type">
          ${tabButton("updated", "Updated", s.updated, "t-ok")}
          ${tabButton("review", "Needs review", s.review, "t-warn")}
          ${tabButton("new", s.skipped ? "New / skipped" : "New products", s.unmatched + s.skipped, "t-bad")}
          ${tabButton("all", "All rows", s.farmer_rows, "")}
          ${tabButton("issues", "Data issues", s.issues, "")}
        </div>
        <div id="tab-panel" role="tabpanel" tabindex="0"></div>
      </div>`;
    renderTab();
  }

  function issueSub(issues) {
    const info = issues.filter((i) => i.severity === "Info").length;
    const check = issues.length - info;
    return info ? `${check} to check · ${info} for information` : "found in the input files";
  }

  const tabButton = (id, label, n, cls) =>
    `<button class="tab ${cls}" type="button" role="tab" id="tab-${id}" aria-controls="tab-panel" data-tab="${id}">${label}<span class="count">${n}</span></button>`;

  function colsTable(title, cols, sheet, headerRow) {
    const rows = Object.entries(cols).map(([k, v]) => `<tr><td>${esc(FIELD_LABEL[k] || k)}</td><td><code>${esc(v)}</code></td></tr>`).join("");
    return `<div><b>${title}</b> <span class="muted small">sheet “${esc(sheet)}”, header on row ${headerRow}</span><table>${rows}</table></div>`;
  }

  function renderTab() {
    const r = state.result;
    for (const el of $$("#results [data-tab]")) {
      const on = el.dataset.tab === state.tab;
      el.classList.toggle("active", on);
      if (el.getAttribute("role") === "tab") {
        el.setAttribute("aria-selected", String(on));
        el.tabIndex = on ? 0 : -1;
      }
    }
    $("#tab-panel").setAttribute("aria-labelledby", "tab-" + state.tab);
    const out = r.outcomes;
    const by = (...statuses) => out.filter((o) => statuses.includes(o.status));
    const list = (items, card, empty) => (items.length ? listWithTools(items, card) : `<div class="empty">${empty}</div>`);
    let html = "";
    if (state.tab === "updated") html = list(by(STATUS.UPDATED), updatedCard, "<b>No product was updated.</b>Check the other tabs.");
    else if (state.tab === "review") html = list(by(STATUS.REVIEW), reviewCard, "<b>Nothing needs your review.</b>Every matched product was updated safely.");
    else if (state.tab === "new") html = list(by(STATUS.UNMATCHED, STATUS.SKIPPED), newCard, "<b>No new products.</b>Every farmer product was found in the catalogue.");
    else if (state.tab === "all") html = allRowsTable(out);
    else html = issuesTable(r.issues);
    $("#tab-panel").innerHTML = html;
  }

  // ---- long lists: filter by name and by reason, show 20 at a time
  function reasonKind(o) {
    const t = o.reason || "";
    if (o.status !== STATUS.REVIEW) return o.status === STATUS.SKIPPED ? "Skipped" : "New product";
    if (/not a number|negative|missing|greater than 0|higher than MRP|whole number|different prices|not valid/i.test(t)) return "Data problem";
    if (/changes by/.test(t)) return "Big price change";
    if (/pack size|variant/i.test(t)) return "Pack size";
    if (/twice|duplicate/i.test(t)) return "Catalogue duplicate";
    return "Uncertain match";
  }

  function listWithTools(items, card) {
    if (items.length <= 6) return `<div class="items">${items.map(card).join("")}</div>`;
    const f = state.filter;
    const kinds = {};
    for (const o of items) kinds[reasonKind(o)] = (kinds[reasonKind(o)] || 0) + 1;
    const q = keyOf(f.q);
    const shown = items.filter((o) => (f.kind === "all" || reasonKind(o) === f.kind) && (!q || keyOf(o.name).includes(q)));
    state.shown = shown;
    const page = shown.slice(0, state.limit);
    const chip = (id, label, n) => `<button class="chip${f.kind === id ? " active" : ""}" type="button" data-kind="${esc(id)}">${esc(label)} (${n})</button>`;
    const withTarget = shown.filter((o) => o.target).length;
    const filtered = f.kind !== "all" || q;
    const bulk = state.tab === "review" && withTarget
      ? `<button class="btn small" type="button" data-bulk title="Selects the suggested catalogue product on each card. Nothing changes until you press Apply.">Select the suggested product for ${filtered ? "the" : "all"} ${plural(withTarget, filtered ? "filtered row" : "row")} that have one</button>` : "";
    return `<div class="list-tools">
        <input type="search" class="list-search" placeholder="Filter by product name" aria-label="Filter by product name" value="${esc(f.q)}">
        ${Object.keys(kinds).length > 1 ? `<div class="filters">${chip("all", "All", items.length)}${Object.entries(kinds).map(([k, n]) => chip(k, k, n)).join("")}</div>` : ""}
        ${bulk}
      </div>
      <p class="muted small list-count">Showing ${page.length} of ${shown.length}${shown.length < items.length ? ` (filtered from ${items.length})` : ""}</p>
      ${page.length ? `<div class="items">${page.map(card).join("")}</div>` : '<div class="empty"><b>Nothing matches the filter.</b></div>'}
      ${shown.length > page.length ? `<div class="more"><button class="btn" type="button" data-more>Show ${Math.min(PAGE, shown.length - page.length)} more</button></div>` : ""}`;
  }

  // ---- building blocks
  function farmerFacts(o) {
    const facts = [];
    if (o.category) facts.push(o.category);
    if (o.delivered === null) facts.push("delivered quantity missing");
    else facts.push(`delivered ${num(o.delivered)} ${o.unit}${o.pack_size && o.pack_size !== 1 ? ` in ${num(o.pack_size)} ${o.unit} packs` : ""}`);
    facts.push(`price ${money(o.sale)} / MRP ${money(o.mrp)}`);
    return facts.join(" · ");
  }

  const fromBlock = (o) =>
    `<div class="from"><span class="tag">Farmer row ${o.farmer_row}</span><h3>${esc(o.name || "(no name)")}</h3><p>${esc(farmerFacts(o))}</p></div>`;

  const targetBlock = (t) =>
    `<div class="to"><span class="tag">Catalogue row ${t.row}${t.item_code ? ` · item ${esc(t.item_code)}` : ""}</span><h3>${esc(t.name)}${t.size ? ` <span class="variant">${esc(t.size)}${/\d/.test(t.variant) && t.variant !== t.size ? ` · ${esc(t.variant)}` : ""}</span>` : ""}</h3><p>${esc(t.category)}</p></div>`;

  const groupBlock = (g) =>
    `<div class="to"><span class="tag">Suggested product</span><h3>${esc(g.name)}</h3><p>${esc(g.category)} · ${plural(g.variants.length, "variant")}: ${esc(g.variants.map((v) => v.size).join(", "))}</p></div>`;

  function scoreBar(score) {
    if (!isNum(score)) return "";
    const cls = score >= 85 ? "" : score >= 60 ? "warn" : "bad";
    return `<div class="score" title="How alike the two product names are, from 0 to 100"><small>name match</small><div class="bar ${cls}"><i style="width:${Math.max(2, Math.min(100, score))}%"></i></div><span>${Math.round(score)}</span></div>`;
  }

  function matchBlock(o, pillCls, pillText) {
    const showScore = o.method !== "manual" && isNum(o.score) && o.score > 0;
    return `<div class="match"><span class="pill ${pillCls}">${pillText}</span>${showScore ? scoreBar(o.score) : ""}</div>`;
  }

  function change(label, oldV, newV, isMoney) {
    const f = isMoney ? money : num;
    const changed = Number(oldV) !== Number(newV) || (oldV === null) !== (newV === null);
    const val = changed
      ? `<s>${f(oldV)}</s><span class="to">→</span><b>${f(newV)}</b>`
      : `${f(newV)} <span class="muted small">no change</span>`;
    return `<div class="chg${changed ? " changed" : ""}"><span class="chg-label">${label}</span><span class="chg-val">${val}</span></div>`;
  }

  function stockHow(o) {
    if (o.delivered === null) return "delivered quantity missing: stock not changed";
    if (state.result.settings.stock_mode === "raw") return `${num(o.delivered)} ${o.unit} delivered, added as written`;
    const t = o.target;
    const of = t && t.size ? ` of ${t.size}${/\d/.test(t.variant) && t.variant !== t.size ? ` (${t.variant})` : ""}` : "";
    if ((o.notes || []).some((n) => /converted|Pack Size missing/.test(n))) {
      return `${num(o.delivered)} ${o.unit} delivered = ${plural(o.stock_added, "pack")}${of || " of the catalogue size"}`;
    }
    if (o.pack_size && o.pack_size !== 1) return `${num(o.delivered)} ${o.unit} ÷ ${num(o.pack_size)} ${o.unit} per pack = ${plural(o.stock_added, "pack")}${of}`;
    return `${num(o.delivered)} ${o.unit} delivered in ${num(o.pack_size || 1)} ${o.unit} packs = ${plural(o.stock_added, "pack")}${of}`;
  }

  function stockChange(o) {
    const changed = Number(o.stock_added) !== 0;
    return `<div class="chg${changed ? " changed" : ""}"><span class="chg-label">Stock</span>
      <span class="chg-val">${num(o.old_stock)} <span class="to">+</span>${num(o.stock_added)} <span class="to">=</span><b>${num(o.new_stock)}</b></span>
      <small>${esc(stockHow(o))}</small></div>`;
  }

  function notesBlock(notes) {
    const shown = (notes || []).map(webText);
    return shown.length ? `<div class="notes"><ul>${shown.map((n) => `<li>${esc(n)}</li>`).join("")}</ul></div>` : "";
  }

  function candidateList(o, chosenName) {
    if (!o.candidates.length) return '<p class="muted">No catalogue product shares a similar word with this name.</p>';
    return `<ul class="cands">${o.candidates.map((c) => {
      const cls = c.score >= 85 ? "" : c.score >= 60 ? "warn" : "bad";
      const pens = c.penalties.map((p) => `<small>− ${esc(p)}</small>`).join("");
      return `<li><span class="${c.name === chosenName ? "chosen" : ""}">${esc(c.name)}${pens}</span>
        <div class="bar ${cls}"><i style="width:${Math.max(2, Math.min(100, c.score))}%"></i></div><span class="sc">${score(c.score)}</span></li>`;
    }).join("")}</ul>`;
  }

  function whyBlock(o, title, open) {
    if (o.method === "manual" && !o.candidates.length) return "";
    return `<details class="why"${open ? " open" : ""}><summary>${title}</summary><div class="why-body">
      <div>Farmer name read as <code>${esc(o.normalized || "–")}</code>. Candidates and scores (0–100):</div>
      ${candidateList(o, o.group ? o.group.name : null)}</div></details>`;
  }

  function decidedLine(o) {
    const [k, d] = decisionFor(o);
    if (!d || o.method !== "manual") return "";
    return `<div class="decided"><span class="pill info">Your decision</span><span>${esc(o.name)} → ${esc(decisionText(d))}</span><button class="link" type="button" data-undo="${esc(k)}">Undo</button></div>`;
  }

  // ---- cards
  function updatedCard(o) {
    const pill = o.method === "manual" ? ["info", "Your decision"] : o.method === "exact" ? ["ok", "Same product"] : ["ok", "Close match"];
    return `<article class="item ok">
      <div class="item-head">${fromBlock(o)}<div class="arrow">${ICON.arrow}</div>${targetBlock(o.target)}${matchBlock(o, pill[0], pill[1])}</div>
      <div class="changes">${change("Sale price", o.old_sale, o.new_sale, true)}${change("MRP", o.old_mrp, o.new_mrp, true)}${stockChange(o)}</div>
      ${notesBlock(o.notes)}${decidedLine(o)}${whyBlock(o, "Why this product?", false)}
    </article>`;
  }

  function option(o, attrs, title, sub, checked) {
    const data = Object.entries(attrs).map(([k, v]) => `data-${k}="${esc(v)}"`).join(" ");
    const row = perRow(o) ? ` data-row="${o.farmer_row}"` : "";
    return `<label class="opt"><input type="radio" name="decide-${o.farmer_row}" ${data}${row}${checked ? " checked" : ""}>
      <span><b>${title}</b><small>${sub}</small></span></label>`;
  }

  function variantOption(o, v) {
    const k = keyFor(o);
    const p = state.pending[k];
    const fit = v.fits === true ? '<span class="fit-yes">pack size matches</span>'
      : v.fits === false ? `<span class="fit-no">different pack size (farmer sells ${esc(o.pack)})</span>` : "";
    const sub = [`row ${v.row}`, v.item_code ? `item ${esc(v.item_code)}` : `product ${esc(v.product_id)}`, fit].filter(Boolean).join(" · ")
      + previewLine(v);
    const pid = v.item_code ? "" : v.product_id;
    const checked = p && p.action === "map" && p.item_code === v.item_code && p.product_id === pid;
    return option(o, { key: k, name: o.name, action: "map", code: v.item_code, pid,
      label: `${v.name} ${v.size}`.trim() },
    `Use ${esc(v.name)}${v.size ? ` · ${esc(v.size)}` : ""}`, sub, checked);
  }

  // exactly what this choice writes, computed by the engine with the same code as a real run
  function previewLine(v) {
    const p = v.preview;
    if (!p) return `<span class="prev">now ${esc(money(v.sale))} / MRP ${esc(money(v.mrp))} · stock ${esc(num(v.stock))}</span>`;
    if (p.problem) return `<span class="prev bad">Would still need a fix: ${esc(webText(p.problem))}</span>`;
    const val = (label, a, b, f) => (Number(a) === Number(b) ? `${label} ${f(b)}` : `${label} ${f(a)} → <b>${f(b)}</b>`);
    const notes = (p.notes || []).filter((n) => /prices are for|changes by/.test(n))
      .map((n) => `<em class="${/changes by/.test(n) ? "warn" : ""}">${esc(webText(n.replace(/ - accepted via manual mapping/, "")))}</em>`);
    return `<span class="prev">Will write: ${val("sale price", v.sale, p.sale, money)} · ${val("MRP", v.mrp, p.mrp, money)} · stock ${num(v.stock)} + ${num(p.stock_added)} = <b>${num(p.new_stock)}</b></span>${notes.join("")}`;
  }

  // search the whole catalogue from a review or new-product card
  const searchBox = (o) => `<div class="cat-search"><input type="search" placeholder="Search the catalogue, e.g. ${esc((o.normalized || o.name || "").split(" ")[0] || "tomato")}"
      aria-label="Search the catalogue for ${esc(o.name)}" data-search="${o.farmer_row}"><div class="cat-results" data-results="${o.farmer_row}"></div></div>`;

  function plainOption(o, action, title, sub) {
    const k = keyFor(o);
    const p = state.pending[k];
    return option(o, { key: k, name: o.name, action, label: title }, title, sub, p && p.action === action);
  }

  function reviewCard(o) {
    const main = o.group ? o.group.variants : o.target ? [o.target] : [];
    const others = o.candidates.filter((c) => !o.group || c.name !== o.group.name);
    const otherVariants = others.flatMap((c) => c.variants);
    const head = o.target ? targetBlock(o.target) : o.group ? groupBlock(o.group)
      : '<div class="to"><h3 class="muted">No product suggested</h3></div>';
    const fixHint = /higher than MRP|not a number|negative|greater than 0|different prices|whole number/.test(o.reason)
      ? '<p class="muted small" style="margin-top:8px">If a value in the farmer file is wrong, correct the file and run again.</p>' : "";
    return `<article class="item warn">
      <div class="item-head">${fromBlock(o)}<div class="arrow">${ICON.arrow}</div>${head}${matchBlock(o, "warn", "Needs review")}</div>
      <div class="alert warn"><b>Why it needs you:</b> ${esc(webText(o.reason))}</div>${fixHint}
      <div class="decide"><b>Your decision</b>
        ${main.map((v) => variantOption(o, v)).join("")}
        ${otherVariants.length ? `<details><summary>Other catalogue products (${others.length})</summary>${otherVariants.map((v) => variantOption(o, v)).join("")}</details>` : ""}
        <details><summary>Search the whole catalogue</summary>${searchBox(o)}</details>
        ${plainOption(o, "new", "It is a new product", "Not in the catalogue: list it with the new products")}
        ${plainOption(o, "skip", "Skip this time", "Leave the catalogue unchanged for this row")}
      </div>
      ${notesBlock(o.notes)}${whyBlock(o, "Show the match details", false)}
    </article>`;
  }

  function newCard(o) {
    const skipped = o.status === STATUS.SKIPPED;
    const k = keyFor(o);
    const [dk, decided] = decisionFor(o);
    const variants = o.candidates.flatMap((c) => c.variants);
    const pick = !skipped
      ? `<details class="decide"${Object.prototype.hasOwnProperty.call(state.pending, k) ? " open" : ""}><summary>Is it in the catalogue after all? Choose the product</summary>
          ${variants.map((v) => variantOption(o, v)).join("")}
          ${searchBox(o)}
          ${plainOption(o, "new", "Keep it as a new product", "Remember this, so it is not suggested again")}</details>`
      : "";
    const undo = decided
      ? `<div class="decided"><span class="pill info">Your decision</span><span>${esc(o.name)} → ${esc(decisionText(decided))}</span><button class="link" type="button" data-undo="${esc(dk)}">Undo</button></div>`
      : "";
    return `<article class="item ${skipped ? "skip" : "bad"}">
      <div class="item-head">${fromBlock(o)}<div class="arrow">${ICON.arrow}</div>
        <div class="to"><span class="tag">${skipped ? "Skipped" : "Not in the catalogue"}</span><h3>${skipped ? "Left unchanged" : "Add it to the catalogue manually"}</h3><p>${esc(webText(o.reason))}</p></div>
        ${matchBlock(o, skipped ? "neutral" : "bad", skipped ? "Skipped" : "New product")}</div>
      ${undo}${o.candidates.length ? whyBlock(o, "Closest catalogue products (all rejected)", false) : `<p class="notes muted">${o.name ? "No catalogue product shares a word with this name." : "This row has no product name."}</p>`}
      ${pick}
    </article>`;
  }

  function allRowsTable(out) {
    const rows = out.map((o) => {
      const best = o.candidates.find((c) => !o.group || c.name !== o.group.name);  // for a new product: the closest one
      const chosen = o.target ? `${esc(o.target.name)} <span class="muted">(row ${o.target.row}${o.target.size ? `, ${esc(o.target.size)}` : ""})</span>`
        : o.group ? `${esc(o.group.name)} <span class="muted">(variant not chosen)</span>` : '<span class="muted">–</span>';
      return `<tr><td class="n" data-label="Row">${o.farmer_row}</td><td data-label="Farmer product"><b>${esc(o.name)}</b></td><td data-label="Read as"><code>${esc(o.normalized || "–")}</code></td>
        <td data-label="Result"><span class="pill ${STATUS_CLASS[o.status]}">${esc(STATUS_LABEL[o.status])}</span></td><td data-label="Catalogue product">${chosen}</td>
        <td class="n" data-label="Score">${o.method === "manual" ? "your decision" : isNum(o.score) ? score(o.score) : "–"}</td>
        <td data-label="Closest other">${best ? `${esc(best.name)} <span class="muted">(${score(best.score)})</span>` : '<span class="muted">–</span>'}</td></tr>`;
    }).join("");
    return `<div class="table-wrap"><table class="data cards-on-phone"><thead><tr><th>Row</th><th>Farmer product</th><th>Read as</th><th>Result</th>
      <th>Catalogue product</th><th>Score</th><th>Closest other product</th></tr></thead><tbody>${rows}</tbody></table></div>`;
  }

  function issuesTable(issues) {
    const counts = { Error: 0, Warning: 0, Info: 0 };
    for (const i of issues) counts[i.severity] = (counts[i.severity] || 0) + 1;
    const f = state.issueFilter;
    const shown = issues.filter((i) => f === "all" || i.severity === f);
    const chip = (id, label, n) => `<button class="chip${f === id ? " active" : ""}" type="button" data-filter="${id}">${label} (${n})</button>`;
    const cls = { Error: "bad", Warning: "warn", Info: "neutral" };
    const rows = shown.map((i) => `<tr><td data-label="Severity"><span class="pill ${cls[i.severity] || "neutral"}">${esc(i.severity)}</span></td>
      <td data-label="Issue">${esc(webText(i.message))}</td><td data-label="Value">${esc(i.value)}</td><td data-label="Column">${esc(i.column)}</td>
      <td class="n" data-label="Row">${i.row ?? ""}</td><td data-label="File">${esc(i.file)}</td></tr>`).join("");
    return `<p class="muted small" style="margin-bottom:12px">Problems found in the input files. They are reported only and never changed.</p>
      <div class="filters">${chip("all", "All", issues.length)}${chip("Error", "Errors", counts.Error)}${chip("Warning", "Warnings", counts.Warning)}${chip("Info", "Info", counts.Info)}</div>
      ${shown.length ? `<div class="table-wrap"><table class="data cards-on-phone"><thead><tr><th>Severity</th><th>Issue</th><th>Value</th><th>Column</th><th>Row</th><th>File</th></tr></thead><tbody>${rows}</tbody></table></div>`
        : '<div class="empty"><b>No data issues.</b></div>'}`;
  }

  // ------------------------------------------------------------------ pending decisions
  function renderApplyBar() {
    const list = Object.values(state.pending);
    const bar = $("#applybar");
    bar.hidden = !list.length;
    document.body.classList.toggle("has-applybar", list.length > 0);
    if (list.length) {
      $("#applybar-text").innerHTML = `<b>${plural(list.length, "decision")} ready:</b> ` +
        list.map((d) => `${esc(d.name)}${d.farmer_row ? ` (row ${esc(d.farmer_row)})` : ""} → ${esc(d.action === "map" ? d.label : decisionText(d))}`).join("; ");
    }
    padForApplyBar();
  }

  function padForApplyBar() {
    const bar = $("#applybar");
    document.body.style.paddingBottom = bar.hidden ? "" : `${bar.offsetHeight + 8}px`;
  }

  function applyPending() {
    for (const [k, d] of Object.entries(state.pending)) {
      state.decisions[k] = { name: d.name, action: d.action, item_code: d.item_code || "", product_id: d.product_id || "",
        note: d.action === "map" ? `approved in web app: ${d.label}` : "", farmer_row: d.farmer_row || "" };
    }
    state.tab = Object.values(state.pending).some((d) => d.action === "map") ? "updated" : "new";
    state.filter = { q: "", kind: "all" };
    state.limit = PAGE;
    state.pending = {};
    saveDecisions();
    renderApplyBar();
    runUpdate({ quiet: true, why: "decisions" });
  }

  // ------------------------------------------------------------------ try the matcher
  async function tryName() {
    const name = $("#try-name").value.trim();
    const box = $("#try-result");
    if (!name) {
      box.innerHTML = '<p class="muted">Type a product name first.</p>';
      $("#try-name").focus();
      return;
    }
    box.innerHTML = '<p class="muted">Matching…</p>';
    try {
      await engineReady;
      const products = state.files.products || sampleFile("products");
      if (state.catalogue !== products.name) {
        box.innerHTML = `<p class="muted">Loading ${esc(products.name)}…</p>`;
        const loaded = await call("load", { products, columns: state.columns.catalogue });
        if (!loaded.ok) throw new Error(loaded.error);
        state.catalogue = products.name;
      }
      const [unit, size] = ($("#try-pack").value || "|").split("|");
      const r = await call("try", { name, unit, pack_size: size ? Number(size) : 0, category: $("#try-cat").value });
      if (!r.ok) throw new Error(r.error);
      box.innerHTML = renderTry(r, products.name, !state.files.products);
    } catch (err) {
      box.innerHTML = `<div class="alert error">${esc(state.engine === "error" ? ENGINE_DOWN : err.message)}</div>`;
    }
  }

  function renderTry(r, catalogueName, sample) {
    let verdict = { matched: ["ok", "Updated automatically"], review: ["warn", "Goes to manual review"], unmatched: ["bad", "New product"] }[r.status];
    const packOnly = r.status === "review" && r.group && /pack size unknown/.test(r.reason);
    if (packOnly) verdict = ["ok", "Product found"];
    let title = "No catalogue product is close enough";
    if (r.target) title = `${r.target.name}${r.target.size ? ` · ${r.target.size}` : ""} (row ${r.target.row})`;
    else if (r.group) title = r.group.name;
    const at = Math.max(0, Math.min(100, Number(r.score) || 0));
    const source = sample
      ? `<p class="try-source">No product file chosen yet, so this uses the <b>sample catalogue</b> (${esc(catalogueName)}). Choose your own file under <a href="#upload">Update</a> to match against it.</p>`
      : `<p class="try-source">Matched against your file <b>${esc(catalogueName)}</b>.</p>`;
    return `${source}<div class="try-top"><span class="pill ${verdict[0]}">${verdict[1]}</span><h3>${esc(title)}</h3></div>
      <p class="try-read">Read as <code>${esc(r.normalized || "–")}</code>${r.pack ? ` · pack ${esc(r.pack)}` : ""}${packOnly ? " · choose a pack size (or write it in the name, e.g. “500 g”) to pick the variant" : r.reason ? ` · ${esc(webText(r.reason))}` : ""}${r.notes.length ? ` · ${esc(r.notes.join("; "))}` : ""}</p>
      <div class="meter" title="Score ${num(r.score)}"><span class="mark" style="left:${at}%"></span>
        <span class="tick" style="left:30%">new product</span><span class="tick" style="left:72.5%">review</span><span class="tick" style="left:92.5%">update</span></div>
      ${candidateList(r, r.group ? r.group.name : null)}
      <p class="muted small" style="margin-top:10px">Name match score ${score(r.score)} of 100.</p>`;
  }

  // ------------------------------------------------------------------ messages
  function showError(message, detail, data = {}) {
    const box = $("#error-box");
    box.innerHTML = `<b>Could not finish:</b> ${esc(message)}${fixBlock(data)}${detail ? `<details><summary>Technical details</summary><pre>${esc(detail)}</pre></details>` : ""}`;
    box.hidden = false;
    box.scrollIntoView({ behavior: "smooth", block: "nearest" });
  }

  // a way to fix the problem in the page: swap the files, or say which column is which
  function fixBlock(data) {
    if (data.swapped) {
      return '<div class="fix bare"><button class="btn primary small" type="button" data-fix="swap">Swap the files and run</button></div>';
    }
    const m = data.missing_columns;
    if (!m || !m.found.length) return "";
    const picked = state.columns[m.file] || {};
    const keep = (f) => m.file === "farmer" && ["sale_price", "mrp"].includes(f)
      ? `<option value="__keep__"${picked[f] === "__keep__" ? " selected" : ""}>Not in this file: keep the current ${esc(FIELD_LABEL[f] || f)}</option>` : "";
    const pickers = m.missing.map((f) => `<label class="fix-row"><span>${esc(FIELD_LABEL[f] || f)}</span>
      <select data-field="${esc(f)}"><option value="">Choose a column…</option>${m.found.map((h) =>
        `<option${picked[f] === h ? " selected" : ""}>${esc(h)}</option>`).join("")}${keep(f)}</select></label>`).join("");
    return `<div class="fix" data-side="${esc(m.file)}"><p>Which column of <b>${esc(m.file_name)}</b> holds each value?</p>
      <div class="fix-grid">${pickers}</div><p class="fix-msg" hidden></p>
      <button class="btn primary small" type="button" data-fix="columns">Use these columns and run</button></div>`;
  }

  function hideError() {
    $("#error-box").hidden = true;
  }

  function toast(title, lines) {
    const t = $("#toast");
    t.innerHTML = `<button class="toast-x" type="button" aria-label="Close">×</button><b>${esc(title)}</b>${lines.length ? `<ul>${lines.map((l) => `<li>${esc(l)}</li>`).join("")}</ul>` : ""}`;
    t.hidden = false;
    clearTimeout(toast.timer);
    toast.timer = setTimeout(() => { t.hidden = true; }, 8000);
  }

  function download(file) {
    const ext = file.name.split(".").pop().toLowerCase();
    const url = URL.createObjectURL(new Blob([file.bytes], { type: MIME[ext] || "application/octet-stream" }));
    const a = document.createElement("a");
    a.href = url;
    a.download = file.name;
    document.body.append(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 10000);
  }

  // ------------------------------------------------------------------ events
  for (const drop of $$(".drop")) {
    const input = $("input", drop);
    const kind = drop.dataset.kind;
    drop.addEventListener("click", (e) => { if (e.target !== input) input.click(); });
    drop.addEventListener("keydown", (e) => {
      if (e.key === "Enter" || e.key === " ") { e.preventDefault(); input.click(); }
    });
    input.addEventListener("change", () => { acceptFiles(kind, input.files); input.value = ""; });
    drop.addEventListener("dragover", (e) => { e.preventDefault(); drop.classList.add("over"); });
    drop.addEventListener("dragleave", () => drop.classList.remove("over"));
    drop.addEventListener("drop", (e) => {
      e.preventDefault();
      drop.classList.remove("over");
      acceptFiles(kind, e.dataTransfer.files);
    });
  }
  window.addEventListener("dragover", (e) => e.preventDefault());
  window.addEventListener("drop", (e) => e.preventDefault());

  function swapFiles() {
    [state.files.products, state.files.farmer] = [state.files.farmer, state.files.products];
    state.columns = { catalogue: {}, farmer: {} };
    state.catalogue = null;
    filesChanged();
  }
  $("#swap-btn").addEventListener("click", swapFiles);

  $("#error-box").addEventListener("click", (e) => {
    const btn = e.target.closest("[data-fix]");
    if (!btn) return;
    if (btn.dataset.fix === "swap") {
      swapFiles();
      runUpdate();
      return;
    }
    const fix = btn.closest(".fix");
    const chosen = {};
    for (const sel of $$("select[data-field]", fix)) if (sel.value) chosen[sel.dataset.field] = sel.value;
    const msg = $(".fix-msg", fix);
    const values = Object.values(chosen).filter((v) => v !== "__keep__");
    if (Object.keys(chosen).length < $$("select[data-field]", fix).length || new Set(values).size < values.length) {
      msg.textContent = "Choose a different column for every value.";
      msg.hidden = false;
      return;
    }
    state.columns[fix.dataset.side] = { ...state.columns[fix.dataset.side], ...chosen };
    state.catalogue = null;
    runUpdate();
  });
  document.addEventListener("click", (e) => { if (e.target.closest("[data-reload]")) location.reload(); });
  window.addEventListener("resize", padForApplyBar);

  $("#sample-btn").addEventListener("click", () => {
    state.files.products = sampleFile("products");
    state.files.farmer = sampleFile("farmer");
    state.columns = { catalogue: {}, farmer: {} };
    state.catalogue = null;
    renderDrops();
    runUpdate();
  });

  $("#run-btn").addEventListener("click", () => runUpdate());

  let rerunTimer = null;
  const settingsChanged = () => {
    const bad = priceLimit() === null;
    $("#price-error").hidden = !bad;
    $("#price-limit").setAttribute("aria-invalid", String(bad));
    clearTimeout(rerunTimer);
    if (bad) return;
    updateSettingsSummary();
    if (state.result) rerunTimer = setTimeout(() => runUpdate({ quiet: true, why: "settings" }), 450);
  };
  for (const el of $$("input[name=stock_mode]")) el.addEventListener("change", settingsChanged);
  $("#price-limit").addEventListener("input", settingsChanged);

  $("#dec-export").addEventListener("click", () => {
    const text = decisionsCsv() || "farmer_product_name,action,item_code,product_id,note,farmer_row\n";
    download({ name: "manual_mappings.csv", bytes: new TextEncoder().encode(text) });
  });
  $("#dec-import").addEventListener("change", async (e) => {
    const file = e.target.files[0];
    e.target.value = "";
    if (!file) return;
    try {
      const n = importDecisions(await file.text());
      saveDecisions();
      if (state.result) runUpdate({ quiet: true, why: "imported" });
      else toast("Decisions imported", [`${plural(n, "decision")} read from ${file.name}. They are used on the next run.`]);
    } catch (err) {
      showError(err.message);
    }
  });
  $("#dec-clear").addEventListener("click", () => {
    const n = Object.keys(state.decisions).length;
    if (!n || !window.confirm(`Remove ${plural(n, "saved decision")}? The affected rows go back to review.`)) return;
    state.decisions = {};
    saveDecisions();
    if (state.result) runUpdate({ quiet: true, why: "decisions" });
  });
  $("#decisions-box").addEventListener("click", (e) => {
    const k = e.target.dataset && e.target.dataset.forget;
    if (!k) return;
    delete state.decisions[k];
    saveDecisions();
    if (state.result) runUpdate({ quiet: true, why: "decisions" });
  });

  $("#results").addEventListener("click", (e) => {
    const el = e.target.closest("[data-tab],[data-dl],[data-undo],[data-filter],[data-kind],[data-more],[data-bulk],#cols-toggle");
    if (!el) return;
    if (el.id === "cols-toggle") {
      const cols = $("#cols");
      cols.hidden = !cols.hidden;
      el.textContent = cols.hidden ? "Show the columns that were found" : "Hide the columns";
    } else if (el.dataset.tab) {
      if (state.tab !== el.dataset.tab) {
        state.filter = { q: "", kind: "all" };
        state.limit = PAGE;
      }
      state.tab = el.dataset.tab;
      renderTab();
      if (el.classList.contains("kpi")) $("#tab-panel").scrollIntoView({ behavior: "smooth", block: "nearest" });
    } else if (el.dataset.dl) {
      download(state.result.downloads[el.dataset.dl]);
    } else if (el.dataset.undo) {
      delete state.decisions[el.dataset.undo];
      saveDecisions();
      runUpdate({ quiet: true, why: "decisions" });
    } else if (el.dataset.filter) {
      state.issueFilter = el.dataset.filter;
      renderTab();
    } else if (el.dataset.kind) {
      state.filter.kind = el.dataset.kind;
      state.limit = PAGE;
      renderTab();
    } else if (el.hasAttribute("data-more")) {
      state.limit += PAGE;
      renderTab();
    } else if (el.hasAttribute("data-bulk")) {
      for (const o of state.shown.filter((x) => x.target)) {
        const t = o.target;
        state.pending[keyFor(o)] = { name: o.name, action: "map", farmer_row: perRow(o) ? String(o.farmer_row) : "", item_code: t.item_code || "",
          product_id: t.item_code ? "" : t.product_id, label: `${t.name} ${t.size}`.trim() };
      }
      renderTab();
      renderApplyBar();
    }
  });

  // typing in the list filter or in a catalogue search box
  let typing = null;
  $("#results").addEventListener("input", (e) => {
    const box = e.target;
    clearTimeout(typing);
    if (box.classList.contains("list-search")) {
      typing = setTimeout(() => {
        state.filter.q = box.value;
        state.limit = PAGE;
        const caret = box.selectionStart;
        renderTab();
        const again = $("#tab-panel .list-search");
        if (again) { again.focus(); again.setSelectionRange(caret, caret); }
      }, 200);
    } else if (box.dataset.search) {
      typing = setTimeout(() => searchCatalogue(box), 300);
    }
  });

  async function searchCatalogue(box) {
    const row = Number(box.dataset.search);
    const target = $(`[data-results="${row}"]`);
    const o = state.result && state.result.outcomes.find((x) => x.farmer_row === row);
    if (!target || !o) return;
    const query = box.value.trim();
    if (query.length < 2) { target.innerHTML = ""; return; }
    target.innerHTML = '<p class="muted small">Searching…</p>';
    try {
      const r = await call("search", { query, farmer_row: row });
      if (!r.ok) throw new Error(r.error);
      if (box.value.trim() !== query) return; // a newer search is on its way
      target.innerHTML = r.results.length
        ? r.results.flatMap((g) => g.variants.map((v) => variantOption(o, { ...v, name: g.name }))).join("")
        : '<p class="muted small">No catalogue product shares a word with this search.</p>';
    } catch (err) {
      target.innerHTML = `<p class="muted small">${esc(err.message)}</p>`;
    }
  }

  $("#results").addEventListener("keydown", (e) => {
    const t = e.target.closest("[role=tab]");
    if (!t || !["ArrowLeft", "ArrowRight", "Home", "End"].includes(e.key)) return;
    const tabs = $$("#results [role=tab]");
    const i = tabs.indexOf(t);
    const next = e.key === "Home" ? 0 : e.key === "End" ? tabs.length - 1 : (i + (e.key === "ArrowRight" ? 1 : -1) + tabs.length) % tabs.length;
    e.preventDefault();
    state.tab = tabs[next].dataset.tab;
    renderTab();
    tabs[next].focus();
  });

  $("#results").addEventListener("change", (e) => {
    const d = e.target.dataset;
    if (!d || !d.action) return;
    state.pending[d.key] = { name: d.name, action: d.action, item_code: d.code || "", product_id: d.pid || "", label: d.label || "",
      farmer_row: d.row || "" };
    renderApplyBar();
  });

  $("#apply-run").addEventListener("click", applyPending);
  $("#toast").addEventListener("click", (e) => { if (e.target.closest(".toast-x")) $("#toast").hidden = true; });
  $("#apply-cancel").addEventListener("click", () => {
    state.pending = {};
    renderApplyBar();
    if (state.result) renderTab();
  });
  // the "Search the whole catalogue" box sits in a closed section: focus it when opened
  $("#results").addEventListener("toggle", (e) => {
    if (e.target.open) { const box = $("[data-search]", e.target); if (box && e.target.querySelector("summary")) box.focus(); }
  }, true);

  $("#try-form").addEventListener("submit", (e) => { e.preventDefault(); tryName(); });
  for (const chip of $$("[data-try]")) {
    chip.addEventListener("click", () => {
      $("#try-name").value = chip.dataset.try;
      $("#try-pack").value = chip.dataset.pack || "";
      $("#try-cat").value = chip.dataset.cat || "";
      tryName();
    });
  }

  // ------------------------------------------------------------------ start
  renderDrops();
  renderDecisionsBox();
  updateSettingsSummary();
  updateRunButton();
  const engineReady = startEngine();
  engineReady.catch(() => { /* already shown by setEngine */ });
  if (location.hash === "#demo") $("#sample-btn").click(); // a link that shows the sample result straight away
})();
