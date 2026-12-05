"""DuckDB warehouse with file versioning.

Tables
  files      one row per (url, sha256): every distinct version ever seen
  fetches    one row per download attempt (audit log)
  cells      tidy extracted values, keyed by sha256
Views
  url_state  per URL: Last-Modified and the version served at the last fetch
  latest_files   the version each URL served most recently
  latest_cells   cells from latest_files only, with series and period
"""

from __future__ import annotations

from pathlib import Path

import duckdb

SCHEMA = """
CREATE TABLE IF NOT EXISTS files (
    url TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    filename TEXT,
    link_text TEXT,
    found_on TEXT,
    page_title TEXT,
    series TEXT,
    period TEXT,
    bytes BIGINT,
    page_count INTEGER,
    first_seen TIMESTAMP NOT NULL,
    last_seen TIMESTAMP,
    extracted_at TIMESTAMP,
    extract_error TEXT,
    PRIMARY KEY (url, sha256)
);
CREATE TABLE IF NOT EXISTS fetches (
    url TEXT NOT NULL,
    fetched_at TIMESTAMP NOT NULL,
    status TEXT NOT NULL,
    sha256 TEXT,
    detail TEXT
);
CREATE TABLE IF NOT EXISTS url_state (
    url TEXT PRIMARY KEY,
    last_modified TEXT,   -- the server's Last-Modified header, sent back as If-Modified-Since
    last_sha TEXT,        -- the version the URL served at the last successful fetch
    checked_at TIMESTAMP
);
CREATE TABLE IF NOT EXISTS cells (
    sha256 TEXT NOT NULL,
    page INTEGER, table_idx INTEGER, row_idx INTEGER, col_idx INTEGER,
    row_label TEXT, col_header TEXT, value_raw TEXT, value_num DOUBLE
);
"""

# Warehouses created before last_seen existed: add it and backfill from first_seen.
MIGRATIONS = """
ALTER TABLE files ADD COLUMN IF NOT EXISTS last_seen TIMESTAMP;
UPDATE files SET last_seen = first_seen WHERE last_seen IS NULL;
"""

# "Latest" = the version the URL served most recently. Ordering by first_seen was wrong when a
# publisher reverted a release (A -> B -> A): A was first seen earliest, so B stayed "latest".
VIEWS = """
CREATE OR REPLACE VIEW latest_files AS
    SELECT * EXCLUDE (rn) FROM (
        SELECT *, row_number() OVER (PARTITION BY url ORDER BY last_seen DESC, first_seen DESC) AS rn FROM files
    ) WHERE rn = 1;
CREATE OR REPLACE VIEW latest_cells AS
    SELECT f.series, f.period, f.filename, f.url, c.*
    FROM cells c JOIN latest_files f USING (sha256);
"""


def connect(db_path: str | Path) -> duckdb.DuckDBPyConnection:
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect(str(db_path))
    con.execute(SCHEMA)
    con.execute(MIGRATIONS)
    con.execute(VIEWS)
    return con


def export(con: duckdb.DuckDBPyConnection, out_dir: str | Path) -> list[Path]:
    """Write open-data outputs: Parquet + CSV for the catalogue, and Parquet per series."""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []

    def q(p: Path) -> str:
        return str(p).replace("'", "''")

    for name, sql in {
        "catalogue": "SELECT url, filename, series, period, sha256, bytes, page_count, first_seen, extracted_at, extract_error FROM latest_files ORDER BY series, period",
        "file_versions": "SELECT url, sha256, first_seen, last_seen FROM files ORDER BY url, first_seen",
    }.items():
        for ext, fmt in (("parquet", "PARQUET"), ("csv", "CSV, HEADER")):
            p = out / f"{name}.{ext}"
            con.execute(f"COPY ({sql}) TO '{q(p)}' (FORMAT {fmt})")
            written.append(p)

    series_dir = out / "cells"
    series_dir.mkdir(exist_ok=True)
    for (series,) in con.execute("SELECT DISTINCT series FROM latest_cells ORDER BY 1").fetchall():
        p = series_dir / f"{series}.parquet"
        lit = str(series).replace("'", "''")
        con.execute(
            f"COPY (SELECT * FROM latest_cells WHERE series = '{lit}' "
            f"ORDER BY period, filename, page, table_idx, row_idx, col_idx) TO '{q(p)}' (FORMAT PARQUET)")
        written.append(p)
    return written
