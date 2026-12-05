"""CPI parser and its checks, on synthetic releases laid out like the real ones (no internet)."""

from __future__ import annotations

from pathlib import Path

import openpyxl
import pytest
from reportlab.lib.pagesizes import A4, landscape
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table
from reportlab.lib.styles import getSampleStyleSheet

from bwstats import cpi

FACTORS = (0.95, 1.05, 1.10, 1.08)  # non-tradeables, domestic, imported, all tradeables vs all items
MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sept", "Oct", "Nov", "Dec"]


def series(start_year: int, n: int, base_idx: float = 100.0, growth: float = 0.004):
    """n months of a steadily rising index; inflation computed from the index a year earlier."""
    idx = [round(base_idx * (1 + growth) ** k, 1) for k in range(n)]
    rows = []
    for k in range(n):
        y, m = start_year + k // 12, k % 12
        infl = round(100 * (idx[k] / idx[k - 12] - 1), 1) if k >= 12 else 2.0
        rows.append((y, m, idx[k], infl))
    return rows


def make_release(path: Path, title: str, base: str, rows, tweak=None):
    """A PDF whose tradeability table looks like Statistics Botswana's."""
    data = [["", "All Items", "", "Non-Tradable", "", "Domestic", "", "Imported", "", "All", ""],
            ["", "Index", "Inflation"] * 1 + ["Index", "Inflation"] * 4,
            ["Weights", "100.00", "", "42.29", "", "15.46", "", "42.26", "", "57.71", ""]]
    for y, m, i, f in rows:
        # other measures move in proportion to all items, so their inflation rates are the same
        vals = [i, f] + [x for k in FACTORS for x in (round(i * k, 1), f)]
        if tweak:
            vals = tweak(y, m, vals)
        label = f"{y} {MONTHS[m]}" if m == 0 or (y, m) == rows[0][:2] else MONTHS[m]
        data.append([label] + [f"({abs(v)})" if v < 0 else str(v) for v in vals])
    styles = getSampleStyleSheet()
    doc = SimpleDocTemplate(str(path), pagesize=landscape(A4))
    doc.build([Paragraph("Commentary page", styles["Normal"]),
               Paragraph(f"TABLE 3: CONSUMER PRICE INDEX BY TRADEABILITY ({base} =100.0)", styles["Normal"]),
               Spacer(1, 6), Table(data)])


def make_xlsx(path: Path, rows, offset: float = 0.0):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Table 4 Dec 2018 = 100"
    ws.append(["", "", "TABLE 4: CPI by tradeability"])
    ws.append(["", "", "", "All Items", "", "Non-Tradeables", "", "Domestic", "", "Imported Tradeables", "", "All", ""])
    ws.append(["", "", "", "Index", "Inflation"] + ["Index", "Inflation"] * 4)
    for y, m, i, f in rows:
        vals = [i + offset, f] + [x for k in FACTORS for x in (i * k, f)]
        ws.append(["", str(y) if m == 0 else "", MONTHS[m][:3]] + vals)
    wb.save(path)


def test_parses_table_and_base(tmp_path):
    rows = series(2024, 34)
    make_release(tmp_path / "r.pdf", "CPI October 2026", "DECEMBER 2018", rows)
    obs = cpi.parse_release_pdf(tmp_path / "r.pdf", "2026-10")
    assert len(obs) == 34 * 5
    first, last = obs[0], obs[-1]
    assert (first.base, first.month, first.measure, first.index) == ("2018-12", "2024-01", "all_items", 100.0)
    assert last.month == "2026-10" and last.measure == "all_tradeables"
    assert {o.measure for o in obs} == set(cpi.MEASURES)


def test_arithmetic_check_catches_an_inconsistent_index(tmp_path):
    rows = series(2024, 30)

    def bad(y, m, vals):  # publish a wrong index for one month, as the March 2016 release did
        return [vals[0] + 3, *vals[1:]] if (y, m) == (2025, 5) else vals

    make_release(tmp_path / "r.pdf", "CPI", "DECEMBER 2018", rows, tweak=bad)
    res = cpi.check_arithmetic(cpi.parse_release_pdf(tmp_path / "r.pdf", "2026-06"))
    # the bad index breaks its own month (2025-06) and the month a year later (2026-06)
    assert {f["month"] for f in res["examples"] if f["measure"] == "all_items"} == {"2025-06", "2026-06"}


def test_agreement_flags_revisions(tmp_path):
    rows = series(2024, 24)
    make_release(tmp_path / "a.pdf", "CPI", "DECEMBER 2018", rows)
    revised = [(y, m, i + (0.3 if (y, m) == (2025, 3) else 0), f) for y, m, i, f in rows]
    make_release(tmp_path / "b.pdf", "CPI", "DECEMBER 2018", revised)
    obs = cpi.parse_release_pdf(tmp_path / "a.pdf", "2025-12") + cpi.parse_release_pdf(tmp_path / "b.pdf", "2026-01")
    res = cpi.check_agreement(obs)
    # one month revised in the second release; the synthetic table moves all five measures together
    assert res["revised"] == 5 and {e["month"] for e in res["examples"]} == {"2025-04"}


def test_excel_cross_check(tmp_path):
    rows = series(2025, 20)
    make_release(tmp_path / "r.pdf", "CPI", "DECEMBER 2018", rows)
    obs = cpi.parse_release_pdf(tmp_path / "r.pdf", "2026-08")
    make_xlsx(tmp_path / "ok.xlsx", rows, offset=0.04)  # full precision; equal once rounded to 1 dp
    assert cpi.check_against_xls(obs, cpi.parse_release_xls(tmp_path / "ok.xlsx"), "x")["mismatches"] == 0
    make_xlsx(tmp_path / "bad.xlsx", rows, offset=0.5)
    res = cpi.check_against_xls(obs, cpi.parse_release_xls(tmp_path / "bad.xlsx"), "x")
    assert res["mismatches"] == 20  # every all-items index differs


def test_old_base_is_not_compared_with_2018_spreadsheet(tmp_path):
    rows = series(2014, 15, base_idx=170)
    make_release(tmp_path / "r.pdf", "CPI", "September 2006", rows)
    obs = cpi.parse_release_pdf(tmp_path / "r.pdf", "2015-03")
    assert obs[0].base == "2006-09"
    make_xlsx(tmp_path / "x.xlsx", series(2014, 15))
    assert cpi.check_against_xls(obs, cpi.parse_release_xls(tmp_path / "x.xlsx"), "x")["compared"] == 0


def test_latest_release_wins():
    O = cpi.Obs
    obs = [O("2026-01", "2018-12", "2025-06", "all_items", 140.0, 3.0),
           O("2026-02", "2018-12", "2025-06", "all_items", 140.2, 3.1)]
    assert cpi.latest_values(obs)[0].index == 140.2


def test_find_releases_pairs_excel_and_skips_others():
    html = """
    <a href="/sites/default/files/Consumer%20Price%20Index%20October%202026.pdf">Consumer Price Index October 2026</a>
    <a href="/sites/default/files/publications/Consumer%20Price%20Index%20October%202026.pdf">Consumer Price Index October 2026</a>
    <a href="/sites/default/files/Publication%20Tables/October%202026%20CPI%20Tables.xls">xls</a>
    <a href="/sites/default/files/publications/Consumer%20Price%20Index%20September%202026.pdf">Consumer Price Index September 2026</a>
    <a href="/sites/default/files/publications/Botswana%20Consumer%20Price%20Index%202025%20in%20Review.pdf">Botswana Consumer Price Index 2025 in Review</a>
    <a href="/sites/default/files/publications/Producer%20Price%20Index%20Q2%202026.pdf">Producer Price Index Q2 2026</a>
    <a href="/sites/default/files/publications/CPI%20October%202012.pdf">Consumer Price Index October 2012</a>
    """
    rel = cpi.find_releases(html, "https://example.org/publication-by-sector/111")
    assert [r.period for r in rel] == ["2012-10", "2026-09", "2026-10"]
    oct26 = rel[-1]
    assert "/publications/" in oct26.pdf_url and oct26.xls_url.endswith(".xls")
    assert rel[1].xls_url is None


@pytest.mark.parametrize("word,num", [("Jan", 1), ("Sept", 9), ("July", 7), ("Dec", 12), ("Weights", None), ("Mayor", 5)])
def test_month_words(word, num):
    # 'Mayor' is accepted as May by design of the 3-letter prefix; rows also need 10 numbers to count.
    assert cpi._month_num(word) == num


@pytest.mark.parametrize("text,expected", [
    ("170.1 6,0 177.2", [170.1, 6.0, 177.2]),      # decimal-comma typo in the March 2016 release
    ("1,234.5 (0.3) -0,4", [1234.5, -0.3, -0.4]),   # thousands separator stays a thousands separator
    ("151.3 1 0 .6 156.3", [151.3, 10.6, 156.3]),     # digits split by the PDF's text layer (January 2012)
    ("140.3 7 . 1 167.0", [140.3, 7.1, 167.0]),
])
def test_decimal_comma_typo(text, expected):
    padded = text + " 1.0" * 10
    assert cpi._numbers(padded)[: len(expected)] == expected


# ---------------------------------------------------------------- spending groups

WEIGHTS = [13.6, 4.3, 6.0, 17.4, 4.9, 3.4, 23.4, 6.9, 2.8, 4.6, 3.7, 9.0]  # sums to 100


def make_group_workbook(path: Path, months=26, transport_jump_at=20, bad_contrib_month=None):
    """Table 1 (contributions, dated columns) and Table 2 (group indices with weights), laid out like the
    agency's workbook: year only on January rows, notes below the table."""
    import datetime as dt
    wb = openpyxl.Workbook()
    t2 = wb.active
    t2.title = "Table 2 Dec 2018=100"
    t2.append(["", "", "TABLE 2 : CONSUMER PRICE INDEX"])
    t2.append([])
    t2.append(["Weights", ""] + WEIGHTS + [100.0])
    rows = []
    for i in range(months):
        y, m = 2019 + i // 12, i % 12 + 1
        g = [100 * (1 + 0.002 * (k + 1)) ** i for k in range(12)]
        if i >= transport_jump_at:
            g[6] *= 1.2
        allv = sum(w * v for w, v in zip(WEIGHTS, g)) / 100
        rows.append((f"{y}-{m:02d}", g, allv))
        t2.append([y if m == 1 else "", ["Jan", "Feb", "Mar", "Apr", "May", "June", "July", "Aug", "Sep", "Oct",
                                         "Nov", "Dec"][m - 1]] + g + [allv])
    t2.append(["", "% change", 0.1])
    t2.append(["", "", "For those using the old base"])
    t1 = wb.create_sheet("Table 1 Dec 2018 = 100")
    later = [r for r in rows if r[0] >= "2020-01"]
    t1.append(["", "", "Group"] + [dt.datetime(int(m[:4]), int(m[5:]), 1) for m, _, _ in later])
    by = {m: (g, a) for m, g, a in rows}
    contrib = {}
    for m, g, a in later:
        g0, a0 = by[cpi._year_ago(m)]
        contrib[m] = [w * (g[k] - g0[k]) / a0 for k, w in enumerate(WEIGHTS)]
        if m == bad_contrib_month:
            contrib[m][6] += 0.3
    t1.append(["", 0, "ALL CPI"] + [100 * (by[m][1] / by[cpi._year_ago(m)][1] - 1) for m, _, _ in later])
    for k, name in enumerate(cpi.GROUPS):
        t1.append(["", k + 1, name] + [contrib[m][k] for m, _, _ in later])
    wb.save(path)
    return rows


def obs_from(rows):
    by = {m: a for m, _, a in rows}
    return [cpi.Obs("x", "2018-12", m, "all_items", round(a, 1), round(100 * (a / by[cpi._year_ago(m)] - 1), 1))
            for m, _, a in rows if cpi._year_ago(m) in by]


def test_group_table_parses_with_weights_and_stops_at_notes(tmp_path):
    rows = make_group_workbook(tmp_path / "t.xlsx")
    weights, groups = cpi.parse_groups_xls(tmp_path / "t.xlsx")
    assert weights["transport"] == pytest.approx(23.4)
    assert len(groups) == 26 * 13
    assert ("2020-06", "all_items") in {(m, g) for m, g, _ in groups}
    res = cpi.check_groups(weights, groups)
    assert res["compared"] == 26 and res["mismatches"] == 0


def test_group_check_catches_a_headline_that_disagrees_with_its_groups(tmp_path):
    make_group_workbook(tmp_path / "t.xlsx")
    weights, groups = cpi.parse_groups_xls(tmp_path / "t.xlsx")
    groups = [(m, g, v + 0.5 if (m, g) == ("2020-03", "all_items") else v) for m, g, v in groups]
    res = cpi.check_groups(weights, groups)
    assert res["mismatches"] == 1 and res["examples"][0]["month"] == "2020-03"


def test_contributions_add_up_and_agency_table_errors_are_found(tmp_path):
    rows = make_group_workbook(tmp_path / "t.xlsx", bad_contrib_month="2020-10")
    weights, groups = cpi.parse_groups_xls(tmp_path / "t.xlsx")
    published = cpi.parse_contributions_xls(tmp_path / "t.xlsx")
    assert {m for m, _, _ in published} == {m for m, _, _ in rows if m >= "2020-01"}
    computed = cpi.compute_contributions(weights, groups)
    res = cpi.check_contributions(published, computed, obs_from(rows))
    assert res["recomputed_mismatches"] == 0
    assert res["agency_table_months_off"] == 1
    assert res["examples"][0]["month"] == "2020-10"
    assert res["examples"][0]["largest_gap_group"] == "transport"


def test_a_price_jump_shows_up_in_its_group(tmp_path):
    rows = make_group_workbook(tmp_path / "t.xlsx", transport_jump_at=20)
    weights, groups = cpi.parse_groups_xls(tmp_path / "t.xlsx")
    c = {(m, g): v for m, g, v in cpi.compute_contributions(weights, groups)}
    month = rows[20][0]
    top = max(cpi.GROUPS, key=lambda g: c[(month, g)])
    assert top == "transport" and c[(month, "transport")] > 4  # 23.4% weight x 20% jump
