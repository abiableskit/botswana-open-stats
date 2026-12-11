"""Command line: python -m bwstats <command> [options]"""

from __future__ import annotations

import argparse
import json
import logging
import os
from pathlib import Path

from . import crawl, pipeline, store
from .http import PoliteClient

BASE_URL = "https://www.statsbots.org.bw/"


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="bwstats", description="Statistics Botswana PDFs -> versioned open data")
    p.add_argument("--data-dir", default="data", help="where raw PDFs, the DuckDB file and exports live")
    p.add_argument("--base-url", default=BASE_URL)
    p.add_argument("-v", "--verbose", action="store_true")
    sub = p.add_subparsers(dest="cmd", required=True)

    r = sub.add_parser("run", help="crawl, download, extract and export")
    r.add_argument("--max-pages", type=int, default=400, help="HTML pages to crawl at most")
    r.add_argument("--max-files", type=int, default=None, help="limit downloads (useful for a first test)")
    r.add_argument("--delay", type=float, default=1.5, help="seconds between requests")

    c = sub.add_parser("cpi", help="build the checked monthly CPI series from every CPI release")
    c.add_argument("--limit", type=int, default=None, help="only the N most recent releases")
    c.add_argument("--delay", type=float, default=1.5, help="seconds between requests")
    c.add_argument("--offline", action="store_true", help="re-parse releases already downloaded (no network)")

    t = sub.add_parser("trade", help="build the checked monthly merchandise trade series from every trade digest")
    t.add_argument("--limit", type=int, default=None, help="only the N most recent digests")
    t.add_argument("--delay", type=float, default=1.5, help="seconds between requests")
    t.add_argument("--offline", action="store_true", help="re-parse digests already downloaded (no network)")

    g = sub.add_parser("gdp", help="build the checked quarterly real GDP series from every GDP release")
    g.add_argument("--limit", type=int, default=None, help="only the N most recent releases")
    g.add_argument("--delay", type=float, default=1.5, help="seconds between requests")
    g.add_argument("--offline", action="store_true", help="re-parse releases already downloaded (no network)")

    sub.add_parser("revisions", help="how far first prints move: revision paths from every published vintage")
    sub.add_parser("nowcast", help="nowcast real GDP growth from the trade digests, back-tested out of sample")
    sub.add_parser("errata", help="list the errors the checks found in the agency's own tables")

    sub.add_parser("discover", help="only list PDF links found (no downloads)")

    i = sub.add_parser("ingest", help="register PDFs from a local folder, then extract and export")
    i.add_argument("folder")

    sub.add_parser("export", help="re-write Parquet/CSV outputs from the warehouse")

    a = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO if a.verbose else logging.WARNING, format="%(levelname)s %(message)s")

    data_dir = Path(a.data_dir)
    data_dir.mkdir(parents=True, exist_ok=True)
    con = store.connect(data_dir / "bwstats.duckdb")
    try:
        _run(a, con, data_dir)
    finally:
        con.close()


def _run(a, con, data_dir: Path) -> None:
    report: dict = {}
    if a.cmd == "nowcast":
        from . import nowcast
        print(json.dumps(nowcast.run(data_dir / "open" / "series"), indent=2))
        return
    if a.cmd == "errata":
        from . import errata
        print(json.dumps(errata.run(data_dir / "open" / "series"), indent=2))
        return
    if a.cmd == "revisions":
        from . import revisions
        print(json.dumps(revisions.run(data_dir / "open" / "series"), indent=2))
        return
    if a.cmd in ("cpi", "trade", "gdp"):
        from . import cpi, gdp, trade
        pipeline.clean_tmp(data_dir)
        client = None if a.offline else PoliteClient(a.base_url, delay=a.delay, contact=os.environ.get("BWSTATS_CONTACT"))
        series = {"cpi": cpi, "trade": trade, "gdp": gdp}[a.cmd]
        print(json.dumps(series.run(con, client, data_dir, limit=a.limit), indent=2))
        return

    if a.cmd in ("run", "ingest"):
        removed = pipeline.clean_tmp(data_dir)
        if removed:
            logging.info("removed %d partial download(s) from an earlier interrupted run", removed)

    if a.cmd in ("run", "discover"):
        client = PoliteClient(a.base_url, delay=getattr(a, "delay", 1.5), contact=os.environ.get("BWSTATS_CONTACT"))
        links = crawl.discover(client, max_pages=getattr(a, "max_pages", 400), max_files=getattr(a, "max_files", None))
        report["pdf_links_found"] = len(links)
        if a.cmd == "discover":
            for link in links:
                print(link.url)
            return
        if a.max_files:
            links = links[: a.max_files]
        report["download"] = pipeline.download_all(con, client, links, data_dir)
    elif a.cmd == "ingest":
        report["ingest"] = pipeline.ingest_dir(con, Path(a.folder), data_dir)

    if a.cmd in ("run", "ingest"):
        report["extract"] = pipeline.extract_pending(con, data_dir)

    written = store.export(con, data_dir / "open")
    report["exported_files"] = len(written)
    report["warehouse"] = dict(zip(
        ["files", "versions", "cells"],
        con.execute("SELECT (SELECT count(DISTINCT url) FROM files), (SELECT count(*) FROM files), (SELECT count(*) FROM cells)").fetchone()))
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
