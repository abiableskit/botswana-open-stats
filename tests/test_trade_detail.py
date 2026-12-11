"""Exports by commodity group (Table 2.2) and by destination (Table 3.2A), from synthetic page text."""

from bwstats import trade_detail as td
from bwstats.trade import Digest, Row

# The rotated header as pdfplumber extracts it: each word reversed.
HEADER_2026 = """SH
\\ doireP laoC reppoC
sdnomaiD
dloG
stcudorP leetS & norI
elttaC eviL
lacirtcelE & yrenihcaM tnempiuqE
stcudorP taeM & taeM
citsalP & citsalP stcudorP
hsA adoS & tlaS selitxeT
tropsnarT & selciheV tnempiuqE sdooG rehtO sdooG
latoT"""
HEADER_2017 = ("SH \\ doireP & reppoC lekciN sdnomaiD dloG & sediH snikS leetS norI detaleR & stcudorP yrenihcaM "
               "lacirtcelE & tnempiuqE & taeM taeM stcudorP & citsalP citsalP stcudorP adoS & tlaS hsA selitxeT & "
               "selciheV tropsnarT tnempiuqE srehtO latoT")


def table22(header: str, rows: list[str], title_tail: str = "January 2026 to March 2026 (Million Pula)") -> str:
    return "\n".join(["Monthly Digest", f"Table 2.2 Principal Export Commodity Groups – {title_tail}", header, *rows,
                      "Change (2.1 ) 11.0 (2,441.4 ) 2.5 0.2 0.0 (90.4 ) 1.8 (2.1 ) (27.4 ) 0.6 (26.8 ) (65.8 ) (2,639.7 )",
                      "% Contribution",
                      "Feb_2026 0.5 17.5 69.4 0.0 0.6 0.0 4.2 0.0 0.7 2.0 0.5 0.9 3.7 100.0",
                      "Mar_2026 0.7 27.5 56.6 0.1 1.0 0.0 4.6 0.1 1.0 2.6 0.8 0.8 4.4 100.0"])


ROWS_2026 = [
    "Jan_2026 21.8 1,236.2 2,925.4 0.0 29.1 0.0 270.5 55.0 41.9 118.8 32.0 75.1 129.4 4,935.2",
    "Feb 18.7 945.6 3,871.4 0.0 31.0 0.0 371.0 27.5 41.0 107.2 34.5 53.6 137.9 5,639.4",
    "Mar 18.8 762.2 2,580.1 0.0 20.1 0.0 263.7 24.5 38.8 58.4 30.6 70.0 95.4 3,962.6",
    "Q1 59.3 2,944.0 9,376.9 0.0 80.2 0.0 905.2 107.0 121.7 284.4 97.1 198.7 362.7 14,537.2",
]


def test_header_groups_reversed_and_ordered():
    g = td.header_groups(HEADER_2026, 14)
    assert g == ["coal", "copper", "diamonds", "gold", "iron_steel", "live_cattle", "machinery", "meat", "plastics",
                 "salt_soda_ash", "textiles", "vehicles", "other", "total"]
    g17 = td.header_groups(HEADER_2017, 13)
    assert g17[:4] == ["copper", "diamonds", "gold", "hides_skins"] and g17[-2:] == ["other", "total"]
    assert td.header_groups(HEADER_2026, 13) is None  # the header must explain every column


def test_parse_groups_skips_contents_and_percentage_rows():
    contents = "TABLE OF CONTENTS\nTable 2.2: Principal Exports Commodity Groups – January 2025 to March 2026 (Million Pula)\n12"
    pages = [contents, table22(HEADER_2026, ROWS_2026)]
    groups, rows = td.parse_groups(pages)
    months = [r for r in rows if r.kind == "month"]
    assert [r.label for r in months] == ["2026-01", "2026-02", "2026-03"]  # not the "% Contribution" repeats
    copper = groups.index("copper")
    assert months[0].values[copper] == 1236.2 and months[-1].values[-1] == 3962.6


def test_spaced_thousands_are_rejoined():
    rows = ["Jan_2014 412.9 5 455.0 33.2 7.4 25.6 56.2 22.3 19.6 41.9 25.8 38.9 71.9 6 210.6",
            "Feb 276.4 4,458.8 42.2 5.5 39.8 71.5 48.0 17.8 46.0 33.0 64.1 96.0 5,199.2",
            "Mar 216.7 5,127.8 32.7 3.0 45.2 70.5 30.1 19.6 48.9 23.7 50.1 101.7 5,770.0",
            "Apr 257.1 6 105.8 36.6 4.7 37.9 103.7 40.8 16.6 40.5 30.9 118.7 94.3 6 887.6"]
    groups, parsed = td.parse_groups([table22(HEADER_2017, rows, "January 2014 to April 2014 (Million Pula)")])
    jan = next(r for r in parsed if r.label == "2014-01")
    assert len(groups) == 13 and jan.values[groups.index("diamonds")] == 5455.0 and jan.values[-1] == 6210.6


def _digest(totals: dict[str, float], diamonds: dict[str, float]) -> Digest:
    trade = [Row("month", m, (0, 0, 0, 0, t, 0, t, 0)) for m, t in totals.items()]
    dia = [Row("month", m, (0,) * 11 + (d,)) for m, d in diamonds.items()]
    return Digest("2026-03", trade, dia, [])


def test_check_three_ways():
    groups, rows = td.parse_groups([table22(HEADER_2026, ROWS_2026)])
    d = td.Detail(groups, rows)
    ok = _digest({"2026-01": 4935.2, "2026-02": 5639.4, "2026-03": 3962.6},
                 {"2026-01": 2925.4, "2026-02": 3871.4, "2026-03": 2580.1})
    assert td.check("2026-03", d, ok) == []
    off = _digest({"2026-01": 4935.2, "2026-02": 5639.4, "2026-03": 4100.0},
                  {"2026-01": 2925.4, "2026-02": 3800.0, "2026-03": 2580.1})
    bad = td.check("2026-03", d, off)
    assert {(b["row"], b["identity"]) for b in bad} == {
        ("2026-03", "total equals Table 1.0 total exports"), ("2026-02", "diamonds equal Table 2.3 diamond exports")}


def test_groups_that_dont_add_up_are_reported():
    rows = list(ROWS_2026)
    rows[1] = rows[1].replace("945.6", "985.6")  # copper 40 too high, total unchanged
    groups, parsed = td.parse_groups([table22(HEADER_2026, rows)])
    bad = td.check("2026-03", td.Detail(groups, parsed), _digest({}, {}))
    assert [(b["row"], b["identity"]) for b in bad] == [("2026-02", "groups add up to the total")]


def test_partners_with_regions_and_two_line_names():
    page = "\n".join([
        "Table 3.2A: Principal Exports by Country, Region and Principal Export Commodity Groups –",
        "September 2026 (Million Pula)", HEADER_2026, "noitubirtnoC %",
        "South Africa 23.6 0.0 100.7 0.0 27.6 0.0 170.2 1.8 34.8 92.0 22.7 18.1 74.6 566.1 11.9",
        "SACU 30.9 1.4 106.6 0.0 32.4 0.0 187.7 2.0 36.6 92.0 23.1 28.7 90.8 632.1 13.3",
        "UAE 0.0 0.0 1,372.3 0.0 0.0 0.0 0.1 0.0 0.0 0.0 0.0 0.0 4.4 1,376.8 29.0",
        "Hong Kong 0.0 0.0 49.5 0.0 0.0 0.0 0.0 0.0 0.0 0.0 0.0 0.0 0.0 49.5 1.0",
        "Belgium 0.0 0.0 474.0 0.0 0.0 0.0 0.0 0.0 0.0 0.0 0.0 0.0 0.0 474.0 10.0",
        "Rest of the 0.0 0.0 22.5 0.0 0.0 0.0 0.4 0.0 0.0 0.0 0.1 0.0 0.5 23.4 0.5",
        "World",
        "Total 31.7 1,303.3 2,683.8 2.5 46.1 0.0 219.4 4.6 49.1 122.8 38.8 36.4 207.5 4,745.9 100.0",
        "Table 3.2B: Principal Exports Commodity Groups as a Percentage of Total Exports",
        "South Africa 4.2 0.0 17.8 0.0 4.9 0.0 30.1 0.3 6.1 16.3 4.0 3.2 13.2 100.0",
    ])
    month, partners = td.parse_partners(["TABLE OF CONTENTS\nTable 3.2A: Principal Exports by Country", page], 14)
    assert month == "2026-09"
    by = {n: (v, reg) for n, v, reg in partners}
    assert by["UAE"] == (1376.8, False) and by["Hong Kong"] == (49.5, False)
    assert by["SACU"][1] and by["Rest of the World"] == (23.4, True) and by["Total"] == (4745.9, True)
    assert "South Africa" in by and by["South Africa"][0] == 566.1  # not the percentage table below
