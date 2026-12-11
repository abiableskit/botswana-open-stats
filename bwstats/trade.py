"""International Merchandise Trade Statistics: a series-specific parser for the monthly digests.

Every monthly digest carries, in its annexure, Table 1.0 "Total Merchandise Trade": for each month,
imports (CIF and FOB, with freight and insurance), domestic exports, re-exports, total exports and
the trade balance, with quarter and year subtotals. Table 2.3 "Diamonds Trade" splits diamond
imports and exports by HS code. Each digest restates the previous 20 months to 4.5 years, so the
same month is printed many times, and trade figures are revised for months after first release.

The checks need no trust in the parser:

1. Identities: in every printed row, CIF = FOB + freight + insurance, total exports = domestic
   exports + re-exports, balance = total exports - imports, and diamond totals = sum of HS codes.
2. Subtotals: every quarter row must equal its three months, every year row its twelve.
3. Agreement: restated months are compared across digests; differences are revisions, reported
   (with how large they are and how long they take to settle) rather than hidden.
4. The agency's own restatement: since 2024 each digest has a "Table A: Data Revision" that reprints
   the previous digest's figures next to the new ones. The previous figures must match what the
   previous digest printed; the new ones must match this digest's Table 1.0.
5. Spreadsheets: since mid-2024 the agency also publishes the tables in Excel. Each digest's PDF
   values must be correct roundings of its own workbook, and the final series must match the
   newest workbook.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import statistics
from collections import defaultdict
from dataclasses import asdict, dataclass
from pathlib import Path
from urllib.parse import unquote, urljoin, urlparse

import pdfplumber
from bs4 import BeautifulSoup

from . import extract
from .cpi import _DECIMAL_COMMA, _rejoin, _sheets

log = logging.getLogger(__name__)

ARCHIVE_PATH = "/publication-by-sector/2778"  # "Merchandise Trade Statistics" publications, newest first

# Table 1.0 columns, in print order.
FLOWS = ["imports_cif", "imports_fob", "freight", "insurance", "domestic_exports", "re_exports", "total_exports",
         "trade_balance"]
# Table 2.3's twelve columns: five HS codes and a total, for imports then exports.
_HS = ["71021000", "71022100", "71022900", "71023100", "71023900"]
DIAMOND_COLUMNS = [f"diamond_imports_{h}" for h in _HS] + ["diamond_imports"] + \
    [f"diamond_exports_{h}" for h in _HS] + ["diamond_exports"]
DIAMONDS = ["diamond_imports", "diamond_exports"]
MEASURES = FLOWS + DIAMONDS + ["non_diamond_exports"]  # the last is derived: total exports - diamond exports

_MONTHS = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]
# Row labels: "Jan_2025", "Feb", "June", "Sept", "Q1", "Total_2025", "Jan 2012".
_LABEL = re.compile(r"^\s*(?P<word>Q[1-4]|[A-Za-z]{2,9})\.?(?:[_\s\-]{0,3}(?P<year>(?:19|20)\d{2}))?\s+(?P<rest>[\d(\-−].*)$")
# "Table 1 Continued:", "Table 1 Cont’d:" on the following pages
_CONT = r"(?:\s*\(?\s*(?:continued|cont[’'`]?d)\.?\s*\)?)?"
# The span in a table's title, "January 2017 to November 2019": the start year when rows print no year.
_SPAN = re.compile(r"\b([A-Za-z]{3,9})\.?\s*((?:19|20)\d{2})\s*(?:to|–|-)\s*[A-Za-z]")
_T1 = re.compile(r"table\s*1(?:\.0)?" + _CONT + r"\s*[:.\-–]?\s*total\s+(?:international\s+)?merchandise\s+trade", re.I)
_T23 = re.compile(r"table\s*2\.3" + _CONT + r"\s*[:.\-–]?\s*diamonds?\s+trade", re.I)
_TA = re.compile(r"table\s*a\s*[:.\-–]?\s*data\s+revision", re.I)
_ANY_TABLE = re.compile(r"^\s*table\s*(?:\d|[a-c]\d?\b)", re.I)


def _month_word(word: str) -> int | None:
    w = word.lower()
    if not w.isalpha() or len(w) < 3 or w[:3] not in _MONTHS:
        return None
    full = ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
            "november", "december"][_MONTHS.index(w[:3])]
    return _MONTHS.index(w[:3]) + 1 if full.startswith(w) or w == "sept" else None


@dataclass(frozen=True)
class Release:
    period: str            # YYYY-MM the digest reports on, from its link (the PDF itself is authoritative)
    title: str
    pdf_url: str
    xls_url: str | None
    order: int             # position on the archive page (0 = newest upload)


@dataclass(frozen=True)
class Obs:
    release: str           # YYYY-MM of the publishing digest
    month: str             # YYYY-MM the value refers to
    measure: str
    value: float           # million pula


@dataclass(frozen=True)
class Row:
    """One printed row of a table, kept in print order so subtotals and identities can be checked."""
    kind: str              # month | quarter | year
    label: str             # YYYY-MM, or e.g. 2025-Q1 / 2025
    values: tuple
    filled: str | None = None  # the column rebuilt from the row's identities when its cell was printed blank


# ---------------------------------------------------------------- finding releases

_LINK_MONTH = re.compile(r"\b(jan|feb|fer|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\b", re.I)


def link_period(text: str) -> str | None:
    """YYYY-MM from a link's text or file name. Combined digests ("June & July 2023") report on the last
    month named. Tolerates the site's typos ("Feruary")."""
    t = text.lower().replace("_", " ")
    years = re.findall(r"(?<!\d)(20\d{2})(?!\d)", t)
    months = [m.group(1) for m in _LINK_MONTH.finditer(t)]
    if not years or not months:
        return None
    mon = {"fer": "feb"}.get(months[-1], months[-1])
    return f"{years[-1]}-{_MONTHS.index(mon) + 1:02d}"


def find_releases(html: str, page_url: str) -> list[Release]:
    """Monthly trade digests on the archive page, each with the Excel tables linked right after it.
    Annual reports and the food-imports flyers are left out. Several uploads of one month (a "Version 2",
    a "_0" copy) are all kept; the run decides between them once it has read their tables."""
    soup = BeautifulSoup(html, "html.parser")
    found: dict[str, Release] = {}
    last_pdf: str | None = None
    order = 0
    for a in soup.find_all("a", href=True):
        url = urljoin(page_url, a["href"])
        path = unquote(urlparse(url).path)
        name = path.rsplit("/", 1)[-1]
        text = " ".join(a.get_text(" ", strip=True).split())
        if path.lower().endswith((".xls", ".xlsx")):
            if last_pdf and found[last_pdf].xls_url is None:
                r = found[last_pdf]
                found[last_pdf] = Release(r.period, r.title, r.pdf_url, url, r.order)
            last_pdf = None
            continue
        if not path.lower().endswith(".pdf"):
            continue
        last_pdf = None
        label = f"{text} {name}"
        if not re.search(r"merchandise\s*trade|\bb?imts\b", label, re.I) or re.search(r"annual|food", label, re.I):
            continue
        period = link_period(text) or link_period(name)
        if not period:
            continue
        # The same file is linked from the page's "latest" box too; prefer the archive copy.
        key = name.lower()
        if key in found:
            if "/publications/" in path and "/publications/" not in found[key].pdf_url:
                r = found[key]
                found[key] = Release(r.period, r.title, url, r.xls_url, r.order)
            last_pdf = key
            continue
        found[key] = Release(period, text, url, None, order)
        order += 1
        last_pdf = key
    return sorted(found.values(), key=lambda r: (r.period, -r.order))


# ---------------------------------------------------------------- parsing a digest

def _tokens(rest: str) -> list[float | None]:
    rest = rest.replace("−", "-")
    rest = re.sub(r"\(\s+", "(", rest)
    rest = re.sub(r"\s+\)", ")", rest)                       # "(4,010.7 )" -> "(4,010.7)"
    rest = re.sub(r"(\d),\s+(\d{3}(?:\.\d|\b))", r"\1,\2", rest)  # "1, 234.5" -> "1,234.5"
    return [extract.parse_number(_DECIMAL_COMMA.sub(r"\1.\2", tok)) for tok in _rejoin(rest.split())]


class _Labels:
    """Turns the table's row labels into months: the year is printed only on January rows (and on the
    first row), quarter and year subtotals sit between the months."""

    def __init__(self):
        self.year: int | None = None
        self.prev = 0

    def start(self, year: int, month: int) -> None:
        if self.year is None:
            self.year, self.prev = year, month - 1

    def read(self, word: str, year: str | None) -> tuple[str, str] | None:
        w = word.lower()
        if re.fullmatch(r"q[1-4]", w):
            return ("quarter", f"{self.year}-Q{w[1]}") if self.year else None
        if w == "total":
            y = int(year) if year else self.year
            return ("year", str(y)) if y else None
        mon = _month_word(word)
        if not mon:
            return None
        if year:
            self.year = int(year)
        elif self.year is not None and mon <= self.prev:
            self.year += 1  # a January row without its year
        if self.year is None:
            return None
        self.prev = mon
        return "month", f"{self.year}-{mon:02d}"


def _is_toc(line: str) -> bool:
    return "...." in line or "…" in line


def _is_title(pat: re.Pattern, line: str) -> bool:
    """A table's own title starts its line. Prefaces quote titles mid-sentence ("The revision is in Table 2.3:
    Diamonds Trade ...", in the June 2022 and November 2023 corrected digests) and must not start the table."""
    return bool(pat.match(line.strip())) and not _is_toc(line)


def _table_rows(pages: list[str], title: re.Pattern, width: int) -> list[Row]:
    """Rows of one table with `width` numbers per row, followed across pages until another table starts
    or a page adds no rows."""
    rows: list[Row] = []
    labels = _Labels()
    active = False
    for text in pages:
        lines = text.split("\n")
        here = [i for i, l in enumerate(lines) if _is_title(title, l)]
        if not active and not here:
            continue
        start = here[0] if here else 0
        if active and not here and any(_ANY_TABLE.search(l) and not _is_toc(l) for l in lines[:12]):
            break  # the next table has begun
        active = True
        if here:
            span = _SPAN.search(lines[start])
            if span and _month_word(span.group(1)):
                labels.start(int(span.group(2)), _month_word(span.group(1)))
        added = 0
        for line in lines[start:]:
            if added and _ANY_TABLE.search(line) and not title.search(line):
                break
            m = _LABEL.match(line)
            if not m:
                continue
            vals, filled = _tokens(m.group("rest")), None
            if any(v is None for v in vals):
                continue
            if width == 8 and len(vals) == 7:
                prev = next((r.values for r in reversed(rows) if r.kind == "month"), None)
                vals, filled = _fill_blank(vals, prev)
            if width == 12 and len(vals) == 10:
                vals = _pad_diamonds(vals)
            if len(vals) != width:
                continue
            lab = labels.read(m.group("word"), m.group("year"))
            if lab is None:
                continue
            rows.append(Row(lab[0], lab[1], tuple(vals), filled))
            if lab[0] == "year" and m.group("year"):
                _relabel_year(rows, labels)
            added += 1
        if rows and not added:
            break
    return rows


def _pad_diamonds(vals: list) -> list:
    """Some digests and workbooks (2026) drop HS 71022900, which is almost always zero, from Table 2.3: four
    codes and a total per flow. Put a zero in its place so every row has the same twelve columns."""
    return vals[:2] + [0.0] + vals[2:7] + [0.0] + vals[7:]


def _identities_hold(v) -> bool:
    cif, fob, fr, ins, dom, rex, tot, bal = v
    return abs(cif - fob - fr - ins) <= 0.15 and abs(tot - dom - rex) <= 0.1 + 1e-6 and abs(bal - tot + cif) <= 0.1 + 1e-6


def _fill_blank(vals: list, prev) -> tuple[list, str | None]:
    """A Table 1.0 row printed with one blank cell (December 2024's re-exports). Rebuild the cell from the row's
    identities; when two positions would both work (a blank domestic-exports or re-exports cell), take the one
    closer to the month before. Returns the row unchanged if no single position fits."""
    fits = []
    for k in range(8):
        v = vals[:k] + [0.0] + vals[k:]
        cif, fob, fr, ins, dom, rex, tot, bal = v
        v[k] = round([fob + fr + ins, cif - fr - ins, cif - fob - ins, cif - fob - fr, tot - rex, tot - dom,
                      dom + rex, tot - cif][k], 1)
        if (k == 7 or v[k] >= 0) and _identities_hold(v):
            fits.append((abs(v[k] - prev[k]) if prev else 0.0, k, v))
    if not fits:
        return vals, None
    _, k, v = min(fits)
    return v, FLOWS[k]


def _relabel_year(rows: list[Row], labels: _Labels) -> None:
    """A "Total_YYYY" row names its year. If the months above it (back to the previous year row) were given
    another year, because the table printed no year where we expected one, relabel them to match."""
    year = rows[-1].label
    block = []
    for i in range(len(rows) - 2, -1, -1):
        if rows[i].kind == "year":
            break
        block.append(i)
    months = [i for i in block if rows[i].kind == "month"]
    if not months or len(months) > 12 or all(rows[i].label[:4] == year for i in months):
        return
    for i in block:
        r = rows[i]
        rows[i] = Row(r.kind, f"{year}{r.label[4:]}", r.values, r.filled)
    labels.year = int(year)


def _revision_rows(pages: list[str]) -> list[tuple[str, tuple]]:
    """Table A: (month, previous digest's imports/exports/balance, this digest's imports/exports/balance)."""
    out = []
    for text in pages:
        lines = text.split("\n")
        here = [i for i, l in enumerate(lines) if _is_title(_TA, l)]
        if not here:
            continue
        for line in lines[here[0]:]:
            m = _LABEL.match(line)
            if not m or not m.group("year") or not _month_word(m.group("word")):
                continue
            vals = _tokens(m.group("rest"))
            if len(vals) >= 6 and all(v is not None for v in vals[:6]):
                out.append((f"{m.group('year')}-{_month_word(m.group('word')):02d}", tuple(vals[:6])))
        if out:
            break
    return out


@dataclass
class Digest:
    release: str | None    # the last month in Table 1.0: what the digest reports on
    trade: list[Row]
    diamonds: list[Row]
    revision: list[tuple[str, tuple]]
    notes: tuple = ()      # anything unusual about how the tables were read

    def obs(self) -> list[Obs]:
        out = []
        for r in self.trade:
            if r.kind == "month":
                out.extend(Obs(self.release, r.label, m, v) for m, v in zip(FLOWS, r.values))
        total = {r.label: r.values[6] for r in self.trade if r.kind == "month"}
        for r in self.diamonds:
            if r.kind == "month":
                out.append(Obs(self.release, r.label, "diamond_imports", r.values[5]))
                out.append(Obs(self.release, r.label, "diamond_exports", r.values[11]))
                if r.label in total:
                    out.append(Obs(self.release, r.label, "non_diamond_exports", round(total[r.label] - r.values[11], 1)))
        return out


def parse_digest(pdf_path: str | Path) -> Digest:
    with pdfplumber.open(str(pdf_path)) as pdf:
        pages = [p.extract_text() or "" for p in pdf.pages]
    trade = _table_rows(pages, _T1, 8)
    months = [r.label for r in trade if r.kind == "month"]
    diamonds = _table_rows(pages, _T23, 12)
    if _exports_first(pages):
        diamonds = [Row(r.kind, r.label, r.values[6:] + r.values[:6], r.filled) for r in diamonds]
    return Digest(max(months) if months else None, trade, diamonds, _revision_rows(pages))


def _exports_first(pages: list[str]) -> bool:
    """Table 2.3 usually prints imports then exports, but some digests (2020-2022) swap them: read the order
    from the "Flow Type" header."""
    for text in pages:
        lines = text.split("\n")
        here = [i for i, l in enumerate(lines) if _is_title(_T23, l)]
        for line in lines[here[0]:here[0] + 6] if here else []:
            low = line.lower()
            if "flow" in low and "import" in low and "export" in low:
                return low.index("export") < low.index("import")
    return False


# ---------------------------------------------------------------- the agency's Excel tables

_XLS_LABEL = re.compile(r"^\s*(Q[1-4]|[A-Za-z]{2,9})\.?(?:[_\s\-]{0,3}((?:19|20)\d{2}))?\s*$")


def _xls_table(rows: list[list], width: int) -> list[Row]:
    """Rows of one sheet. The label column is wherever "Period" heads it (the first or second column, depending
    on the month); blank numeric cells count as zero; the start year comes from the title when rows print none."""
    labels, out, col = _Labels(), [], None
    for r in rows:
        r = [c.strip() if isinstance(c, str) else c for c in r]
        if out and any(isinstance(c, str) and re.match(r"table\s*\d", c, re.I) for c in r):
            break  # a second table below the first (the January 2025 workbook repeats the previous month's)
        for c in r:
            if isinstance(c, str):
                span = _SPAN.search(c)
                if span and _month_word(span.group(1)) and re.search(r"table", c, re.I):
                    labels.start(int(span.group(2)), _month_word(span.group(1)))
        if col is None:
            col = next((i for i, c in enumerate(r) if isinstance(c, str) and c.lower().startswith("period")), None)
            continue
        if col >= len(r) or not isinstance(r[col], str):
            continue
        m = _XLS_LABEL.match(r[col])
        cells = r[col + 1:col + 1 + width]
        vals = [0.0 if c in (None, "") else extract.parse_number(c) if isinstance(c, str) else c for c in cells]
        if width == 12 and len([c for c in r[col + 1:] if c not in (None, "")]) == 10:
            vals = _pad_diamonds(vals[:10])
        if not m or len(vals) != width or not all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in vals):
            continue
        lab = labels.read(m.group(1), m.group(2))
        if lab:
            out.append(Row(lab[0], lab[1], tuple(float(v) for v in vals)))
            if lab[0] == "year" and m.group(2):
                _relabel_year(out, labels)
    return out


def _sheet_kind(rows: list[list]) -> str | None:
    """Which table a sheet holds, from its title and headers (sheet names vary month to month: "Table 1.0",
    "1", "TABLE 1", "Table 1 Nov", "Table 2,3")."""
    head = " ".join(str(c) for r in rows[:10] for c in r if c not in (None, "")).lower()
    if re.search(r"table\s*1(\.0)?\b.{0,15}total\s+merchandise", head) and "imports cif" in head:
        return "trade"
    if re.search(r"table\s*2[.,]3\b.{0,5}diamond", head) or ("diamond" in head and "71021000" in head):
        return "diamonds"
    # Some months' sheets carry no title at all, only the column headers.
    if "period" in head and "imports cif" in head and "trade balance" in head:
        return "trade"
    if "flow" in head and "71021000" in head and "total exports" in head:
        return "diamonds"
    return None


def parse_workbook(path: str | Path) -> Digest:
    """Table 1.0 and Table 2.3 from the agency's workbook, at full precision."""
    trade, diamonds = [], []
    for _, rows in _sheets(Path(path)):
        kind = _sheet_kind(rows)
        if kind == "trade" and not trade:
            trade = _xls_table(rows, 8)
        elif kind == "diamonds" and not diamonds:
            diamonds = _xls_table(rows, 12)
            flow = next((" ".join(str(c) for c in r).lower() for r in rows[:10] if "flow" in " ".join(str(c) for c in r).lower()), "")
            if "export" in flow and "import" in flow and flow.index("export") < flow.index("import"):
                diamonds = [Row(r.kind, r.label, r.values[6:] + r.values[:6]) for r in diamonds]
    notes = []
    # The February 2026 workbook's Table 1.0 is in pula, not million pula (its Table 2.3 is in millions):
    # judge each sheet by its own monthly totals, which run in the thousands of millions.
    for name, k in (("Table 1.0", 0), ("Table 2.3", 11)):
        rows = trade if name == "Table 1.0" else diamonds
        vals = sorted(abs(r.values[k]) for r in rows if r.kind == "month")
        if vals and vals[len(vals) // 2] > 1e6:
            rows[:] = [Row(r.kind, r.label, tuple(v / 1e6 for v in r.values)) for r in rows]
            notes.append(f"{name} in pula, divided by 1,000,000")
    months = [r.label for r in trade if r.kind == "month"]
    return Digest(max(months) if months else None, trade, diamonds, [], tuple(notes))


# ---------------------------------------------------------------- checks

def check_identities(release: str, d: Digest, tol: float = 0.15) -> list[dict]:
    """Within each printed row: CIF = FOB + freight + insurance; total exports = domestic + re-exports;
    balance = total exports - imports; diamond totals = sum of their five HS codes. Each printed value is
    rounded to 0.1, so a sum of up to five of them may be off by a little more than that."""
    out = []
    for r in d.trade:
        cif, fob, fr, ins, dom, rex, tot, bal = r.values
        for name, lhs, rhs, t in (("cif = fob + freight + insurance", cif, fob + fr + ins, tol),
                                  ("total = domestic + re-exports", tot, dom + rex, 0.1 + 1e-6),
                                  ("balance = exports - imports", bal, tot - cif, 0.1 + 1e-6)):
            if abs(lhs - rhs) > t:
                out.append({"release": release, "table": "1.0", "row": r.label, "identity": name,
                            "printed": lhs, "from_parts": round(rhs, 2)})
    for r in d.diamonds:
        for name, total, parts in (("diamond imports = sum of HS codes", r.values[5], r.values[0:5]),
                                   ("diamond exports = sum of HS codes", r.values[11], r.values[6:11])):
            if abs(total - sum(parts)) > 0.3 + 1e-6:
                out.append({"release": release, "table": "2.3", "row": r.label, "identity": name,
                            "printed": total, "from_parts": round(sum(parts), 2)})
    return out


def check_subtotals(release: str, rows: list[Row], table: str, tol: float = 0.3) -> tuple[int, list[dict]]:
    """Each quarter row must equal the three months printed above it, each year row its twelve months."""
    checked, bad = 0, []
    months: dict[str, tuple] = {}
    since_last: list[Row] = []
    for r in rows:
        if r.kind == "month":
            months[r.label] = r.values
            since_last.append(r)
            continue
        if r.kind == "quarter":
            parts = [x.values for x in since_last]
            since_last = []
            if len(parts) != 3:
                continue  # a partial quarter, or a missing label
        else:
            parts = [months[f"{r.label}-{m:02d}"] for m in range(1, 13) if f"{r.label}-{m:02d}" in months]
            since_last = []
            if len(parts) != 12:
                continue
        checked += 1
        sums = [sum(col) for col in zip(*parts)]
        off = [k for k in range(len(sums)) if abs(sums[k] - r.values[k]) > tol * len(parts) / 3]
        if off:
            names = FLOWS if table == "1.0" else DIAMOND_COLUMNS
            bad.append({"release": release, "table": table, "row": r.label,
                        "columns": {names[k]: {"printed": r.values[k], "sum_of_months": round(sums[k], 2)} for k in off}})
    return checked, bad


def _group(problems: list[dict], key) -> list[dict]:
    """The same wrong row is usually reprinted in later digests: one problem, many releases."""
    grouped: dict[tuple, dict] = {}
    for p in problems:
        g = grouped.setdefault(key(p), {**{k: v for k, v in p.items() if k != "release"},
                                        "releases": 0, "first_release": p["release"], "last_release": p["release"]})
        g["releases"] += 1
        g["first_release"] = min(g["first_release"], p["release"])
        g["last_release"] = max(g["last_release"], p["release"])
    return sorted(grouped.values(), key=lambda g: (g["first_release"], str(g.get("row"))))


def check_agreement(obs: list[Obs]) -> dict:
    """Restated months compared across digests. Trade data are revised as late customs records arrive, so
    differences are expected: the report says how many, how large, and how long until a month settles."""
    by: dict[tuple, dict[str, float]] = defaultdict(dict)
    for o in obs:
        by[(o.month, o.measure)][o.release] = o.value
    multi = {k: v for k, v in by.items() if len(v) > 1}
    revised = {k: v for k, v in multi.items() if len(set(v.values())) > 1}
    summary = {}
    for measure in ("imports_cif", "total_exports"):
        pct, settle = [], []
        for (month, m), v in multi.items():
            if m != measure:
                continue
            rel = sorted(v)
            first, last = v[rel[0]], v[rel[-1]]
            if first:
                pct.append(100 * (last - first) / abs(first))
            # months after the reference month until the value stops changing
            final = next(r for r in rel if all(v[x] == last for x in rel[rel.index(r):]))
            y, mo = map(int, month.split("-"))
            fy, fm = map(int, final.split("-"))
            settle.append((fy - y) * 12 + fm - mo)
        if pct:
            summary[measure] = {
                "months": len(pct),
                "revised_after_first_print": sum(1 for p in pct if p),
                "median_revision_pct": round(statistics.median(pct), 2),
                "median_abs_revision_pct": round(statistics.median(abs(p) for p in pct), 2),
                "largest_revision_pct": round(max(pct, key=abs), 2),
                "median_months_to_settle": statistics.median(settle),
            }
    examples = []
    for (month, measure), v in sorted(revised.items(), key=lambda kv: -abs(max(kv[1].values()) - min(kv[1].values())))[:10]:
        examples.append({"month": month, "measure": measure, "by_release": dict(sorted(v.items()))})
    return {"values_published_more_than_once": len(multi), "revised": len(revised), "revision_summary": summary,
            "largest_revisions": examples}


def check_revision_tables(digests: dict[str, Digest], tol: float = 0.1 + 1e-6) -> dict:
    """Table A reprints the previous digest's figures beside the new ones. The previous figures must match
    what the previous digest actually printed, and the new ones this digest's own Table 1.0."""
    compared, bad, tables = 0, [], 0
    releases = sorted(digests)
    for i, rel in enumerate(releases):
        d = digests[rel]
        if not d.revision:
            continue
        tables += 1
        own = {r.label: r.values for r in d.trade if r.kind == "month"}
        prev = digests[releases[i - 1]] if i else None
        prev_vals = {r.label: r.values for r in prev.trade if r.kind == "month"} if prev else {}
        for month, v in d.revision:
            for side, src, vals in (("previous digest", prev_vals, v[:3]), ("this digest", own, v[3:6])):
                if month not in src:
                    continue
                printed = (src[month][0], src[month][6], src[month][7])
                for name, a, b in zip(("imports_cif", "total_exports", "trade_balance"), vals, printed):
                    compared += 1
                    if abs(a - b) > tol:
                        bad.append({"release": rel, "month": month, "side": side, "measure": name,
                                    "table_a": a, "table_1": b,
                                    "compared_with": releases[i - 1] if side == "previous digest" else rel})
    return {"digests_with_table_a": tables, "compared": compared, "mismatches": len(bad), "examples": bad[:10]}


def check_against_workbook(obs: list[Obs], wb: Digest, label: str) -> dict:
    """PDF values must be correct roundings (to 0.1) of the agency's full-precision workbook."""
    ref = {(o.month, o.measure): o.value for o in wb.obs()}
    compared, bad = 0, []
    for o in obs:
        x = ref.get((o.month, o.measure))
        if x is None or o.measure == "non_diamond_exports":
            continue
        compared += 1
        if abs(x - o.value) > 0.05 + 1e-6:
            bad.append({"workbook": label, "month": o.month, "measure": o.measure, "pdf": o.value,
                        "excel": round(x, 3)})
    return {"compared": compared, "mismatches": len(bad), "examples": bad[:10]}


def latest_values(obs: list[Obs]) -> list[Obs]:
    best: dict[tuple, Obs] = {}
    for o in obs:
        key = (o.month, o.measure)
        if key not in best or o.release > best[key].release:
            best[key] = o
    return sorted(best.values(), key=lambda o: (o.measure, o.month))


# ---------------------------------------------------------------- end to end

_VERSION = re.compile(r"version\s*(\d)|\bv(\d)\b|revis|\brv\b|\br\b(?=\.pdf$)", re.I)


def _version_rank(r: Release) -> tuple:
    """Among several uploads of one month's digest: an explicit later version wins, then the newest upload."""
    text = f"{r.title} {unquote(urlparse(r.pdf_url).path.rsplit('/', 1)[-1])}"
    m = _VERSION.search(text)
    n = int(next((g for g in m.groups() if g), 2)) if m else 1
    return (n, -r.order)


def _fetch_workbook(client, url: str, dest_dir: Path) -> Path | None:
    """Store a workbook under its content hash, like the PDFs; every version is kept. index.json maps each
    URL to the versions fetched, with the server's Last-Modified so unchanged files aren't re-downloaded."""
    dest_dir.mkdir(parents=True, exist_ok=True)
    index_file = dest_dir / "index.json"
    index = json.loads(index_file.read_text()) if index_file.exists() else {}
    seen = index.get(url, [])
    ext = Path(urlparse(url).path).suffix.lower()
    have = dest_dir / f"{seen[-1]['sha256']}{ext}" if seen else None
    if client is None:
        return have if have and have.exists() else None
    headers = {"If-Modified-Since": seen[-1]["last_modified"]} if seen and seen[-1].get("last_modified") and have.exists() else {}
    try:
        r = client.get(url, headers=headers)
    except Exception as exc:
        log.warning("Excel tables not downloaded %s: %s", url, exc)
        return have if have and have.exists() else None
    if r.status_code == 304:
        return have
    body = r.content
    if body[:4] not in (b"PK\x03\x04", b"\xd0\xcf\x11\xe0"):  # xlsx (zip) / xls (OLE2); not an HTML error page
        log.warning("not a workbook: %s", url)
        return have if have and have.exists() else None
    sha = hashlib.sha256(body).hexdigest()
    path = dest_dir / f"{sha}{ext}"
    if not path.exists():
        path.write_bytes(body)
    if not seen or seen[-1]["sha256"] != sha:
        seen.append({"sha256": sha, "last_modified": r.headers.get("Last-Modified")})
    else:
        seen[-1]["last_modified"] = r.headers.get("Last-Modified")
    index[url] = seen
    index_file.write_text(json.dumps(index, indent=1))
    return path


def run(con, client, data_dir: Path, limit: int | None = None) -> dict:
    """Download every monthly trade digest (versioned like any other file), parse, check, publish.
    With client=None, rebuild from files already in the warehouse (no network)."""
    from . import crawl, pipeline

    page_url = urljoin(client.base_url if client else "https://www.statsbots.org.bw/", ARCHIVE_PATH.lstrip("/"))
    releases_file = data_dir / "trade_releases.json"
    if client:
        releases = find_releases(client.get(page_url).text, page_url)
        releases_file.write_text(json.dumps([asdict(r) for r in releases], indent=1))
    else:
        releases = [Release(**r) for r in json.loads(releases_file.read_text())]
    if limit:
        keep = sorted({r.period for r in releases})[-limit:]
        releases = [r for r in releases if r.period in keep]
    links = [crawl.FileLink(r.pdf_url, unquote(urlparse(r.pdf_url).path.rsplit("/", 1)[-1]), r.title, page_url,
                            "Merchandise Trade Statistics") for r in releases]
    download = pipeline.download_all(con, client, links, data_dir) if client else {"offline": True}

    # Parse every upload; the release month comes from the PDF's own Table 1.0, not from the link.
    sha_of = dict(con.execute("SELECT url, sha256 FROM latest_files").fetchall())
    candidates: dict[str, list[tuple[Release, Digest]]] = defaultdict(list)
    not_parsed, period_differs = [], []
    for r in releases:
        sha = sha_of.get(r.pdf_url)
        d = parse_digest(pipeline._raw_path(data_dir, sha)) if sha else None
        if d is None or d.release is None:
            not_parsed.append({"link_period": r.period, "url": r.pdf_url, "downloaded": bool(sha)})
            continue
        if d.release != r.period:
            period_differs.append({"link_period": r.period, "table_ends": d.release, "url": r.pdf_url})
        candidates[d.release].append((r, d))
    digests: dict[str, Digest] = {}
    chosen: dict[str, Release] = {}
    superseded = []
    for period, cands in candidates.items():
        cands.sort(key=lambda rd: _version_rank(rd[0]), reverse=True)
        chosen[period], digests[period] = cands[0]
        superseded += [{"release": period, "kept": cands[0][0].pdf_url, "dropped": c.pdf_url} for c, _ in cands[1:]]

    obs = [o for p in sorted(digests) for o in digests[p].obs()]
    identity_bad, sub_checked, sub_bad = [], 0, []
    for p, d in sorted(digests.items()):
        identity_bad += check_identities(p, d)
        for rows, table in ((d.trade, "1.0"), (d.diamonds, "2.3")):
            n, bad = check_subtotals(p, rows, table)
            sub_checked += n
            sub_bad += bad

    # The agency's workbooks: each digest against its own, the final series against the newest.
    same_release = {"workbooks": 0, "compared": 0, "mismatches": 0, "mislinked": []}
    newest = None
    for period, r in sorted(chosen.items()):
        xls = next((x.xls_url for x, _ in candidates[period] if x.xls_url), None)
        if not xls:
            continue
        path = _fetch_workbook(client, xls, data_dir / "trade_tables")
        if not path:
            continue
        try:
            wb = parse_workbook(path)
        except Exception as exc:
            log.warning("Excel tables for %s unreadable: %s", period, exc)
            continue
        if wb.release != period:
            same_release["mislinked"].append({"release": period, "workbook_ends": wb.release, "url": xls})
            continue
        res = check_against_workbook([o for o in obs if o.release == period], wb, period)
        if wb.notes:
            same_release.setdefault("notes", []).append({"workbook": period, "notes": list(wb.notes)})
        same_release.setdefault("by_workbook", {})[period] = {"compared": res["compared"], "mismatches": res["mismatches"],
                                                            **({"examples": res["examples"][:5]} if res["mismatches"] else {})}
        same_release["workbooks"] += 1
        same_release["compared"] += res["compared"]
        same_release["mismatches"] += res["mismatches"]
        if newest is None or period > newest[0]:
            newest = (period, wb)

    # What is exported and to whom: Tables 2.2 and 3.2A of the same digests.
    from . import trade_detail
    paths = {period: pipeline._raw_path(data_dir, sha_of[r.pdf_url]) for period, r in chosen.items()}
    groups, partners, detail_report = trade_detail.build(paths, digests)

    final = latest_values(obs)
    report = {
        "units": "million pula (BWP); imports CIF, exports FOB",
        "releases_found": len({r.period for r in releases}),
        "uploads_found": len(releases),
        "releases_parsed": len(digests),
        "not_parsed": not_parsed,
        "release_month_differs_from_link": period_differs,
        "superseded_uploads": superseded,
        "blank_cells_rebuilt": [{"release": p, "row": r.label, "column": r.filled}
                                for p, d in sorted(digests.items()) for r in d.trade if r.filled],
        "first_month": min((o.month for o in obs), default=None),
        "last_month": max((o.month for o in obs), default=None),
        "diamonds_from": min((o.month for o in obs if o.measure == "diamond_exports"), default=None),
        "observations": len(obs),
        "download": download,
        "checks": {
            "row_identities": {"rows": sum(len(d.trade) + len(d.diamonds) for d in digests.values()),
                               "failures": len(identity_bad),
                               "problems": _group(identity_bad, lambda p: (p["table"], p["row"], p["identity"], p["printed"]))},
            "subtotals": {"checked": sub_checked, "failures": len(sub_bad),
                          "problems": _group(sub_bad, lambda p: (p["table"], p["row"], json.dumps(p["columns"], sort_keys=True)))},
            "agreement_between_releases": check_agreement(obs),
            "agency_revision_tables": check_revision_tables(digests),
            "pdf_vs_same_release_excel": same_release,
            "series_vs_newest_excel": (check_against_workbook(final, newest[1], newest[0]) | {"workbook": newest[0]})
            if newest else None,
            "exports_by_group": detail_report,
        },
    }
    _publish(final, obs, report, data_dir / "open" / "series")
    _publish_detail(groups, partners, data_dir / "open" / "series")
    return report


def _publish(final: list[Obs], obs: list[Obs], report: dict, out: Path) -> None:
    import pyarrow as pa
    import pyarrow.csv as pacsv
    import pyarrow.parquet as pq

    out.mkdir(parents=True, exist_ok=True)
    schema = pa.schema([("release", pa.string()), ("month", pa.string()), ("measure", pa.string()),
                        ("value", pa.float64())])
    for name, rows in (("trade_monthly", final), ("trade_all_vintages", obs)):
        table = pa.Table.from_pylist([asdict(o) for o in rows], schema=schema)
        pq.write_table(table, out / f"{name}.parquet")
        pacsv.write_csv(table, out / f"{name}.csv")
    (out / "trade_checks.json").write_text(json.dumps(report, indent=2))


def _publish_detail(groups: list, partners: list, out: Path) -> None:
    import pyarrow as pa
    import pyarrow.csv as pacsv
    import pyarrow.parquet as pq

    for name, rows in (("trade_exports_by_group", groups), ("trade_exports_by_partner", partners)):
        if not rows:
            continue
        table = pa.Table.from_pylist([asdict(o) for o in rows])
        pq.write_table(table, out / f"{name}.parquet")
        pacsv.write_csv(table, out / f"{name}.csv")
