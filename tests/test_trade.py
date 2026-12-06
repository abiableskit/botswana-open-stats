"""Trade parser and its checks, on synthetic digests laid out like the real ones (no internet)."""

from __future__ import annotations

from pathlib import Path

import openpyxl
import pytest
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table

from bwstats import trade

MON = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def months(start: tuple[int, int], n: int, shift: float = 0.0):
    """n months of trade that satisfies every identity: (y, m, [8 flows], [12 diamond columns])."""
    out = []
    y, m = start
    for k in range(n):
        cif = round(7000 + 37.3 * k + shift, 1)
        fr, ins = round(330 + k % 7, 1), round(2 + 0.1 * (k % 5), 1)
        fob = round(cif - fr - ins, 1)
        dom = round(5000 + 91.7 * ((k * 7) % 11), 1)
        rex = round(0.3 * (k % 4), 1)
        tot = round(dom + rex, 1)
        dimp = [round(10.0 + k, 1), 0.1, 0.0, round(500.0 + 3 * k, 1), 100.0]
        dexp = [0.0, 1.5, 0.0, round(2500.0 + 13 * k, 1), 400.0]
        out.append((y, m, [cif, fob, fr, ins, dom, rex, tot, round(tot - cif, 1)],
                    dimp + [round(sum(dimp), 1)] + dexp + [round(sum(dexp), 1)]))
        m += 1
        if m > 12:
            y, m = y + 1, 1
    return out


def fmt(v: float) -> str:
    s = f"{abs(v):,.1f}"
    return f"({s} )" if v < 0 else s  # the digests print negatives as "(4,010.7 )"


def table_rows(rows, which: int, broken_quarter=None):
    """Rows as printed: year on January (and the first) row only, quarter and year subtotals between them."""
    out, q = [], []
    for i, (y, m, flows, dia) in enumerate(rows):
        vals = flows if which == 1 else dia
        label = f"{MON[m - 1]}_{y}" if m == 1 or i == 0 else MON[m - 1]
        out.append([label] + [fmt(v) for v in vals])
        q.append(vals)
        if m % 3 == 0:
            if len(q) == 3:
                s = [round(sum(c), 1) for c in zip(*q)]
                if (y, m // 3) == broken_quarter:  # like Q1 2026 in the September 2026 digest
                    s = [s[0], s[0]] + [0.0] * (len(s) - 3) + [-s[0]]
                out.append([f"Q{m // 3}"] + [fmt(v) for v in s])
            q = []
        if m == 12:
            year = [r for r in rows if r[0] == y]
            if len(year) == 12:
                yv = [round(sum(c), 1) for c in zip(*[(r[2] if which == 1 else r[3]) for r in year])]
                out.append([f"Total_{y}"] + [fmt(v) for v in yv])
    return out


def make_digest(path: Path, rows, split_at=None, revision=None, broken_quarter=None, tweak=None):
    """A digest with a contents page, Table A (optional), Table 1.0 (optionally continued on a second page),
    another table, then Table 2.3."""
    styles = getSampleStyleSheet()
    t1 = table_rows(rows, 1, broken_quarter)
    if tweak:
        t1 = tweak(t1)
    head = [["Period\\ Flow Type", "Imports CIF", "Imports FOB", "Freight", "Insurance", "Domestic Exports",
             "Re-Exports", "Total Exports", "Trade Balance"]]
    story = [Paragraph("List of Tables", styles["Normal"]),
             Paragraph("Table 1.0: Total Merchandise Trade – January to September (Million Pula)........11", styles["Normal"]),
             PageBreak()]
    if revision:
        story += [Paragraph("TABLE A: Data Revision: two months (Million Pula)", styles["Normal"]),
                  Table([["Period", "Imports", "Exports", "Balance"] * 3] +
                        [[lab] + [fmt(v) for v in vals] for lab, vals in revision]), PageBreak()]
    if split_at:
        story += [Paragraph("Table 1.0: Total Merchandise Trade – (Million Pula)", styles["Normal"]),
                  Table(head + t1[:split_at]), PageBreak(),
                  Paragraph("Table 1.0 Continued: Total Merchandise Trade – (Million Pula)", styles["Normal"]),
                  Table(head + t1[split_at:]), PageBreak()]
    else:
        story += [Paragraph("Table 1.0: Total Merchandise Trade – (Million Pula)", styles["Normal"]),
                  Table(head + t1), PageBreak()]
    story += [Paragraph("Table 2.2 Principal Export Commodity Groups (Million Pula)", styles["Normal"]),
              Table([["Jan_2025"] + ["1.0"] * 14]), PageBreak(),
              Paragraph("Table 2.3: Diamonds Trade – (Million Pula)", styles["Normal"]), Spacer(1, 6),
              Table([["Period", "71021000", "71022100", "71022900", "71023100", "71023900", "Total"] * 2] +
                    table_rows(rows, 23))]
    SimpleDocTemplate(str(path), pagesize=landscape(A4)).build(story)


def make_workbook(path: Path, rows, offset: float = 0.0):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Table 1.0"
    ws.append(["TABLE 1.0: Total Merchandise Trade"])
    ws.append([])
    ws.append(["Period\\ FlowType", "Imports CIF", "Imports FOB", "Freight", "Insurance", "Domestic Exports",
               "Re-Exports", "Total Exports", "Trade Balance"])
    for i, (y, m, flows, _) in enumerate(rows):
        ws.append([f"{MON[m - 1]}_{y}" if m == 1 or i == 0 else MON[m - 1]] + [flows[0] + offset] + flows[1:])
    ws2 = wb.create_sheet("2.3")  # sheet names vary; the reader goes by the title inside
    ws2.append(["Table 2.3: Diamonds Trade – January 2025 to September 2026 (Million Pula)"])
    ws2.append(["Flow Type", "Imports", "", "", "", "", "", "Total Exports"])
    ws2.append(["Period \\ HS", 71021000.0, 71022100.0, 71022900.0, 71023100.0, 71023900.0, "Total"] * 1)
    for i, (y, m, _, dia) in enumerate(rows):
        ws2.append([f"{MON[m - 1]}_{y}" if m == 1 or i == 0 else MON[m - 1]] + dia)
    wb.save(path)


def test_parses_trade_and_diamonds(tmp_path):
    rows = months((2025, 1), 21)
    make_digest(tmp_path / "d.pdf", rows)
    d = trade.parse_digest(tmp_path / "d.pdf")
    assert d.release == "2026-09"
    month_rows = [r for r in d.trade if r.kind == "month"]
    assert len(month_rows) == 21 and month_rows[0].label == "2025-01" and month_rows[12].label == "2026-01"
    assert [r.label for r in d.trade if r.kind != "month"][:2] == ["2025-Q1", "2025-Q2"]
    assert "2025" in {r.label for r in d.trade if r.kind == "year"}
    obs = {(o.month, o.measure): o.value for o in d.obs()}
    y, m, flows, dia = rows[3]
    assert obs[("2025-04", "imports_cif")] == flows[0]
    assert obs[("2025-04", "trade_balance")] == flows[7] < 0           # "(1,234.5 )" read as negative
    assert obs[("2025-04", "diamond_exports")] == dia[11]
    assert obs[("2025-04", "non_diamond_exports")] == pytest.approx(flows[6] - dia[11])
    assert {o.measure for o in d.obs()} == set(trade.MEASURES)


def test_identities_and_subtotals_hold_on_a_clean_digest(tmp_path):
    make_digest(tmp_path / "d.pdf", months((2025, 1), 21))
    d = trade.parse_digest(tmp_path / "d.pdf")
    assert trade.check_identities(d.release, d) == []
    n, bad = trade.check_subtotals(d.release, d.trade, "1.0")
    assert n == 8 and bad == []  # 6 full quarters + Q3 2026 + Total_2025
    assert trade.check_subtotals(d.release, d.diamonds, "2.3")[1] == []


def test_subtotal_check_catches_a_broken_quarter(tmp_path):
    make_digest(tmp_path / "d.pdf", months((2025, 1), 21), broken_quarter=(2026, 1))
    d = trade.parse_digest(tmp_path / "d.pdf")
    _, bad = trade.check_subtotals(d.release, d.trade, "1.0")
    assert [b["row"] for b in bad] == ["2026-Q1"]
    assert {"total_exports", "domestic_exports"} <= set(bad[0]["columns"])
    assert "imports_cif" not in bad[0]["columns"]


def test_identity_check_catches_a_wrong_balance(tmp_path):
    def bad_balance(t1):
        t1[4][8] = fmt(123.4)  # 2025-04's balance
        return t1

    make_digest(tmp_path / "d.pdf", months((2025, 1), 15), tweak=bad_balance)
    d = trade.parse_digest(tmp_path / "d.pdf")
    probs = trade.check_identities(d.release, d)
    assert [(p["row"], p["identity"]) for p in probs] == [("2025-04", "balance = exports - imports")]


def test_table_continued_on_the_next_page(tmp_path):
    rows = months((2012, 1), 55)
    make_digest(tmp_path / "d.pdf", rows, split_at=30)
    d = trade.parse_digest(tmp_path / "d.pdf")
    assert len([r for r in d.trade if r.kind == "month"]) == 55
    assert d.release == "2016-07"


def test_agreement_reports_revisions_and_settling():
    O = trade.Obs
    obs = [O("2026-07", "2026-06", "total_exports", 5000.0), O("2026-08", "2026-06", "total_exports", 5300.0),
           O("2026-09", "2026-06", "total_exports", 5300.0), O("2026-08", "2026-07", "total_exports", 6000.0),
           O("2026-09", "2026-07", "total_exports", 6000.0)]
    res = trade.check_agreement(obs)
    assert res["revised"] == 1 and res["values_published_more_than_once"] == 2
    s = res["revision_summary"]["total_exports"]
    assert s["largest_revision_pct"] == 6.0 and s["revised_after_first_print"] == 1
    assert res["largest_revisions"][0]["by_release"] == {"2026-07": 5000.0, "2026-08": 5300.0, "2026-09": 5300.0}


def test_revision_table_is_checked_against_both_digests(tmp_path):
    old = months((2025, 1), 20)
    new = months((2025, 1), 21, shift=0.0)
    # The new digest revises August 2026 imports up by 100.
    y, m, f, dia = new[19]
    f = [f[0] + 100, f[1] + 100] + f[2:7] + [round(f[6] - f[0] - 100, 1)]
    new[19] = (y, m, f, dia)
    aug_old, aug_new = old[19][2], new[19][2]
    good = [("Aug_2026", [aug_old[0], aug_old[6], aug_old[7], aug_new[0], aug_new[6], aug_new[7]])]
    make_digest(tmp_path / "a.pdf", old)
    make_digest(tmp_path / "b.pdf", new, revision=good)
    digests = {"2026-08": trade.parse_digest(tmp_path / "a.pdf"), "2026-09": trade.parse_digest(tmp_path / "b.pdf")}
    assert digests["2026-09"].revision[0][0] == "2026-08"
    res = trade.check_revision_tables(digests)
    assert res["compared"] == 6 and res["mismatches"] == 0
    wrong = [("Aug_2026", [aug_old[0] + 50, aug_old[6], aug_old[7], aug_new[0], aug_new[6], aug_new[7]])]
    make_digest(tmp_path / "b.pdf", new, revision=wrong)
    digests["2026-09"] = trade.parse_digest(tmp_path / "b.pdf")
    res = trade.check_revision_tables(digests)
    assert res["mismatches"] == 1 and res["examples"][0]["side"] == "previous digest"


def test_workbook_cross_check(tmp_path):
    rows = months((2025, 1), 21)
    make_digest(tmp_path / "d.pdf", rows)
    obs = trade.parse_digest(tmp_path / "d.pdf").obs()
    make_workbook(tmp_path / "ok.xlsx", rows, offset=0.04)  # full precision, same once rounded
    wb = trade.parse_workbook(tmp_path / "ok.xlsx")
    assert wb.release == "2026-09"
    res = trade.check_against_workbook(obs, wb, "x")
    assert res["compared"] == 21 * 10 and res["mismatches"] == 0
    make_workbook(tmp_path / "bad.xlsx", rows, offset=0.4)
    assert trade.check_against_workbook(obs, trade.parse_workbook(tmp_path / "bad.xlsx"), "x")["mismatches"] == 21


def test_latest_release_wins():
    O = trade.Obs
    obs = [O("2026-08", "2026-07", "imports_cif", 7249.2), O("2026-09", "2026-07", "imports_cif", 7253.8)]
    assert trade.latest_values(obs)[0].value == 7253.8


def test_find_releases():
    base = "/sites/default/files/publications/"
    html = f"""
    <a href="/sites/default/files/International%20Merchandise%20Trade%20Statistics%20Monthly%20Digest-September%202026.pdf">International Merchandise Trade Statistics Monthly Digest- September 2026</a>
    <a href="{base}International%20Merchandise%20Trade%20Statistics%20Monthly%20Digest-September%202026.pdf">International Merchandise Trade Statistics Monthly Digest- September 2026</a>
    <a href="/sites/default/files/Publication%20Tables/IMTS%20September%202026%20Tables.xls"><svg></svg></a>
    <a href="{base}Botswana%20Food%20and%20Beverages%20Imports%20August%202026.pdf">Botswana Food and Beverage Imports - August 2026</a>
    <a href="{base}International%20Merchandise%20Trade%20Statistics%20Annual%20Report%202024.pdf">International Merchandise Trade Statistics Annual Report 2024</a>
    <a href="{base}IMTS%20June%20%20July%202023.pdf">International Merchandise Trade Statistics June &amp; July 2023</a>
    <a href="{base}IMTS%20Feruary%202023%20Revised.pdf">International  Merchandise Trade Statistics V2</a>
    <a href="{base}IMTS%20Feruary%202023%20Revised_0.pdf">International Merchandise Trade Data 2023</a>
    <a href="{base}BIMTS%20October%202020.pdf">International Merchandise Trade Statistics October 2020</a>
    """
    rel = trade.find_releases(html, "https://example.org/publication-by-sector/2778")
    assert [r.period for r in rel] == ["2020-10", "2023-02", "2023-02", "2023-07", "2026-09"]
    sep = rel[-1]
    assert "/publications/" in sep.pdf_url and sep.xls_url.endswith(".xls")
    assert all(r.xls_url is None for r in rel[:-1])
    # two uploads of February 2023: both "Revised", the one listed first on the page wins
    feb = [r for r in rel if r.period == "2023-02"]
    assert max(feb, key=trade._version_rank).pdf_url.endswith("Revised.pdf")


@pytest.mark.parametrize("text,period", [
    ("International Merchandise Trade Statistics June & July 2023", "2023-07"),
    ("IMTS Feruary 2023 Revised.pdf", "2023-02"),
    ("International Merchandise Trade Statistics September & Octob", None),  # truncated: no year
    ("IMTS FEBRUARY  MARCH 2020 R.pdf", "2020-03"),
])
def test_link_period(text, period):
    assert trade.link_period(text) == period


def test_version_rank_prefers_a_later_version():
    R = trade.Release
    a = R("2026-05", "Digest May 2026", "https://x/International%20Merchandise%20Trade%20Statistics-Monthly%20Digest%20May%202026.pdf", None, 3)
    b = R("2026-05", "Digest May 2026", "https://x/International%20Merchandise%20Trade%20Statistics-Monthly%20Digest%20May%202026%20Version%202.pdf", None, 5)
    assert max([a, b], key=trade._version_rank) is b


@pytest.mark.parametrize("text,expected", [
    ("7,198.8 6,841.5 (4,010.7 )", [7198.8, 6841.5, -4010.7]),  # space before the closing bracket
    ("P7, 234.7 1, 368.5", [7234.7, 1368.5]),                    # "1, 368.5": thousands split by a space
    ("1 0 .6 6,0", [10.6, 6.0]),                                 # split digits, decimal comma (as in CPI)
])
def test_tokens(text, expected):
    assert trade._tokens(text)[: len(expected)] == expected


# ---------------------------------------------------------------- layouts found in the real archive

def make_awkward_digest(path: Path, rows, start: str):
    """Everything the real archive throws at the parser at once: a preface that quotes the tables' titles
    (June 2022, November 2023), month rows with no year at all (2019-2021, 2023), a "Cont’d" second page
    (2016-2017), diamonds printed exports-first (2020-2022) with one HS code dropped (2026)."""
    styles = getSampleStyleSheet()
    strip = lambda t: [[r[0].split("_")[0] if not r[0].startswith("Total") else r[0]] + r[1:] for r in t]
    t1 = strip(table_rows(rows, 1))
    dia = []
    for r in strip(table_rows(rows, 23)):
        v = r[1:]
        dia.append([r[0]] + v[6:8] + v[9:12] + v[0:2] + v[3:6])  # exports first, 71022900 dropped
    span = f"{start} to September 2026"
    story = [Paragraph(f"Preface: this version corrects Table 1.0: Total Merchandise Trade – {span} and "
                       f"Table 2.3: Diamonds Trade – {span}, whose headings were interchanged.", styles["Normal"]),
             PageBreak(),
             Paragraph(f"Table 1.0: Total Merchandise Trade – {span} (Million Pula)", styles["Normal"]),
             Table(t1[:20]), PageBreak(),
             Paragraph(f"Table 1 Cont’d: Total Merchandise Trade – {span} (Million Pula)", styles["Normal"]),
             Table(t1[20:]), PageBreak(),
             Paragraph(f"Table 2.3: Diamonds Trade – {span} (Million Pula)", styles["Normal"]),
             Paragraph("Flow Type Total Exports Imports", styles["Normal"]),
             Table(dia)]
    SimpleDocTemplate(str(path), pagesize=landscape(A4)).build(story)


def test_awkward_layouts(tmp_path):
    rows = months((2025, 1), 21)
    make_awkward_digest(tmp_path / "d.pdf", rows, "January 2025")
    d = trade.parse_digest(tmp_path / "d.pdf")
    assert d.release == "2026-09"
    assert [r.label for r in d.trade if r.kind == "month"] == [f"{y}-{m:02d}" for y, m, _, _ in rows]
    obs = {(o.month, o.measure): o.value for o in d.obs()}
    y, m, flows, dia = rows[14]
    assert obs[("2026-03", "imports_cif")] == flows[0]
    assert obs[("2026-03", "diamond_exports")] == dia[11] and obs[("2026-03", "diamond_imports")] == dia[5]
    assert trade.check_identities(d.release, d) == []
    assert trade.check_subtotals(d.release, d.diamonds, "2.3")[1] == []


def test_year_rows_correct_a_wrong_start_year(tmp_path):
    """If the title's span is wrong (or missing) the "Total_YYYY" rows still put the months in the right year."""
    rows = months((2025, 1), 21)
    make_awkward_digest(tmp_path / "d.pdf", rows, "January 2024")
    d = trade.parse_digest(tmp_path / "d.pdf")
    assert [r.label for r in d.trade if r.kind == "month"][:13][-1] == "2026-01"
    assert d.release == "2026-09"


def test_blank_cell_is_rebuilt_from_the_identities():
    # December 2024: re-exports printed blank; domestic and total exports equal.
    row = [7927.2, 7586.1, 338.2, 3.0, 3117.7, 3117.7, -4809.6]
    prev = (9302.2, 8889.1, 410.7, 2.3, 4021.1, 0.7, 4021.8, -5280.4)
    vals, col = trade._fill_blank(row, prev)
    assert col == "re_exports" and vals[5] == 0.0 and len(vals) == 8
    vals, col = trade._fill_blank([7927.2, 7586.1, 338.2, 3.0, 3117.7, 999.0, -4809.6], prev)
    assert col is None  # nothing fits: the row is left out rather than guessed


def test_workbook_layouts(tmp_path):
    """Sheet named "1", labels in the second column, a blank re-exports cell, the start year only in the title."""
    rows = months((2025, 1), 13)
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "1"
    ws.append([None, "Table 1.0: Total Merchandise Trade – January 2025 to January 2026 (Million Pula)"])
    ws.append([None, "Period\\ Flow Type", "Imports CIF", "Imports FOB", "Freight", "Insurance", "Domestic Exports",
               "Re-Exports", "Total Exports", "Trade Balance"])
    for y, m, flows, _ in rows:
        f = list(flows)
        if f[5] == 0:
            f[5] = None
        ws.append(["2025" if (y, m) == (2025, 1) else None, MON[m - 1]] + f)
    wb.save(tmp_path / "w.xlsx")
    d = trade.parse_workbook(tmp_path / "w.xlsx")
    assert d.release == "2026-01" and len(d.trade) == 13
    assert {r.values[5] for r in d.trade if r.kind == "month"} >= {0.0}


def test_workbook_in_pula_and_a_second_table_below(tmp_path):
    """February 2026: Table 1.0 in pula, not million pula. January 2025: the previous month's table is pasted
    below the current one, and must not be read as more months."""
    rows = months((2025, 1), 3)
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["Table 1.0: Total Merchandise Trade – January 2025 to March 2025 (Million Pula)"])
    ws.append(["Period\\ FlowType", "Imports CIF", "Imports FOB", "Freight", "Insurance", "Domestic Exports",
               "Re-Exports", "Total Exports", "Trade Balance"])
    for i, (y, m, flows, _) in enumerate(rows):
        ws.append([f"{MON[m - 1]}_{y}" if i == 0 else MON[m - 1]] + [v * 1e6 for v in flows])
    ws.append([])
    ws.append(["Table 1.0: Total Merchandise Trade – January 2024 to February 2025 (Million Pula)"])
    ws.append(["Period\\ FlowType", "Imports CIF"])
    ws.append(["Jan_2024"] + [1.0] * 8)
    wb.save(tmp_path / "w.xlsx")
    d = trade.parse_workbook(tmp_path / "w.xlsx")
    assert [r.label for r in d.trade] == ["2025-01", "2025-02", "2025-03"]
    assert d.trade[0].values[0] == pytest.approx(rows[0][2][0])
    assert d.notes == ("Table 1.0 in pula, divided by 1,000,000",)
