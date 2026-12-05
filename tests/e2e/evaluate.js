// End-user checks of the web app (docs/index.html) in a real browser, scored like a reward:
// each check adds +weight when it passes and -weight when it fails. Run from this folder:
//
//   npm install && npx playwright-core install chromium && npm run check
//
// (or set CHROME_PATH to an installed Chrome / Chromium). It starts its own local server,
// makes test files (messy, swapped, corrupt, 150 rows ...), clicks through the page like a
// user, checks the downloaded Excel files with Python and prints the score.
const { chromium } = require("playwright-core");
const { spawnSync } = require("child_process");
const fs = require("fs");
const http = require("http");
const path = require("path");
const { pathToFileURL } = require("url");

const ROOT = path.resolve(__dirname, "..", "..");
const OUT = path.join(__dirname, ".out");
const FX = path.join(OUT, "fixtures");
const AXE = fs.readFileSync(require.resolve("axe-core/axe.min.js"), "utf8");
const SAMPLE_P = path.join(ROOT, "input", "Product Details XL.xls");
const SAMPLE_F = path.join(ROOT, "input", "Farmer Extract XL.xls");
const PYTHON = process.env.PYTHON || [path.join(ROOT, ".venv", "bin", "python"), path.join(ROOT, ".venv", "Scripts", "python.exe")]
  .find((p) => fs.existsSync(p)) || "python3";
let BASE = "";
fs.rmSync(OUT, { recursive: true, force: true });
fs.mkdirSync(path.join(OUT, "shots"), { recursive: true });
fs.mkdirSync(path.join(OUT, "downloads"), { recursive: true });

function python(script, ...args) {
  const r = spawnSync(PYTHON, [path.join(__dirname, script), ...args], { cwd: ROOT, encoding: "utf8" });
  if (r.status !== 0) throw new Error(`${script} failed:\n${r.stderr || r.error}`);
  return r.stdout;
}

function serve(dir) {
  const types = { ".html": "text/html; charset=utf-8", ".png": "image/png", ".js": "text/javascript", ".css": "text/css" };
  const server = http.createServer((req, res) => {
    const file = path.join(dir, decodeURIComponent(req.url.split(/[?#]/)[0]).replace(/\/$/, "/index.html"));
    if (!file.startsWith(dir) || !fs.existsSync(file)) { res.writeHead(404); return res.end(); }
    res.writeHead(200, { "Content-Type": types[path.extname(file)] || "application/octet-stream" });
    fs.createReadStream(file).pipe(res);
  });
  return new Promise((resolve) => server.listen(0, "127.0.0.1", () => resolve(server)));
}

const results = [];
const only = process.env.ONLY ? new RegExp(process.env.ONLY, "i") : null;
async function check(area, name, weight, fn) {
  if (only && !only.test(area + " " + name)) return;
  const t0 = Date.now();
  let ok = false, detail = "";
  try {
    const r = await fn();
    ok = r === true || (typeof r === "object" && r !== null && r.ok === true);
    detail = typeof r === "object" && r !== null ? r.detail || "" : r === true ? "" : String(r);
  } catch (e) {
    detail = "EXCEPTION " + String(e.message || e).split("\n")[0];
  }
  detail = detail.replace(/\s+/g, " ").trim();
  results.push({ area, name, weight, ok, detail, ms: Date.now() - t0 });
  console.log(`${ok ? "PASS" : "FAIL"} [${area}] ${name}${detail ? " -- " + detail : ""}`);
}

let browser, context;
const consoleErrors = [];
async function newPage(viewport = { width: 1366, height: 900 }) {
  const page = await context.newPage();
  await page.setViewportSize(viewport);
  page.on("console", (m) => { if (m.type() === "error") consoleErrors.push(m.text()); });
  page.on("pageerror", (e) => consoleErrors.push("pageerror: " + e.message));
  return page;
}
const ready = (page, ms = 90000) => page.waitForSelector("#engine.ready", { timeout: ms });
const kpis = (page) => page.$$eval(".kpi-num", (els) => els.map((e) => Number(e.textContent)));
const errorText = (page) => page.$eval("#error-box", (e) => (e.hidden ? "" : e.innerText));
async function settle(page) {
  await page.waitForTimeout(150);
  await page.waitForFunction(() => !document.querySelector("#run-btn").classList.contains("busy"), null, { timeout: 90000 });
  await page.waitForTimeout(150);
}
async function setFiles(page, products, farmer) {
  if (products) await page.setInputFiles(".drop[data-kind=products] input", products);
  if (farmer) await page.setInputFiles(".drop[data-kind=farmer] input", farmer);
}
async function runWith(page, products, farmer) {
  await setFiles(page, products, farmer);
  await page.click("#run-btn");
  await settle(page);
}
async function sample(page) {
  await page.click("#sample-btn");
  await settle(page);
}
async function tab(page, id) {
  await page.click(`.tab[data-tab=${id}]`);
  await page.waitForTimeout(80);
}
async function axe(page) {
  await page.addScriptTag({ content: AXE });
  const r = await page.evaluate(async () => {
    const res = await window.axe.run(document, { resultTypes: ["violations"] });
    return res.violations.map((v) => ({ id: v.id, impact: v.impact, n: v.nodes.length, help: v.help,
      target: v.nodes.slice(0, 3).map((n) => n.target.join(" ")) }));
  });
  return r;
}
async function download(page, selector, dir = `${OUT}/downloads`) {
  const [dl] = await Promise.all([page.waitForEvent("download", { timeout: 15000 }), page.click(selector)]);
  const target = path.join(dir, dl.suggestedFilename());
  await dl.saveAs(target);
  return target;
}
const overflowX = (page) => page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);

(async () => {
  python("make_fixtures.py", FX);
  const server = await serve(path.join(ROOT, "docs"));
  BASE = `http://127.0.0.1:${server.address().port}/`;
  browser = await chromium.launch({ executablePath: process.env.CHROME_PATH || undefined, headless: true });
  context = await browser.newContext({ acceptDownloads: true });
  const tStart = Date.now();

  // ------------------------------------------------------------- 1. first load
  const p = await newPage();
  let loadMs = 0;
  await check("Load", "page opens with a clear title", 1, async () => {
    await p.goto(BASE);
    const h1 = await p.textContent("h1");
    return { ok: /catalogue/i.test(await p.title()) && h1.length > 10, detail: h1 };
  });
  await check("Load", "Run is disabled and explains why before files are chosen", 1, async () => {
    const dis = await p.$eval("#run-btn", (b) => b.disabled);
    const hint = await p.textContent("#run-hint");
    return { ok: dis && /both files/i.test(hint), detail: hint };
  });
  await check("Load", "engine ready within 30 s", 2, async () => {
    const t0 = Date.now();
    await ready(p);
    loadMs = Date.now() - t0;
    return { ok: loadMs < 30000, detail: `${(loadMs / 1000).toFixed(1)} s` };
  });
  await p.screenshot({ path: `${OUT}/shots/landing-1366.png`, fullPage: false });
  await check("Accessibility", "axe: no serious/critical violations on the start page", 2, async () => {
    const v = (await axe(p)).filter((x) => ["serious", "critical"].includes(x.impact));
    return { ok: !v.length, detail: v.map((x) => `${x.id}(${x.n}): ${x.target.join(" | ")}`).join("; ") };
  });
  await check("Accessibility", "drop zone works from the keyboard", 1, async () => {
    await p.focus(".drop[data-kind=products]");
    const [chooser] = await Promise.all([p.waitForEvent("filechooser", { timeout: 3000 }), p.keyboard.press("Enter")]);
    return !!chooser;
  });

  // ------------------------------------------------------------- 2. sample run
  let runMs = 0;
  await check("Sample run", "sample files give 4 updated / 1 review / 4 new / 7 cells / 19 issues", 3, async () => {
    const t0 = Date.now();
    await sample(p);
    runMs = Date.now() - t0;
    const k = await kpis(p);
    return { ok: k.join() === "4,1,4,7,19", detail: k.join() };
  });
  await check("Performance", "sample run takes under 8 s", 1, async () => ({ ok: runMs < 8000, detail: `${(runMs / 1000).toFixed(1)} s` }));
  await check("Sample run", "the review tab opens first when something needs review", 1, async () =>
    p.$eval(".tab[data-tab=review]", (e) => e.classList.contains("active")));
  await check("Sample run", "results section is scrolled into view", 1, async () => {
    await p.waitForTimeout(800);
    const top = await p.$eval("#results", (e) => e.getBoundingClientRect().top);
    return { ok: top > -50 && top < 300, detail: `top=${Math.round(top)}` };
  });
  await p.screenshot({ path: `${OUT}/shots/results-review-1366.png`, fullPage: false });
  await check("Sample run", "Rose Apple review card offers variants, new and skip", 2, async () => {
    const card = p.locator("article.item.warn", { hasText: "Rose Apple" });
    const text = await card.innerText();
    const radios = await card.locator("input[type=radio]").count();
    return { ok: /why it needs you/i.test(text) && radios >= 4, detail: `${radios} options` };
  });
  await check("Sample run", "updated tab: Yellow Capsicum shows 69 -> 55 and stock 0 + 8 = 8", 2, async () => {
    await tab(p, "updated");
    const n = await p.locator("#tab-panel article.item").count();
    const t = (await p.locator("article.item", { hasText: "Yellow Capsicum" }).innerText()).replace(/\s+/g, " ");
    return { ok: n === 4 && /₹69\s*→\s*₹55/.test(t) && /\b0\s*\+\s*8\s*=\s*8\b/.test(t), detail: `${n} cards; ${t.slice(0, 160)}` };
  });
  await p.screenshot({ path: `${OUT}/shots/results-updated-1366.png`, fullPage: false });
  await check("Sample run", "new tab lists 4 products", 1, async () => {
    await tab(p, "new");
    return { ok: (await p.locator("#tab-panel article.item").count()) === 4 };
  });
  await check("Sample run", "all-rows table has 9 rows", 1, async () => {
    await tab(p, "all");
    return { ok: (await p.locator("#tab-panel tbody tr").count()) === 9 };
  });
  await check("Sample run", "issues table has 19 rows and the filters work", 1, async () => {
    await tab(p, "issues");
    const all = await p.locator("#tab-panel tbody tr").count();
    const chip = await p.textContent("[data-filter=Warning]");
    await p.click("[data-filter=Warning]");
    const warn = await p.locator("#tab-panel tbody tr").count();
    return { ok: all === 19 && chip.includes(`(${warn})`), detail: `all=${all} warn=${warn} chip=${chip}` };
  });
  await check("Sample run", "found-columns panel opens", 1, async () => {
    await p.click("#cols-toggle");
    return { ok: (await p.locator("#cols table").count()) === 2 && (await p.isVisible("#cols")) };
  });
  await check("Accessibility", "tabs expose aria-selected", 1, async () => {
    const sel = await p.$$eval("[role=tab]", (els) => els.map((e) => e.getAttribute("aria-selected")));
    return { ok: sel.filter((v) => v === "true").length === 1 && !sel.includes(null), detail: sel.join() };
  });

  // ------------------------------------------------------------- 3. review flow
  await tab(p, "review");
  await check("Review flow", "choosing a variant shows the apply bar", 2, async () => {
    await p.locator("article.item.warn", { hasText: "Rose Apple" }).locator("input[data-action=map]").first().check();
    await p.waitForTimeout(100);
    return { ok: await p.isVisible("#applybar"), detail: await p.textContent("#applybar-text") };
  });
  await p.screenshot({ path: `${OUT}/shots/review-chosen-1366.png`, fullPage: false });
  await check("Review flow", "each choice previews what it will write (500 g at ₹90 = same price per kg)", 2, async () => {
    const t = (await p.locator("article.item.warn", { hasText: "Rose Apple" }).innerText()).replace(/\s+/g, " ");
    return { ok: /Will write: sale price ₹145 → ₹90/.test(t) && /stock 0 \+ 4 = 4/.test(t), detail: (t.match(/Will write[^·]*·[^·]*·[^W]*/) || [""])[0].slice(0, 160) };
  });
  await check("Review flow", "cancel clears the choice", 1, async () => {
    await p.click("#apply-cancel");
    await p.waitForTimeout(100);
    const checked = await p.locator("article.item.warn input:checked").count();
    return { ok: !(await p.isVisible("#applybar")) && checked === 0 };
  });
  await check("Review flow", "apply moves Rose Apple to updated (5 / 0) with feedback", 3, async () => {
    await p.locator("article.item.warn", { hasText: "Rose Apple" }).locator("input[data-action=map]").first().check();
    await p.click("#apply-run");
    await settle(p);
    const k = await kpis(p);
    const toastShown = await p.isVisible("#toast");
    return { ok: k[0] === 5 && k[1] === 0 && toastShown, detail: `${k.join()} toast=${toastShown}` };
  });
  await p.screenshot({ path: `${OUT}/shots/after-apply-1366.png`, fullPage: false });
  await check("Review flow", "decision is saved in the browser", 1, async () => {
    const saved = await p.evaluate(() => localStorage.getItem("catalog-sync.decisions.v1") || "");
    return { ok: /rose apple/i.test(saved), detail: saved.slice(0, 120) };
  });

  // ------------------------------------------------------------- 4. downloads
  const files = {};
  await check("Downloads", "updated Product Excel downloads", 2, async () => {
    files.updated = await download(p, "[data-dl=updated]");
    return { ok: /\.xlsx$/.test(files.updated) && fs.statSync(files.updated).size > 10000, detail: path.basename(files.updated) };
  });
  await check("Downloads", "update report downloads", 1, async () => {
    files.report = await download(p, "[data-dl=report]");
    return { ok: fs.statSync(files.report).size > 3000, detail: path.basename(files.report) };
  });
  await check("Downloads", "review CSV downloads", 1, async () => {
    files.review = await download(p, "[data-dl=review_csv]");
    return { ok: /farmer_product_name/.test(fs.readFileSync(files.review, "utf8")), detail: path.basename(files.review) };
  });
  fs.writeFileSync(`${OUT}/downloads.json`, JSON.stringify(files));

  await check("Review flow", "a new product can be matched by searching the whole catalogue", 2, async () => {
    await p.reload();
    await sample(p);
    await tab(p, "new");
    const card = p.locator("article.item", { hasText: "Mint Leaves" });
    await card.locator("details.decide > summary").click();
    await card.locator("[data-search]").fill("apple");
    await p.waitForFunction(() => document.querySelectorAll("[data-results] .opt").length > 0, null, { timeout: 15000 });
    const n = await card.locator("[data-results] .opt").count();
    const t = await card.locator("[data-results]").innerText();
    return { ok: n > 0 && /Will write/.test(t), detail: `${n} options` };
  });
  await check("Review flow", "saved decision is reused after a reload", 2, async () => {
    await p.reload();
    await sample(p);
    const k = await kpis(p);
    const box = await p.textContent("#decisions-box");
    return { ok: k[0] === 5 && /rose apple/i.test(box), detail: k.join() };
  });
  await check("Review flow", "undo puts Rose Apple back in review", 2, async () => {
    await tab(p, "updated");
    await p.click("[data-undo]");
    await settle(p);
    const k = await kpis(p);
    return { ok: k[0] === 4 && k[1] === 1, detail: k.join() };
  });

  // ------------------------------------------------------------- 5. settings
  await check("Settings", "stock mode 'as written' re-runs and adds 2 to capsicum", 2, async () => {
    await p.click("#settings summary");
    await p.check("input[name=stock_mode][value=raw]");
    await p.waitForTimeout(700);
    await settle(p);
    await tab(p, "updated");
    const t = (await p.locator("article.item", { hasText: "Yellow Capsicum" }).innerText()).replace(/\s+/g, " ");
    return { ok: /0 \+ ?2 = ?2/.test(t), detail: t.match(/Stock.{0,60}/)?.[0] };
  });
  await check("Settings", "the toast says what the setting changed", 1, async () => {
    const t = await p.textContent("#toast").catch(() => "");
    return { ok: /Settings applied/.test(t) && /Yellow Capsicum: stock \+8 → \+2/.test(t), detail: t.replace(/\s+/g, " ").slice(0, 160) };
  });
  await check("Settings", "a negative price limit is refused with a message", 1, async () => {
    await p.fill("#price-limit", "-20");
    await p.waitForTimeout(150);
    const shown = await p.isVisible("#price-error");
    await p.fill("#price-limit", "50");
    await p.waitForTimeout(700);
    await settle(p);
    return shown;
  });
  await check("Settings", "price limit 10% sends the capsicum price drop to review", 2, async () => {
    await p.check("input[name=stock_mode][value=packs]");
    await p.fill("#price-limit", "10");
    await p.waitForTimeout(700);
    await settle(p);
    const k = await kpis(p);
    const summary = await p.textContent("#settings-summary");
    await p.fill("#price-limit", "50");
    await p.waitForTimeout(700);
    await settle(p);
    return { ok: k[1] > 1 && /10%/.test(summary), detail: `${k.join()} | ${summary}` };
  });
  await check("Settings", "with no saved decisions, Download CSV and Clear all are disabled", 1, async () =>
    p.$eval("#dec-export", (b) => b.disabled) && p.$eval("#dec-clear", (b) => b.disabled));
  await check("Settings", "importing a decisions CSV approves Rose Apple", 2, async () => {
    const csv = `${OUT}/import.csv`;
    fs.writeFileSync(csv, "farmer_product_name,action,item_code\nRose Apple,map,22000\n");
    await p.setInputFiles("#dec-import", csv);
    await p.waitForTimeout(300);
    await settle(p);
    const k = await kpis(p);
    return { ok: k[0] === 5, detail: k.join() };
  });
  await check("Settings", "decisions export as CSV", 1, async () => {
    const f = await download(p, "#dec-export", OUT);
    return { ok: /farmer_product_name,action/.test(fs.readFileSync(f, "utf8")) && /Rose Apple,map,22000/.test(fs.readFileSync(f, "utf8")) };
  });
  await check("Settings", "clear all removes saved decisions", 1, async () => {
    p.once("dialog", (d) => d.accept());
    await p.click("#dec-clear");
    await p.waitForTimeout(300);
    await settle(p);
    const k = await kpis(p);
    const saved = await p.evaluate(() => localStorage.getItem("catalog-sync.decisions.v1"));
    return { ok: k[0] === 4 && (!saved || saved === "{}"), detail: k.join() };
  });

  // ------------------------------------------------------------- 6. matcher demo
  await check("Matcher demo", "example chips give the expected answers", 3, async () => {
    const want = { "kacha kela": "Updated", "Capsicam Yelow": "Updated", "Capsicum Yellow": "Updated", Palak: "Updated",
      Beetroot: "New product", "Lettuce Green": "New product", Banana: "review" };
    const got = [];
    for (const [name, exp] of Object.entries(want)) {
      await p.click(`[data-try="${name}"]`);
      await p.waitForFunction(() => document.querySelector("#try-result .pill"), null, { timeout: 30000 });
      await p.waitForTimeout(50);
      const pill = await p.textContent("#try-result .pill");
      got.push(`${name}:${pill}${pill.toLowerCase().includes(exp.toLowerCase()) ? "" : " (WRONG)"}`);
    }
    return { ok: !got.some((g) => g.includes("WRONG")), detail: got.join(", ") };
  });
  await check("Matcher demo", "spelt-as-it-sounds names and sizes in the name work", 2, async () => {
    const got = [];
    for (const [name, want] of [["rose aple 500g", /Rose Apple.*500 g/], ["yelow capsikam 250 g", /Yellow Capsicum.*250 g/], ["Capsicum Yellow 500g", /Yellow Capsicum.*500 g/]]) {
      await p.fill("#try-name", name);
      await p.selectOption("#try-pack", "");
      await p.selectOption("#try-cat", "");
      await p.press("#try-name", "Enter");
      await p.waitForFunction((n) => document.querySelector("#try-result").innerText.includes("Read as") && !document.querySelector("#try-result").innerText.includes("Matching"), name, { timeout: 15000 });
      await p.waitForTimeout(100);
      const t = (await p.innerText("#try-result")).replace(/\s+/g, " ");
      got.push(`${name}: ${want.test(t.slice(0, 120)) && /Updated automatically/.test(t) ? "ok" : "WRONG " + t.slice(0, 80)}`);
    }
    return { ok: !got.some((g) => g.includes("WRONG")), detail: got.join(" | ") };
  });
  await check("Matcher demo", "typing a name and pressing Enter works", 1, async () => {
    await p.fill("#try-name", "fresh paneer");
    await p.press("#try-name", "Enter");
    await p.waitForFunction(() => /paneer/i.test(document.querySelector("#try-result").innerText), null, { timeout: 15000 });
    return true;
  });
  await p.locator("#try").screenshot({ path: `${OUT}/shots/try-1366.png` });

  // ------------------------------------------------------------- 7. own files and bad files
  const q = await newPage();
  await q.goto(BASE);
  await ready(q);
  await check("Own files", "uploading the two sample files gives the same result", 2, async () => {
    await runWith(q, SAMPLE_P, SAMPLE_F);
    return { ok: (await kpis(q)).slice(0, 3).join() === "4,1,4", detail: (await kpis(q)).join() };
  });
  await check("Own files", "CSV files work (products.csv + farmer.csv)", 2, async () => {
    await runWith(q, `${FX}/products.csv`, `${FX}/farmer.csv`);
    return { ok: (await kpis(q)).slice(0, 3).join() === "4,1,4", detail: (await kpis(q)).join() + " " + (await errorText(q)) };
  });
  await check("Own files", "messy farmer file (other headers, title rows, bad values) runs", 3, async () => {
    await runWith(q, SAMPLE_P, `${FX}/farmer_messy.xlsx`);
    const err = await errorText(q);
    return { ok: !err, detail: err ? err.slice(0, 200) : (await kpis(q)).join() };
  });
  await check("Own files", "messy file: typo and Hindi names updated, bad values held back", 3, async () => {
    const out = await q.evaluate(() => 0);
    const k = await kpis(q).catch(() => []);
    await tab(q, "all");
    const rows = await q.$$eval("#tab-panel tbody tr", (trs) => trs.map((tr) => tr.innerText.replace(/\s+/g, " ")));
    const status = (re) => (rows.find((r) => re.test(r)) || "").match(/Updated|Needs review|New product|Skipped/)?.[0];
    const s = { capsicum: status(/capsicam/i), kela: status(/kacha kela/i), palak: status(/palak/i), papaya: status(/papaya/i),
      mint: status(/mint/i), dragon: status(/dragon/i), rose: status(/rose apple/i) };
    const ok = s.capsicum === "Updated" && s.kela === "Updated" && s.papaya === "Needs review" && s.dragon === "New product"
      && s.palak !== "Updated" && s.mint !== "Updated" && s.rose !== "Updated";
    return { ok, detail: JSON.stringify(s) + " kpis " + k.join() };
  });
  await q.screenshot({ path: `${OUT}/shots/messy-1366.png`, fullPage: false });
  await check("Error handling", "swapped files: says the files look swapped", 2, async () => {
    await runWith(q, SAMPLE_F, SAMPLE_P);
    const err = await errorText(q);
    return { ok: /swap/i.test(err), detail: err.slice(0, 200) };
  });
  await q.screenshot({ path: `${OUT}/shots/swapped-1366.png`, fullPage: false });
  await check("Error handling", "swapped files: one click swaps them and runs", 2, async () => {
    const btn = q.locator("#error-box [data-fix=swap]");
    if (!(await btn.count())) return { ok: false, detail: "no swap button" };
    await btn.click();
    await settle(q);
    return { ok: !(await errorText(q)) && (await kpis(q))[0] === 4, detail: (await kpis(q)).join() };
  });
  await check("Error handling", "a .txt file is refused with a clear message", 1, async () => {
    await setFiles(q, null, `${FX}/notes.txt`);
    const err = await errorText(q);
    return { ok: /not an excel/i.test(err), detail: err.slice(0, 120) };
  });
  await check("Error handling", "a corrupt .xlsx gives a friendly message", 1, async () => {
    await runWith(q, SAMPLE_P, `${FX}/corrupt.xlsx`);
    const err = await errorText(q);
    return { ok: !!err && !/traceback|Error:/.test(err.split("\n")[0]), detail: err.slice(0, 160) };
  });
  await check("Error handling", "an empty workbook gives a friendly message", 1, async () => {
    await runWith(q, SAMPLE_P, `${FX}/empty.xlsx`);
    const err = await errorText(q);
    return { ok: /empty/i.test(err), detail: err.slice(0, 160) };
  });
  await check("Error handling", "missing columns: no config.toml advice, a way to fix it in the page", 2, async () => {
    await runWith(q, SAMPLE_P, `${FX}/no_columns.xlsx`);
    const err = await errorText(q);
    const picker = await q.locator("#error-box select").count();
    return { ok: !/config\.toml/.test(err) && picker > 0, detail: `${picker} column pickers; ${err.slice(0, 160)}` };
  });
  await q.screenshot({ path: `${OUT}/shots/nocols-1366.png`, fullPage: false });
  await check("Error handling", "missing columns: picking the columns in the page runs the update", 2, async () => {
    const odd = `${OUT}/odd_headers.csv`;
    fs.writeFileSync(odd, "Foo,Bar,Baz,Qux\nPalak,5,28,30\n");
    await runWith(q, null, odd);
    for (const [f, h] of [["name", "Foo"], ["delivered", "Bar"], ["sale_price", "Baz"], ["mrp", "Qux"]]) {
      await q.selectOption(`#error-box select[data-field=${f}]`, h);
    }
    await q.click("#error-box [data-fix=columns]");
    await settle(q);
    const k = await kpis(q);
    return { ok: !(await errorText(q)) && k[0] === 1, detail: k.join() + " " + (await errorText(q)).slice(0, 100) };
  });
  await check("Error handling", "after a failed run the old results are hidden and the bad file is marked", 2, async () => {
    await runWith(q, SAMPLE_P, SAMPLE_F);
    await runWith(q, null, `${FX}/corrupt.xlsx`);
    const hidden = await q.$eval("#results", (e) => e.hidden);
    const marked = await q.$eval(".drop[data-kind=farmer]", (e) => e.classList.contains("has-error"));
    return { ok: hidden && marked, detail: `results hidden=${hidden}, farmer drop marked=${marked}` };
  });
  await check("Own files", "choosing a new file marks the old results as outdated", 1, async () => {
    await runWith(q, SAMPLE_P, SAMPLE_F);
    await setFiles(q, null, `${FX}/farmer.csv`);
    await q.waitForTimeout(150);
    return q.isVisible("#results .stale-note");
  });
  await check("Error handling", "an old error disappears after a good run", 1, async () => {
    await runWith(q, SAMPLE_P, SAMPLE_F);
    return { ok: !(await errorText(q)) && (await kpis(q))[0] === 4 };
  });
  await check("Own files", "two files chosen together are put in the right places", 1, async () => {
    await q.setInputFiles(".drop[data-kind=products] input", [SAMPLE_F, SAMPLE_P]);
    await q.waitForTimeout(200);
    const prod = await q.textContent(".drop[data-kind=products] .drop-file");
    const farm = await q.textContent(".drop[data-kind=farmer] .drop-file");
    return { ok: /Product Details/.test(prod) && /Farmer Extract/.test(farm), detail: `${prod} | ${farm}` };
  });
  await check("Performance", "150-row delivery runs in under 20 s and every row is reported", 2, async () => {
    const t0 = Date.now();
    await runWith(q, SAMPLE_P, `${FX}/farmer_big.xlsx`);
    const ms = Date.now() - t0;
    const k = await kpis(q);
    const all = await q.$eval(".tab[data-tab=all] .count", (e) => Number(e.textContent));
    return { ok: ms < 20000 && all === 150, detail: `${(ms / 1000).toFixed(1)} s, kpis ${k.join()}` };
  });
  await check("Review flow", "long review list: 20 at a time, filter chips and a name filter", 2, async () => {
    await tab(q, "review");
    const cards = await q.locator("#tab-panel article.item").count();
    const chips = await q.locator("#tab-panel [data-kind]").count();
    await q.fill("#tab-panel .list-search", "mango");
    await q.waitForTimeout(450);
    const filtered = await q.locator("#tab-panel article.item").count();
    const names = await q.$$eval("#tab-panel article.item .from h3", (els) => els.map((e) => e.textContent));
    await q.fill("#tab-panel .list-search", "");
    await q.waitForTimeout(450);
    return { ok: cards <= 20 && chips >= 2 && filtered >= 1 && names.every((n) => /mango/i.test(n)), detail: `${cards} cards, ${chips} chips, filter 'mango' -> ${filtered}` };
  });
  await check("Performance", "tab switching stays fast with 150 rows (< 400 ms)", 1, async () => {
    const t0 = Date.now();
    for (const t of ["review", "updated", "new", "all", "issues"]) await tab(q, t);
    const per = (Date.now() - t0 - 5 * 80) / 5;
    return { ok: per < 400, detail: `${Math.round(per)} ms per tab` };
  });
  await check("Resilience", "double-clicking Run starts one run only", 1, async () => {
    await setFiles(q, SAMPLE_P, SAMPLE_F);
    await q.dblclick("#run-btn");
    await settle(q);
    return { ok: !(await errorText(q)) && (await kpis(q))[0] === 4 };
  });
  await q.close();

  // ------------------------------------------------------------- 8. responsive
  for (const [w, h] of [[360, 740], [390, 844], [768, 1024], [1024, 768], [1440, 900]]) {
    const r = await newPage({ width: w, height: h });
    await r.goto(BASE + "#demo");
    await ready(r);
    await r.waitForSelector(".kpi-num", { timeout: 60000 });
    await settle(r);
    await check("Responsive", `${w}px: no sideways scrolling on any tab`, 1, async () => {
      const bad = [];
      for (const t of ["review", "updated", "new", "all", "issues"]) {
        await tab(r, t);
        const o = await overflowX(r);
        if (o > 1) bad.push(`${t}:${o}px`);
      }
      return { ok: !bad.length, detail: bad.join(" ") };
    });
    await tab(r, "review");
    await r.screenshot({ path: `${OUT}/shots/review-${w}.png`, fullPage: true });
    await tab(r, "updated");
    await r.screenshot({ path: `${OUT}/shots/updated-${w}.png`, fullPage: false });
    if (w <= 390) {
      await check("Responsive", `${w}px: buttons and links are at least 32 px tall`, 1, async () => {
        const small = await r.$$eval("button, a, select, input:not([type=radio]):not([type=checkbox]):not([hidden]), label.opt, summary", (els) =>
          els.filter((e) => e.offsetParent !== null).map((e) => [e.getBoundingClientRect(), e])
            .filter(([b]) => b.height > 0 && b.height < 32)
            .map(([b, e]) => `${(e.innerText || e.getAttribute("aria-label") || e.className || e.tagName).trim().slice(0, 24)}=${Math.round(b.height)}`));
        return { ok: small.length === 0, detail: small.slice(0, 8).join(", ") + (small.length > 8 ? ` +${small.length - 8}` : "") };
      });
      await check("Responsive", `${w}px: the issues table fits the screen (issue text visible)`, 1, async () => {
        await tab(r, "issues");
        const right = await r.$$eval("#tab-panel td[data-label=Issue]", (els) => Math.max(...els.map((e) => e.getBoundingClientRect().right)));
        return { ok: right <= w, detail: `issue column right edge ${Math.round(right)} px` };
      });
      await check("Responsive", `${w}px: top bar items do not overlap`, 1, async () => {
        const boxes = await r.$$eval(".topbar .brand, .topbar .topnav, .topbar .engine", (els) =>
          els.filter((e) => getComputedStyle(e).display !== "none").map((e) => e.getBoundingClientRect().toJSON()));
        const hit = (a, b) => a.left < b.right - 1 && b.left < a.right - 1 && a.top < b.bottom - 1 && b.top < a.bottom - 1;
        let overlap = false;
        for (let i = 0; i < boxes.length; i++) for (let j = i + 1; j < boxes.length; j++) if (hit(boxes[i], boxes[j])) overlap = true;
        return { ok: !overlap, detail: `${boxes.length} visible items` };
      });
      await check("Responsive", `${w}px: the apply bar does not hide the page bottom`, 1, async () => {
        await tab(r, "review");
        await r.locator("article.item.warn input[data-action=map]").first().check();
        await r.waitForTimeout(100);
        const bar = await r.$eval("#applybar", (e) => e.getBoundingClientRect().height);
        const pad = await r.evaluate(() => parseFloat(getComputedStyle(document.body).paddingBottom));
        await r.screenshot({ path: `${OUT}/shots/applybar-${w}.png`, fullPage: false });
        await r.click("#apply-cancel");
        return { ok: pad >= bar - 2, detail: `bar ${Math.round(bar)} px, body padding ${pad} px` };
      });
    }
    if (w === 768) {
      await check("Responsive", "768px: the section links are still reachable", 1, async () => r.isVisible(".topnav a[href='#how']"));
    }
    if (w === 1440) {
      await check("Accessibility", "axe: no serious/critical violations on the results", 2, async () => {
        const v = [];
        for (const t of ["review", "updated", "issues"]) {
          await tab(r, t);
          for (const x of await axe(r)) if (["serious", "critical"].includes(x.impact)) v.push(`${t}/${x.id}(${x.n}): ${x.target[0]}`);
        }
        return { ok: !v.length, detail: [...new Set(v)].join("; ") };
      });
      await check("Accessibility", "keyboard focus is visible on buttons", 1, async () => {
        await r.keyboard.press("Tab");
        await r.focus("#sample-btn");
        await r.keyboard.press("Shift+Tab");
        await r.keyboard.press("Tab");
        const style = await r.evaluate(() => {
          const s = getComputedStyle(document.activeElement);
          return `${document.activeElement.id} ${s.outlineStyle} ${s.outlineWidth} ${s.boxShadow}`;
        });
        return { ok: /solid|auto/.test(style) || /rgb/.test(style.split(" ").slice(3).join(" ")), detail: style };
      });
    }
    await r.close();
  }

  // ------------------------------------------------------------- 9. resilience
  await check("Resilience", "no internet: clear message, Run stays disabled", 2, async () => {
    const off = await browser.newContext();
    const page = await off.newPage();
    await page.route(/cdn\.jsdelivr\.net/, (route) => route.abort());
    await page.goto(BASE);
    await page.waitForSelector("#engine.error", { timeout: 30000 });
    await setFiles(page, SAMPLE_P, SAMPLE_F);
    const dis = await page.$eval("#run-btn", (b) => b.disabled);
    const err = (await errorText(page)) + " " + (await page.$eval("#engine-box", (e) => (e.hidden ? "" : e.innerText)).catch(() => ""));
    await page.screenshot({ path: `${OUT}/shots/offline-1366.png` });
    await off.close();
    return { ok: dis && /internet/i.test(err), detail: err.slice(0, 200) };
  });
  await check("Resilience", "pressing the sample button before the engine is ready still works", 1, async () => {
    const fresh = await browser.newContext();
    const page = await fresh.newPage();
    await page.goto(BASE);
    await page.click("#sample-btn");
    await page.waitForSelector(".kpi-num", { timeout: 90000 });
    const k = await kpis(page);
    await fresh.close();
    return { ok: k[0] === 4, detail: k.join() };
  });
  await check("Resilience", "works when opened as a local file (file://)", 2, async () => {
    const page = await newPage();
    await page.goto(pathToFileURL(path.join(ROOT, "docs", "index.html")).href + "#demo");
    await page.waitForSelector(".kpi-num", { timeout: 90000 });
    const k = await kpis(page);
    await page.close();
    return { ok: k.join() === "4,1,4,7,19", detail: k.join() };
  });
  await check("Load", "no console errors during the whole session", 2, async () => {
    const real = consoleErrors.filter((e) => !/ERR_FAILED|net::|404|Failed to load resource/.test(e));
    return { ok: real.length === 0, detail: [...new Set(real)].slice(0, 5).join(" | ") };
  });

  await browser.close();
  server.close();
  python("check_files.py", OUT);
  for (const r of JSON.parse(fs.readFileSync(path.join(OUT, "correctness.json"), "utf8"))) results.push(r);
  const reward = results.reduce((s, r) => s + (r.ok ? r.weight : -r.weight), 0);
  const max = results.reduce((s, r) => s + r.weight, 0);
  const summary = { reward, max, pct: Math.round(((reward + max) / (2 * max)) * 100),
    passed: results.filter((r) => r.ok).length, failed: results.filter((r) => !r.ok).length,
    engine_load_s: loadMs / 1000, sample_run_s: runMs / 1000, minutes: ((Date.now() - tStart) / 60000).toFixed(1) };
  fs.writeFileSync(`${OUT}/score.json`, JSON.stringify({ summary, results }, null, 1));
  console.log(`\nSCORE ${reward} of ${max} (${summary.passed} passed, ${summary.failed} failed) - details in tests/e2e/.out/score.json`);
  process.exit(summary.failed ? 1 : 0);
})().catch((e) => { console.error("EVALUATION STOPPED:", e); process.exit(2); });
