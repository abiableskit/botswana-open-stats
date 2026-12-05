"""Consumer Price Index: a series-specific parser, checked three independent ways.

The generic extractor turns every PDF table into loose cells. This module goes further for one
series: it reads the "CPI by tradeability" table that every monthly CPI release has carried
since at least 2012 (all items, non-tradeables, domestic and imported tradeables, all
tradeables; an index and an annual inflation rate for each), and turns it into a clean
monthly time series.

Each release restates about three years of months, so the same month is published many times.
That gives three checks that need no trust in the parser:

1. Arithmetic: the published inflation rate must match the published index against the same
   month a year earlier (within rounding).
2. Agreement: every release that restates a month must agree with the others; differences
   are revisions, reported rather than hidden.
3. Spreadsheets: since mid-2024 Statistics Botswana also publishes Excel tables. The PDF parse
   must reproduce the agency's own spreadsheet to the published decimal.
"""

from __future__ import annotations

import json
import logging
import re
from collections import defaultdict
from dataclasses import asdict, dataclass
from pathlib import Path
from urllib.parse import unquote, urljoin, urlparse

import pdfplumber
from bs4 import BeautifulSoup

from . import classify, extract

log = logging.getLogger(__name__)

ARCHIVE_PATH = "/publication-by-sector/111"  # "Prices" publications, newest first

MEASURES = ["all_items", "non_tradeables", "domestic_tradeables", "imported_tradeables", "all_tradeables"]

_MONTH = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], start=1)}
_ROW = re.compile(r"^\s*(?:(\d{4})\s+)?([A-Za-z]{3,9})\.?\s+(.*)$")
_BASE = re.compile(r"\(\s*([A-Za-z]+)\.?\s+(\d{4})\s*=\s*100", re.I)
_TITLE = re.compile(r"trade?abilit", re.I)


def _month_num(word: str) -> int | None:
    return _MONTH.get(word.lower()[:3]) if word.lower()[:3] in _MONTH and word.isalpha() else None


@dataclass(frozen=True)
class Release:
    period: str            # YYYY-MM the release reports on
    title: str
    pdf_url: str
    xls_url: str | None


@dataclass(frozen=True)
class Obs:
    release: str           # YYYY-MM of the publishing release
    base: str              # YYYY-MM of the index base period (index = 100)
    month: str             # YYYY-MM the value refers to
    measure: str
    index: float
    inflation: float | None


# ---------------------------------------------------------------- finding releases

def find_releases(html: str, page_url: str) -> list[Release]:
    """Monthly CPI releases on the prices archive page, each with the Excel tables published
    alongside it when there are any. Annual reviews and other price indices are left out."""
    soup = BeautifulSoup(html, "html.parser")
    found: dict[str, Release] = {}
    last_pdf: tuple[str, str, str] | None = None  # (period, title, url) awaiting its Excel link
    for a in soup.find_all("a", href=True):
        url = urljoin(page_url, a["href"])
        path = unquote(urlparse(url).path).lower()
        text = " ".join(a.get_text(" ", strip=True).split())
        label = f"{text} {path.rsplit('/', 1)[-1]}"
        if path.endswith((".xls", ".xlsx")):
            if last_pdf and last_pdf[0] in found and found[last_pdf[0]].xls_url is None:
                found[last_pdf[0]] = Release(last_pdf[0], last_pdf[1], last_pdf[2], url)
            last_pdf = None
            continue
        if not path.endswith(".pdf"):
            continue
        last_pdf = None
        if not re.search(r"consumer\s*price|\bcpi\b", label, re.I) or re.search(r"review|producer", label, re.I):
            continue
        period = classify.infer_period(text) or classify.infer_period(label)
        if not period or len(period) != 7 or "Q" in period:
            continue
        # The same release is linked from several places; prefer the archive copy.
        if period not in found or ("/publications/" in path and "/publications/" not in found[period].pdf_url):
            found[period] = Release(period, text, url, found[period].xls_url if period in found else None)
        last_pdf = (period, text, url)
    return sorted(found.values(), key=lambda r: r.period)


# ---------------------------------------------------------------- parsing a release

_DECIMAL_COMMA = re.compile(r"^(\(?-?\d+),(\d{1,2}\)?)$")  # "6,0": thousands groups always have 3 digits


def _rejoin(tokens: list[str]) -> list[str]:
    """Some PDFs' text layers split numbers into characters ("1 0 .6" for 10.6, "7 . 1" for 7.1;
    January 2012). Every value in this table has a decimal point, so a bare single digit is always
    a fragment: join it with the fragments that follow up to and including the decimals."""
    out: list[str] = []
    for tok in tokens:
        if (tok == "." or re.fullmatch(r"\.\d+", tok)) and out and re.fullmatch(r"-?\d", out[-1]):
            frag = tok
            while out and re.fullmatch(r"-?\d", out[-1]):
                frag = out.pop() + frag
            out.append(frag)
        elif out and out[-1].endswith(".") and re.fullmatch(r"\d+", tok):
            out[-1] += tok
        else:
            out.append(tok)
    return out


def _numbers(rest: str) -> list[float] | None:
    # Some releases slip in a decimal comma (the March 2016 table prints "6,0" for 6.0), which
    # the generic parser would read as 60. In this table a comma followed by 1-2 digits is a decimal.
    vals = [extract.parse_number(_DECIMAL_COMMA.sub(r"\1.\2", tok)) for tok in _rejoin(rest.split())]
    if len(vals) < 10 or any(v is None for v in vals[:10]):
        return None
    return vals[:10]


def parse_release_pdf(pdf_path: str | Path, release: str) -> list[Obs]:
    """Read the tradeability table from one CPI release, following it onto the next page if it
    continues there. Returns [] if the table isn't found."""
    obs: list[Obs] = []
    base, year, prev = None, None, 0
    with pdfplumber.open(str(pdf_path)) as pdf:
        for page in pdf.pages:
            text = page.extract_text() or ""
            if base is None:
                head = "\n".join(text.split("\n")[:8])
                if not (_TITLE.search(head) and re.search(r"table", head, re.I)):
                    continue
                base_m = _BASE.search(head)
                if not base_m or not _month_num(base_m.group(1)):
                    continue
                base = f"{base_m.group(2)}-{_month_num(base_m.group(1)):02d}"
            found_here = 0
            for line in text.split("\n"):
                m = _ROW.match(line)
                if not m or not _month_num(m.group(2)):
                    continue
                vals = _numbers(m.group(3))
                if vals is None:
                    continue
                mon = _month_num(m.group(2))
                if m.group(1):
                    year = int(m.group(1))
                elif year is not None and mon <= prev:
                    year += 1  # year label missing on a January row
                if year is None:
                    continue
                prev = mon
                found_here += 1
                for k, measure in enumerate(MEASURES):
                    obs.append(Obs(release, base, f"{year}-{mon:02d}", measure, vals[2 * k], vals[2 * k + 1]))
            if obs and not found_here:
                break  # the table has ended
    return obs


def parse_release_xls(path: str | Path) -> list[tuple[str, str, float, float | None]]:
    """(month, measure, index, inflation) from the agency's Excel tables, at full precision.
    Only the December 2018 = 100 tradeability sheet is read."""
    rows = _sheet_rows(Path(path))
    out = []
    year = None
    for row in rows:
        cells = list(row)
        for j, c in enumerate(cells):
            if isinstance(c, str) and _month_num(c.strip()):
                y = cells[j - 1] if j else None
                if isinstance(y, (int, float)) and 1900 < y < 2100:
                    year = int(y)
                elif isinstance(y, str) and y.strip().isdigit():
                    year = int(y.strip())
                nums = cells[j + 1: j + 11]
                if year and len(nums) == 10 and all(isinstance(v, (int, float)) for v in nums[0::2]) and nums[0]:
                    mon = _month_num(c.strip())
                    for k, measure in enumerate(MEASURES):
                        infl = nums[2 * k + 1]
                        out.append((f"{year}-{mon:02d}", measure, float(nums[2 * k]),
                                    float(infl) if isinstance(infl, (int, float)) else None))
                break
    return out


def _sheet_rows(path: Path):
    """Rows of the tradeability sheet (the one whose header mentions imported tradeables)."""
    if path.suffix.lower() == ".xlsx":
        import openpyxl
        wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
        sheets = [(ws.title, [list(r) for r in ws.iter_rows(values_only=True)]) for ws in wb.worksheets]
    else:
        import xlrd
        wb = xlrd.open_workbook(str(path))
        sheets = [(sh.name, [sh.row_values(r) for r in range(sh.nrows)]) for sh in wb.sheets()]
    for name, rows in sheets:
        head = " ".join(str(c) for r in rows[:10] for c in r if c not in (None, "")).lower()
        if "imported" in head and "inflation" in head and "2018" in (name + head):
            return rows
    return []


# ---------------------------------------------------------------- checks

def check_arithmetic(obs: list[Obs], tol: float = 0.15) -> dict:
    """Inflation should equal index / index a year earlier - 1, within the rounding of
    one-decimal indices (about 0.1 percentage points)."""
    by = {(o.release, o.base, o.measure, o.month): o for o in obs}
    checked, failures = 0, []
    for o in obs:
        y, m = map(int, o.month.split("-"))
        prior = by.get((o.release, o.base, o.measure, f"{y - 1}-{m:02d}"))
        if prior is None or o.inflation is None or not prior.index:
            continue
        implied = 100 * (o.index / prior.index - 1)
        checked += 1
        if abs(implied - o.inflation) > tol:
            failures.append({"release": o.release, "month": o.month, "measure": o.measure,
                             "published": o.inflation, "implied": round(implied, 2)})
    # The same wrong number is usually reprinted in every release that restates that month, so group
    # failures by the value involved: one underlying problem, many releases.
    grouped: dict[tuple, dict] = {}
    for f in failures:
        g = grouped.setdefault((f["month"], f["measure"], f["published"]), {
            "month": f["month"], "measure": f["measure"], "published": f["published"], "implied": f["implied"],
            "releases": 0, "first_release": f["release"], "last_release": f["release"]})
        g["releases"] += 1
        g["first_release"] = min(g["first_release"], f["release"])
        g["last_release"] = max(g["last_release"], f["release"])
    return {"checked": checked, "failures": len(failures), "distinct_problems": len(grouped),
            "problems": sorted(grouped.values(), key=lambda g: (g["month"], g["measure"])), "examples": failures[:10]}


def check_agreement(obs: list[Obs]) -> dict:
    """Every release restating a month should print the same numbers; differences are revisions."""
    groups: dict[tuple, set] = defaultdict(set)
    seen_in: dict[tuple, list] = defaultdict(list)
    for o in obs:
        key = (o.base, o.month, o.measure)
        groups[key].add((o.index, o.inflation))
        seen_in[key].append(o.release)
    multi = {k: v for k, v in groups.items() if len(seen_in[k]) > 1}
    revised = {k: v for k, v in multi.items() if len(v) > 1}
    examples = []
    for (base, month, measure), vals in sorted(revised.items())[:10]:
        examples.append({"base": base, "month": month, "measure": measure, "versions": sorted(map(list, vals))})
    return {"values_published_more_than_once": len(multi), "revised": len(revised), "examples": examples}


def check_against_xls(obs: list[Obs], xls_rows: list[tuple], label: str) -> dict:
    """Compare PDF values with the agency's spreadsheet, rounded to the decimal the PDF prints."""
    ref = {(m, measure): (i, f) for m, measure, i, f in xls_rows}
    compared, mismatches = 0, []
    for o in obs:
        if o.base != "2018-12" or (o.month, o.measure) not in ref:
            continue
        i, f = ref[(o.month, o.measure)]
        for name, pdf_v, xls_v in (("index", o.index, i), ("inflation", o.inflation, f)):
            if pdf_v is None or xls_v is None:
                continue
            compared += 1
            # The printed value must be a correct rounding of the precise one: within half a unit
            # of the last printed decimal (values exactly on .x5 may print either way).
            if abs(xls_v - pdf_v) > 0.05 + 1e-6:
                mismatches.append({"workbook": label, "month": o.month, "measure": o.measure,
                                   "field": name, "pdf": pdf_v, "excel": round(xls_v, 3)})
    return {"compared": compared, "mismatches": len(mismatches), "examples": mismatches[:10]}


def latest_values(obs: list[Obs]) -> list[Obs]:
    """One value per (base, month, measure): the one from the most recent release."""
    best: dict[tuple, Obs] = {}
    for o in obs:
        key = (o.base, o.month, o.measure)
        if key not in best or o.release > best[key].release:
            best[key] = o
    return sorted(best.values(), key=lambda o: (o.measure, o.base, o.month))


# ---------------------------------------------------------------- end to end

def run(con, client, data_dir: Path, limit: int | None = None) -> dict:
    """Download every monthly CPI release (versioned like any other file), parse, check, publish.
    With client=None, rebuild from files already in the warehouse (no network)."""
    from . import crawl, pipeline

    page_url = urljoin(client.base_url if client else "https://www.statsbots.org.bw/", ARCHIVE_PATH.lstrip("/"))
    releases_file = data_dir / "cpi_releases.json"
    if client:
        releases = find_releases(client.get(page_url).text, page_url)
        releases_file.write_text(json.dumps([asdict(r) for r in releases], indent=1))
    else:
        releases = [Release(**r) for r in json.loads(releases_file.read_text())]
    if limit:
        releases = releases[-limit:]
    links = [crawl.FileLink(r.pdf_url, unquote(urlparse(r.pdf_url).path.rsplit("/", 1)[-1]), r.title, page_url,
                            "Prices statistics") for r in releases]
    download = pipeline.download_all(con, client, links, data_dir) if client else {"offline": True}

    sha_of = dict(con.execute("SELECT url, sha256 FROM latest_files").fetchall())
    obs: list[Obs] = []
    parsed, not_parsed = [], []
    for r in releases:
        sha = sha_of.get(r.pdf_url)
        rows = parse_release_pdf(pipeline._raw_path(data_dir, sha), r.period) if sha else []
        (parsed if rows else not_parsed).append(r.period)
        obs.extend(rows)

    # The agency's spreadsheets: each release against its own workbook, and the whole
    # series against the newest workbook (which carries the full history at full precision).
    xls_dir = data_dir / "cpi_tables"
    xls_dir.mkdir(parents=True, exist_ok=True)
    same_release = {"compared": 0, "mismatches": 0, "examples": [], "workbooks": 0, "mislinked": []}
    newest = None
    for r in releases:
        if not r.xls_url:
            continue
        dest = xls_dir / f"{r.period}{Path(urlparse(r.xls_url).path).suffix.lower()}"
        if not dest.exists():
            if not client:
                continue
            try:
                dest.write_bytes(client.get(r.xls_url).content)
            except Exception as exc:
                log.warning("Excel tables for %s not downloaded: %s", r.period, exc)
                continue
        try:
            xrows = parse_release_xls(dest)
        except Exception as exc:
            log.warning("Excel tables for %s unreadable: %s", r.period, exc)
            continue
        if not xrows:
            continue
        last_month = max(m for m, *_ in xrows)
        if last_month != r.period:
            # The link next to this release points at another month's workbook.
            same_release["mislinked"].append({"release": r.period, "workbook_ends": last_month})
            continue
        res = check_against_xls([o for o in obs if o.release == r.period], xrows, r.period)
        same_release["workbooks"] += 1
        same_release["compared"] += res["compared"]
        same_release["mismatches"] += res["mismatches"]
        same_release["examples"] += res["examples"][: 10 - len(same_release["examples"])]
        if newest is None or r.period > newest[0]:
            newest = (r.period, xrows)

    final = latest_values(obs)
    report = {
        "releases_found": len(releases),
        "releases_parsed": len(parsed),
        "not_parsed": not_parsed,
        "first_month": min((o.month for o in obs), default=None),
        "last_month": max((o.month for o in obs), default=None),
        "observations": len(obs),
        "download": download,
        "checks": {
            "arithmetic": check_arithmetic(obs),
            "agreement_between_releases": check_agreement(obs),
            "pdf_vs_same_release_excel": same_release,
            "series_vs_newest_excel": (check_against_xls(final, newest[1], newest[0]) | {"workbook": newest[0]})
            if newest else None,
        },
    }
    _publish(final, obs, report, data_dir / "open" / "series")
    return report


def _publish(final: list[Obs], obs: list[Obs], report: dict, out: Path) -> None:
    import pyarrow as pa
    import pyarrow.csv as pacsv
    import pyarrow.parquet as pq

    out.mkdir(parents=True, exist_ok=True)
    for name, rows in (("cpi_monthly", final), ("cpi_all_vintages", obs)):
        table = pa.Table.from_pylist([asdict(o) for o in rows])
        pq.write_table(table, out / f"{name}.parquet")
        pacsv.write_csv(table, out / f"{name}.csv")
    (out / "cpi_checks.json").write_text(json.dumps(report, indent=2))
