"""Revision paths: first print against later vintages, from synthetic vintage tables."""

import csv
import json

from bwstats import revisions as rv


def ym(i: int) -> str:
    return f"{i // 12}-{i % 12 + 1:02d}"


def vintages(first_print: float, final: float, months: int = 50, settle_after: int = 3):
    """Every month m is first printed in release m at first_print, then from release m+settle_after on
    printed at final. Releases run monthly over `months` months from January 2015."""
    start = 2015 * 12
    rows = []
    for m in range(start, start + months):
        for r in range(m, start + months):
            rows.append((ym(r), ym(m), "total_exports", first_print if r - m < settle_after else final))
    return rows


def test_gap_units():
    assert rv.gap(110, 100, "pct") == 10
    assert rv.gap(-110, -100, "pct") == -10  # percent of the absolute latest value
    assert rv.gap(5.5, 5.0, "points") == 0.5
    assert rv.gap(3, 0, "pct") == 0.0


def test_paths_need_full_history():
    v = {ym(2015 * 12 + k): 100.0 for k in range(10)}
    assert rv.paths(v, "pct", ym(2015 * 12 + 9)) is None  # only 9 months of history


def test_settling_month_by_month():
    rows = vintages(90, 100, months=50, settle_after=3)
    months, summary = rv.analyse(rows, "trade", "total_exports", "pct")
    by_age = {s.age: s for s in summary}
    # Months 0..13 have 36 months of history at release 49; every one moves 10% three months after first print.
    assert by_age[0].months == 14
    assert by_age[0].median_abs_gap == 10 and by_age[0].share_within_1 == 0
    assert by_age[2].median_abs_gap == 10
    assert by_age[3].median_abs_gap == 0 and by_age[3].share_within_1 == 1
    # Every month (not only settled ones) gets its first-vs-latest revision.
    m0 = months[0]
    assert (m0.first, m0.latest, m0.revision) == (90, 100, 10)
    young = months[-1]  # first printed in the last release: no later vintage yet
    assert young.first == young.latest and young.revision == 0


def test_backfilled_months_are_not_first_prints():
    start = 2015 * 12
    # A history table in release 2015-12 prints 2014; only 2015-12 itself is a real first print.
    rows = [(ym(start + 11), ym(start - 12 + k), "total_exports", 50.0) for k in range(24)]
    months, _ = rv.analyse(rows, "trade", "total_exports", "pct")
    assert {m.month for m in months} == {ym(start + 9), ym(start + 10), ym(start + 11)}


def test_gaps_in_releases_use_the_latest_vintage_so_far():
    start = 2015 * 12
    v = {ym(start): 80.0, ym(start + 5): 100.0, ym(start + 40): 100.0}
    path, first, latest = rv.paths(v, "pct", ym(start + 40))
    gaps = dict(path)
    assert first == ym(start) and latest == 100
    assert gaps[4] == -20 and gaps[5] == 0


def test_run_writes_outputs(tmp_path):
    rows = vintages(95, 100, months=45, settle_after=1)
    with open(tmp_path / "trade_all_vintages.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["release", "month", "measure", "value"])
        w.writerows(rows)
    with open(tmp_path / "cpi_all_vintages.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["release", "base", "month", "measure", "index", "inflation"])
        for r, m, _, _ in rows:
            w.writerow([r, "2018-12", m, "all_items", 100, 3.0])
    report = rv.run(tmp_path)
    t = report["trade.total_exports"]
    assert t["first_print_median_abs_gap"] == 5 and t["months_until_9_in_10_within_1"] == 1
    assert report["cpi.all_items"]["first_print_median_abs_gap"] == 0
    assert json.loads((tmp_path / "revisions.json").read_text()) == report
    assert (tmp_path / "revisions_by_age.csv").exists() and (tmp_path / "revisions_by_month.csv").exists()
