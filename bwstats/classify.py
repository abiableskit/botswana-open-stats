"""Infer which statistical series a file belongs to and the period it covers, from its name."""

from __future__ import annotations

import re

# Ordered: first match wins. Codes are stable identifiers used in the warehouse.
SERIES_RULES: list[tuple[str, str]] = [
    ("CPI", r"consumer\s*price\s*index|\bcpi\b"),
    ("TRADE", r"merchandise\s*trade|trade\s*statistics|\bb?imts\b"),
    ("GDP", r"gross\s*domestic\s*product|\bgdp\b|national\s*accounts"),
    ("MINING_INDEX", r"mining\s*production|index\s*of\s*the\s*physical\s*volume"),
    ("FORMAL_EMPLOYMENT", r"formal\s*sector\s*employment"),
    ("LABOUR", r"labour\s*force|employment|unemployment|\bqmlfs\b|\bqlfs\b"),
    ("PPI", r"producer\s*price"),
    ("ELECTRICITY", r"electricity|energy"),
    ("TRANSPORT", r"transport|infrastructure"),
    ("TOURISM", r"tourism|tourist"),
    ("AGRICULTURE", r"agricultur|livestock|crop"),
    ("VITAL", r"vital\s*stat|marriage|birth|death"),
    ("CENSUS", r"census"),
    ("CATALOGUE", r"catalogue|annual\s*report"),
]

MONTHS = {m: i for i, m in enumerate(
    ["january", "february", "march", "april", "may", "june", "july",
     "august", "september", "october", "november", "december"], start=1)}
MONTH_ABBR = {m[:3]: i for m, i in MONTHS.items()}


def classify_series(text: str) -> str:
    t = text.lower()
    for code, pattern in SERIES_RULES:
        if re.search(pattern, t):
            return code
    return "OTHER"


def infer_period(text: str) -> str | None:
    """Return 'YYYY-MM', 'YYYY-Qn' or 'YYYY'. Ranges like 'January-December 2025' resolve to the year."""
    t = text.lower().replace("_", " ")
    year_m = re.findall(r"(?<!\d)(20\d{2}|19\d{2})(?!\d)", t)
    if not year_m:
        return None
    year = year_m[-1]

    q = re.search(r"(?:\bq|quarter\s*)([1-4])\b", t)
    if q:
        return f"{year}-Q{q.group(1)}"

    months = re.findall(r"\b(" + "|".join(MONTHS) + r")\b", t)
    if len(set(months)) > 1:  # a range of months -> annual
        return year
    if months:
        return f"{year}-{MONTHS[months[0]]:02d}"
    abbr = re.findall(r"\b(" + "|".join(MONTH_ABBR) + r")\b", t)
    if len(set(abbr)) == 1:
        return f"{year}-{MONTH_ABBR[abbr[0]]:02d}"
    return year
