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
| 1 | **Open-data pipeline** (this repo) | Crawl, version and extract every Statistics Botswana release into Parquet/CSV | v0.1 working |
| 2 | **Diamond-shock GDP nowcaster** | Estimate quarterly GDP before the official release, from diamond prices, mining output and trade data | Planned |
| 3 | **Diversification map** | Apply Hausmann & Klinger's product-space method to rank non-diamond products Botswana is closest to exporting | Planned |
| 4 | **Public debt tracker** | Track government debt against the statutory ceiling as each budget and debt release lands | Planned |
| 5 | **Barriers to hiring** | Re-analyse the World Bank Enterprise Survey to show which obstacles hold back hiring, by sector | Planned |

Projects 2–4 depend on series-specific parsers (GDP, trade, mining index), the next step for this pipeline.

## Known limits (v0.1)

**Extraction**
- Table extraction is generic: the first row of each table is taken as the header and the first column as the row label. Multi-level headers, tables that continue across pages and merged cells come out flattened or misaligned. Series-specific parsers (CPI and trade first) are the next step.
- Tables printed as images (scanned pages) produce nothing; that needs OCR.
- `value_num` is a best guess. Years in headers parse as numbers, footnote markers (`123*`) and ranges do not parse, and units (P million, %, index points) are not recorded. `value_raw` is always kept so values can be re-parsed.
- A file that fails to extract is not retried automatically.

**Classification**
- Series and period come from file names and link text only. Event documents, speeches and unusual names land in `OTHER` or have no period. Fiscal years (`2024/25`) resolve to the first year. Check `catalogue.csv`.

**Crawling and refreshes**
- The crawl is breadth-first and capped at `--max-pages` (400 by default). The site holds more than that, so some releases are only found once the cap is raised.
- The site is slow (often 10–16 s a request) and drops connections; with the 1.5 s politeness delay a first full run takes many hours. Later runs send `If-Modified-Since` and skip unchanged files, so they are much faster.
- Change detection trusts the server's `Last-Modified` date. A file replaced without its date changing is missed until its date moves.
- Only one run can use a warehouse at a time (DuckDB allows a single writer).

**Data use**
- Use of the data is subject to Statistics Botswana's terms of use. Credit them as the source.
