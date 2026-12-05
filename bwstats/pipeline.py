"""Orchestration: crawl -> download (versioned by content hash) -> extract -> warehouse -> export."""

from __future__ import annotations

import hashlib
import logging
import os
import shutil
import tempfile
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path

from . import classify, crawl, extract, store
from .http import PoliteClient

log = logging.getLogger(__name__)


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _raw_path(data_dir: Path, sha: str) -> Path:
    return data_dir / "raw" / sha[:2] / f"{sha}.pdf"


def _tmpfile(data_dir: Path) -> Path:
    tmp_dir = data_dir / "tmp"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(suffix=".pdf", dir=tmp_dir)
    os.close(fd)
    return Path(name)


def clean_tmp(data_dir: Path) -> int:
    """Delete partial downloads left by an interrupted run. Call only while holding the warehouse
    (DuckDB allows one writer, so no other run can be using these files)."""
    stale = list((data_dir / "tmp").glob("*.pdf")) + list(data_dir.glob("tmp*.pdf"))  # second: old layout
    for f in stale:
        f.unlink(missing_ok=True)
    return len(stale)


def _looks_like_pdf(path: Path) -> bool:
    """PDFs start with '%PDF-' (the spec tolerates a little junk before it). Guards against an
    HTML error or login page served with status 200 being stored as a new 'version'."""
    with open(path, "rb") as f:
        return b"%PDF-" in f.read(1024)


def _hash_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _register(con, data_dir: Path, tmp: Path, meta: dict) -> tuple[str, bool]:
    """Move a downloaded file into content-addressed storage and record it. Returns (sha, is_new_version)."""
    sha = _hash_file(tmp)
    dest = _raw_path(data_dir, sha)
    if not dest.exists():
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(tmp), dest)
    else:
        tmp.unlink(missing_ok=True)
    now = _now()
    exists = con.execute("SELECT 1 FROM files WHERE url = ? AND sha256 = ?", [meta["url"], sha]).fetchone()
    if exists:
        con.execute("UPDATE files SET last_seen = ? WHERE url = ? AND sha256 = ?", [now, meta["url"], sha])
        return sha, False
    label = " ".join(filter(None, [meta.get("filename"), meta.get("link_text")]))
    con.execute(
        "INSERT INTO files (url, sha256, filename, link_text, found_on, page_title, series, period, bytes, first_seen, last_seen) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [meta["url"], sha, meta.get("filename"), meta.get("link_text"), meta.get("found_on"),
         meta.get("page_title"), classify.classify_series(label), classify.infer_period(meta.get("filename") or label),
         dest.stat().st_size, now, now],
    )
    return sha, True


def download_all(con, client: PoliteClient, links: list[crawl.FileLink], data_dir: Path) -> dict:
    stats = {"new_versions": 0, "unchanged": 0, "failed": 0}
    for link in links:
        tmp = _tmpfile(data_dir)
        try:
            # Ask the server to skip the body if the file hasn't changed since our last fetch.
            # Without this every weekly run re-downloads every PDF (hours on a slow site).
            state = con.execute("SELECT last_modified, last_sha FROM url_state WHERE url = ?", [link.url]).fetchone()
            headers = {}
            if state and state[0] and state[1] and _raw_path(data_dir, state[1]).exists():
                headers["If-Modified-Since"] = state[0]
            with client.get(link.url, stream=True, headers=headers) as r:
                if r.status_code == 304:
                    tmp.unlink(missing_ok=True)
                    now = _now()
                    con.execute("UPDATE files SET last_seen = ? WHERE url = ? AND sha256 = ?", [now, link.url, state[1]])
                    con.execute("UPDATE url_state SET checked_at = ? WHERE url = ?", [now, link.url])
                    con.execute("INSERT INTO fetches VALUES (?, ?, 'not_modified', ?, NULL)", [link.url, now, state[1]])
                    stats["unchanged"] += 1
                    continue
                last_modified = r.headers.get("Last-Modified")
                with open(tmp, "wb") as f:
                    for chunk in r.iter_content(1 << 16):
                        f.write(chunk)
            if not _looks_like_pdf(tmp):
                raise ValueError(f"not a PDF (Content-Type: {r.headers.get('Content-Type')})")
            sha, is_new = _register(con, data_dir, tmp, asdict(link))
            con.execute(
                "INSERT OR REPLACE INTO url_state VALUES (?, ?, ?, ?)", [link.url, last_modified, sha, _now()])
            status = "new_version" if is_new else "unchanged"
            stats["new_versions" if is_new else "unchanged"] += 1
            con.execute("INSERT INTO fetches VALUES (?, ?, ?, ?, NULL)", [link.url, _now(), status, sha])
        except Exception as exc:
            tmp.unlink(missing_ok=True)
            stats["failed"] += 1
            log.warning("download failed %s: %s", link.url, exc)
            con.execute("INSERT INTO fetches VALUES (?, ?, 'failed', NULL, ?)", [link.url, _now(), str(exc)[:500]])
    return stats


def ingest_dir(con, folder: Path, data_dir: Path) -> dict:
    """Register PDFs already on disk (manual downloads, archives). URL is recorded as
    file://<path relative to folder>, so two different files with the same name in different
    subfolders are not mistaken for versions of one release."""
    stats = {"new_versions": 0, "unchanged": 0, "failed": 0}
    for pdf in sorted(folder.glob("**/*.pdf")):
        tmp = _tmpfile(data_dir)
        shutil.copyfile(pdf, tmp)
        if not _looks_like_pdf(tmp):
            tmp.unlink(missing_ok=True)
            stats["failed"] += 1
            log.warning("not a PDF, skipped: %s", pdf)
            continue
        rel = pdf.relative_to(folder).as_posix()
        meta = {"url": f"file://{rel}", "filename": pdf.name, "link_text": "", "found_on": str(folder), "page_title": ""}
        _, is_new = _register(con, data_dir, tmp, meta)
        stats["new_versions" if is_new else "unchanged"] += 1
    return stats


def extract_pending(con, data_dir: Path, max_pages: int | None = None) -> dict:
    """Extract every stored version that has not been extracted yet (each sha only once)."""
    pending = con.execute(
        "SELECT DISTINCT sha256 FROM files WHERE extracted_at IS NULL "
        "AND sha256 NOT IN (SELECT DISTINCT sha256 FROM files WHERE extracted_at IS NOT NULL)"
    ).fetchall()
    stats = {"extracted": 0, "cells": 0, "errors": 0}
    for (sha,) in pending:
        err, pages, cells = None, None, []
        try:
            cells, pages = extract.extract_cells(str(_raw_path(data_dir, sha)), max_pages=max_pages)
        except Exception as exc:
            err = f"{type(exc).__name__}: {exc}"[:500]
            stats["errors"] += 1
        con.execute("DELETE FROM cells WHERE sha256 = ?", [sha])
        if cells:
            con.executemany(
                "INSERT INTO cells VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [[sha, c.page, c.table_idx, c.row_idx, c.col_idx, c.row_label, c.col_header, c.value_raw, c.value_num]
                 for c in cells])
        con.execute("UPDATE files SET extracted_at = ?, page_count = ?, extract_error = ? WHERE sha256 = ?",
                    [_now(), pages, err, sha])
        stats["extracted"] += 1
        stats["cells"] += len(cells)
    # Copy extraction status to other URLs that point at an already-extracted identical file.
    con.execute("""
        UPDATE files SET extracted_at = s.extracted_at, page_count = s.page_count, extract_error = s.extract_error
        FROM (SELECT sha256, max(extracted_at) AS extracted_at, max(page_count) AS page_count, max(extract_error) AS extract_error
              FROM files WHERE extracted_at IS NOT NULL GROUP BY sha256) s
        WHERE files.sha256 = s.sha256 AND files.extracted_at IS NULL""")
    return stats
