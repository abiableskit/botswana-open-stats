"""Read-only API over the Postgres tables that load.py fills.

    DATABASE_URL=... uv run uvicorn main:app --reload
"""
import math
import os
import time
from contextlib import asynccontextmanager
from typing import Annotated, Literal

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

RATE_LIMIT = int(os.environ.get("RATE_LIMIT", 60))  # requests per client
RATE_WINDOW = 60                                     # seconds
MAX_CLIENTS = 10_000                                 # caps memory use
# Header in which the host's proxy puts the visitor's address. Leave unset until you've confirmed
# the host sets it: visitors can fake any other header.
CLIENT_IP_HEADER = os.environ.get("CLIENT_IP_HEADER")

# Both statements are required by https://www.statsbots.org.bw/terms-use
ATTRIBUTION = {
    "source": "Statistics Botswana",
    "source_url": "https://www.statsbots.org.bw/",
    "terms": "https://www.statsbots.org.bw/terms-use",
    "notice": ("Basic data from Statistics Botswana. The extraction, checks, revision history and "
               "error list are Botswana Open Stats' own independent processing of that data. "
               "Unofficial, and not endorsed by Statistics Botswana."),
}

Topic = Literal["cpi", "trade", "gdp"] | None
Period = Annotated[str | None, Query(pattern=r"^\d{4}(-(0[1-9]|1[0-2])|-Q[1-4])?$")]


def configure(con):
    con.read_only = True


# prepare_threshold=None: safe with Neon's pooled connection string.
# Small pool: every running copy of the function opens its own.
pool = ConnectionPool(os.environ["DATABASE_URL"], min_size=0, max_size=4, open=False, configure=configure,
                      check=ConnectionPool.check_connection,
                      kwargs={"row_factory": dict_row, "prepare_threshold": None})


@asynccontextmanager
async def lifespan(_):
    pool.open()
    yield
    pool.close()


app = FastAPI(title="Botswana Open Stats API", version="0.2.0", lifespan=lifespan,
              description=f"{ATTRIBUTION['notice']} Terms: {ATTRIBUTION['terms']}")
hits: dict[str, tuple[int, int]] = {}  # client -> (window, requests); counted per running copy


@app.middleware("http")
async def rate_limit(request: Request, call_next):
    if request.url.path == "/health":  # hosts poll this
        return await call_next(request)
    now = time.time()
    window = int(now // RATE_WINDOW)
    client = request.client.host if request.client else "unknown"
    if CLIENT_IP_HEADER and (forwarded := request.headers.get(CLIENT_IP_HEADER)):
        client = forwarded.split(",")[-1].strip()  # the last entry is the one the proxy added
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


def rows(sql, params=None):
    with pool.connection() as con:
        return con.execute(sql, params).fetchall()


def get_series(series_id):
    found = rows("SELECT * FROM series WHERE id = %s", [series_id])
    if not found:
        raise HTTPException(404, f"Unknown series '{series_id}'. See /v1/series")
    return found[0]


@app.get("/health")
def health():
    return {"status": "ok", "latest_release": {r["topic"]: r["latest"] for r in rows(
        """SELECT topic, max(release) AS latest FROM observations
           JOIN series ON id = series_id GROUP BY topic ORDER BY topic""")}}


@app.get("/v1/series")
def list_series(topic: Topic = None):
    return {"attribution": ATTRIBUTION, "data": rows("""
        SELECT s.*, min(period) AS first_period, max(period) AS last_period
        FROM series s JOIN observations ON s.id = series_id
        WHERE %(topic)s::text IS NULL OR topic = %(topic)s
        GROUP BY s.id ORDER BY s.id""", {"topic": topic})}


@app.get("/v1/series/{series_id}")
def observations(series_id: str,
                 start: Annotated[Period, Query(alias="from")] = None,
                 end: Annotated[Period, Query(alias="to")] = None,
                 as_of: Period = None):
    """Latest values, or with as_of, the values as they stood at that release."""
    meta = get_series(series_id)
    # '~' sorts after every character used in a period, so to=2020 includes all of 2020
    data = rows("""
        SELECT DISTINCT ON (period) period, value, base, release FROM observations
        WHERE series_id = %(id)s
          AND (%(start)s::text IS NULL OR period >= %(start)s)
          AND (%(end)s::text IS NULL OR period <= %(end)s || '~')
          AND (%(as_of)s::text IS NULL OR release <= %(as_of)s || '~')
        ORDER BY period, release DESC, printing""",
        {"id": series_id, "start": start, "end": end, "as_of": as_of})
    return {"attribution": ATTRIBUTION, "series": meta, "as_of": as_of, "count": len(data), "data": data}


@app.get("/v1/series/{series_id}/revisions/{period}")
def revisions(series_id: str, period: str):
    """Every value printed for one period, oldest release first."""
    meta = get_series(series_id)
    data = rows("""SELECT release, printing, base, value FROM observations
        WHERE series_id = %s AND period = %s ORDER BY release, printing""", [series_id, period])
    if not data:
        raise HTTPException(404, f"No values for {period}")
    return {"attribution": ATTRIBUTION, "series": meta, "period": period, "data": data}


@app.get("/v1/errata")
def errata(topic: Topic = None):
    return {"attribution": ATTRIBUTION, "data": rows("""
        SELECT * FROM errata WHERE %(topic)s::text IS NULL OR topic = %(topic)s
        ORDER BY topic, first_release, period""", {"topic": topic})}
