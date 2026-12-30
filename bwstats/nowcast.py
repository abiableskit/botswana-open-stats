"""Nowcast real GDP growth before the agency publishes it, from the monthly trade digests.

The trade digest for a quarter's last month comes out several weeks before that quarter's GDP release. The
nowcast uses only what was published by then:

- target: real GDP growth on the same quarter a year earlier, as first published (the number the nowcast is
  trying to anticipate);
- indicators: growth of diamond exports, other exports and imports over the same quarter a year earlier, all
  taken from the digest for the quarter's last month (that is, as first printed, not as later revised);
- baseline: "no change", the previous quarter's growth as first published, which is what a reader would
  have had otherwise.

The method was fixed before looking at results: ordinary least squares on the three indicators, refitted
every quarter on all earlier quarters (at least MIN_TRAIN of them), so every back-test error is out of sample.

    python -m bwstats nowcast        # reads gdp_all_vintages, trade_all_vintages; writes nowcast.json
"""

from __future__ import annotations

import csv
import json
import random
from collections import defaultdict
from pathlib import Path
from statistics import mean

MIN_TRAIN = 12
FEATURES = ["diamond_exports", "non_diamond_exports", "imports_cif"]


def q_of(month: str) -> str:
    y, m = int(month[:4]), int(month[5:7])
    return f"{y}-Q{(m - 1) // 3 + 1}"


def q_add(q: str, k: int) -> str:
    y, n = int(q[:4]), int(q[-1])
    i = y * 4 + n - 1 + k
    return f"{i // 4}-Q{i % 4 + 1}"


def q_months(q: str) -> list[str]:
    y, n = int(q[:4]), int(q[-1])
    return [f"{y}-{3 * (n - 1) + k:02d}" for k in (1, 2, 3)]


def gdp_first_growth(rows: list[dict]) -> dict[str, float]:
    """Growth of quarter q over q-4 as printed in the release for quarter q (its first print)."""
    by_rel: dict[str, dict[str, float]] = defaultdict(dict)
    for r in rows:
        if r["measure"] == "gdp" and "-Q" in r["period"]:
            by_rel[r["release"]][r["period"]] = float(r["value"])
    out = {}
    for rel, levels in by_rel.items():
        prev = levels.get(q_add(rel, -4))
        if rel in levels and prev:
            out[rel] = 100 * (levels[rel] / prev - 1)
    return out


def gdp_latest_growth(rows: list[dict]) -> dict[str, float]:
    newest = max(r["release"] for r in rows)
    levels = {r["period"]: float(r["value"]) for r in rows
              if r["release"] == newest and r["measure"] == "gdp" and "-Q" in r["period"]}
    return {q: 100 * (v / levels[q_add(q, -4)] - 1) for q, v in levels.items() if q_add(q, -4) in levels}


def trade_indicators(rows: list[dict]) -> dict[str, dict[str, float]]:
    """For each quarter: year-on-year growth of each feature over the quarter, from the digest published for
    the quarter's last month (as first printed)."""
    by_rel: dict[str, dict[tuple[str, str], float]] = defaultdict(dict)
    for r in rows:
        if r["measure"] in FEATURES:
            by_rel[r["release"]][(r["month"], r["measure"])] = float(r["value"])
    out = {}
    for rel, v in by_rel.items():
        if int(rel[5:7]) % 3:
            continue  # only the digest for a quarter's last month
        q = q_of(rel)
        now, then = q_months(q), q_months(q_add(q, -4))
        feats = {}
        for f in FEATURES:
            a = [v.get((m, f)) for m in now]
            b = [v.get((m, f)) for m in then]
            if None in a or None in b or not sum(b):
                break
            feats[f] = 100 * (sum(a) / sum(b) - 1)
        else:
            out[q] = feats
    return out


def ols(X: list[list[float]], y: list[float]) -> list[float]:
    """Least squares with an intercept, by the normal equations (k is tiny)."""
    A = [[1.0] + list(x) for x in X]
    k = len(A[0])
    M = [[sum(a[i] * a[j] for a in A) for j in range(k)] for i in range(k)]
    v = [sum(a[i] * t for a, t in zip(A, y)) for i in range(k)]
    # Gaussian elimination with partial pivoting.
    for c in range(k):
        p = max(range(c, k), key=lambda r: abs(M[r][c]))
        M[c], M[p], v[c], v[p] = M[p], M[c], v[p], v[c]
        for r in range(k):
            if r != c and M[c][c]:
                f = M[r][c] / M[c][c]
                M[r] = [a - f * b for a, b in zip(M[r], M[c])]
                v[r] -= f * v[c]
    return [v[i] / M[i][i] for i in range(k)]


def predict(beta: list[float], x: list[float]) -> float:
    return beta[0] + sum(b * xi for b, xi in zip(beta[1:], x))


def backtest(target: dict[str, float], feats: dict[str, dict[str, float]]) -> list[dict]:
    """Expanding-window, out-of-sample nowcasts for every quarter with enough history before it."""
    qs = sorted(q for q in target if q in feats and q_add(q, -1) in target)
    out = []
    for i, q in enumerate(qs):
        train = [p for p in qs[:i]]
        if len(train) < MIN_TRAIN:
            continue
        beta = ols([[feats[p][f] for f in FEATURES] for p in train], [target[p] for p in train])
        out.append({"quarter": q, "actual_first": round(target[q], 2),
                    "nowcast": round(predict(beta, [feats[q][f] for f in FEATURES]), 2),
                    "no_change": round(target[q_add(q, -1)], 2), "train_quarters": len(train)})
    return out


def _gain_ci(rows: list[dict], key: str, n: int = 2000, seed: int = 7) -> tuple[float, float]:
    """95% bootstrap interval for the mean of |no-change error| - |nowcast error| (positive: nowcast better)."""
    d = [abs(r[key] - r["no_change"]) - abs(r[key] - r["nowcast"]) for r in rows]
    rng = random.Random(seed)
    means = sorted(mean(rng.choice(d) for _ in d) for _ in range(n))
    return round(means[int(0.025 * n)], 2), round(means[int(0.975 * n)], 2)


def summarise(rows: list[dict], key: str) -> dict:
    if not rows:
        return {}
    mae = mean(abs(r[key] - r["nowcast"]) for r in rows)
    mae0 = mean(abs(r[key] - r["no_change"]) for r in rows)
    return {"quarters": len(rows), "from": rows[0]["quarter"], "to": rows[-1]["quarter"],
            "mae_nowcast": round(mae, 2), "mae_no_change": round(mae0, 2), "gain": round(mae0 - mae, 2),
            "gain_ci": _gain_ci(rows, key),
            "nowcast_closer": sum(abs(r[key] - r["nowcast"]) < abs(r[key] - r["no_change"]) for r in rows)}


def _read(path: Path) -> list[dict]:
    with open(path) as f:
        return list(csv.DictReader(f))


def run(series_dir: Path) -> dict:
    g = _read(series_dir / "gdp_all_vintages.csv")
    t = _read(series_dir / "trade_all_vintages.csv")
    first = gdp_first_growth(g)
    latest = gdp_latest_growth(g)
    feats = trade_indicators(t)
    rows = backtest(first, feats)
    for r in rows:
        r["actual_latest"] = round(latest[r["quarter"]], 2) if r["quarter"] in latest else None
    covid = {"2020-Q2", "2020-Q3", "2021-Q2"}
    calm = [r for r in rows if r["quarter"] not in covid]

    # The live nowcast: the newest quarter with trade data but no GDP release yet. Only quarters after the
    # last published one count: 2022-Q1 and Q2 have no first print (their links hold another release), so
    # they would otherwise look open for ever. When GDP has caught up with the digests, live is None.
    last_gdp = max(first, default="")
    open_q = sorted(q for q in feats if q > last_gdp)
    live = None
    if open_q:
        q = open_q[-1]
        train = sorted(p for p in first if p in feats)
        beta = ols([[feats[p][f] for f in FEATURES] for p in train], [first[p] for p in train])
        resid = [first[p] - predict(beta, [feats[p][f] for f in FEATURES]) for p in train]
        errs = sorted(abs(r["actual_first"] - r["nowcast"]) for r in rows) or sorted(abs(e) for e in resid)
        band = errs[int(0.8 * (len(errs) - 1))]
        live = {"quarter": q, "nowcast": round(predict(beta, [feats[q][f] for f in FEATURES]), 2),
                "likely_low": None, "likely_high": None, "band_from": "80% of back-test errors were smaller",
                "indicators": {f: round(feats[q][f], 1) for f in FEATURES},
                "coefficients": dict(zip(["intercept"] + FEATURES, [round(b, 3) for b in beta])),
                "last_published_quarter": last_gdp, "last_published_growth": round(first[last_gdp], 2),
                "train_quarters": len(train)}
        live["likely_low"] = round(live["nowcast"] - band, 1)
        live["likely_high"] = round(live["nowcast"] + band, 1)

    report = {
        "method": "OLS on year-on-year growth of diamond exports, other exports and imports (first prints from the "
                  "digest for the quarter's last month), refitted each quarter on all earlier quarters",
        "target": "real GDP growth on the same quarter a year earlier, as first published",
        "baseline": "no change: the previous quarter's growth as first published",
        "min_train": MIN_TRAIN,
        "all_quarters": summarise(rows, "actual_first"),
        "excluding_covid": summarise(calm, "actual_first") | {"excluded": sorted(covid & {r['quarter'] for r in rows})},
        "against_latest_estimates": summarise([r for r in rows if r["actual_latest"] is not None], "actual_latest"),
        "live": live,
        "backtest": rows,
    }
    (series_dir / "nowcast.json").write_text(json.dumps(report, indent=2))
    return {k: v for k, v in report.items() if k != "backtest"}
