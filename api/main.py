"""Read-only API over published/series. Run: uvicorn api.main:app --reload"""
import math
import os
import time
from pathlib import Path
from typing import Annotated, Literal

import duckdb
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

HERE = Path(__file__).resolve().parent
DATA = Path(os.environ.get("BWSTATS_DATA", HERE.parent / "published" / "series"))

RATE_LIMIT = int(os.environ.get("RATE_LIMIT", 60))  # requests per client
RATE_WINDOW = 60                                     # seconds
MAX_CLIENTS = 10_000                                 # caps memory use

# Both statements are required by https://www.statsbots.org.bw/terms-use
ATTRIBUTION = {
    "source": "Statistics Botswana",
    "source_url": "https://www.statsbots.org.bw/",
    "terms": "https://www.statsbots.org.bw/terms-use",
    "notice": ("Basic data from Statistics Botswana. The extraction, checks, revision history and "
               "error list are Botswana Open Stats' own independent processing of that data. "
               "Unofficial, and not endorsed by Statistics Botswana."),
}

Period = Annotated[str | None, Query(pattern=r"^\d{4}(-(0[1-9]|1[0-2])|-Q[1-4])?$")]


def build(data: Path) -> duckdb.DuckDBPyConnection:
    """Load the checked CSVs into an in-memory database."""
    con = duckdb.connect()
    con.execute((HERE / "schema.sql").read_text())

    def csv(name):
        path = str(data / name).replace("'", "''")
        return f"read_csv('{path}', header=true, all_varchar=true)"

    con.execute(f"""
        CREATE TEMP TABLE raw AS
        SELECT 'cpi' AS topic, measure || '.index' AS measure, 'index' AS unit,
               'monthly' AS frequency, month AS period, release, base,
               TRY_CAST("index" AS DOUBLE) AS value
        FROM {csv('cpi_all_vintages.csv')}
        UNION ALL
        SELECT 'cpi', measure || '.inflation', '% on a year earlier',
               'monthly', month, release, base, TRY_CAST(inflation AS DOUBLE)
        FROM {csv('cpi_all_vintages.csv')}
        UNION ALL
        SELECT 'trade', measure, 'million pula', 'monthly', month, release, NULL,
               TRY_CAST(value AS DOUBLE)
        FROM {csv('trade_all_vintages.csv')}
        UNION ALL
        SELECT 'gdp',
               measure || CASE WHEN period LIKE '%Q%' THEN '.quarterly' ELSE '.annual' END,
               'million pula, constant prices',
               CASE WHEN period LIKE '%Q%' THEN 'quarterly' ELSE 'annual' END,
               period, release, base, TRY_CAST(value AS DOUBLE)
        FROM {csv('gdp_all_vintages.csv')}
    """)
    con.execute("""INSERT INTO series
        SELECT DISTINCT topic || '.' || measure, topic, measure, unit, frequency FROM raw""")
    con.execute("""INSERT INTO observations
        SELECT topic || '.' || measure, period, release, base, value,
               row_number() OVER (PARTITION BY topic, measure, period, release ORDER BY rowid)
        FROM raw WHERE value IS NOT NULL""")
    con.execute(f"""INSERT INTO errata
        SELECT lower(series), publication, first_release, last_release, "table",
               period, what, printed, should_be, evidence
        FROM {csv('agency_errata.csv')}""")
    con.execute("DROP TABLE raw")
    return con


db = build(DATA)
app = FastAPI(title="Botswana Open Stats API", version="0.1.0",
              description=f"{ATTRIBUTION['notice']} Terms: {ATTRIBUTION['terms']}")
hits: dict[str, tuple[int, int]] = {}  # client -> (window, requests); one process only


@app.middleware("http")
async def rate_limit(request: Request, call_next):
    if request.url.path == "/health":  # hosts poll this
        return await call_next(request)
    now = time.time()
    window = int(now // RATE_WINDOW)
    client = request.client.host if request.client else "unknown"
    seen, count = hits.get(client, (window, 0))
    count = count + 1 if seen == window else 1
    if client not in hits and len(hits) >= MAX_CLIENTS:
        for key in [k for k, (w, _) in hits.items() if w != window]:
            del hits[key]
        if len(hits) >= MAX_CLIENTS:
            return JSONResponse({"detail": "Server busy"}, 503, {"Retry-After": "60"})
    hits[client] = (window, count)
    if count > RATE_LIMIT:
        wait = math.ceil((window + 1) * RATE_WINDOW - now)
        return JSONResponse({"detail": f"Limit is {RATE_LIMIT} requests a minute"},
                            429, {"Retry-After": str(wait)})
    response = await call_next(request)
    response.headers["X-RateLimit-Limit"] = str(RATE_LIMIT)
    response.headers["X-RateLimit-Remaining"] = str(RATE_LIMIT - count)
    return response


# Added after the limiter so that 429 replies carry CORS headers too
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["GET"])


def rows(sql, params=()):
    cur = db.cursor().execute(sql, params)
    names = [c[0] for c in cur.description]
    return [dict(zip(names, r)) for r in cur.fetchall()]


def get_series(series_id):
    found = rows("SELECT * FROM series WHERE id = ?", [series_id])
    if not found:
        raise HTTPException(404, f"Unknown series '{series_id}'. See /v1/series")
    return found[0]


@app.get("/health")
def health():
    return {"status": "ok", "latest_release": {r["topic"]: r["latest"] for r in rows(
        """SELECT topic, max(release) AS latest FROM observations
           JOIN series ON id = series_id GROUP BY topic ORDER BY topic""")}}


@app.get("/v1/series")
def list_series(topic: Literal["cpi", "trade", "gdp"] | None = None):
    return {"attribution": ATTRIBUTION, "data": rows("""
        SELECT s.*, min(period) AS first_period, max(period) AS last_period
        FROM series s JOIN observations ON id = series_id
        WHERE ? IS NULL OR topic = ? GROUP BY ALL ORDER BY id""", [topic, topic])}


@app.get("/v1/series/{series_id}")
def observations(series_id: str,
                 start: Annotated[Period, Query(alias="from")] = None,
                 end: Annotated[Period, Query(alias="to")] = None,
                 as_of: Period = None):
    """Latest values, or with as_of, the values as they stood at that release."""
    meta = get_series(series_id)
    data = rows("""
        SELECT period, value, base, release FROM observations
        WHERE series_id = ?
          AND (? IS NULL OR period >= ?)
          AND (? IS NULL OR period <= ? || '~')
          AND (? IS NULL OR release <= ? || '~')
        QUALIFY row_number() OVER (PARTITION BY period ORDER BY release DESC, printing) = 1
        ORDER BY period""", [series_id, start, start, end, end, as_of, as_of])
    return {"attribution": ATTRIBUTION, "series": meta, "as_of": as_of, "count": len(data), "data": data}


@app.get("/v1/series/{series_id}/revisions/{period}")
def revisions(series_id: str, period: str):
    """Every value printed for one period, oldest release first."""
    meta = get_series(series_id)
    data = rows("""SELECT release, printing, base, value FROM observations
        WHERE series_id = ? AND period = ? ORDER BY release, printing""", [series_id, period])
    if not data:
        raise HTTPException(404, f"No values for {period}")
    return {"attribution": ATTRIBUTION, "series": meta, "period": period, "data": data}


@app.get("/v1/errata")
def errata(topic: Literal["cpi", "trade", "gdp"] | None = None):
    return {"attribution": ATTRIBUTION, "data": rows("""SELECT * FROM errata WHERE ? IS NULL OR topic = ?
        ORDER BY topic, first_release, period""", [topic, topic])}
