"""Replace the database contents with the CSVs in published/series.

    DATABASE_URL=... uv run python load.py

Everything happens in one transaction: if any step fails, the old data stays.
"""
import csv
import os
from collections import Counter
from pathlib import Path

import psycopg

HERE = Path(__file__).resolve().parent
DATA = HERE.parent / "published" / "series"


def read(name, data=DATA):
    with open(data / name, newline="", encoding="utf-8") as f:
        yield from csv.DictReader(f)


def values(data=DATA):
    """(topic, measure, unit, frequency, period, release, base, value) for every printed value."""
    for r in read("cpi_all_vintages.csv", data):
        for col, unit in (("index", "index"), ("inflation", "% on a year earlier")):
            yield ("cpi", f"{r['measure']}.{col}", unit, "monthly",
                   r["month"], r["release"], r["base"], r[col])
    for r in read("trade_all_vintages.csv", data):
        yield ("trade", r["measure"], "million pula", "monthly",
               r["month"], r["release"], None, r["value"])
    for r in read("gdp_all_vintages.csv", data):
        frequency = "quarterly" if "Q" in r["period"] else "annual"
        yield ("gdp", f"{r['measure']}.{frequency}", "million pula, constant prices", frequency,
               r["period"], r["release"], r["base"], r["value"])


def load(con, data=DATA):
    series, observations, seen = {}, [], Counter()
    for topic, measure, unit, frequency, period, release, base, value in values(data):
        if value == "":
            continue
        sid = f"{topic}.{measure}"
        series[sid] = (sid, topic, measure, unit, frequency)
        seen[sid, period, release] += 1
        observations.append((sid, period, release, seen[sid, period, release], base, float(value)))
    missing = {"cpi", "trade", "gdp"} - {s[1] for s in series.values()}
    if missing:
        raise SystemExit(f"No values for {sorted(missing)}; database left unchanged")
    errata = [(r["series"].lower(), r["publication"], r["first_release"], r["last_release"],
               r["table"], r["period"], r["what"], r["printed"], r["should_be"], r["evidence"])
              for r in read("agency_errata.csv", data)]

    with con.transaction(), con.cursor() as cur:
        cur.execute((HERE / "schema.sql").read_text(encoding="utf-8"))
        cur.execute("TRUNCATE errata, observations, series")
        for table, rows in (("series", series.values()), ("observations", observations), ("errata", errata)):
            with cur.copy(f"COPY {table} FROM STDIN") as copy:
                for row in rows:
                    copy.write_row(row)
    return {"series": len(series), "observations": len(observations), "errata": len(errata)}


if __name__ == "__main__":
    with psycopg.connect(os.environ["DATABASE_URL"]) as connection:
        print(load(connection))
