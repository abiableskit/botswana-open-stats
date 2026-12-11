"""What Botswana exports and to whom: Tables 2.2 and 3.2A of the monthly trade digest.

Table 2.2 gives exports by principal commodity group, month by month, over about two years. Its column headers
are printed rotated, so the text layer holds them reversed ("reppoC" for "Copper"), and the set of groups
changes over the years (copper and nickel together until 2022, copper alone and coal later; hides and skins
dropped). The parser reads the groups from each digest's own header, then checks every row three ways: the
groups add up to the total, the total equals Table 1.0's total exports, and the diamonds column equals Table 2.3.

Table 3.2A gives exports by destination country and region for the digest's own month only.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

import pdfplumber

from . import trade
from .trade import _CONT, _LABEL, _Labels, _SPAN, _is_title, _month_word, _table_rows, _tokens

_T22 = re.compile(r"table\s*2\.2" + _CONT + r"\s*[:.\-–]?\s*(?:table\s*2\.2\s*[:.\-–]?\s*)?principal\s+exports?\s+commodity",
                  re.I)
_T32A = re.compile(r"table\s*3\.2\s*a\s*[:.\-–]?\s*(?:total|principal)\s+exports?\s+by", re.I)
# Rows below the monthly data that would otherwise read as months ("Aug_2026" under "% Contribution").
_STOP = re.compile(r"^\s*(?:%\s*)?(?:change|contribution)\b|^\s*%\s*contribution", re.I)

_SPACED = re.compile(r"(?<![\w.,])(\d{1,3}) (\d{3}\.\d)(?!\d)")

# Each group, by a word that appears in its header and in no other.
GROUPS = [
    ("coal", r"coal"),
    ("copper", r"copper|nickel|matte"),
    ("diamonds", r"diamonds?"),
    ("gold", r"gold"),
    ("hides_skins", r"hides|skins"),
    ("iron_steel", r"iron|steel"),
    ("live_cattle", r"cattle"),
    ("machinery", r"machinery|electrical"),
    ("meat", r"meat"),
    ("plastics", r"plastics?"),
    ("salt_soda_ash", r"soda|salt"),
    ("textiles", r"textiles?"),
    ("vehicles", r"vehicles?|transport"),
    ("other", r"others?"),
    ("total", r"total"),
]
NAMES = {
    "coal": "Coal", "copper": "Copper (with nickel until 2022)", "diamonds": "Diamonds", "gold": "Gold",
    "hides_skins": "Hides and skins", "iron_steel": "Iron and steel", "live_cattle": "Live cattle",
    "machinery": "Machinery and electrical equipment", "meat": "Meat", "plastics": "Plastics",
    "salt_soda_ash": "Salt and soda ash", "textiles": "Textiles", "vehicles": "Vehicles and transport equipment",
    "other": "Other goods",
}
# Rows of Table 3.2A that are regions or totals, not single destinations.
REGIONS = {"sacu", "sadc", "other sadc", "africa", "other africa", "asia", "other asia", "eu", "other eu",
           "rest of the world", "total", "europe", "other europe", "americas", "other americas", "oceania",
           "other countries", "rest of world"}


def _unreverse(text: str) -> str:
    return " ".join(tok[::-1] for tok in text.split())


def header_groups(header: str, width: int) -> list[str] | None:
    """The groups named in a header, in column order, if there are exactly `width` of them. Tries the text as
    extracted and with each word reversed (rotated headers)."""
    for text in (_unreverse(header), header):
        t = text.lower()
        found = []
        for key, pat in GROUPS:
            m = re.search(r"\b(?:" + pat + r")\b", t)
            if m:
                found.append((m.start(), key))
        groups = [k for _, k in sorted(found)]
        if len(groups) == width and groups[-1] == "total":
            return groups
    return None


def _cut(pages: list[str]) -> list[str]:
    """Drop the change and percentage rows printed under the monthly figures."""
    out = []
    for text in pages:
        lines, keep = text.split("\n"), []
        for line in lines:
            if _STOP.match(line):
                break
            keep.append(line)
        out.append("\n".join(keep))
    return out


@dataclass
class Detail:
    groups: list[str] = field(default_factory=list)
    rows: list = field(default_factory=list)  # trade.Row, values in `groups` order
    partners: list[tuple[str, float, bool]] = field(default_factory=list)  # (name, total exports, is a region)
    partner_month: str | None = None
    problem: str | None = None


def parse_groups(pages: list[str]) -> tuple[list[str], list] | str:
    """(groups, rows) from Table 2.2, or a reason it couldn't be read."""
    for i, text in enumerate(pages):
        lines = text.split("\n")
        here = [k for k, l in enumerate(lines) if _is_title(_T22, l)]
        if not here:
            continue
        start = here[0]
        # Rows labelled by a month, quarter or year total (the title itself starts "Table 2.2 ...").
        data = [k for k in range(start + 1, len(lines)) if (m := _LABEL.match(lines[k]))
                and (_month_word(m.group("word")) or re.fullmatch(r"q[1-4]|total", m.group("word"), re.I))]
        if len(data) < 4:
            continue  # a contents page or a preface quoting the title
        widths = Counter(len(_tokens(_LABEL.match(lines[k]).group("rest"))) for k in data)
        width = widths.most_common(1)[0][0]
        # The header sits between the title and the first row; some digests put it above the title.
        heads = (" ".join(lines[start + 1:data[0]]), " ".join(lines[:data[0]]))
        groups = next((g for h in heads if (g := header_groups(h, width))), None)
        body = pages[i:]
        if not groups:
            # Some digests print thousands with a space ("5 455.0"): rejoin and try again.
            body = [_SPACED.sub(r"\1,\2", t) for t in body]
            fixed = [_SPACED.sub(r"\1,\2", lines[k]) for k in data]
            width = Counter(len(_tokens(_LABEL.match(l).group("rest"))) for l in fixed).most_common(1)[0][0]
            groups = next((g for h in heads if (g := header_groups(h, width))), None)
        if not groups:
            return f"header not understood ({width} columns)"
        rows, seen = [], set()
        for r in _table_rows(_cut(body), _T22, width):
            # Percentage rows printed under the table repeat the last months' labels ("Feb_2018 ... 100.0").
            if (r.kind, r.label) not in seen:
                seen.add((r.kind, r.label))
                rows.append(r)
        return groups, rows
    return "table not found"


def parse_partners(pages: list[str], width: int) -> tuple[str | None, list[tuple[str, float, bool]]]:
    """Exports by destination for the digest's month: (month, [(name, total, is_region)])."""
    name_row = re.compile(r"^\s*(?P<name>[A-Za-z][A-Za-z .,'’&()\-]*?)\s+(?P<rest>[\d(][\d,.()\s\-]*)$")
    for text in pages:
        lines = text.split("\n")
        here = [k for k, l in enumerate(lines) if _is_title(_T32A, l)]
        if not here:
            continue
        head = " ".join(lines[here[0]:here[0] + 3])
        m = re.search(r"[–\-]\s*([A-Za-z]{3,9})\.?\s*((?:19|20)\d{2})", head)
        month = f"{m.group(2)}-{_month_word(m.group(1)):02d}" if m and _month_word(m.group(1)) else None
        out = []
        for k, line in enumerate(lines[here[0] + 1:], start=here[0] + 1):
            r = name_row.match(line)
            if not r:
                continue
            vals = _tokens(r.group("rest"))
            if any(v is None for v in vals) or len(vals) not in (width, width + 1):
                continue
            name = re.sub(r"\s+", " ", r.group("name")).strip()
            # "Rest of the" / "World" printed on two lines.
            if k + 1 < len(lines) and re.fullmatch(r"\s*[A-Za-z]+\s*", lines[k + 1]) and name.lower().endswith((" the", " of")):
                name = f"{name} {lines[k + 1].strip()}"
            total = vals[width - 1]
            low = name.lower()
            out.append((name, total, low in REGIONS or low.startswith("total") or low.endswith("world")))
            if low.startswith("total"):
                break  # the table ends at its total row
        if len(out) >= 5:  # otherwise a contents page or a preface quoting the title
            return month, out
    return None, []


def parse_detail(pdf_path: str | Path) -> Detail:
    with pdfplumber.open(str(pdf_path)) as pdf:
        pages = [p.extract_text() or "" for p in pdf.pages]
    got = parse_groups(pages)
    if isinstance(got, str):
        return Detail(problem=got)
    groups, rows = got
    month, partners = parse_partners(pages, len(groups))
    return Detail(groups, rows, partners, month)


def check(release: str, d: Detail, digest: trade.Digest, tol: float = 0.15) -> list[dict]:
    """Every Table 2.2 month row: groups add up to the total; the total matches Table 1.0's total exports; the
    diamonds column matches Table 2.3's diamond exports (all from the same digest)."""
    t1 = {r.label: r.values[6] for r in digest.trade if r.kind == "month"}
    t23 = {r.label: r.values[11] for r in digest.diamonds if r.kind == "month"}
    gi = {g: i for i, g in enumerate(d.groups)}
    out = []
    for r in d.rows:
        if r.kind != "month":
            continue
        v = r.values
        parts = sum(v[i] for g, i in gi.items() if g != "total")
        tests = [("groups add up to the total", v[gi["total"]], round(parts, 1), max(tol, 0.06 * len(gi) / 2))]
        if r.label in t1:
            tests.append(("total equals Table 1.0 total exports", v[gi["total"]], t1[r.label], 0.1 + 1e-6))
        if "diamonds" in gi and r.label in t23:
            tests.append(("diamonds equal Table 2.3 diamond exports", v[gi["diamonds"]], t23[r.label], 0.1 + 1e-6))
        for name, printed, other, t in tests:
            if abs(printed - other) > t:
                out.append({"table": "2.2", "row": r.label, "identity": name, "printed": printed,
                            "from_parts": other, "release": release})
    return out


@dataclass(frozen=True)
class GroupObs:
    release: str
    month: str
    group: str
    value: float


@dataclass(frozen=True)
class PartnerObs:
    month: str
    partner: str
    value: float
    region: bool


def build(paths: dict[str, Path], digests: dict[str, trade.Digest], max_bad_share: float = 0.2
          ) -> tuple[list[GroupObs], list[PartnerObs], dict]:
    """Parse Tables 2.2 and 3.2A from each chosen digest. A digest whose Table 2.2 rows fail the checks more
    than `max_bad_share` of the time is treated as unread (its columns were probably misread); otherwise only
    the rows that pass are kept. For each month the newest digest's value wins."""
    obs: list[GroupObs] = []
    partners: list[PartnerObs] = []
    not_read, dropped, problems, partner_rejected, from_shares = [], [], [], [], []
    checked = 0
    for period in sorted(paths):
        d = parse_detail(paths[period])
        if d.problem:
            not_read.append({"release": period, "reason": d.problem})
            continue
        months = [r for r in d.rows if r.kind == "month"]
        bad = check(period, d, digests[period])
        bad_rows = {b["row"] for b in bad}
        if months and len(bad_rows) > max_bad_share * len(months):
            dropped.append({"release": period, "rows": len(months), "failing": len(bad_rows), "columns": d.groups})
            continue
        checked += len(months)
        problems += bad
        for r in months:
            if r.label in bad_rows:
                continue
            obs += [GroupObs(period, r.label, g, v) for g, v in zip(d.groups, r.values)]
        # Keep a month's destinations only if their total row ("Total" or "World") is the month's total exports
        # in Table 1.0. Since mid-2024 the table is printed in percent of total exports: those shares are turned
        # into values with Table 1.0's total, and the month is counted in partner_months_from_shares.
        t1 = {r.label: r.values[6] for r in digests[period].trade if r.kind == "month"}
        tot = next((v for n, v, _ in d.partners if n.lower().startswith("total") or n.lower() == "world"), None)
        ok = d.partner_month == period and tot is not None and period in t1
        if ok and abs(tot - t1[period]) <= 0.2:
            partners += [PartnerObs(period, n, v, reg) for n, v, reg in d.partners]
        elif ok and abs(tot - 100.0) <= 0.2 and abs(t1[period] - 100.0) > 1:
            partners += [PartnerObs(period, n, round(v * t1[period] / 100, 1), reg) for n, v, reg in d.partners]
            from_shares.append(period)
        elif d.partners:
            partner_rejected.append({"release": period, "total_row": tot, "table_1_total": t1.get(period)})
    latest: dict[tuple[str, str], GroupObs] = {}
    for o in obs:
        k = (o.month, o.group)
        if k not in latest or o.release > latest[k].release:
            latest[k] = o
    report = {
        "digests_read": len(paths) - len(not_read) - len(dropped),
        "not_read": not_read,
        "dropped_too_many_failures": dropped,
        "rows_checked": checked,
        "failures": len(problems),
        "problems": trade._group(problems, lambda p: (p["row"], p["identity"], p["printed"])),
        "partner_months": len({p.month for p in partners}),
        "partner_months_from_shares": from_shares,
        "partner_months_rejected": partner_rejected,
    }
    return sorted(latest.values(), key=lambda o: (o.month, o.group)), partners, report
