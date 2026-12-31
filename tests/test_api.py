import csv

import pytest
from fastapi.testclient import TestClient

from api import main
from api.main import DATA, app

client = TestClient(app)


@pytest.fixture(autouse=True)
def fresh_limits(monkeypatch):
    main.hits.clear()
    monkeypatch.setattr(main.time, "time", lambda: 1_000_000.0)


def get(path, **params):
    r = client.get(path, params=params)
    assert r.status_code == 200, r.text
    return r.json()


def published(name):
    with open(DATA / name, newline="") as f:
        return list(csv.DictReader(f))


def expected():
    out = {}
    for r in published("cpi_monthly.csv"):
        for col in ("index", "inflation"):
            if r[col]:
                out.setdefault(f"cpi.{r['measure']}.{col}", {})[r["month"]] = float(r[col])
    for r in published("trade_monthly.csv"):
        out.setdefault(f"trade.{r['measure']}", {})[r["month"]] = float(r["value"])
    for r in published("gdp_quarterly.csv"):
        freq = "quarterly" if "Q" in r["period"] else "annual"
        out.setdefault(f"gdp.{r['measure']}.{freq}", {})[r["period"]] = float(r["value"])
    return out


@pytest.mark.parametrize("series_id,want", expected().items())
def test_latest_values_match_published_files(series_id, want):
    got = {d["period"]: d["value"] for d in get(f"/v1/series/{series_id}")["data"]}
    assert got == want


def test_range_includes_whole_end_year():
    d = get("/v1/series/cpi.all_items.inflation", **{"from": "2020", "to": "2020"})
    assert [x["period"] for x in d["data"]] == [f"2020-{m:02}" for m in range(1, 13)]


def test_as_of_hides_later_releases():
    d = get("/v1/series/trade.total_exports", as_of="2020-06")
    assert d["data"] and all(x["release"] <= "2020-06" for x in d["data"])


def test_revisions_in_release_order():
    rel = [x["release"] for x in get("/v1/series/trade.total_exports/revisions/2016-04")["data"]]
    assert len(rel) > 1 and rel == sorted(rel)


def test_bad_requests():
    assert client.get("/v1/series/nope").status_code == 404
    assert client.get("/v1/series/trade.total_exports?from=2020-13").status_code == 422
    assert client.post("/v1/series").status_code == 405


def test_errata_and_health():
    assert len(get("/v1/errata")["data"]) == len(published("agency_errata.csv"))
    assert get("/health")["status"] == "ok"


def test_rate_limit(monkeypatch):
    monkeypatch.setattr(main, "RATE_LIMIT", 3)
    assert [client.get("/v1/series").status_code for _ in range(4)] == [200, 200, 200, 429]
    blocked = client.get("/v1/series", headers={"Origin": "https://example.com"})
    assert int(blocked.headers["Retry-After"]) > 0
    assert blocked.headers["access-control-allow-origin"] == "*"
    assert client.get("/health").status_code == 200
    assert TestClient(app, client=("10.0.0.2", 1)).get("/v1/series").status_code == 200
    monkeypatch.setattr(main.time, "time", lambda: 1_000_060.0)
    assert client.get("/v1/series").status_code == 200


def test_client_table_is_bounded(monkeypatch):
    monkeypatch.setattr(main, "MAX_CLIENTS", 1)
    assert client.get("/v1/series").status_code == 200
    assert TestClient(app, client=("10.0.0.2", 1)).get("/v1/series").status_code == 503
    assert len(main.hits) == 1


@pytest.mark.parametrize("path", [
    "/v1/series", "/v1/series/trade.total_exports",
    "/v1/series/trade.total_exports/revisions/2016-04", "/v1/errata"])
def test_every_data_response_credits_the_source(path):
    credit = get(path)["attribution"]
    assert credit["source"] == "Statistics Botswana"
    assert "own independent processing" in credit["notice"]
