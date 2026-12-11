"""Quarterly real GDP from every Statistics Botswana GDP release.

Each quarterly release prints Table 3, value added by industry at constant prices, for every year and quarter
since the base period (2006 prices until 2018, 2016 prices after the 2019 rebase). The first column is
agriculture, the second mining and quarrying, the last GDP at constant prices, in every layout used since
2013. The parser keeps those three per quarter and year, every vintage, and checks:

- quarters add up to the annual figure printed in the same table;
- every release that restates a quarter agrees with the others on the same base (revisions are measured).

    python -m bwstats gdp [--offline]
"""

from __future__ import annotations

import json
import logging
import re
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
from pathlib import Path
from statistics import median
from urllib.parse import unquote, urljoin, urlparse

import pdfplumber
from bs4 import BeautifulSoup

from .trade import _CONT, _tokens

log = logging.getLogger(__name__)

ARCHIVE_PATH = "/publication-by-sector/national-accounts"
MEASURES = ["agriculture", "mining", "gdp"]

_T3 = re.compile(r"^\s*table\s*3" + _CONT + r"\s*[:.\-–]?\s*value\s+added\s+by\s+kind\s+of\s+economic\s+activity\s+at\s+constant",
                 re.I)
_T4 = re.compile(r"^\s*table\s*4\b", re.I)
_BASE = re.compile(r"constant\s*(?:(\d{4})\s*)?prices", re.I)
_ROW = re.compile(r"^\s*(?:(?P<year>(?:19|20)\d{2})\b\s*)?(?:Q\s*(?P<q>[1-4])\b)?\s*(?P<rest>[\-−(]?\d[\d,.\s()\-−]*)$")
_ORD = {"first": 1, "second": 2, "third": 3, "fourth": 4}


@dataclass(frozen=True)
class Release:
    period: str  # YYYY-Qn from the link; the run uses the table's own last quarter
    title: str
    pdf_url: str
    xls_url: str | None
    order: int


@dataclass(frozen=True)
class Obs:
    release: str
    base: str
    period: str  # YYYY-Qn or YYYY
    measure: str
    value: float


def link_period(text: str) -> str | None:
    t = text.lower().replace("_", " ").replace("%20", " ")
    years = re.findall(r"(?<!\d)(20\d{2})(?!\d)", t)
    if not years:
        return None
    m = (re.search(r"\bq\s*([1-4])\b", t) or re.search(r"quarter\s*([1-4])\b", t)
         or re.search(r"\b(first|second|third|fourth)\s+quarter", t))
    if not m:
        return None
    q = _ORD.get(m.group(1), None) or int(m.group(1))
    return f"{years[-1]}-Q{q}"


def find_releases(html: str, page_url: str) -> list[Release]:
    """Quarterly GDP releases, each with the Excel tables linked right after it when there are any. Annual
    national accounts reports, rebasing notes and guidelines are left out."""
    soup = BeautifulSoup(html, "html.parser")
    found: dict[str, Release] = {}
    last: str | None = None
    order = 0
    for a in soup.find_all("a", href=True):
        url = urljoin(page_url, a["href"])
        path = unquote(urlparse(url).path)
        name = path.rsplit("/", 1)[-1]
        text = " ".join(a.get_text(" ", strip=True).split())
        if path.lower().endswith((".xls", ".xlsx")):
            if last and found[last].xls_url is None and re.search(r"gdp", name, re.I):
                r = found[last]
                found[last] = Release(r.period, r.title, r.pdf_url, url, r.order)
            last = None
            continue
        if not path.lower().endswith(".pdf"):
            continue
        last = None
        label = f"{text} {name}"
        if not re.search(r"gross\s*domestic\s*product|\bgdp\b|domestic\s*gross\s*product", label, re.I):
            continue
        if re.search(r"report|rebase|guideline|per\s*capita|performance|brief\b", label, re.I):
            continue
        period = link_period(text) or link_period(name)
        if not period:
            continue
        key = name.lower()
        if key in found:
            last = key
            continue
        found[key] = Release(period, text, url, None, order)
        order += 1
        last = key
    return sorted(found.values(), key=lambda r: (r.period, -r.order))


# ---------------------------------------------------------------- parsing

@dataclass
class Parsed:
    base: str | None
    rows: dict[str, tuple[float, float, float]]  # period -> (agriculture, mining, gdp)
    width: int = 0

    @property
    def last_quarter(self) -> str | None:
        qs = [p for p in self.rows if "-Q" in p]
        return max(qs, key=_qkey) if qs else None


def _qkey(p: str) -> tuple[int, int]:
    y, _, q = p.partition("-Q")
    return int(y), int(q or 0)


def parse_table3(pages: list[str]) -> Parsed:
    lines: list[str] = []
    base = None
    on = False
    for text in pages:
        for line in text.split("\n"):
            if _T3.match(line) and "...." not in line:
                on = True
                if base is None:
                    b = _BASE.search(line)
                    base = b.group(1) if b and b.group(1) else None
                continue
            if on and _T4.match(line) and "...." not in line:
                on = False
            if on:
                lines.append(line)
    cands = []
    for line in lines:
        m = _ROW.match(line)
        if not m or not (m.group("year") or m.group("q")):
            continue
        vals = _tokens(m.group("rest").replace("−", "-"))
        if any(v is None for v in vals) or len(vals) < 5:
            continue
        if vals[-1] == 100.0 and max(vals) <= 100.0:
            continue  # a row of percentage shares (Table 2), printed under Table 3's title on a two-page spread
        cands.append((m.group("year"), m.group("q"), vals))
    if not cands:
        return Parsed(base, {})
    width = Counter(len(v) for _, _, v in cands).most_common(1)[0][0]
    rows: dict[str, tuple[float, float, float]] = {}
    qyear = None
    for year, q, vals in cands:
        if len(vals) != width:
            continue
        if q:
            if year:
                qyear = int(year)
            elif qyear is not None and q == "1":
                qyear += 1  # a first quarter printed without its year
            if qyear is None:
                continue
            key = f"{qyear}-Q{q}"
        else:
            key = year
        rows.setdefault(key, (vals[0], vals[1], vals[-1]))
    return Parsed(base, rows, width)


def parse_release(pdf_path: str | Path) -> Parsed:
    with pdfplumber.open(str(pdf_path)) as pdf:
        pages = [p.extract_text() or "" for p in pdf.pages]
    p = parse_table3(pages)
    if p.base is None:
        # The base year is sometimes only in the footnotes or the introduction.
        m = re.search(r"constant\s*(\d{4})\s*prices|(\d{4})\s*prices", " ".join(pages[:6]), re.I)
        p.base = (m.group(1) or m.group(2)) if m else None
    return p


# ---------------------------------------------------------------- checks

def check_quarters(release: str, p: Parsed, tol: float = 0.6) -> tuple[int, list[dict]]:
    """Four quarters must add up to the year printed in the same table."""
    checked, bad = 0, []
    years = {k for k in p.rows if "-Q" not in k}
    for y in sorted(years):
        qs = [p.rows.get(f"{y}-Q{q}") for q in range(1, 5)]
        if any(q is None for q in qs):
            continue
        for i, me in enumerate(MEASURES):
            checked += 1
            total = round(sum(q[i] for q in qs), 1)
            if abs(total - p.rows[y][i]) > tol:
                bad.append({"release": release, "year": y, "measure": me, "printed": p.rows[y][i], "sum_of_quarters": total})
    return checked, bad


def check_agreement(obs: list[Obs]) -> dict:
    """Same quarter, same base, different releases: how often and how far it is revised."""
    by: dict[tuple, dict[str, float]] = defaultdict(dict)
    for o in obs:
        if "-Q" in o.period:
            by[(o.base, o.period, o.measure)][o.release] = o.value
    multi = {k: v for k, v in by.items() if len(v) > 1}
    revised = {k: v for k, v in multi.items() if max(v.values()) - min(v.values()) > 0.05}
    first_vs_last = []
    for (base, period, me), v in multi.items():
        if me != "gdp":
            continue
        rels = sorted(v)
        if v[rels[-1]]:
            first_vs_last.append(abs(100 * (v[rels[0]] - v[rels[-1]]) / v[rels[-1]]))
    return {"values_published_more_than_once": len(multi), "revised": len(revised),
            "gdp_median_abs_revision_pct": round(median(first_vs_last), 2) if first_vs_last else None}


# ---------------------------------------------------------------- series

def latest(obs: list[Obs]) -> list[Obs]:
    """For each period and measure, the newest release's value on the newest base."""
    best: dict[tuple, Obs] = {}
    for o in obs:
        k = (o.period, o.measure)
        if k not in best or (o.base, o.release) > (best[k].base, best[k].release):
            best[k] = o
    return sorted(best.values(), key=lambda o: (_qkey(o.period), o.measure))


def growth(rows: dict[str, float]) -> dict[str, float]:
    """Year-on-year growth of quarterly levels, in percent."""
    out = {}
    for p, v in rows.items():
        if "-Q" not in p:
            continue
        y, q = _qkey(p)
        prev = rows.get(f"{y - 1}-Q{q}")
        if prev:
            out[p] = round(100 * (v / prev - 1), 2)
    return out


def run(con, client, data_dir: Path, limit: int | None = None) -> dict:
    from . import crawl, pipeline

    page_url = urljoin(client.base_url if client else "https://www.statsbots.org.bw/", ARCHIVE_PATH.lstrip("/"))
    releases_file = data_dir / "gdp_releases.json"
    if client:
        releases = find_releases(client.get(page_url).text, page_url)
        releases_file.write_text(json.dumps([asdict(r) for r in releases], indent=1))
    else:
        releases = [Release(**r) for r in json.loads(releases_file.read_text())]
    if limit:
        keep = sorted({r.period for r in releases})[-limit:]
        releases = [r for r in releases if r.period in keep]
    links = [crawl.FileLink(r.pdf_url, unquote(urlparse(r.pdf_url).path.rsplit("/", 1)[-1]), r.title, page_url,
                            "National Accounts") for r in releases]
    download = pipeline.download_all(con, client, links, data_dir) if client else {"offline": True}

    sha_of = dict(con.execute("SELECT url, sha256 FROM latest_files").fetchall())
    parsed: dict[str, tuple[Release, Parsed]] = {}
    not_parsed, period_differs = [], []
    for r in releases:
        sha = sha_of.get(r.pdf_url)
        p = parse_release(pipeline._raw_path(data_dir, sha)) if sha else None
        if p is None or not p.last_quarter or not p.base:
            not_parsed.append({"link_period": r.period, "url": r.pdf_url, "downloaded": bool(sha),
                               "reason": "not downloaded" if not sha else "Table 3 not read" if not (p and p.rows) else "no base year"})
            continue
        if p.last_quarter != r.period:
            period_differs.append({"link_period": r.period, "table_ends": p.last_quarter, "url": r.pdf_url})
        # Several uploads of one quarter (a revised copy): keep the later upload.
        prev = parsed.get(p.last_quarter)
        if prev is None or r.order < prev[0].order:
            parsed[p.last_quarter] = (r, p)

    obs, q_checked, q_bad = [], 0, []
    for rel, (_, p) in sorted(parsed.items(), key=lambda kv: _qkey(kv[0])):
        for period, vals in p.rows.items():
            for me, v in zip(MEASURES, vals):
                obs.append(Obs(rel, p.base, period, me, v))
        n, bad = check_quarters(rel, p)
        q_checked += n
        q_bad += bad
    final = latest(obs)
    report = {
        "units": "million pula at constant prices",
        "releases_found": len({r.period for r in releases}),
        "uploads_found": len(releases),
        "releases_parsed": len(parsed),
        "not_parsed": not_parsed,
        "release_quarter_differs_from_link": period_differs,
        "bases": dict(Counter(p.base for _, p in parsed.values())),
        "first_quarter": min((o.period for o in obs if "-Q" in o.period), key=_qkey, default=None),
        "last_quarter": max((o.period for o in obs if "-Q" in o.period), key=_qkey, default=None),
        "observations": len(obs),
        "download": download,
        "checks": {
            "quarters_add_up_to_year": {"checked": q_checked, "failures": len(q_bad), "problems": q_bad[:40]},
            "agreement_between_releases": check_agreement(obs),
        },
    }
    _publish(final, obs, report, data_dir / "open" / "series")
    return report


def _publish(final: list[Obs], obs: list[Obs], report: dict, out: Path) -> None:
    import pyarrow as pa
    import pyarrow.csv as pacsv
    import pyarrow.parquet as pq

    out.mkdir(parents=True, exist_ok=True)
    schema = pa.schema([("release", pa.string()), ("base", pa.string()), ("period", pa.string()),
                        ("measure", pa.string()), ("value", pa.float64())])
    for name, rows in (("gdp_quarterly", final), ("gdp_all_vintages", obs)):
        table = pa.Table.from_pylist([asdict(o) for o in rows], schema=schema)
        pq.write_table(table, out / f"{name}.parquet")
        pacsv.write_csv(table, out / f"{name}.csv")
    (out / "gdp_checks.json").write_text(json.dumps(report, indent=2))
