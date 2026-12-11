"""Quarterly GDP: release links, Table 3 in both layouts, and the checks. Synthetic text, no internet."""

from bwstats import gdp


def test_link_period_variants():
    cases = {
        "Gross Domestic Product Second Quarter Of 2026": "2026-Q2",
        "Gross Domestic Product - First Quarter 2026": "2026-Q1",
        "Gross Domestic Product Quarter 2, 2022": "2022-Q2",
        "Gross Domestic Product  Q 4  2019": "2019-Q4",
        "Gross Domestic Product Q3  December 2016": "2016-Q3",
        "Gross Domestic Product Quarter 1 of 2025": "2025-Q1",
        "GDP%20Q2%202018.pdf": "2018-Q2",
        "National Accounts Statistics Report 2022": None,
    }
    for text, want in cases.items():
        assert gdp.link_period(text) == want, text


def test_find_releases_skips_reports_and_pairs_workbooks():
    html = """
    <a href="/files/publications/Gross%20Domestic%20Product%20Second%20Quarter%20Of%202026.pdf">Gross Domestic Product Second Quarter Of 2026</a>
    <a href="/files/publications/2026%20Q2%20GDP%20Stats%20Brief%20Tables.xls"><svg/></a>
    <a href="/files/publications/National%20Accounts%20Statistics%20Report%202022.pdf">National Accounts Statistics Report 2022</a>
    <a href="/files/publications/GDP%20Q2%202018.pdf">Gross Domestic Product   Q2 2018</a>
    <a href="/files/Consumer%20Price%20Index%20October%202026.pdf">Consumer Price Index October 2026</a>
    """
    rels = gdp.find_releases(html, "https://example.org/publication-by-sector/national-accounts")
    assert [r.period for r in rels] == ["2018-Q2", "2026-Q2"]
    assert rels[1].xls_url.endswith("Tables.xls") and rels[0].xls_url is None


def _table(base: str, rows: list[str]) -> list[str]:
    return [
        "TABLE OF CONTENTS\nTable 3: Value Added by Kind of Economic Activity at Constant 2016 Prices (P million)....12",
        "\n".join([f"TABLE 3: Value Added by Kind of Economic Activity at Constant {base} Prices (P million)",
                   "radnelaC raey erutlucirgA gniniM", *rows[:5]]),
        "\n".join([f"TABLE 3 CONT'D: Value Added by Kind of Economic Activity at Constant {base} Prices (P million)",
                   *rows[5:],
                   "TABLE 4: Percentage Change in Gross Value Added by Kind of Economic Activity",
                   "2026 Q1 1.0 2.0 3.0 4.0 5.0 6.0"]),
    ]


ROWS = [
    "2024 3,265.9 33,577.6 10,682.0 2,725.9 198,675.1",
    "2025 3,312.6 28,874.1 10,889.1 2,273.8 197,217.0",
    "2024 Q1 800.0 9,000.0 2,600.0 700.0 50,000.0",
    "Q2 810.0 8,000.0 2,650.0 650.0 49,000.0",
    "Q3 820.0 8,500.0 2,700.0 680.0 49,500.0",
    "Q4 835.9 8,077.6 2,732.0 695.9 50,175.1",
    "2025 Q1 820.0 7,000.0 2,700.0 560.0 49,000.0",
    "Q2 830.0 7,200.0 2,710.0 570.0 49,200.0",
    "Q3 830.0 7,300.0 2,730.0 570.0 49,500.0",
    "Q4 832.6 7,374.1 2,749.1 573.8 49,517.0",
    "2026 Q1 840.0 6,800.0 2,760.0 580.0 50,700.0",
    "Q2 845.0 (100.0) 2,770.0 585.0 51,500.0",
]


def test_parse_table3_rows_base_and_last_quarter():
    p = gdp.parse_table3(_table("2016", ROWS))
    assert p.base == "2016" and p.width == 5
    assert p.rows["2024"] == (3265.9, 33577.6, 198675.1)
    assert p.rows["2024-Q2"] == (810.0, 8000.0, 49000.0)
    assert p.rows["2026-Q2"] == (845.0, -100.0, 51500.0)  # parentheses are negative; quarters carry the year
    assert p.last_quarter == "2026-Q2"
    assert "2026-Q1" in p.rows and p.rows["2026-Q1"][2] == 50700.0  # Table 4 isn't read into Table 3


def test_quarters_add_up_check():
    p = gdp.parse_table3(_table("2016", ROWS))
    checked, bad = gdp.check_quarters("2026-Q2", p)
    assert checked == 6 and bad == []
    rows = list(ROWS)
    rows[3] = "Q2 810.0 8,000.0 2,650.0 650.0 49,900.0"  # GDP 900 too high
    _, bad = gdp.check_quarters("2026-Q2", gdp.parse_table3(_table("2016", rows)))
    assert [(b["year"], b["measure"]) for b in bad] == [("2024", "gdp")]


def test_growth_and_latest():
    levels = {"2024-Q1": 100.0, "2025-Q1": 103.0, "2025-Q2": 50.0, "2025": 400.0}
    assert gdp.growth(levels) == {"2025-Q1": 3.0}
    obs = [gdp.Obs("2018-Q2", "2006", "2017-Q1", "gdp", 22000.0), gdp.Obs("2026-Q2", "2016", "2017-Q1", "gdp", 41000.0),
           gdp.Obs("2025-Q4", "2016", "2017-Q1", "gdp", 40900.0)]
    assert [o.value for o in gdp.latest(obs)] == [41000.0]


def test_agreement_counts_revisions_within_a_base():
    obs = [gdp.Obs("2025-Q3", "2016", "2025-Q3", "gdp", 100.0), gdp.Obs("2025-Q4", "2016", "2025-Q3", "gdp", 102.0),
           gdp.Obs("2025-Q4", "2016", "2025-Q2", "gdp", 99.0), gdp.Obs("2026-Q1", "2016", "2025-Q2", "gdp", 99.0),
           gdp.Obs("2018-Q2", "2006", "2017-Q1", "gdp", 22000.0)]
    a = gdp.check_agreement(obs)
    assert a["values_published_more_than_once"] == 2 and a["revised"] == 1
    assert a["gdp_median_abs_revision_pct"] == round((100 * 2 / 102 + 0) / 2, 2)


def test_share_rows_from_a_two_page_spread_are_skipped():
    pages = ["\n".join(["Table 3: Value Added by Kind of Economic Activity at Constant 2006 Prices (P million)",
                         "2024 Q1 2.3 16.4 6.1 -0.0 81.2 100.0", "Q2 2.4 24.4 5.5 -0.4 68.1 100.0", *ROWS])]
    p = gdp.parse_table3(pages)
    assert p.rows["2024-Q1"] == (800.0, 9000.0, 50000.0) and p.rows["2024-Q2"] == (810.0, 8000.0, 49000.0)
