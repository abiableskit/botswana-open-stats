"""How far to trust the latest month: revision paths from every published vintage.

Both series keep every value as each release printed it (cpi_all_vintages, trade_all_vintages). For each
month this finds its first print, the value as it stood k months later, and the latest value, then
summarises by age: the typical gap between what was published k months after the first print and the
latest value. Only months with enough history count, so a young month can't look settled just because
it hasn't had time to move.

    python -m bwstats revisions        # reads and writes data/open/series/
"""

from __future__ import annotations

import csv
import json
from dataclasses import asdict, dataclass
from pathlib import Path
from statistics import median

HORIZON = 36  # months of history a month needs before it counts in the summary
FIRST_PRINT_LAG = 2  # a month's first print must come within this many months of the month itself

# (series, measure, how the gap is measured). Trade values are compared in percent of the latest value;
# inflation rates are already percentages, so their gap is in percentage points.
TRACKED = [
    ("trade", "total_exports", "pct"),
    ("trade", "imports_cif", "pct"),
    ("trade", "diamond_exports", "pct"),
    ("trade", "non_diamond_exports", "pct"),
    ("cpi", "all_items", "points"),
]


def ym_index(ym: str) -> int:
    return int(ym[:4]) * 12 + int(ym[5:7]) - 1


@dataclass(frozen=True)
class MonthRevision:
    series: str
    measure: str
    month: str
    first_release: str
    first: float
    latest_release: str
    latest: float
    revision: float  # latest minus first, in the measure's unit (percent of latest, or points)
    unit: str


@dataclass(frozen=True)
class AgeSummary:
    series: str
    measure: str
    unit: str
    age: int  # months after the first print
    months: int  # months with at least HORIZON months of history
    median_abs_gap: float
    p90_abs_gap: float
    share_within_1: float  # share of months within 1% (or 1 point) of the latest value


def gap(value: float, latest: float, unit: str) -> float:
    if unit == "points":
        return value - latest
    return 100 * (value - latest) / abs(latest) if latest else 0.0


def paths(vintages: dict[str, float], unit: str, last_release: str) -> tuple[list[tuple[int, float]], str, float] | None:
    """For one month's vintages {release: value}: [(age, gap to latest)] for ages 0..HORIZON, plus the first
    release and the latest value. None if the month hasn't had HORIZON months since its first print."""
    rels = sorted(vintages)
    first = rels[0]
    if ym_index(last_release) - ym_index(first) < HORIZON:
        return None
    latest = vintages[rels[-1]]
    out, j = [], 0
    for age in range(HORIZON + 1):
        cutoff = ym_index(first) + age
        while j + 1 < len(rels) and ym_index(rels[j + 1]) <= cutoff:
            j += 1
        out.append((age, gap(vintages[rels[j]], latest, unit)))
    return out, first, latest


def analyse(rows: list[tuple[str, str, str, float]], series: str, measure: str, unit: str
            ) -> tuple[list[MonthRevision], list[AgeSummary]]:
    """rows: (release, month, measure, value). Returns per-month first-vs-latest and the summary by age."""
    by_month: dict[str, dict[str, float]] = {}
    for release, month, me, value in rows:
        if me == measure and value is not None:
            by_month.setdefault(month, {})[release] = value
    if not by_month:
        return [], []
    last_release = max(r for v in by_month.values() for r in v)
    months, gaps = [], {age: [] for age in range(HORIZON + 1)}
    for month, v in sorted(by_month.items()):
        rels = sorted(v)
        # Skip months first seen in a back-filled history table, so "first print" means a real first print.
        if ym_index(rels[0]) - ym_index(month) > FIRST_PRINT_LAG:
            continue
        months.append(MonthRevision(series, measure, month, rels[0], v[rels[0]], rels[-1], v[rels[-1]],
                                    round(-gap(v[rels[0]], v[rels[-1]], unit), 3), unit))
        p = paths(v, unit, last_release)
        if p:
            for age, g in p[0]:
                gaps[age].append(abs(g))
    summary = []
    for age, gs in gaps.items():
        if not gs:
            continue
        s = sorted(gs)
        summary.append(AgeSummary(series, measure, unit, age, len(s), round(median(s), 3),
                                  round(s[min(len(s) - 1, int(0.9 * len(s)))], 3),
                                  round(sum(g <= 1 for g in s) / len(s), 3)))
    return months, summary


def _read(path: Path, value_col: str) -> list[tuple[str, str, str, float]]:
    out = []
    with open(path) as f:
        for r in csv.DictReader(f):
            if r[value_col] not in ("", None):
                out.append((r["release"], r["month"], r["measure"], float(r[value_col])))
    return out


def run(series_dir: Path) -> dict:
    sources = {"trade": (series_dir / "trade_all_vintages.csv", "value"),
               "cpi": (series_dir / "cpi_all_vintages.csv", "inflation")}
    loaded = {s: _read(p, col) for s, (p, col) in sources.items() if p.exists()}
    months, summary = [], []
    for series, measure, unit in TRACKED:
        if series in loaded:
            m, s = analyse(loaded[series], series, measure, unit)
            months += m
            summary += s
    _write(series_dir / "revisions_by_month", [asdict(m) for m in months])
    _write(series_dir / "revisions_by_age", [asdict(s) for s in summary])
    report = {}
    for series, measure, unit in TRACKED:
        s = {x.age: x for x in summary if x.series == series and x.measure == measure}
        if not s:
            continue
        # How long until nine months in ten are within 1% (or 1 point) of their latest value.
        settle = next((a for a in sorted(s) if s[a].share_within_1 >= 0.9), None)
        report[f"{series}.{measure}"] = {
            "unit": unit, "months": s[0].months,
            "first_print_median_abs_gap": s[0].median_abs_gap, "first_print_p90_abs_gap": s[0].p90_abs_gap,
            "first_print_within_1": s[0].share_within_1,
            "after_12_months_median_abs_gap": s[12].median_abs_gap if 12 in s else None,
            "months_until_9_in_10_within_1": settle,
        }
    (series_dir / "revisions.json").write_text(json.dumps(report, indent=2))
    return report


def _write(stem: Path, rows: list[dict]) -> None:
    if not rows:
        return
    with open(stem.with_suffix(".csv"), "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    try:
        import pyarrow as pa
        import pyarrow.parquet as pq
        pq.write_table(pa.Table.from_pylist(rows), stem.with_suffix(".parquet"))
    except ImportError:
        pass
