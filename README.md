# Product Catalogue Updater

Automated update of the e-commerce **Product Excel** from a **Farmer Extract Excel**, available as a **web app** (no installation) and as a **command-line tool** for scheduled runs. Both use the same Python engine.

| Field | Rule |
|---|---|
| Sale Price | overwritten with the farmer *Sale Price* |
| MRP | overwritten with the farmer *MRP* |
| Stock | existing stock **+ delivered quantity**, counted in sellable packs of the matched variant |
| Every other cell | left exactly as it was (checked automatically: only the updated cells differ from the original) |

Products are matched by name even when spelling, wording, word order or language differ. Rows the tool is not sure about go to **manual review**, and products that are not in the catalogue go to an **unmatched / new** list. The tool never guesses silently.

![Results page of the web app](docs/screenshots/results.png)

---

## 1. Quick start

**Web app (recommended for a first look, nothing to install)**

1. Open `docs/index.html` in Chrome or Edge. Or run `./run.sh web` (`run.bat web` on Windows), which serves it at http://localhost:8765.
2. Click **“Run with the assignment's sample files”**, or drop your own two Excel files.
3. Check the results, decide the review items, and download the updated Excel.

The page needs internet only once, to download the Python runtime (about 10 MB, then cached). Your Excel files never leave the computer: the engine runs inside the browser.

**Command line (for automation)**

```bash
./run.sh                 # macOS / Linux: creates .venv on first run, processes input/*product* + input/*farmer*
run.bat                  # Windows
```

## 2. Deliverables

| What | Where |
|---|---|
| Updated Product Excel | `output/Product Details XL - Updated.xlsx` (changed cells highlighted in yellow) |
| Run report | `output/Update Report.xlsx`: Summary, Updated Products, Manual Review, Unmatched Products, Match Details, Data Issues |
| Review decisions template | `output/review_decisions.csv` |
| Web app | `docs/index.html` (one self-contained page, built from `web/`) |
| Source code | `catalog_sync/` (Python package), `web/` (web app), `config.toml`, `tests/` |
| Documentation | this file |

## 3. Result on the supplied files

| Farmer product | Result | Catalogue row | Change |
|---|---|---|---|
| Palak | Updated | 89 *Palak / Spinach - Natural* | price 29→29, MRP 30→30, stock 990 + 45 = **1035** |
| Yellow Capsicum | Updated | 517 *Yellow Capsicum - Natural*, **250 g** variant | price 69→**55**, MRP 70→**55**, stock 0 + 8 = **8** (2 kg ÷ 0.25 kg) |
| Raw Banana | Updated | 527 *Raw Banana (For Curry) - Natural* | price 25→**21**, MRP 25→25, stock 1 + 4 = **5** |
| Papaya | Updated | 522 *Papaya* (950–1050 g piece) | price 55→55, MRP 55→55, stock 3 + 5 = **8** |
| Rose Apple | **Manual review** | *Rose Apple/Panneer - Natural* | Farmer sells **250 g** packs, catalogue only has 500 g and 1 kg. The farmer price (₹45) is for 250 g, so it is not written onto a 500 g variant automatically. If a person approves the 500 g variant, the price is converted to ₹90 / MRP ₹100 (same price per kg) and the page shows this **before** applying. |
| Cauliflower, 1 pc | Unmatched / new | – | not in the catalogue |
| Lettuce Green | Unmatched / new | – | not in the catalogue (correctly **not** matched to *Green Grapes*) |
| Mint Leaves | Unmatched / new | – | not in the catalogue (correctly **not** matched to *Mango Leaves*) |
| Beetroot Ooty | Unmatched / new | – | only a beetroot **drink** exists (*Kanji Traditional Drink (Beetroot)*), which the tool rejects |

4 updated, 7 cells changed, 1 for review, 4 new products. The run also found **19 data issues** in the input files. They are reported only and never changed: 10 duplicate `product_id`s, 1 duplicate `item_code`, 2 products with sale price > MRP, a missing Brand, a unit written as `250gm`, and both files being `.xlsx` workbooks saved with an `.xls` extension.

## 4. The web app

| Step | What you see |
|---|---|
| Upload | Two drop zones (drag both files at once and they are sorted by name), a swap button, and settings for the stock rule and the price safety limit. Files put in the wrong slots are recognised (**Swap the files and run**). If a column name is not recognised, the page asks which column is which. |
| Results | Counters for updated / review / new / changed cells / data issues, then one card per product with **old → new** values and how the stock was calculated. |
| Review | Each review item shows why it was held back and, for every possible choice, exactly what it will write (*Will write: sale price ₹145 → ₹90 · MRP ₹150 → ₹100 · stock 0 + 4 = 4*). The preview is computed by the same code as the real run. You can also search the whole catalogue from a card. Long lists (150 rows) get a name filter, filters by reason and paging. Click **Apply and run again** and the row updates. Decisions are remembered, can be undone, and can be exported as `manual_mappings.csv` for the command line. |
| Download | The updated Product Excel, the Update Report and the review template. These are the same files the command line writes. |
| Try the matcher | Type any name (`kacha kela`, `Capsicam Yelow`, `rose aple 500g`, `Beetroot`) and see the score, the candidates and the reasons. |

| An updated product | A review item | The matcher explained |
|---|---|---|
| ![Updated product card](docs/screenshots/updated-card.png) | ![Review card](docs/screenshots/review-card.png) | ![Try the matcher](docs/screenshots/try.png) |

**How it runs:** the page loads [Pyodide](https://pyodide.org) (CPython compiled to WebAssembly) and runs the unchanged `catalog_sync` package in a background worker. RapidFuzz is a C++ library that Pyodide does not have, so `catalog_sync/fuzzy.py` contains a pure-Python version of the same formulas. A test checks on 5,000 word pairs that both give identical numbers, and another test checks that the whole result is identical. The Excel file downloaded from the web app was compared cell by cell with the command-line output, and they are the same.

`python web/build.py` rebuilds `docs/index.html` after a change. A test fails if the page is out of date.

## 5. Command line

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python -m catalog_sync --products "input/Product Details XL.xls" \
                                 --farmer   "input/Farmer Extract XL.xls" --output-dir output
```

Useful options: `--dry-run` (show results, write nothing), `--stock-mode raw` (add delivered quantity as-is), `--config my.toml`, `--mappings file.csv`, `--help`.

**Next delivery:** drop the new farmer file in `input/` (and use the latest updated catalogue as the product file), then run again. Input files are never modified.

## 6. Approach

```mermaid
flowchart LR
    A[Read both files<br/>find sheet, header row,<br/>columns by name] --> B[Clean + validate<br/>numbers, units, blanks]
    B --> C[Normalise names<br/>synonyms, plurals,<br/>noise words, Hindi]
    C --> D[Score candidates<br/>0-100]
    D --> E{Decision}
    E -->|sure| F[Pick variant<br/>by pack size]
    E -->|unsure| R[Manual review]
    E -->|no match| U[Unmatched / new]
    F --> V{Value checks}
    V -->|ok| W[Update 3 cells]
    V -->|suspicious| R
```

### 6.1 Intelligent product matching

1. **Normalise both names.** Lower-case. A name written only in Hindi script is read in English letters (`पालक → palak`, `कच्चा केला → kachcha kela`); the Hindi part of a mixed catalogue name is kept as one more alias (`Milk (देसी गाय दूध)` is also found as `दूध`). Remove pack sizes (`1 pc`, `450-550 gm`) and words that do not name the product (`Natural`, `Organic`, `Fresh`, `(Tue-Fri)`, refund notes). Make plurals singular (`Leaves → leaf`, `Tomatoes → tomato`). Apply synonyms from `config.toml` (`Palak → spinach`, `Shimla Mirch → capsicum`, `Kacha Kela → raw banana`, …), in any word order (`kela kacha` too). A name with `/` becomes several aliases (`Rose Apple/Panneer` → `rose apple`, `panneer`). Words in brackets or after ` - ` count half (`Raw Banana (For Curry)`).
2. **Find candidates** through a word index that tolerates typos. Words of 5–8 letters may have 1 typo and longer words 2. A swap of two letters counts as one typo, so `Capsicam`, `Yelow` and `apneer` still match. Words spelt the way they sound also count, at the lowest accepted similarity: a sound key treats c/k/q, ph/f, z/s, w/v, double letters and Hindi transliteration pairs (dh/d, aa/a, ee/i, oo/u) alike, so `aple`, `capsikam`, `dhania` and `mung` are found, while `red`/`rod`, `lime`/`line` and `onion`/`union` stay different.
3. **Score each candidate from 0 to 100.**
   * The same set of core words in any order (`Capsicum Yellow` = `Yellow Capsicum`) scores **100**.
   * Otherwise the score is 55 % share of farmer words found + 30 % share of catalogue words found + 15 % whole-name similarity. Words are weighted by rarity (IDF), so `mint` counts much more than `leaves`.
   * A different category family (*Vegetables* vs *Ready to Eat*) costs 15 points. A different product form (*drink, powder, pickle, flower, …*) costs 10 points per word.
4. **Decide.**
   * Score ≥ 85 and at least 8 points ahead of the next product: matched.
   * Score 60–85, two products too close, or the catalogue listing the same product twice: **manual review**.
   * Also review when a farmer name with several names (`rava/suji corn native`) matches one product through a short part (`rava`), while another product contains more of its words.
   * Score below 60: **unmatched / new product**.
5. **Choose the variant by pack size.** Farmer `Pack Size × Unit` is compared with the catalogue `quantity + unit`, or with a weight written in the variant name (`950 - 1050 gm`). Example: 0.25 kg selects the 250 g row. If the Pack Size cell is empty, a size written in the name (`Yellow Capsicum 250g`) is used. If no variant fits, the row goes to review.

### 6.2 Updating values
* **Stock is counted in packs.** The catalogue stock of a 250 g variant counts 250 g packs, so 2 kg delivered adds 2 ÷ 0.25 = **8**. This is what the extract's own *Count of Pack* column calculates. The tool recalculates that formula and checks that it agrees. For pack size 1 the result equals the delivered quantity. Use `stock_mode = "raw"` (or the web setting) to add the delivered number as-is.
* **Prices follow the pack size.** Farmer prices are per farmer pack. Automatic updates only use a variant with the same pack size. When a person maps a product to a variant of another size, Sale Price and MRP are converted so the price per kg stays the same (₹45 per 250 g → ₹90 per 500 g), and the note says so.
* Before anything is written, these cases go to **manual review**: Sale Price > MRP, a price change above 50 %, a delivery that is not a whole number of packs, and non-numeric or negative values.
* When several farmer rows point at the same product, their quantities are added together. If their prices disagree, all of them go to review.
* Only the three target cells are written, into a copy of the original workbook. Formatting, column widths and filters are preserved. Writes are atomic (temp file + rename).

### 6.3 Missing values and inconsistencies

| Situation | Behaviour |
|---|---|
| File named `.xls` but really `.xlsx`; real `.xls`; `.csv` | format detected from file content |
| Header not on row 1, extra or moved columns, renamed headers (`Delivered Qty`, `Qty Delivered`, `Selling Price`, `M.R.P. (Rs)`, `UOM`) | header row and columns found by name aliases, in any word order and typo tolerant |
| A column name the tool does not know | command line: the message names the columns found and the `config.toml` section; web app: pick the column from a list and run |
| Product file and farmer file swapped | recognised; the web app offers **Swap the files and run** |
| Blank Sale Price / MRP | existing value kept, noted in report |
| Blank Delivered Qty | stock unchanged, noted |
| Blank Pack Size | size written in the product name, else the catalogue pack size, or 1 for piece/bundle items |
| `₹29`, `Rs. 1,250/-`, `"45"` | read as numbers |
| `abc`, negative numbers, formulas without values | row sent to review |
| Empty rows / row without a product name | ignored / reported as skipped |
| Duplicate IDs, sale price > MRP, odd units, missing cells in the catalogue | listed in *Data Issues* (never changed) |
| Output file open in Excel | clear message instead of a crash |

### 6.4 Manual review loop (minimal manual work)
* **Web app:** choose the right variant (or *new product* / *skip*) on the review card and click **Apply and run again**. The decision is remembered for later runs.
* **Command line:** fill `action` in `output/review_decisions.csv` (`map` + `item_code`, `new` or `skip`), save it as `manual_mappings.csv` in the project folder and run again. Fill the optional `farmer_row` column to apply a decision to that farmer row only. Decisions are reused on every later run, so each product needs to be reviewed only once.

## 7. Reusability
Everything that may change lives in `config.toml`, so no code changes are needed:
* column-name aliases for both files
* synonyms and local names (Hindi / regional)
* noise words, product-form words, category families
* thresholds, price-change limit, stock mode, highlight colour

## 8. Tools
* **Python 3.10+**
* **openpyxl**: reads and writes Excel while keeping formatting
* **RapidFuzz**: fast fuzzy string similarity (Indel ratio, OSA edit distance), with an identical pure-Python fallback for the browser
* **Pyodide**: runs the Python engine inside the browser for the web app (plain HTML, CSS and JavaScript, no framework)
* **pytest** and **ruff**: tests and lint
* AI pair-programming assistant (Claude) used for drafting and reviewing; all results verified with tests

## 9. Tests
```bash
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m pytest -q        # 100 tests
```
* **Text rules:** cleaning, plurals, synonyms, numbers, pack sizes.
* **Matching against the real catalogue:** spelling mistakes, word order, synonyms, variant choice, and traps (Beetroot vs Beetroot drink, Lettuce Green vs Green Grapes, Mint Leaves vs Mango Leaves).
* **End-to-end:** the exact expected result for the supplied files, and a cell-by-cell check that only the 7 updated cells differ from the original.
* **A deliberately messy farmer file:** title rows above the header, renamed columns, `₹` prices, blanks, duplicates, Sale Price > MRP, a price jump, a row without a name.
* **Robustness:** every catalogue product name, with random typos and shuffled word order, must never be matched to a *different* product. Across 10 random seeds and 9,400 lookups there are **0 wrong matches**, and 58 % are matched automatically (the rest go to review, which is allowed). Uncertain cases go to review instead.
* **Web app:** the pure-Python similarity functions equal RapidFuzz on 5,000 word pairs; the web JSON result equals the command-line result; the built page is up to date.

### End-user checks in a real browser (`tests/e2e/`)
A script uses the web app the way a person would and scores it. Each check adds its weight when it passes and subtracts it when it fails.

```bash
cd tests/e2e && npm install && npx playwright-core install chromium && npm run check
# SCORE 132 of 132 (87 passed, 0 failed)
```

* **77 browser checks:**
  * the sample run, the review → apply → undo flow, and the preview equalling what is written
  * downloads, settings, saved decisions, and the matcher demo
  * messy, CSV, swapped, corrupt and empty files, unknown columns, and a 150-row delivery
  * phone, tablet and desktop widths (no sideways scrolling, touch target sizes)
  * accessibility with axe-core (no serious or critical findings), keyboard use
  * no internet, opening the page as a local file, and console errors
* **10 file checks:** the downloaded Excel is compared cell by cell with the input and with the command-line output. Only Sale Price, MRP and Stock may differ, and every change must be highlighted.

The web app was improved in rounds. Each round ran these checks and had an independent reviewer use the page as a first-time user; the problems found were then fixed. In the first round 49 of 63 checks passed; now all 87 pass. Fixes included converting prices to the chosen pack size, header names in any word order, swap detection, column pickers, sound-alike spelling, filters for long review lists, and phone layouts. The second reviewer scored the page +22 (27 good, 8 confusing, 5 wrong); after the fixes all 13 of those items scored good (+39). Those fixes: weight packs for a per-piece product go to review, a decision can be saved for one farmer row (`farmer_row` column in `manual_mappings.csv`) to settle two rows for one product, Hindi script names, synonyms in any word order, a "keep the current MRP" choice when the farmer file has no MRP column, and turning off downloads while results are out of date.

## 10. Assumptions
* *Cost Price* is per unit (per kg / piece). It is used only for a loss warning (sale price below the cost of one pack).
* A farmer product with no matching pack size is **not** forced onto another variant, because the price is per pack (see Rose Apple). If a person chooses another variant, prices are converted at the same price per kg.
* Catalogue items in the "Not Used" category are still matched, because the category does not say they are inactive.

## 11. Project layout
```
catalog_sync/
  cli.py        command line, auto-finds files in input/
  pipeline.py   run(): read → match → validate → write
  excel_io.py   format detection, header/column detection, safe save
  records.py    typed rows + data-quality checks
  text.py       normalisation, synonyms, units, number parsing
  matcher.py    candidate search, scoring, decision, variant choice
  fuzzy.py      string similarity (RapidFuzz or identical pure Python)
  report.py     Update Report workbook
  web.py        JSON interface used by the web app
web/            web app source: index.html, style.css, app.js, worker.js, build.py, vendor/ (openpyxl wheels)
docs/           built web app (index.html) and screenshots
config.toml           all settings
manual_mappings.csv   reviewer decisions (starts empty)
input/  output/
tests/          pytest suite; tests/e2e/ = end-user checks in a real browser (Node + Playwright)
```
