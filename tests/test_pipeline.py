"""End-to-end test against a local mock of the Statistics Botswana site (no internet needed)."""

from __future__ import annotations

import functools
import http.server
import json
import os
import threading
import time
from pathlib import Path

import duckdb
import pytest
from reportlab.lib.pagesizes import A4
from reportlab.platypus import SimpleDocTemplate, Table, TableStyle

from bwstats import classify, extract
from bwstats.__main__ import main


def make_pdf(path: Path, rows: list[list[str]]) -> None:
    doc = SimpleDocTemplate(str(path), pagesize=A4)
    t = Table(rows)
    t.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.5, "black")]))
    doc.build([t])


CPI_ROWS = [["Group", "Weight", "Oct 2025", "Oct 2026"],
            ["Food", "12.6", "140.2", "149.1"],
            ["Transport", "23.0", "151.7", "(1,953.1)"],
            ["All items", "100", "145.0", "6.2%"]]
TRADE_ROWS = [["Month", "Imports (P million)", "Exports (P million)"],
              ["September 2026", "6,396.1", "4,635.1"]]


@pytest.fixture()
def site(tmp_path: Path):
    root = tmp_path / "site"
    files = root / "sites" / "default" / "files"
    files.mkdir(parents=True)
    make_pdf(files / "Consumer Price Index October 2026.pdf", CPI_ROWS)
    make_pdf(files / "International Merchandise Trade Statistics Monthly Digest-September 2026.pdf", TRADE_ROWS)
    (root / "robots.txt").write_text("User-agent: *\nDisallow: /admin/\n")
    (root / "index.html").write_text('<a href="/statistics-by-sector">Sectors</a><a href="/admin/x">x</a>')
    (root / "statistics-by-sector").mkdir()
    (root / "statistics-by-sector" / "index.html").write_text(
        '<h2><a href="/cpi-oct-2026">CPI</a></h2><a href="/statistics-by-sector?page=1">next</a>')
    (root / "cpi-oct-2026").mkdir()
    (root / "cpi-oct-2026" / "index.html").write_text(
        '<title>CPI October 2026</title>'
        '<a href="/sites/default/files/Consumer%20Price%20Index%20October%202026.pdf">Download</a>'
        '<a href="/sites/default/files/International%20Merchandise%20Trade%20Statistics%20Monthly%20Digest-September%202026.pdf">Trade</a>'
        '<a href="https://example.org/other.pdf">offsite</a>')

    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(root))
    handler.log_message = lambda *a, **k: None
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}/", files
    srv.shutdown()


def run(base: str, data: Path, capsys, *extra: str) -> dict:
    main(["--data-dir", str(data), "--base-url", base, "run", "--delay", "0", *extra])
    return json.loads(capsys.readouterr().out)


def touch_later(path: Path, seconds: int) -> None:
    """Last-Modified has one-second resolution; a real revision happens days later."""
    t = time.time() + seconds
    os.utime(path, (t, t))


def test_end_to_end_and_versioning(site, tmp_path, capsys):
    base, files = site
    data = tmp_path / "data"

    r1 = run(base, data, capsys)
    assert r1["pdf_links_found"] == 2  # off-site PDF ignored
    assert r1["download"] == {"new_versions": 2, "unchanged": 0, "failed": 0}
    assert r1["extract"]["errors"] == 0 and r1["extract"]["cells"] > 0

    con = duckdb.connect(str(data / "bwstats.duckdb"), read_only=True)
    meta = dict(con.execute("SELECT series, period FROM latest_files").fetchall())
    assert meta == {"CPI": "2026-10", "TRADE": "2026-09"}
    val = con.execute("SELECT value_num FROM latest_cells WHERE series='TRADE' AND col_header LIKE 'Exports%'").fetchone()[0]
    assert val == pytest.approx(4635.1)
    neg = con.execute("SELECT value_num FROM latest_cells WHERE value_raw='(1,953.1)'").fetchone()[0]
    assert neg == pytest.approx(-1953.1)
    con.close()
    assert (data / "open" / "catalogue.csv").exists()
    assert (data / "open" / "cells" / "CPI.parquet").exists()

    # Second run, nothing changed -> no new versions, nothing re-extracted, and the server
    # answered 304 Not Modified, so the PDFs were not downloaded again.
    r2 = run(base, data, capsys)
    assert r2["download"]["unchanged"] == 2 and r2["extract"]["extracted"] == 0
    con = duckdb.connect(str(data / "bwstats.duckdb"), read_only=True)
    assert con.execute("SELECT count(*) FROM fetches WHERE status = 'not_modified'").fetchone()[0] == 2
    con.close()

    # Publisher silently revises the CPI release -> a new version is kept, old one preserved.
    revised = [row[:] for row in CPI_ROWS]
    revised[1][3] = "150.0"
    make_pdf(files / "Consumer Price Index October 2026.pdf", revised)
    touch_later(files / "Consumer Price Index October 2026.pdf", 10)
    r3 = run(base, data, capsys)
    assert r3["download"]["new_versions"] == 1 and r3["warehouse"]["versions"] == 3
    con = duckdb.connect(str(data / "bwstats.duckdb"), read_only=True)
    assert con.execute("SELECT value_raw FROM latest_cells WHERE row_label='Food' AND col_header='Oct 2026'").fetchone()[0] == "150.0"
    assert con.execute("SELECT count(*) FROM files WHERE series='CPI'").fetchone()[0] == 2


@pytest.mark.parametrize("raw,expected", [
    ("1,234.5", 1234.5), ("(12.0)", -12.0), ("P67,538.5", 67538.5), ("6.2%", 6.2),
    ("-", None), ("..", None), ("Food", None), ("−3.1", -3.1)])
def test_parse_number(raw, expected):
    assert extract.parse_number(raw) == expected


@pytest.mark.parametrize("name,series,period", [
    ("Consumer Price Index October 2026.pdf", "CPI", "2026-10"),
    ("Gross Domestic Product Q3 2025.pdf", "GDP", "2025-Q3"),
    ("Publication Catalogue January-December 2025.pdf", "CATALOGUE", "2025"),
    ("Quarterly Multi-Topic Survey Labour Force Q2 2024.pdf", "LABOUR", "2024-Q2"),
    ("Transport & Infrastructure Statistics Report 2025.pdf", "TRANSPORT", "2025"),
])
def test_classify(name, series, period):
    assert classify.classify_series(name) == series
    assert classify.infer_period(name) == period


CPI = "Consumer Price Index October 2026.pdf"


def latest_food(data: Path) -> str:
    con = duckdb.connect(str(data / "bwstats.duckdb"), read_only=True)
    try:
        return con.execute(
            "SELECT value_raw FROM latest_cells WHERE row_label='Food' AND col_header='Oct 2026'").fetchone()[0]
    finally:
        con.close()


def test_revert_to_earlier_version_becomes_latest(site, tmp_path, capsys):
    """A -> B -> A: the URL now serves A again, so A must be 'latest' (it used to stay B)."""
    base, files = site
    data = tmp_path / "data"
    original = (files / CPI).read_bytes()
    run(base, data, capsys)

    revised = [row[:] for row in CPI_ROWS]
    revised[1][3] = "150.0"
    make_pdf(files / CPI, revised)
    touch_later(files / CPI, 10)
    run(base, data, capsys)
    assert latest_food(data) == "150.0"

    (files / CPI).write_bytes(original)
    touch_later(files / CPI, 20)
    r = run(base, data, capsys)
    assert r["download"]["new_versions"] == 0  # A is already stored
    assert latest_food(data) == "149.1"


def test_html_served_as_pdf_is_not_stored(site, tmp_path, capsys):
    base, files = site
    data = tmp_path / "data"
    (files / CPI).write_text("<html><body>Site under maintenance</body></html>")
    r = run(base, data, capsys)
    assert r["download"] == {"new_versions": 1, "unchanged": 0, "failed": 1}
    con = duckdb.connect(str(data / "bwstats.duckdb"), read_only=True)
    assert con.execute("SELECT count(*) FROM files WHERE series = 'CPI'").fetchone()[0] == 0
    assert "not a PDF" in con.execute("SELECT detail FROM fetches WHERE status = 'failed'").fetchone()[0]
    con.close()


def test_max_files_stops_the_crawl_early(site):
    """It used to crawl every page (400 by default) before applying --max-files."""
    from bwstats import crawl
    from bwstats.http import PoliteClient
    base, _ = site
    visits = []

    class Counting(PoliteClient):
        def get(self, url, **kw):
            visits.append(url)
            return super().get(url, **kw)

    crawl.discover(Counting(base, delay=0))
    full = len(visits)
    visits.clear()
    links = crawl.discover(Counting(base, delay=0), max_files=1)
    assert links and len(visits) < full
    assert not any("page=1" in v for v in visits)  # never went on to the next listing page


def test_partial_downloads_from_interrupted_run_are_removed(site, tmp_path, capsys):
    base, _ = site
    data = tmp_path / "data"
    (data / "tmp").mkdir(parents=True)
    (data / "tmp" / "tmpabc.pdf").write_bytes(b"%PDF-partial")
    (data / "tmpold.pdf").write_bytes(b"%PDF-partial")  # location used by earlier versions
    run(base, data, capsys)
    assert not list((data / "tmp").glob("*.pdf")) and not list(data.glob("tmp*.pdf"))


def test_ingest_keeps_same_named_files_in_different_folders_apart(tmp_path, capsys):
    src = tmp_path / "pdfs"
    for sub, value in (("2025", "1.0"), ("2026", "2.0")):
        (src / sub).mkdir(parents=True)
        make_pdf(src / sub / "report.pdf", [["a", "b"], ["x", value]])
    main(["--data-dir", str(tmp_path / "data"), "ingest", str(src)])
    out = json.loads(capsys.readouterr().out)
    assert out["ingest"]["new_versions"] == 2 and out["warehouse"]["files"] == 2


def test_old_warehouse_is_migrated(tmp_path):
    """A warehouse made before last_seen existed opens and gets the column backfilled."""
    from bwstats import store
    db = tmp_path / "old.duckdb"
    con = duckdb.connect(str(db))
    con.execute("CREATE TABLE files (url TEXT NOT NULL, sha256 TEXT NOT NULL, filename TEXT, link_text TEXT, "
                "found_on TEXT, page_title TEXT, series TEXT, period TEXT, bytes BIGINT, page_count INTEGER, "
                "first_seen TIMESTAMP NOT NULL, extracted_at TIMESTAMP, extract_error TEXT, PRIMARY KEY (url, sha256))")
    con.execute("CREATE VIEW latest_files AS SELECT * FROM files")
    con.execute("INSERT INTO files (url, sha256, first_seen) VALUES ('u', 's', TIMESTAMP '2025-01-01')")
    con.close()
    con = store.connect(db)
    assert con.execute("SELECT last_seen FROM latest_files").fetchone()[0].year == 2025
    con.close()


def test_relative_junk_links_are_not_crawled():
    from bwstats import crawl
    assert crawl.SKIP_SEGMENTS.intersection("/document-groups/terms-use".split("/"))
    assert not crawl.SKIP_SEGMENTS.intersection("/publication-by-sector/782".split("/"))
