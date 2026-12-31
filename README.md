# Botswana Open Stats

[![Weekly refresh](https://github.com/abiableskit/botswana-open-stats/actions/workflows/refresh.yml/badge.svg)](https://github.com/abiableskit/botswana-open-stats/actions/workflows/refresh.yml)

Project page with charts, checks and how it's built: https://abiableskit.github.io/botswana-open-stats/

Statistics Botswana publishes its releases (CPI, trade, GDP, mining, labour and more) mainly as PDFs. This pipeline turns them into clean, versioned, machine-readable data: Parquet and CSV files that anyone can load into Python, R, Excel or a BI tool.

## What it does

1. **Discover**: crawls statsbots.org.bw politely (it respects robots.txt, waits 1.5 s between requests and retries on errors) and finds every PDF release.
2. **Download and version**: stores each file under its SHA-256 hash. If the publisher quietly revises a release, the new version is kept *and* the old one is preserved, so revisions can be audited.
3. **Extract**: pulls every table into a tidy long format: `page, table, row, column, row label, column header, raw text, parsed number`. The raw text is always kept, so nothing is lost when a number is parsed wrongly.
4. **Classify**: tags each file with a series code (CPI, TRADE, GDP, MINING_INDEX, LABOUR, …) and a reference period (`2026-10`, `2025-Q3`, `2025`).
5. **Publish**: writes `data/open/catalogue.{csv,parquet}`, `file_versions.{csv,parquet}` and `cells/<SERIES>.parquet`.

## Use the data

The weekly workflow commits the checked series to [`published/series/`](published/series). Load any file straight from GitHub:

```python
import pandas as pd, duckdb

URL = "https://raw.githubusercontent.com/abiableskit/botswana-open-stats/main/published/series/"
cpi = pd.read_csv(URL + "cpi_monthly.csv")

duckdb.sql("""
    SELECT month, inflation
    FROM cpi
    WHERE measure = 'all_items'
    ORDER BY month DESC
    LIMIT 3
""").show()
```

| File | One row per | Columns | From | Units |
|---|---|---|---|---|
| `cpi_monthly` | month and measure (latest release) | release, base, month, measure, index, inflation | Jan 2009 | index; inflation in % on a year earlier |
| `cpi_groups` | month and spending group | month, group, index | Jan 2003 | index (Dec 2018 = 100) |
| `cpi_contributions` | month and group | month, group, points | Jan 2020 | percentage points of annual inflation |
| `trade_monthly` | month and measure (latest digest) | release, month, measure, value | Jan 2012 | million pula; imports CIF, exports FOB |
| `trade_exports_by_group` | month and commodity group | release, month, group, value | Jan 2012 | million pula |
| `trade_exports_by_partner` | month and destination | month, partner, value, region | Aug 2016 | million pula; `region` is true for groupings such as SACU |
| `gdp_quarterly` | period and measure (latest release) | release, base, period, measure, value | 2004 | million pula at constant prices; price base in `base` |
| `*_all_vintages` | value as each release printed it | as above | | for revision analysis |
| `*_checks.json`, `revisions*`, `nowcast.json`, `agency_errata.*` | | | | check results, revision analysis, nowcast, errors found in the agency's tables |

Index levels on different bases aren't comparable, and GDP growth should only be computed within one `base`. Recent months are provisional.
The workflow commits only when the tests and every series step have succeeded, so a failed run leaves the previous files in place.

For exact package versions, install from `requirements-lock.txt`.

## API

A small read-only API over the published series, in [`api/`](api). It reads from Postgres and is built to run on
[Neon](https://neon.com), as a Python function next to its database. It isn't live yet. To run it locally you need
[uv](https://docs.astral.sh/uv/) and a Postgres database:

```bash
cd api
export DATABASE_URL=postgresql://...
uv run python load.py                 # replaces the contents of series, observations and errata
uv run uvicorn main:app --reload      # then open http://127.0.0.1:8000/docs
TEST_DATABASE_URL=postgresql://... uv run pytest   # works in its own temporary schema
```

To put it on Neon, set the repository variable `NEON_PROJECT_ID` and the secret `NEON_API_KEY`, then run the `neon-api`
workflow. It tests, loads the data and deploys. After each weekly refresh it reloads the data by itself.

| Endpoint | Returns |
|---|---|
| `/v1/series?topic=cpi` | the available series, with units and date ranges |
| `/v1/series/{id}?from=2020&to=2026-06&as_of=2025-12` | latest values, or with `as_of`, the values as they stood at that release |
| `/v1/series/{id}/revisions/{period}` | every value printed for one period |
| `/v1/errata` | errors found in the agency's tables |
| `/health` | the latest release loaded |

`release` and `as_of` refer to the period a release reports on, not the day it was published. Where one release prints a
period twice, `/revisions` shows both and the other endpoints use the first, as the pipeline does.

Each IP address gets 60 requests a minute (`RATE_LIMIT` changes this). The count is kept separately by each running copy of
the function, so it's a brake on heavy use, not an exact cap. `CLIENT_IP_HEADER` names the header in which the host passes
on the visitor's address; without it, visitors behind the host's proxy may share one limit.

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
   of the twelve group indices (95 months, largest gap under 0.001 index points).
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
digests: 111 monthly releases from June 2016 to October 2026. Each one restates between 13 months and four and a half
years, so the series runs from **January 2012 to October 2026** (178 months). Each digest gives two tables:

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
   exports + re-exports, and balance = exports − imports, and each diamond total must equal its HS codes. 9,481 rows
   were checked: 31 failures from 28 distinct problems, all in the agency's own printing. For example, the March 2017
   digest prints February's balance as 2,488.9 where exports minus imports is 2,472.6, and the February 2026 digest
   prints January 2026 diamond exports as 2,624.6 where its HS codes add up to 2,924.8.
2. **Subtotals.** Every quarter row must equal its three months, and every year row its twelve. 2,660 were checked
   and 14 fail. These include the September 2026 digest's Q1 2026 row, which shows zero exports and freight (wrong in
   the PDF and the Excel alike); the 2021 and Q4 2021 rows of the December 2021 digest, which are about 230 million
   above their months; and an October 2023 "Total 2022" diamonds row that repeats Q4 2022.
3. **Agreement across releases.** 1,947 values are published more than once, and 1,440 of them are revised at some
   point. Trade data are revised routinely as late customs records arrive. The typical month's imports end up 2.1% away
   from their first print, and exports 1.2%. Imports take a median of 24 months to stop changing, and exports 20
   months. A few first prints are far off: May 2020 exports were first printed as 274.6 million and settled at
   3,198.3, and November 2025 exports rose from 3,861.3 to 8,826.8 as late diamond exports arrived. **First prints of
   recent months are provisional; use `trade_all_vintages` to see how far they usually move.**
4. **The agency's own revision table.** Since 2024 each digest's "Table A" reprints the previous digest's figures next
   to the new ones. Its old figures must match what the previous digest printed, and its new figures must match this
   digest's Table 1.0. 84 values were compared across 11 digests, and 2 mismatch: the June 2026 Table A prints the same
   balance (−2,307.9) for both April and May.
5. **The agency's spreadsheets.** 30 workbooks (April 2024 onwards) were compared with their own PDFs: 7,714 values,
   8 mismatches. All 8 are diamond figures in the January and February 2026 digests, where the workbook is right and
   the PDF's diamonds table is wrong (the workbook values match the PDF's own HS codes). The final series matches the
   newest workbook on all 220 values it covers.

Outputs in `data/open/series/`:
- `trade_monthly`: one value per month and measure, from the latest release that prints it.
- `trade_all_vintages`: every value as each release printed it; 37,681 rows from 111 releases.
- `trade_checks.json`: the check report, with every problem found, the rebuilt cells and the dropped uploads.

Each table has the columns `release, month, measure, value`. Measures: `imports_cif, imports_fob, freight, insurance,
domestic_exports, re_exports, total_exports, trade_balance, diamond_imports, diamond_exports, non_diamond_exports`.

What the data shows: diamonds were about 90% of exports from 2017 to 2021. They fell to 69% in 2024, and to 63% in
January–October 2026. Non-diamond exports rose from 5.4 billion pula in 2019 to 20.5 billion in 2025, mostly copper.
Botswana has run a trade deficit in every year since 2023.

### Exports by commodity group and destination

The same run also reads two more tables from each digest:

- **Table 2.2, principal exports by commodity group** (copper, diamonds, machinery, soda ash, meat, live cattle, …).
  Its column headings are printed sideways, so the text layer holds them reversed ("reppoC"), and the set of groups
  changes over the years (copper is absent from 2017 to 2020, after the copper-nickel mines closed). The parser reads
  each digest's own heading. Every row is checked three ways: the groups must add up to the total, the total must equal
  Table 1.0's total exports, and diamonds must equal Table 2.3. Failing rows are left out, and a digest with more than
  a fifth of its rows failing is left out entirely.
- **Table 3.2A, exports by destination** for the digest's own month. A month is kept only if its total row equals
  Table 1.0's total exports. Since mid-2024 the table is printed in percent of total exports; those shares are turned
  into values with Table 1.0's total (listed in `partner_months_from_shares`).

Outputs: `trade_exports_by_group` (`release, month, group, value`) and `trade_exports_by_partner`
(`month, partner, value, region`; `region` marks SACU, the EU, "Rest of the World" and the total row).

## Quarterly GDP

```bash
python -m bwstats gdp              # every quarterly GDP release on the national accounts page
python -m bwstats gdp --offline    # re-parse releases already downloaded
```

The GDP parser reads Table 3 (value added by kind of economic activity at constant prices, million pula) from every
quarterly release: 47 of 50 releases, first prints from 2014-Q2 to 2026-Q3, with history back to 2004. It keeps
agriculture, mining and GDP. Releases up to 2020-Q4 are at 2006 prices and later ones at 2016 prices; the price base is
read from each table's title and stored with every value, and growth is only ever computed within one base.

The quarter a release covers is read from its table, not its link: one 2015 file is named for 2014, and two files
linked as 2022-Q1 and 2022-Q2 actually hold the 2021-Q4 release, so those two quarters have no first print.

Checks:
1. **Quarters add up to the year** in the same table: 1,905 checked, 6 fail by 2–6 million pula (the 2020-Q4
   release's 2019 GDP, and five years in the 2024-Q1 release). They are listed in `agency_errata`.
2. **Agreement across releases** on the same base: 447 values are printed more than once and 311 of them are revised;
   the typical GDP revision is 0.22%.

Outputs: `gdp_quarterly` (latest value per period and measure, with its base), `gdp_all_vintages` (every value as each
release printed it) and `gdp_checks.json`.

## A GDP nowcast from the trade digests

```bash
python -m bwstats nowcast          # reads gdp_all_vintages and trade_all_vintages; writes nowcast.json
```

The trade digest for a quarter's last month comes out weeks before that quarter's GDP release. The nowcast estimates
real GDP growth on a year earlier from the growth of diamond exports, other exports and imports, using each digest as
first printed (not as later revised), so it only uses what a reader had at the time. The method was fixed before
looking at the results: ordinary least squares, refitted every quarter on all earlier quarters (at least 12), so every
back-test error is out of sample. The baseline is "no change": the previous quarter's growth as first published.

Result over 21 test quarters (2020-Q3 to 2026-Q3): a mean absolute error of 5.2 percentage points against 8.2 for "no
change", and closer in 12 of 21 quarters. **The 95% bootstrap interval for the gain (−0.7 to 7.1 points) includes
zero, so the test can't yet tell the nowcast from the baseline.** Leaving out the lockdown quarters gives 4.4 against
6.2. Its inputs are values, not volumes, so diamond prices move them as well as output.

`live` in `nowcast.json` is the estimate for the newest quarter still waiting for its GDP release. It is `null` when GDP
has caught up with the digests, until the digest for the next quarter's last month comes out.

## How far first prints move

```bash
python -m bwstats revisions        # writes revisions_by_month, revisions_by_age and revisions.json
```

Because every version of every value is kept, the pipeline can measure how close a first print is to the value the
month ends up at, and how that gap shrinks with each later release. Only months with 36 months of later releases
count, so recent months can't look settled just because they haven't had time to move.

| Series | Months | Median gap at first print | First prints within 1% | Months until 9 in 10 are within 1% |
|---|---|---|---|---|
| Total exports | 90 | 2.0% | 33% | 9 |
| Imports (CIF) | 90 | 2.4% | 22% | 8 |
| Diamond exports | 89 | 1.6% | 46% | 9 |
| Non-diamond exports | 89 | 5.1% | 8% | 23 |
| CPI inflation rate | 145 | 0 points | 100% | 0 |

Inflation rates are never revised after publication; trade figures routinely are.

## Errors in the agency's own tables

```bash
python -m bwstats errata           # reads the CPI, trade and GDP check reports; writes agency_errata.{csv,json}
```

A dated list of every place where a published table contradicts itself or another table the agency published:
inflation rates the index doesn't support, rows that don't satisfy their identities, subtotals that aren't the sum of
their months or quarters, a revision table that disagrees with the digests it summarises, a PDF that disagrees with its
own spreadsheet. Each entry has the release, table, period, the printed figure, what it should be and what it was
checked against. Rounding is below the checks' tolerances and revisions aren't errors, so neither is listed. The
current list has 144 entries (CPI 12, trade 126, GDP 6).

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
| 1 | **Open-data pipeline** (this repo) | Crawl, version and extract every Statistics Botswana release into Parquet/CSV; CPI parsed into a checked monthly series, with group indices and contributions; merchandise trade (imports, exports, diamonds, commodity groups, destinations) parsed and checked since 2012; quarterly real GDP since 2004; revision analysis and a list of errors in the agency's tables | Working |
| 2 | **Diamond-shock GDP nowcaster** | Estimate quarterly GDP before the official release, from diamond prices, mining output and trade data | First version: trade-only, back-tested (above); needs volumes and mining output |
| 3 | **Diversification map** | Apply Hausmann & Klinger's product-space method to rank non-diamond products Botswana is closest to exporting | Planned |
| 4 | **Public debt tracker** | Track government debt against the statutory ceiling as each budget and debt release lands | Planned |
| 5 | **Barriers to hiring** | Re-analyse the World Bank Enterprise Survey to show which obstacles hold back hiring, by sector | Planned |

Projects 2–4 need more series-specific parsers like the CPI, trade and GDP ones; the mining production index is next.

## Known limits

**Extraction**
- Table extraction is generic: the first row of each table is taken as the header and the first column as the row label. Multi-level headers, tables that continue across pages and merged cells come out flattened or misaligned. That is why series get their own parsers: CPI, trade and GDP have one (above).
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
- Exports by commodity group (Table 2.2) and destination (Table 3.2A) are parsed; imports by group (Table 2.1),
  import origins, mode of transport and transit trade are not. Three digests' Table 2.2 headings aren't understood
  and five are left out for failing the checks, so some years have fewer than twelve checked months. Five months'
  destination tables have no usable total row and are left out.
- Destinations are where goods were shipped, not where they were finally sold: most diamonds go to trading and
  cutting centres (UAE, Belgium, India).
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

**GDP and the nowcast**
- Only agriculture, mining and total GDP at constant prices are kept from Table 3; other industries, current prices
  and the expenditure side are not parsed yet. Three early releases (2013-Q4 and two 2014-Q1 files) aren't read.
- 2022-Q1 and 2022-Q2 have no first print: the files linked under those quarters hold the 2021-Q4 release.
- The nowcast's record is 20 quarters, including the lockdown, and its gain over "no change" isn't statistically
  clear yet. Its inputs are trade values, so diamond price swings move them as well as volumes.

**Classification**
- Series and period come from file names and link text only. Event documents, speeches and unusual names land in `OTHER` or have no period. Fiscal years (`2024/25`) resolve to the first year. Check `catalogue.csv`.

**Crawling and refreshes**
- The crawl is breadth-first and capped at `--max-pages` (400 by default). The site holds more than that, so some releases are only found once the cap is raised.
- The site is slow (often 10–16 s a request) and drops connections; with the 1.5 s politeness delay a first full run takes many hours. Later runs send `If-Modified-Since` and skip unchanged files, so they are much faster.
- Change detection trusts the server's `Last-Modified` date. A file replaced without its date changing is missed until its date moves.
- Only one run can use a warehouse at a time (DuckDB allows a single writer).

**Data use**
- Use of the data is subject to Statistics Botswana's terms of use. Credit them as the source.

## Published series

Every weekly run copies the checked CSV and JSON series to [`published/series/`](published/series/) and commits them, so
they can be read straight from GitHub without running the pipeline.
