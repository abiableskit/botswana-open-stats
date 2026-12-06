# Botswana Open Stats

Statistics Botswana publishes its releases (CPI, trade, GDP, mining, labour and more) mainly as PDFs. This pipeline turns them into clean, versioned, machine-readable data: Parquet and CSV files that anyone can load into Python, R, Excel or a BI tool.

## What it does

1. **Discover**: crawls statsbots.org.bw politely (it respects robots.txt, waits 1.5 s between requests and retries on errors) and finds every PDF release.
2. **Download and version**: stores each file under its SHA-256 hash. If the publisher quietly revises a release, the new version is kept *and* the old one is preserved, so revisions can be audited.
3. **Extract**: pulls every table into a tidy long format: `page, table, row, column, row label, column header, raw text, parsed number`. The raw text is always kept, so nothing is lost when a number is parsed wrongly.
4. **Classify**: tags each file with a series code (CPI, TRADE, GDP, MINING_INDEX, LABOUR, …) and a reference period (`2026-10`, `2025-Q3`, `2025`).
5. **Publish**: writes `data/open/catalogue.{csv,parquet}`, `file_versions.{csv,parquet}` and `cells/<SERIES>.parquet`.

## Quick start

```bash
pip install -r requirements.txt
python -m bwstats -v run --max-files 5     # small first test: stops crawling once 5 PDFs are found
python -m bwstats -v run                   # full run
python -m bwstats discover                 # list PDF links only
python -m bwstats ingest path/to/pdfs      # use PDFs you already downloaded
```

Set `BWSTATS_CONTACT=you@example.com` so the site operators can reach you. It is added to the user agent.

## The CPI series: from PDFs to a checked time series

The generic extraction above turns tables into loose cells. For the Consumer Price Index the pipeline goes further:

```bash
python -m bwstats cpi            # every monthly CPI release on the prices archive page
python -m bwstats cpi --limit 6  # the six most recent, for a quick test
```

It downloads every monthly release (versioned like any other file), reads the **CPI by tradeability** table that every
release has carried since 2012 (all items, non-tradeables, domestic and imported tradeables, all tradeables: an index and
an annual inflation rate for each), adds the twelve spending-group indices, their weights and the agency's contribution
table from the newest workbook, and checks the result five independent ways:

1. **Arithmetic**: each published inflation rate must match the published index against a year earlier (within rounding).
2. **Agreement**: each release restates about three years of months, so every restated value must match the other
   releases. Differences are revisions, reported rather than hidden.
3. **The agency's spreadsheets**: since mid-2024 Statistics Botswana also publishes Excel tables. Each release's PDF values
   must be correct roundings of its own workbook, and the final series must match the newest workbook.
4. **Groups add up to the headline**: since the December 2018 base, the all-items index must equal the weighted average
   of the twelve group indices (94 months, largest gap under 0.001 index points).
5. **Contributions add up to inflation**: each group's contribution (weight × change in its index ÷ all-items index a
   year earlier) is recomputed and must sum to the PDF inflation rate; the agency's own contribution table is compared
   group by group.

Outputs in `data/open/series/`: `cpi_monthly` (one value per month and measure, from the latest release),
`cpi_all_vintages` (every value as each release printed it, for revision analysis), `cpi_groups` (the twelve group
indices and all items, monthly since 2003), `cpi_contributions` (percentage points of annual inflation from each group,
recomputed, since 2020) and `cpi_checks.json` (the check report, including the group weights).

The checks have already earned their keep: they caught a decimal-comma typo in one release (`6,0` read as 60%), an index
value inconsistent with its own published inflation rate (printed in 20 releases before it was corrected), an Excel
link on the website that opens the wrong month's tables, and 14 months (October 2021 to July 2023) where the agency's
contribution table doesn't add up to its own inflation rate, by up to 0.28 points. See `cpi_checks.json`.

What the group data shows: in April 2026 transport prices rose 21% in one month; with transport 23.4% of the basket,
that accounts for 5.6 of the 6.7% rise in the all-items index.

## The trade series: monthly imports, exports and diamonds

```bash
python -m bwstats trade            # every monthly trade digest on the trade archive page
python -m bwstats trade --limit 6  # the six most recent, for a quick test
python -m bwstats trade --offline  # re-parse digests already downloaded (no network)
```

The second series-specific parser reads Statistics Botswana's monthly *International Merchandise Trade Statistics*
digests: 110 monthly releases from June 2016 to September 2026. Each one restates between 13 months and four and a half
years, so the series runs from **January 2012 to September 2026** (177 months). Each digest gives two tables:

- **Table 1.0, total merchandise trade:** imports CIF and FOB, freight, insurance, domestic exports, re-exports,
  total exports and the trade balance, with quarter and year subtotals.
- **Table 2.3, diamonds trade:** diamond imports and exports by HS code, from which the pipeline derives
  **non-diamond exports** (total exports minus diamond exports).

All values are in million pula. Imports are CIF (they include freight and insurance) and exports are FOB.

The month a digest reports on is read from its own Table 1.0, not from the link text. The site has combined
digests ("June & July 2023"), file-name typos ("Feruary") and several uploads of one month ("Version 2", "Revised",
`_0` copies). Where one month has several uploads, the later version is kept and the dropped one is listed in the
report.

Trade figures are checked five ways:

1. **Row identities.** Every printed row must satisfy CIF = FOB + freight + insurance, total exports = domestic
   exports + re-exports, and balance = exports − imports, and each diamond total must equal its HS codes. 9,422 rows
   were checked: 31 failures from 28 distinct problems, all in the agency's own printing. For example, the March 2017
   digest prints February's balance as 2,488.9 where exports minus imports is 2,472.6, and the February 2026 digest
   prints January 2026 diamond exports as 2,624.6 where its HS codes add up to 2,924.8.
2. **Subtotals.** Every quarter row must equal its three months, and every year row its twelve. 2,646 were checked
   and 14 fail. These include the September 2026 digest's Q1 2026 row, which shows zero exports and freight (wrong in
   the PDF and the Excel alike); the 2021 and Q4 2021 rows of the December 2021 digest, which are about 230 million
   above their months; and an October 2023 "Total 2022" diamonds row that repeats Q4 2022.
3. **Agreement across releases.** 1,936 values are published more than once, and 1,430 of them are revised at some
   point. Trade data are revised routinely as late customs records arrive. The typical month's imports end up 2.1% away
   from their first print, and exports 1.1%. Imports take a median of 24 months to stop changing, and exports 20
   months. A few first prints are far off: May 2020 exports were first printed as 274.6 million and settled at
   3,198.3, and November 2025 exports rose from 3,861.3 to 8,826.8 as late diamond exports arrived. **First prints of
   recent months are provisional; use `trade_all_vintages` to see how far they usually move.**
4. **The agency's own revision table.** Since 2024 each digest's "Table A" reprints the previous digest's figures next
   to the new ones. Its old figures must match what the previous digest printed, and its new figures must match this
   digest's Table 1.0. 84 values were compared across 11 digests, and 2 mismatch: the June 2026 Table A prints the same
   balance (−2,307.9) for both April and May.
5. **The agency's spreadsheets.** 29 workbooks (April 2024 onwards) were compared with their own PDFs: 7,496 values,
   8 mismatches. All 8 are diamond figures in the January and February 2026 digests, where the workbook is right and
   the PDF's diamonds table is wrong (the workbook values match the PDF's own HS codes). The final series matches the
   newest workbook on all 210 values it covers.

Outputs in `data/open/series/`:
- `trade_monthly`: one value per month and measure, from the latest release that prints it.
- `trade_all_vintages`: every value as each release printed it; 37,442 rows from 110 releases.
- `trade_checks.json`: the check report, with every problem found, the rebuilt cells and the dropped uploads.

Each table has the columns `release, month, measure, value`. Measures: `imports_cif, imports_fob, freight, insurance,
domestic_exports, re_exports, total_exports, trade_balance, diamond_imports, diamond_exports, non_diamond_exports`.

What the data shows: diamonds were about 90% of exports from 2017 to 2021. They fell to 69% in 2024, and to 63% in
January–September 2026. Non-diamond exports rose from 5.4 billion pula in 2019 to 20.5 billion in 2025, mostly copper.
Botswana has run a trade deficit in every year since 2023.

## Query it

```python
import duckdb
duckdb.sql("""
  SELECT period, row_label, col_header, value_num
  FROM read_parquet('data/open/cells/CPI.parquet')
  WHERE row_label ILIKE 'all items%'
  ORDER BY period
""")
```

## Architecture

```
statsbots.org.bw ──crawl──▶ PDF links ──download──▶ data/raw/<sha>.pdf  (content-addressed)
                                                   │
                                     DuckDB warehouse (files, fetches, cells)
                                                   │
                                   views: latest_files, latest_cells
                                                   │
                                     data/open/*.parquet / *.csv
```

`.github/workflows/refresh.yml` runs every Monday, carries the warehouse between runs and uploads the open-data bundle as a build artifact.

## Tests

`pytest -q` spins up a local mock of the site, generates sample PDFs, runs the full pipeline and checks versioning, which means a revised release must create a new version. No internet is needed.

## Why this exists

Statistics Botswana publishes most of its figures only as PDFs, and Botswana is described as "capacity constrained" in
international open-data assessments. Without machine-readable, versioned data, even simple questions are slow to answer:
how is the economy doing since diamond output fell, and what else could Botswana export?

## Roadmap: what this data makes possible

This pipeline is the foundation. Each project below reads its output instead of re-scraping PDFs.

| # | Project | What it does | Status |
|---|---|---|---|
| 1 | **Open-data pipeline** (this repo) | Crawl, version and extract every Statistics Botswana release into Parquet/CSV; CPI parsed into a checked monthly series, with group indices and contributions; merchandise trade (imports, exports, diamonds) parsed and checked since 2012 | Working |
| 2 | **Diamond-shock GDP nowcaster** | Estimate quarterly GDP before the official release, from diamond prices, mining output and trade data | Planned |
| 3 | **Diversification map** | Apply Hausmann & Klinger's product-space method to rank non-diamond products Botswana is closest to exporting | Planned |
| 4 | **Public debt tracker** | Track government debt against the statutory ceiling as each budget and debt release lands | Planned |
| 5 | **Barriers to hiring** | Re-analyse the World Bank Enterprise Survey to show which obstacles hold back hiring, by sector | Planned |

Projects 2–4 need more series-specific parsers like the CPI and trade ones (GDP, mining index); GDP is next.

## Known limits (v0.1)

**Extraction**
- Table extraction is generic: the first row of each table is taken as the header and the first column as the row label. Multi-level headers, tables that continue across pages and merged cells come out flattened or misaligned. That is why series get their own parsers: CPI and trade have one (above); GDP is next.
- Tables printed as images (scanned pages) produce nothing; that needs OCR.
- `value_num` is a best guess. Years in headers parse as numbers, footnote markers (`123*`) and ranges do not parse, and units (P million, %, index points) are not recorded. `value_raw` is always kept so values can be re-parsed.
- A file that fails to extract is not retried automatically.

**CPI series**
- The twelve group indices and contributions come from the newest workbook, which restates their full history; the
  PDFs' own group tables aren't parsed. Regional indices aren't published as a series yet.
- Contributions are recomputed only from January 2020, the first month whose year-earlier index is on the December 2018
  base; before that the group weights and indices don't add up to the headline.
- Index levels on the older bases (September 2006 and September 2016 = 100) differ in scale. Inflation rates are
  comparable throughout; index levels across bases are not.
- Two releases (April and May 2013) print the table as an image. Every month they cover is restated, and checked, in
  other releases, so the series has no gap.
- The Excel cross-check covers the releases since mid-2024 (the agency's spreadsheets start then); older months are covered
  by the arithmetic and agreement checks only.

**Trade series**
- Recent months are provisional. A first print can be far below the settled value (May 2020 exports by a factor of
  11), and months typically keep changing for about two years. Don't treat the last few months as final.
- Only the headline table and the diamonds table are parsed. The commodity-group tables (2.1 and 2.2), trading
  partners, mode of transport and transit trade are not yet published as series; their rotated column headings need
  their own handling.
- Re-exports were 1–2.5 billion pula a year until 2016 and under 0.1 billion since 2018. This looks like a change in
  how re-exports are recorded rather than a real collapse. Total exports are unaffected.
- When a Table 1.0 row is printed with one blank cell (29 cases, all re-exports), the cell is rebuilt from the row's
  identities and listed in `blank_cells_rebuilt`. A row where no single value fits is left out, not guessed.
- Months the agency prints with no year are dated from the table's title span ("January 2017 to November 2019") and
  corrected against its "Total_YYYY" rows. A table with neither would be misdated, but none in the archive is.
- The Excel cross-check covers April 2024 onwards (the agency's workbooks start then). One workbook (February 2026)
  is in pula rather than million pula and is rescaled; the report notes it.
- Where one month has two uploads that are equally recent, the one listed first on the archive page is kept
  (February 2023: two "Revised" files).

**Classification**
- Series and period come from file names and link text only. Event documents, speeches and unusual names land in `OTHER` or have no period. Fiscal years (`2024/25`) resolve to the first year. Check `catalogue.csv`.

**Crawling and refreshes**
- The crawl is breadth-first and capped at `--max-pages` (400 by default). The site holds more than that, so some releases are only found once the cap is raised.
- The site is slow (often 10–16 s a request) and drops connections; with the 1.5 s politeness delay a first full run takes many hours. Later runs send `If-Modified-Since` and skip unchanged files, so they are much faster.
- Change detection trusts the server's `Last-Modified` date. A file replaced without its date changing is missed until its date moves.
- Only one run can use a warehouse at a time (DuckDB allows a single writer).

**Data use**
- Use of the data is subject to Statistics Botswana's terms of use. Credit them as the source.
