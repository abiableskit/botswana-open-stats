"""Discover publication pages and PDF links on the Statistics Botswana site.

The crawler does not depend on CSS classes (the site is a Drupal install whose
markup can change). It walks same-site HTML links breadth-first from a set of
seed pages, follows ?page=N pagination, and records every link ending in .pdf
together with the page it was found on and the link text.
"""

from __future__ import annotations

import logging
from collections import deque
from dataclasses import dataclass
from urllib.parse import unquote, urldefrag, urljoin, urlparse

from bs4 import BeautifulSoup

from .http import PoliteClient

log = logging.getLogger(__name__)

DEFAULT_SEEDS = [
    "/",
    "/statistics-by-sector",
    "/sector/other",
]

# Paths that never lead to publications; skipping them keeps the crawl small.
SKIP_PREFIXES = ("/user", "/search", "/contact", "/terms-use", "/admin", "/node/add", "/filter")
# The site also has relative links such as href="terms-use", which resolve under every section
# (/document-groups/terms-use, ...) and all return 404. Skip those path segments wherever they appear.
SKIP_SEGMENTS = {"user", "search", "contact", "terms-use", "admin", "filter"}
SKIP_EXT = (".jpg", ".jpeg", ".png", ".gif", ".svg", ".zip", ".doc", ".docx", ".css", ".js")


@dataclass(frozen=True)
class FileLink:
    url: str
    filename: str
    link_text: str
    found_on: str
    page_title: str


def _clean(url: str) -> str:
    return urldefrag(url)[0]


def discover(client: PoliteClient, seeds: list[str] | None = None, max_pages: int = 400,
             max_files: int | None = None) -> list[FileLink]:
    """Crawl breadth-first. With max_files, stop as soon as that many PDF links are known,
    so a small test run doesn't first crawl hundreds of pages."""
    seeds = seeds or DEFAULT_SEEDS
    queue = deque(_clean(urljoin(client.base_url, s)) for s in seeds)
    seen_pages: set[str] = set()
    files: dict[str, FileLink] = {}

    while queue and len(seen_pages) < max_pages and not (max_files and len(files) >= max_files):
        url = queue.popleft()
        if url in seen_pages:
            continue
        seen_pages.add(url)
        try:
            resp = client.get(url)
        except Exception as exc:  # keep crawling past one bad page
            log.warning("skip %s: %s", url, exc)
            continue
        if "html" not in resp.headers.get("Content-Type", "html"):
            continue

        soup = BeautifulSoup(resp.text, "html.parser")
        title = (soup.title.get_text(strip=True) if soup.title else "")[:300]

        for a in soup.find_all("a", href=True):
            href = _clean(urljoin(url, a["href"]))
            if not client.same_site(href):
                continue
            path = urlparse(href).path.lower()
            if path.endswith(".pdf"):
                if href not in files:
                    files[href] = FileLink(
                        url=href,
                        filename=unquote(path.rsplit("/", 1)[-1]),
                        link_text=a.get_text(" ", strip=True)[:300],
                        found_on=url,
                        page_title=title,
                    )
                continue
            if (path.startswith(SKIP_PREFIXES) or path.endswith(SKIP_EXT) or "/sites/default/files/" in path
                    or SKIP_SEGMENTS.intersection(path.split("/"))):
                continue
            if href not in seen_pages:
                queue.append(href)

    log.info("crawled %d pages, found %d PDF files", len(seen_pages), len(files))
    return sorted(files.values(), key=lambda f: f.url)
