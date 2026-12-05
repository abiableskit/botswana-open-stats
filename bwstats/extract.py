"""Extract tables from PDF releases into a tidy long format.

Every non-empty cell becomes one row: (page, table, row, col, header, raw value,
parsed number). Keeping the raw text alongside the parsed number means nothing
is lost when the parser guesses wrong, and analysts can re-parse later.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

import pdfplumber

_NUM = re.compile(r"^\(?-?[\d\s,]*\.?\d+\)?%?$")


def parse_number(raw: str | None) -> float | None:
    """Statistics Botswana uses ',' for thousands and '.' for decimals.
    '(1,953.1)' -> -1953.1 ; 'P67,538.5' -> 67538.5 ; '6.2%' -> 6.2 ; '-', '..', 'n/a' -> None."""
    if raw is None:
        return None
    s = raw.strip().replace("−", "-")
    if s[:1] == "P":  # Pula prefix
        s = s[1:].strip()
    if not s or not _NUM.match(s):
        return None
    neg = s.startswith("(") and s.endswith(")")
    s = s.strip("()%").replace(",", "").replace(" ", "")
    try:
        v = float(s)
    except ValueError:
        return None
    return -v if neg else v


@dataclass
class Cell:
    page: int
    table_idx: int
    row_idx: int
    col_idx: int
    row_label: str | None
    col_header: str | None
    value_raw: str
    value_num: float | None


def _norm(x) -> str | None:
    if x is None:
        return None
    s = " ".join(str(x).split())
    return s or None


def extract_cells(pdf_path: str, max_pages: int | None = None) -> tuple[list[Cell], int]:
    """Return (cells, page_count). Header = first row of each table; row label = first column."""
    cells: list[Cell] = []
    with pdfplumber.open(pdf_path) as pdf:
        pages = pdf.pages if max_pages is None else pdf.pages[:max_pages]
        for pno, page in enumerate(pages, start=1):
            for tno, table in enumerate(page.extract_tables(), start=1):
                rows = [[_norm(c) for c in r] for r in table if r and any(c not in (None, "") for c in r)]
                if len(rows) < 2:
                    continue
                header = rows[0]
                for rno, row in enumerate(rows[1:], start=1):
                    label = row[0] if row else None
                    for cno, val in enumerate(row):
                        if val is None:
                            continue
                        cells.append(Cell(
                            page=pno, table_idx=tno, row_idx=rno, col_idx=cno,
                            row_label=label,
                            col_header=header[cno] if cno < len(header) else None,
                            value_raw=val, value_num=parse_number(val),
                        ))
        return cells, len(pdf.pages)
