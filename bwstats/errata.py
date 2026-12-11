"""A dated list of errors in the agency's own tables, from the CPI, trade and GDP check reports.

Every entry is something a published table contradicts within itself or against another table the agency
published: a row that doesn't add up, a subtotal that isn't the sum of its months, an inflation rate the
index doesn't support, a revision table that disagrees with the digests it summarises. Differences caused by
rounding are below the checks' tolerances and don't appear. Revisions between releases are not errors and
aren't listed.

    python -m bwstats errata        # reads the check reports in data/open/series/, writes agency_errata.*
"""

from __future__ import annotations

import csv
import json
from pathlib import Path

from .trade import DIAMOND_COLUMNS

FIELDS = ["series", "publication", "first_release", "last_release", "releases", "table", "period", "what",
          "printed", "should_be", "difference", "evidence"]


def _diff(a, b):
    return round(a - b, 3) if isinstance(a, (int, float)) and isinstance(b, (int, float)) else None


def cpi_errata(report: dict) -> list[dict]:
    c = report["checks"]
    out = []
    for p in c["arithmetic"].get("problems", []):
        out.append({
            "series": "CPI", "publication": "Consumer Price Index", "first_release": p["first_release"],
            "last_release": p["last_release"], "releases": p["releases"], "table": "tradeability table",
            "period": p["month"], "what": f"{p['measure'].replace('_', ' ')} inflation rate",
            "printed": p["published"], "should_be": p["implied"], "difference": _diff(p["published"], p["implied"]),
            "evidence": "the published index against the same month a year earlier",
        })
    con = c.get("contributions_add_up_to_inflation") or {}
    for e in con.get("examples", []):
        if abs(e["table_sum"] - e["inflation"]) <= 0.1:
            continue
        out.append({
            "series": "CPI", "publication": "Consumer Price Index", "first_release": e["month"],
            "last_release": e["month"], "releases": 1, "table": "contributions to inflation", "period": e["month"],
            "what": "sum of group contributions", "printed": e["table_sum"], "should_be": e["inflation"],
            "difference": _diff(e["table_sum"], e["inflation"]),
            "evidence": f"the published all-items inflation rate; recomputing from group indices and weights gives "
                        f"{e['recomputed_sum']} (largest gap: {e['largest_gap_group'].replace('_', ' ')})",
        })
    for m in c["pdf_vs_same_release_excel"].get("mislinked", []):
        out.append({
            "series": "CPI", "publication": "Consumer Price Index", "first_release": m["release"],
            "last_release": m["release"], "releases": 1, "table": "website link", "period": m["release"],
            "what": "Excel tables linked beside the release", "printed": m["workbook_ends"], "should_be": m["release"],
            "difference": None, "evidence": "the linked workbook's own last month",
        })
    return out


_TRADE_WHAT = {
    "balance = exports - imports": ("trade balance", "total exports minus imports (CIF) in the same row"),
    "imports cif = fob + freight + insurance": ("imports CIF", "imports FOB plus freight and insurance in the same row"),
    "total exports = domestic + re-exports": ("total exports", "domestic exports plus re-exports in the same row"),
    "diamond exports = sum of HS codes": ("diamond exports", "the sum of the diamond HS codes in the same row"),
    "cif = fob + freight + insurance": ("imports CIF", "imports FOB plus freight and insurance in the same row"),
    "total = domestic + re-exports": ("total exports", "domestic exports plus re-exports in the same row"),
    "diamond imports = sum of HS codes": ("diamond imports", "the sum of the diamond HS codes in the same row"),
}


def trade_errata(report: dict) -> list[dict]:
    c = report["checks"]
    out = []
    for p in c["row_identities"].get("problems", []):
        what, evidence = _TRADE_WHAT.get(p["identity"], (p["identity"], "the other cells in the same row"))
        out.append({
            "series": "Trade", "publication": "International Merchandise Trade Statistics monthly digest",
            "first_release": p["first_release"], "last_release": p["last_release"], "releases": p["releases"],
            "table": f"Table {p['table']}", "period": p["row"], "what": what, "printed": p["printed"],
            "should_be": p["from_parts"], "difference": _diff(p["printed"], p["from_parts"]), "evidence": evidence,
        })
    for p in c["subtotals"].get("problems", []):
        for col, v in p["columns"].items():
            if col.startswith("col") and col[3:].isdigit():  # reports written before columns were named
                col = DIAMOND_COLUMNS[int(col[3:]) - 1] if p["table"] == "2.3" else col
            col = col.replace("_7102", " HS 7102")
            out.append({
                "series": "Trade", "publication": "International Merchandise Trade Statistics monthly digest",
                "first_release": p["first_release"], "last_release": p["last_release"], "releases": p["releases"],
                "table": f"Table {p['table']}", "period": p["row"], "what": f"{col.replace('_', ' ')} subtotal",
                "printed": v["printed"], "should_be": v["sum_of_months"], "difference": _diff(v["printed"], v["sum_of_months"]),
                "evidence": "the sum of the months it covers, in the same table",
            })
    for e in c["agency_revision_tables"].get("examples", []):
        out.append({
            "series": "Trade", "publication": "International Merchandise Trade Statistics monthly digest",
            "first_release": e["release"], "last_release": e["release"], "releases": 1, "table": "Table A (data revision)",
            "period": e["month"], "what": f"{e['measure'].replace('_', ' ')}, {e['side']}", "printed": e["table_a"],
            "should_be": e["table_1"], "difference": _diff(e["table_a"], e["table_1"]),
            "evidence": f"Table 1.0 of the {e['compared_with']} digest",
        })
    for wb, w in (c["pdf_vs_same_release_excel"].get("by_workbook") or {}).items():
        for e in w.get("examples", []):
            out.append({
                "series": "Trade", "publication": "International Merchandise Trade Statistics monthly digest",
                "first_release": wb, "last_release": wb, "releases": 1, "table": "Table 2.3 (PDF against Excel)",
                "period": e["month"], "what": e["measure"].replace("_", " "), "printed": e["pdf"],
                "should_be": round(e["excel"], 1), "difference": _diff(e["pdf"], round(e["excel"], 1)),
                "evidence": "the Excel tables published with the same digest",
            })
    for p in (c.get("exports_by_group") or {}).get("problems", []):
        out.append({
            "series": "Trade", "publication": "International Merchandise Trade Statistics monthly digest",
            "first_release": p["first_release"], "last_release": p["last_release"], "releases": p["releases"],
            "table": "Table 2.2", "period": p["row"], "what": p["identity"], "printed": p["printed"],
            "should_be": p["from_parts"], "difference": _diff(p["printed"], p["from_parts"]),
            "evidence": "other tables in the same digest",
        })
    return out


def gdp_errata(report: dict) -> list[dict]:
    out = []
    for p in report["checks"]["quarters_add_up_to_year"].get("problems", []):
        out.append({
            "series": "GDP", "publication": "Gross Domestic Product", "first_release": p["release"],
            "last_release": p["release"], "releases": 1, "table": "Table 3 (constant prices)", "period": p["year"],
            "what": f"{'GDP' if p['measure'] == 'gdp' else p['measure']}, whole year",
            "printed": p["printed"], "should_be": p["sum_of_quarters"],
            "difference": _diff(p["printed"], p["sum_of_quarters"]),
            "evidence": "the sum of the year's four quarters in the same table",
        })
    return out


def run(series_dir: Path) -> dict:
    rows = []
    for name, fn in (("cpi_checks.json", cpi_errata), ("trade_checks.json", trade_errata),
                     ("gdp_checks.json", gdp_errata)):
        path = series_dir / name
        if path.exists():
            rows += fn(json.loads(path.read_text()))
    rows.sort(key=lambda r: (r["first_release"], r["series"], r["period"]))
    with open(series_dir / "agency_errata.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        w.writerows(rows)
    (series_dir / "agency_errata.json").write_text(json.dumps(rows, indent=1))
    by_series: dict[str, int] = {}
    for r in rows:
        by_series[r["series"]] = by_series.get(r["series"], 0) + 1
    return {"errata": len(rows), "by_series": by_series,
            "first": rows[0]["first_release"] if rows else None, "last": rows[-1]["first_release"] if rows else None}
