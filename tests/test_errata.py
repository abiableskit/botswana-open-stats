"""The agency-errors list, built from small synthetic check reports."""

import csv
import json

from bwstats import errata

CPI = {"checks": {
    "arithmetic": {"problems": [{"month": "2013-11", "measure": "all_items", "published": 4.1, "implied": 4.38,
                                 "releases": 20, "first_release": "2013-11", "last_release": "2015-06"}]},
    "contributions_add_up_to_inflation": {"examples": [
        {"month": "2021-10", "inflation": 8.8, "table_sum": 8.921, "recomputed_sum": 8.821, "largest_gap_group": "transport"},
        {"month": "2021-11", "inflation": 8.6, "table_sum": 8.65, "recomputed_sum": 8.6, "largest_gap_group": "food"}]},
    "pdf_vs_same_release_excel": {"mislinked": [{"release": "2025-06", "workbook_ends": "2025-07"}]},
}}
TRADE = {"checks": {
    "row_identities": {"problems": [{"table": "1.0", "row": "2017-02", "identity": "balance = exports - imports",
                                     "printed": 2488.9, "from_parts": 2472.6, "releases": 2,
                                     "first_release": "2017-03", "last_release": "2017-04"}]},
    "subtotals": {"problems": [{"table": "2.3", "row": "2014-Q2", "columns": {"col10": {"printed": 16196.0, "sum_of_months": 16195.2}},
                                "releases": 1, "first_release": "2017-01", "last_release": "2017-01"}]},
    "agency_revision_tables": {"examples": [{"release": "2026-06", "month": "2026-04", "side": "previous digest",
                                             "measure": "trade_balance", "table_a": -2307.9, "table_1": -2198.7,
                                             "compared_with": "2026-05"}]},
    "pdf_vs_same_release_excel": {"by_workbook": {"2026-02": {"examples": [
        {"workbook": "2026-02", "month": "2026-01", "measure": "diamond_exports", "pdf": 2624.6, "excel": 2924.855}]}}},
    "exports_by_group": {"problems": [{"table": "2.2", "row": "2023-08", "identity": "total equals Table 1.0 total exports",
                                       "printed": 6634.7, "from_parts": 7680.1, "releases": 1,
                                       "first_release": "2023-10", "last_release": "2023-10"}]},
}}


def test_cpi_entries():
    rows = errata.cpi_errata(CPI)
    assert [r["what"] for r in rows] == ["all items inflation rate", "sum of group contributions",
                                         "Excel tables linked beside the release"]  # 2021-11 is within rounding
    assert rows[0]["difference"] == -0.28 and rows[0]["releases"] == 20


def test_trade_entries_name_columns_and_tables():
    rows = errata.trade_errata(TRADE)
    whats = {r["table"]: r["what"] for r in rows}
    assert whats["Table 1.0"] == "trade balance"
    assert whats["Table 2.3"] == "diamond exports HS 71023100 subtotal"  # col10 named by its HS code
    assert whats["Table A (data revision)"] == "trade balance, previous digest"
    assert whats["Table 2.3 (PDF against Excel)"] == "diamond exports"
    assert whats["Table 2.2"] == "total equals Table 1.0 total exports"
    excel = next(r for r in rows if r["table"].endswith("Excel)"))
    assert excel["should_be"] == 2924.9 and excel["difference"] == -300.3


def test_run_writes_sorted_files(tmp_path):
    (tmp_path / "cpi_checks.json").write_text(json.dumps(CPI))
    (tmp_path / "trade_checks.json").write_text(json.dumps(TRADE))
    summary = errata.run(tmp_path)
    assert summary == {"errata": 8, "by_series": {"CPI": 3, "Trade": 5}, "first": "2013-11", "last": "2026-06"}
    rows = list(csv.DictReader(open(tmp_path / "agency_errata.csv")))
    assert [r["first_release"] for r in rows] == sorted(r["first_release"] for r in rows)
    assert json.loads((tmp_path / "agency_errata.json").read_text())[0]["series"] == "CPI"


def test_gdp_entries_from_quarters_that_dont_add_up():
    report = {"checks": {"quarters_add_up_to_year": {"problems": [
        {"release": "2024-Q1", "year": "2020", "measure": "gdp", "printed": 167720.3, "sum_of_quarters": 167725.9}]}}}
    (row,) = errata.gdp_errata(report)
    assert row["series"] == "GDP" and row["what"] == "GDP, whole year" and row["difference"] == -5.6
